"""Facts about where a repository comes from: stars, published advisories, certificates and same-named repos.

For reading only. Nothing here reaches core/verdict or an agent, so it cannot change a label. It states numbers
and signals, never that stars are real or not, or that a repository is what it claims. A section that could not
be read is "unavailable" with a reason; "none" is only used when the server answered that there is nothing.

Every address is built from the owner and repo that parse_github_url read from the link.
"""

from __future__ import annotations

import math
import re
import time
from collections.abc import Callable
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from urllib.parse import quote, urlencode

from core.trust import http
from core.trust.http import BEST_PRACTICES, GITHUB_API, REASON_TEXT, SCORECARD_API, Request, Result, Transport
from core.trust.readme import Claims, claims, read_readme
from core.workflow.fetch import parse_github_url

STEP_DEADLINE = 15.0
STARS_FOR_CHART = 50
STARS_FOR_FORK_SIGNAL = 1000
FAMOUS_STARS = 1000
HISTORY_PAGES = 4
WEEKS_PER_PAGE = 30
ADVISORIES_SHOWN = 5
TEXT_MAX = 200
PASSING_LEVELS = ("passing", "silver", "gold")

BURST_TEXT = ("7 ngày liên tiếp nhiều nhất chiếm {share}% tổng số sao. Có thể do được báo hoặc mạng xã hội nhắc "
              "tới. Dữ liệu công khai không đủ để kết luận sao thật hay ảo.")
FEW_FORKS_TEXT = ("Nhiều sao nhưng số fork dưới 1% số sao. Có thể do được báo hoặc mạng xã hội nhắc tới. "
                  "Dữ liệu công khai không đủ để kết luận sao thật hay ảo.")
LOOKALIKE_TEXT = "Tên chủ rất giống {owner}. Kiểm tra lại link."
SAME_NAME_TEXT = "Trùng tên với {repo} nhưng khác chủ. Kiểm tra đây có đúng repo bạn tìm không."
MISMATCH_TEXT = "Huy hiệu chứng chỉ trong README không khớp với nơi cấp."

_FULL_NAME = re.compile(r"[A-Za-z0-9_.-]{1,100}/[A-Za-z0-9_.-]{1,100}")


def check_trust(
    source_url: str,
    checkout: Path,
    *,
    cache_dir: Path,
    cancelled: Callable[[], bool] = lambda: False,
    transport: Transport | None = None,
    now: datetime | None = None,
    deadline: float = STEP_DEADLINE,
) -> dict[str, Any]:
    """The data of one source.trust event. A failed call shows in its section; it does not raise."""
    link = parse_github_url(source_url)
    owner, name = link.owner, link.repo
    slug = f"{owner}/{name}"
    now = now or datetime.now(timezone.utc)
    end = time.monotonic() + deadline
    used: list[Result] = []

    def fetch(requests: dict[str, Request]) -> dict[str, Result]:
        found = http.fetch_all(list(requests.values()), transport=transport or http.open_url, cache_dir=cache_dir,
                               now=now, end=end, cancelled=cancelled)
        used.extend(r for r in found.values() if r.ok)
        return {key: found[request.url] for key, request in requests.items()}

    github = f"https://{GITHUB_API}"
    base = f"{github}/repos/{slug}"
    readme = read_readme(checkout)
    mentioned = claims(readme, {slug.lower()})
    search = urlencode({"q": f"{name} in:name stars:>={FAMOUS_STARS}", "sort": "stars", "order": "desc",
                        "per_page": 100})
    first = {
        "repo": Request(base, _is_repo),
        "advisories": Request(f"{base}/security-advisories?state=published&sort=published&direction=desc"
                              f"&per_page={ADVISORIES_SHOWN}", _is_list),
        "search": Request(f"{github}/search/repositories?{search}", _is_search),
        "scorecard": Request(f"https://{SCORECARD_API}/projects/github.com/{slug}", _is_scorecard, missing_ok=True),
    }
    for number, _ in mentioned.badges:
        first[f"bp:{number}"] = Request(f"https://{BEST_PRACTICES}/projects/{number}.json", _is_project)
    if not mentioned.badges:
        pq = quote(f"https://github.com/{slug}", safe="")
        first["bp_search"] = Request(f"https://{BEST_PRACTICES}/projects.json?pq={pq}", _is_list)
    answers = fetch(first)

    repo = answers["repo"]
    data = repo.data if repo.ok else {}
    full_name = data.get("full_name", slug)
    parent = (data.get("parent") or {}).get("full_name") if data.get("fork") else None
    parent = parent if isinstance(parent, str) and _FULL_NAME.fullmatch(parent) else None
    # A link of the parent on a badge line does not make a fork's badge someone else's.
    mentioned = claims(readme, {s.lower() for s in (slug, full_name, parent) if s})
    moved_owner = full_name.split("/")[0].lower() != owner.lower()

    second: dict[str, Request] = {}
    if repo.ok:
        if not moved_owner:
            kind = "orgs" if data["owner"].get("type") == "Organization" else "users"
            second["owner"] = Request(f"{github}/{kind}/{owner}", _is_account)
        if data["stargazers_count"] >= STARS_FOR_CHART:
            age_weeks = (now - _time(data["created_at"])).days / 7 + 1
            for page in range(1, min(HISTORY_PAGES, max(1, math.ceil(age_weeks / WEEKS_PER_PAGE))) + 1):
                second[f"history:{page}"] = Request(f"{base}/stargazers/history?per_page=100&page={page}", _is_history)
    answers.update(fetch(second))

    flags: list[dict[str, str]] = []
    report = {
        "repo": _repo_section(repo, slug, parent),
        "owner": _owner_section(repo, answers.get("owner"), owner, moved_owner),
        "stars": _stars_section(repo, answers, now, flags),
        "advisories": _advisory_section(answers["advisories"]),
        "scorecard": _scorecard_section(answers["scorecard"], slug),
        "certificates": _certificate_section(mentioned, answers, {slug.lower(), full_name.lower()}, repo.ok, parent,
                                             flags),
        "same_name": _same_name_section(repo, answers["search"], name, {owner.lower(), full_name.split("/")[0].lower()},
                                        parent, flags),
    }
    oldest = min((r.at for r in used), default=now)
    return {**report, "flags": flags, "fetched_at": oldest.isoformat(timespec="seconds"),
            "cached": any(r.cached for r in used)}


# --- shapes ------------------------------------------------------------------------------------------

def _count(value: Any) -> bool:
    return type(value) is int and value >= 0


def _time(text: str) -> datetime:
    moment = datetime.fromisoformat(text.replace("Z", "+00:00"))
    return moment if moment.tzinfo else moment.replace(tzinfo=timezone.utc)


def _is_time(value: Any) -> bool:
    try:
        _time(value)
    except (AttributeError, TypeError, ValueError):
        return False
    return True


def _is_list(data: Any) -> bool:
    return isinstance(data, list) and all(isinstance(row, dict) for row in data)


def _is_repo(data: Any) -> bool:
    return (isinstance(data, dict) and isinstance(data.get("full_name"), str)
            and _FULL_NAME.fullmatch(data["full_name"]) is not None and isinstance(data.get("owner"), dict)
            and _count(data.get("stargazers_count")) and _count(data.get("forks_count"))
            and _is_time(data.get("created_at")))


def _is_account(data: Any) -> bool:
    return isinstance(data, dict) and isinstance(data.get("login"), str) and _is_time(data.get("created_at"))


def _is_history(data: Any) -> bool:
    return _is_list(data) and all(
        _count(row.get("week")) and row["week"] < 2**33 and isinstance(row.get("days"), list)
        and len(row["days"]) == 7 and all(_count(d) for d in row["days"]) for row in data)


def _is_search(data: Any) -> bool:
    return (isinstance(data, dict) and _count(data.get("total_count")) and data.get("incomplete_results") is False
            and _is_list(data.get("items")) and all(
                isinstance(i.get("full_name"), str) and _FULL_NAME.fullmatch(i["full_name"]) is not None
                and _count(i.get("stargazers_count")) for i in data["items"]))


def _is_scorecard(data: Any) -> bool:
    return (isinstance(data, dict) and type(data.get("score")) in (int, float) and -1 <= data["score"] <= 10
            and isinstance(data.get("date"), str))


def _is_project(data: Any) -> bool:
    return isinstance(data, dict) and type(data.get("id")) is int and isinstance(data.get("repo_url"), str)


# --- sections ----------------------------------------------------------------------------------------

def _text(value: Any) -> str | None:
    if not isinstance(value, str) or not value:
        return None
    return value[:TEXT_MAX]


def _missing(result: Result) -> dict[str, Any]:
    return {"status": "unavailable", "reason": REASON_TEXT[result.reason]}


def _repo_section(repo: Result, slug: str, parent: str | None) -> dict[str, Any]:
    if not repo.ok:
        return _missing(repo)
    data = repo.data
    licence = data.get("license")
    return {
        "status": "ok",
        "full_name": data["full_name"],
        "moved_to": data["full_name"] if data["full_name"].lower() != slug.lower() else None,
        "stars": data["stargazers_count"],
        "forks": data["forks_count"],
        "created_at": _text(data["created_at"]),
        "pushed_at": _text(data.get("pushed_at")),
        "license": _text(licence.get("spdx_id")) if isinstance(licence, dict) else None,
        "archived": data.get("archived") is True,
        "parent": parent,
    }


def _owner_section(repo: Result, account: Result | None, owner: str, moved: bool) -> dict[str, Any]:
    if not repo.ok:
        return _missing(repo)
    if moved:
        return {"status": "unavailable", "reason": "repo đã chuyển chủ, chưa tra chủ mới"}
    if not account.ok:
        return _missing(account)
    is_org = repo.data["owner"].get("type") == "Organization"
    return {
        "status": "ok",
        "login": _text(account.data["login"]) or owner,
        "type": "organization" if is_org else "user",
        "created_at": _text(account.data["created_at"]),
        "verified": account.data.get("is_verified") is True if is_org else None,
    }


def _stars_section(repo: Result, answers: dict[str, Result], now: datetime, flags: list) -> dict[str, Any]:
    if not repo.ok:
        return _missing(repo)
    total, forks = repo.data["stargazers_count"], repo.data["forks_count"]
    if total < STARS_FOR_CHART:
        return {"status": "too_few"}
    if total >= STARS_FOR_FORK_SIGNAL and forks * 100 < total:
        flags.append({"code": "few_forks", "section": "stars", "text": FEW_FORKS_TEXT})
    pages = [answers[key] for key in sorted(k for k in answers if k.startswith("history:"))]
    failed = next((p for p in pages if not p.ok), None)
    if failed is not None:
        return {**_missing(failed), "weeks": []}
    weeks = {row["week"]: row["days"] for page in pages for row in page.data}
    if not weeks:
        return {"status": "unavailable", "reason": "máy chủ không trả về lịch sử sao", "weeks": []}
    days = [count for week in sorted(weeks) for count in weeks[week]]
    peak = max(sum(days[i:i + 7]) for i in range(max(1, len(days) - 6)))
    created = _time(repo.data["created_at"])
    if now - created > timedelta(days=30) and peak * 2 >= total:
        share = min(100, peak * 100 // total)
        flags.append({"code": "stars_burst", "section": "stars", "text": BURST_TEXT.format(share=share)})

    def day(stamp: int) -> str:
        return datetime.fromtimestamp(stamp, timezone.utc).date().isoformat()

    truncated = (len(pages) == HISTORY_PAGES and len(pages[-1].data) >= WEEKS_PER_PAGE
                 and min(weeks) > created.timestamp())
    return {
        "status": "ok",
        "weeks": [{"start": day(w), "count": sum(weeks[w])} for w in sorted(weeks)][-HISTORY_PAGES * WEEKS_PER_PAGE:],
        "truncated": truncated,
        "peak_7d": peak,
    }


def _advisory_section(found: Result) -> dict[str, Any]:
    if not found.ok:
        return _missing(found)
    published = [a for a in found.data if a.get("state") == "published"]
    published.sort(key=lambda a: str(a.get("published_at") or ""), reverse=True)
    items = []
    for advisory in published[:ADVISORIES_SHOWN]:
        url = _text(advisory.get("html_url"))
        items.append({
            "id": _text(advisory.get("ghsa_id")) or "không có mã",
            "severity": _text(advisory.get("severity")),
            "published_at": _text(advisory.get("published_at")),
            "url": url if url and url.startswith("https://github.com/") else None,
        })
    return {"status": "ok" if items else "none", "items": items,
            "more": found.more or len(published) > ADVISORIES_SHOWN}


def _scorecard_section(found: Result, slug: str) -> dict[str, Any]:
    if not found.ok:
        return _missing(found)
    if found.data is None:
        return {"status": "none"}
    return {"status": "ok", "score": float(found.data["score"]), "date": _text(found.data["date"]),
            "url": f"https://scorecard.dev/viewer/?uri=github.com/{slug}"}


def _repo_of(project_url: Any) -> str | None:
    """"owner/repo" (lower case) of a record's repo_url, or None when it is not a GitHub repository."""
    if not isinstance(project_url, str):
        return None
    url = project_url.strip().lower().rstrip("/").removesuffix(".git")
    prefix = "https://github.com/"
    return url[len(prefix):] if url.startswith(prefix) else None


def _certificate(number: Any, result: str, detail: str) -> dict[str, Any]:
    return {"name": "OpenSSF Best Practices", "result": result, "detail": detail,
            "url": f"https://{BEST_PRACTICES}/projects/{number}"}


def _certificate_section(mentioned: Claims, answers: dict[str, Result], own_repos: set[str], repo_known: bool,
                         parent: str | None, flags: list) -> dict[str, Any]:
    items: list[dict[str, Any]] = []
    for number, claimed in mentioned.badges:
        record = answers[f"bp:{number}"]
        if not record.ok:
            items.append(_certificate(number, "unverified", f"Không tra được ở nơi cấp: {REASON_TEXT[record.reason]}."))
            continue
        target = _repo_of(record.data["repo_url"])
        passing = record.data.get("badge_level") in PASSING_LEVELS
        if target in own_repos and passing:
            items.append(_certificate(number, "matches", "Nơi cấp ghi đúng repo này."))
        elif parent and target == parent.lower():
            items.append(_certificate(number, "parent", "Huy hiệu này là của repo gốc."))
        elif not claimed:
            items.append(_certificate(number, "unverified",
                                      "README có nhắc tới huy hiệu này, không chắc repo tự nhận là của mình."))
        elif target in own_repos:
            items.append(_certificate(number, "mismatch", "Hồ sơ ở nơi cấp chưa đạt mức passing."))
        elif repo_known:
            items.append(_certificate(number, "mismatch", "Nơi cấp ghi huy hiệu này cho một repo khác."))
        else:
            # Without the repository's own record a fork cannot be told apart.
            items.append(_certificate(number, "unverified",
                                      "Nơi cấp ghi repo khác, nhưng chưa biết repo này có phải bản sao không."))
    search = answers.get("bp_search")
    if search is not None and search.ok:
        for row in search.data:
            if _repo_of(row.get("repo_url")) in own_repos and row.get("badge_level") in PASSING_LEVELS \
                    and type(row.get("id")) is int:
                items.append(_certificate(row["id"], "matches", "Nơi cấp ghi đúng repo này."))
                break
    if any(i["result"] == "mismatch" for i in items):
        flags.append({"code": "certificate_mismatch", "section": "certificates", "text": MISMATCH_TEXT})
    items.extend({"name": name, "result": "unverified", "detail": "README có nêu, nhưng không có nơi công khai để tra.",
                  "url": None} for name in mentioned.uncheckable)
    if items:
        return {"status": "ok", "items": items}
    if search is not None and not search.ok:
        return _missing(search)
    return {"status": "none", "items": []}


def _distance(a: str, b: str) -> int:
    row = list(range(len(b) + 1))
    for i, x in enumerate(a, 1):
        previous, row[0] = row[0], i
        for j, y in enumerate(b, 1):
            previous, row[j] = row[j], min(row[j] + 1, row[j - 1] + 1, previous + (x != y))
    return row[-1]


def _same_name_section(repo: Result, search: Result, name: str, owners: set[str], parent: str | None,
                       flags: list) -> dict[str, Any]:
    if not repo.ok:
        return _missing(repo)
    if repo.data.get("fork") is True and parent:
        return {"status": "copy", "other": parent, "url": f"https://github.com/{parent}"}
    if not search.ok:
        return _missing(search)
    stars = repo.data["stargazers_count"]
    famous = []
    for item in search.data["items"]:
        other_owner, other_name = item["full_name"].split("/")
        if (other_name.lower() == name.lower() and other_owner.lower() not in owners
                and item["stargazers_count"] >= FAMOUS_STARS):
            famous.append((item["full_name"], other_owner, item["stargazers_count"]))

    def flagged(code: str, other: str, text: str) -> dict[str, Any]:
        flags.append({"code": code, "section": "same_name", "text": text})
        return {"status": "flagged", "other": other, "url": f"https://github.com/{other}"}

    mine = repo.data["full_name"].split("/")[0].lower()
    for other, other_owner, other_stars in famous:
        # Only the smaller repository is told it looks like the other one.
        if len(mine) >= 5 and stars < other_stars and 0 < _distance(mine, other_owner.lower()) <= 2:
            return flagged("owner_lookalike", other, LOOKALIKE_TEXT.format(owner=other_owner))
    cut_short = search.data["total_count"] > len(search.data["items"])
    if len(famous) >= 2 or (famous and cut_short):
        return {"status": "common"}
    if famous and stars * 100 < famous[0][2]:
        return flagged("same_name", famous[0][0], SAME_NAME_TEXT.format(repo=famous[0][0]))
    return {"status": "none"}
