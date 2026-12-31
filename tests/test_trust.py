"""Source-trust data: what is read, how it is judged, and that "could not read" is never shown as "none".

No network: every test passes its own transport. The JSON shapes follow real responses of the three hosts.
"""

import json
import threading
import time
from datetime import datetime, timezone
from urllib.parse import parse_qs, urlsplit

import pytest

from core.trust import check_trust
from core.trust import http as trust_http
from core.trust.http import Response

NOW = datetime(2027, 1, 1, tzinfo=timezone.utc)
DAY = 86400
BP = "https://www.bestpractices.dev"


def _repo(owner="acme-labs", name="tool", stars=10, forks=2, **extra):
    data = {
        "full_name": f"{owner}/{name}", "name": name, "owner": {"login": owner, "type": "Organization"},
        "stargazers_count": stars, "forks_count": forks, "created_at": "2025-01-01T00:00:00Z",
        "pushed_at": "2026-12-01T00:00:00Z", "license": {"spdx_id": "MIT"}, "fork": False, "archived": False,
    }
    data.update(extra)
    return data


def _weeks(per_day, weeks=30, start=datetime(2026, 12, 28, tzinfo=timezone.utc)):
    """Newest week first, like the API. per_day(i) is the count of the day i days before the newest week's end."""
    out = []
    for w in range(weeks):
        days = [per_day(w * 7 + (6 - d)) for d in range(7)]
        out.append({"week": int(start.timestamp()) - w * 7 * DAY, "total": sum(days), "days": days})
    return out


class Fake:
    """Answers by path. A value is (status, body) or an exception. Anything not listed is an empty success."""

    def __init__(self, repo=None, routes=None):
        self.routes = {
            "repo": (200, repo or _repo()),
            "owner": (200, {"login": "acme-labs", "created_at": "2019-05-01T00:00:00Z", "is_verified": True}),
            "history": (200, []),
            "advisories": (200, []),
            "search": (200, {"total_count": 0, "incomplete_results": False, "items": []}),
            "scorecard": (404, ""),
            "bp_search": (200, []),
        }
        self.routes.update(routes or {})
        self.urls = []

    def __call__(self, url, timeout):
        self.urls.append(url)
        parts = urlsplit(url)
        path = parts.path
        if parts.netloc == "api.securityscorecards.dev":
            key = "scorecard"
        elif parts.netloc == "www.bestpractices.dev":
            key = "bp_search" if path == "/projects.json" else "bp:" + path.split("/")[-1].removesuffix(".json")
        elif path.startswith(("/orgs/", "/users/")):
            key = "owner"
        elif path.endswith("/stargazers/history"):
            page = parse_qs(parts.query)["page"][0]
            key = f"history{page}" if f"history{page}" in self.routes else "history"
        elif path.endswith("/security-advisories"):
            key = "advisories"
        elif path == "/search/repositories":
            key = "search"
        else:
            key = "repo"
        value = self.routes.get(key, (404, {"message": "Not Found"}))
        if isinstance(value, BaseException):
            raise value
        status, body, *headers = value
        raw = body if isinstance(body, str) else json.dumps(body)
        return Response(status, raw.encode("utf-8"), headers[0] if headers else {})


def _check(tmp_path, fake, url="https://github.com/acme-labs/tool", readme=None, **kwargs):
    checkout = tmp_path / "checkout"
    checkout.mkdir(exist_ok=True)
    if readme is not None:
        (checkout / "README.md").write_text(readme, encoding="utf-8")
    kwargs.setdefault("cache_dir", tmp_path / "cache")
    return check_trust(url, checkout, transport=fake, now=NOW, **kwargs)


def _codes(report):
    return [f["code"] for f in report["flags"]]


# --- which calls are made ---------------------------------------------------------------------------

def test_only_the_three_hosts_are_called_and_history_is_skipped_under_50_stars(tmp_path):
    fake = Fake(_repo(stars=49))
    report = _check(tmp_path, fake)
    hosts = {urlsplit(u).netloc for u in fake.urls}
    assert hosts == {"api.github.com", "api.securityscorecards.dev", "www.bestpractices.dev"}
    assert not any("stargazers" in u for u in fake.urls)
    assert report["stars"]["status"] == "too_few"
    assert report["repo"]["stars"] == 49 and report["repo"]["license"] == "MIT"
    assert report["owner"]["verified"] is True and report["owner"]["created_at"] == "2019-05-01T00:00:00Z"
    assert report["flags"] == []


def test_history_takes_at_most_four_pages_and_says_when_older_weeks_are_left_out(tmp_path):
    page = (200, _weeks(lambda i: 1))
    fake = Fake(_repo(stars=5000, forks=600, created_at="2015-01-01T00:00:00Z"), {"history": page})
    report = _check(tmp_path, fake)
    assert sum("stargazers/history" in u for u in fake.urls) == 4
    assert report["stars"]["status"] == "ok"
    assert report["stars"]["truncated"] is True
    starts = [w["start"] for w in report["stars"]["weeks"]]
    assert starts == sorted(starts)  # oldest first


def test_a_renamed_repo_is_named(tmp_path):
    fake = Fake(_repo(owner="react", name="create-react-app"))
    report = _check(tmp_path, fake, url="https://github.com/facebook/create-react-app")
    assert report["repo"]["moved_to"] == "react/create-react-app"


# --- stars ------------------------------------------------------------------------------------------

def _burst(tmp_path, week_stars, total=1000, created="2025-01-01T00:00:00Z"):
    """`week_stars` of the stars arrive inside 7 consecutive days; the rest is spread thin."""
    fake = Fake(_repo(stars=total, forks=total, created_at=created),
                {"history": (200, _weeks(lambda i: week_stars if i == 10 else 0))})
    return _check(tmp_path, fake)


def test_half_of_all_stars_in_seven_days_is_reported(tmp_path):
    report = _burst(tmp_path, 500)
    assert _codes(report) == ["stars_burst"]
    assert report["stars"]["peak_7d"] == 500
    assert "không đủ để kết luận" in report["flags"][0]["text"]


def test_just_under_half_is_not_reported(tmp_path):
    assert _codes(_burst(tmp_path, 499)) == []


def test_a_burst_in_a_repo_of_30_days_or_less_is_not_reported(tmp_path):
    assert _codes(_burst(tmp_path, 900, created="2026-12-02T00:00:00Z")) == []
    assert _codes(_burst(tmp_path / "older" if (tmp_path / "older").mkdir() is None else tmp_path, 900,
                         created="2026-12-01T00:00:00Z")) == ["stars_burst"]


@pytest.mark.parametrize("stars,forks,expected", [
    (1000, 9, ["few_forks"]),
    (1000, 10, []),
    (999, 0, []),
])
def test_many_stars_with_very_few_forks(tmp_path, stars, forks, expected):
    fake = Fake(_repo(stars=stars, forks=forks), {"history": (200, _weeks(lambda i: 1))})
    assert _codes(_check(tmp_path, fake)) == expected


def test_no_flag_text_calls_stars_fake_or_a_repo_forged(tmp_path):
    report = _burst(tmp_path, 900)
    text = json.dumps(report, ensure_ascii=False).lower()
    assert "sao ảo" not in text and "giả mạo" not in text


# --- advisories -------------------------------------------------------------------------------------

def _advisory(n, state="published", url=None):
    return {"ghsa_id": f"GHSA-000{n}", "severity": "high", "state": state, "published_at": f"2026-0{n}-01T00:00:00Z",
            "html_url": url or f"https://github.com/acme-labs/tool/security/advisories/GHSA-000{n}"}


def test_published_advisories_newest_first_at_most_five(tmp_path):
    rows = [_advisory(n) for n in range(1, 8)] + [_advisory(8, state="draft")]
    report = _check(tmp_path, Fake(routes={"advisories": (200, rows)}))
    assert report["advisories"]["status"] == "ok"
    assert [a["id"] for a in report["advisories"]["items"]] == [f"GHSA-000{n}" for n in (7, 6, 5, 4, 3)]
    assert report["advisories"]["more"] is True


def test_no_advisory_is_none_and_a_foreign_link_is_dropped(tmp_path):
    assert _check(tmp_path, Fake())["advisories"]["status"] == "none"
    bad = Fake(routes={"advisories": (200, [_advisory(1, url="https://evil.example/x")])})
    report = _check(tmp_path, bad, cache_dir=tmp_path / "other")
    assert report["advisories"]["items"][0]["url"] is None


# --- "could not read" is not "none" -----------------------------------------------------------------

BROKEN = {
    "rate_limit": (403, {"message": "API rate limit exceeded"}, {"x-ratelimit-remaining": "0"}),
    "not_found": (404, {"message": "Not Found"}),
    "network": OSError("unreachable"),
    "bad_data": (200, "{not json"),
}


@pytest.mark.parametrize("reason,answer", BROKEN.items())
def test_a_failed_read_is_unavailable_in_every_section(tmp_path, reason, answer):
    routes = {k: answer for k in ("repo", "owner", "advisories", "search", "scorecard", "bp_search")}
    if reason == "not_found":
        del routes["scorecard"]  # for Scorecard 404 means "not graded"
    report = _check(tmp_path, Fake(routes=routes))
    for name in ("repo", "owner", "stars", "advisories", "same_name", "certificates"):
        assert report[name]["status"] == "unavailable", name
    assert report["repo"]["reason"]
    assert report["flags"] == []
    if reason != "not_found":
        assert report["scorecard"]["status"] == "unavailable"


@pytest.mark.parametrize("answer", BROKEN.values())
def test_a_failed_history_page_gives_no_chart_and_no_burst(tmp_path, answer):
    fake = Fake(_repo(stars=2000, forks=1), {"history": answer})
    report = _check(tmp_path, fake)
    assert report["stars"]["status"] == "unavailable" and report["stars"]["weeks"] == []
    assert _codes(report) == ["few_forks"]  # read from the repo itself


@pytest.mark.parametrize("body", [[], "text", 5, {"items": "x", "full_name": 3}, None])
def test_json_of_the_wrong_shape_is_unavailable(tmp_path, body):
    routes = {k: (200, body) for k in ("repo", "search", "scorecard")}
    routes["advisories"] = (200, {"message": "x"})
    report = _check(tmp_path, Fake(routes=routes))
    for name in ("repo", "same_name", "scorecard", "advisories"):
        assert report[name]["status"] == "unavailable", name


def test_scorecard_not_graded_is_neutral_and_a_score_is_shown(tmp_path):
    assert _check(tmp_path, Fake())["scorecard"]["status"] == "none"
    graded = Fake(routes={"scorecard": (200, {"date": "2026-12-30T01:00:00Z", "score": 8.4})})
    card = _check(tmp_path, graded, cache_dir=tmp_path / "other")["scorecard"]
    assert (card["status"], card["score"], card["date"]) == ("ok", 8.4, "2026-12-30T01:00:00Z")
    assert card["url"] == "https://scorecard.dev/viewer/?uri=github.com/acme-labs/tool"


# --- certificates -----------------------------------------------------------------------------------

BADGE = f"# Tool\n\n[![OpenSSF]({BP}/projects/7/badge)]({BP}/projects/7)\n\n## Use\n"


def _project(repo_url, level="passing", id=7):
    return (200, {"id": id, "repo_url": repo_url, "badge_level": level})


def _certs(tmp_path, readme, routes, repo=None):
    return _check(tmp_path, Fake(repo, routes), readme=readme)["certificates"]["items"]


def test_own_badge_matches_ignoring_case_dot_git_and_slash(tmp_path):
    items = _certs(tmp_path, BADGE, {"bp:7": _project("https://github.com/Acme-Labs/Tool.git/")})
    assert [i["result"] for i in items] == ["matches"]
    assert items[0]["url"] == f"{BP}/projects/7"


def test_a_badge_borrowed_from_another_repo_does_not_match(tmp_path):
    report = _check(tmp_path, Fake(routes={"bp:7": _project("https://github.com/other/thing")}), readme=BADGE)
    assert [i["result"] for i in report["certificates"]["items"]] == ["mismatch"]
    assert _codes(report) == ["certificate_mismatch"]


def test_an_own_badge_below_passing_does_not_match(tmp_path):
    items = _certs(tmp_path, BADGE, {"bp:7": _project("https://github.com/acme-labs/tool", "in_progress")})
    assert [i["result"] for i in items] == ["mismatch"]


def test_a_fork_that_keeps_the_parents_badge_is_not_a_mismatch(tmp_path):
    fork = _repo(fork=True, parent={"full_name": "up/tool"})
    items = _certs(tmp_path, BADGE, {"bp:7": _project("https://github.com/up/tool")}, repo=fork)
    assert [i["result"] for i in items] == ["parent"]
    assert "repo gốc" in items[0]["detail"]


@pytest.mark.parametrize("readme", [
    # a list of other projects with their badges
    f"# Awesome\n\n- [Lib](https://github.com/other/lib) ![b]({BP}/projects/7/badge)\n",
    f"# Awesome\n\n| Lib | [![b]({BP}/projects/7/badge)]({BP}/projects/7) |\n",
    f"# Tool\n\n## Libraries we like\n\n![b]({BP}/projects/7/badge)\n",
    # a mention, not a badge
    f"# Tool\n\nSee the report of another project: {BP}/projects/7\n",
    f"# Tool\n\n<a href='https://github.com/other/lib'><img src='{BP}/projects/7/badge'></a>\n",
])
def test_a_badge_that_may_not_be_the_repos_own_is_unverified(tmp_path, readme):
    report = _check(tmp_path, Fake(routes={"bp:7": _project("https://github.com/other/thing")}), readme=readme)
    assert [i["result"] for i in report["certificates"]["items"]] == ["unverified"]
    assert report["flags"] == []


def test_an_unreachable_issuer_is_unverified(tmp_path):
    items = _certs(tmp_path, BADGE, {"bp:7": OSError("down")})
    assert [i["result"] for i in items] == ["unverified"]


def test_without_a_badge_the_record_is_found_by_exact_repo_url(tmp_path):
    rows = [{"id": 3, "repo_url": "https://github.com/acme-labs/tool-extra", "badge_level": "gold"},
            {"id": 9, "repo_url": "https://github.com/acme-labs/tool", "badge_level": "silver"}]
    items = _certs(tmp_path, "# Tool\n", {"bp_search": (200, rows)})
    assert [(i["result"], i["url"]) for i in items] == [("matches", f"{BP}/projects/9")]


def test_certificates_with_no_place_to_check_are_unverified(tmp_path):
    items = _certs(tmp_path, "# Tool\n\nWe are SOC 2 and ISO/IEC 27001 certified.\n", {})
    assert [(i["name"], i["result"]) for i in items] == [("SOC 2", "unverified"), ("ISO 27001", "unverified")]


def test_no_claim_and_no_record_is_none(tmp_path):
    assert _check(tmp_path, Fake(), readme="# Tool\n")["certificates"]["status"] == "none"


def test_a_long_hostile_readme_is_read_quickly(tmp_path):
    readme = "# t\n" + ("[![" * 20000) + f"{BP}/projects/" + "1" * 50000 + "\nSOC " * 20000
    started = time.monotonic()
    _check(tmp_path, Fake(), readme=readme)
    assert time.monotonic() - started < 2.0


# --- same name --------------------------------------------------------------------------------------

def _found(*rows, total=None):
    items = [{"name": n.split("/")[1], "full_name": n, "owner": {"login": n.split("/")[0]},
              "stargazers_count": s, "html_url": f"https://github.com/{n}"} for n, s in rows]
    return (200, {"total_count": total or len(items), "incomplete_results": False, "items": items})


def test_one_famous_repo_with_the_same_name_and_under_one_percent_is_reported(tmp_path):
    report = _check(tmp_path, Fake(_repo(stars=19), {"search": _found(("bigco/tool", 2000))}))
    assert _codes(report) == ["same_name"]
    assert report["same_name"]["other"] == "bigco/tool"
    at_one_percent = Fake(_repo(stars=20), {"search": _found(("bigco/tool", 2000))})
    assert _check(tmp_path, at_one_percent, cache_dir=tmp_path / "other")["flags"] == []


def test_a_name_that_is_only_similar_or_under_1000_stars_is_not_compared(tmp_path):
    fake = Fake(_repo(stars=1), {"search": _found(("bigco/tool-kit", 9000), ("small/tool", 999))})
    assert _check(tmp_path, fake)["same_name"]["status"] == "none"


@pytest.mark.parametrize("owner", ["dting007", "pabloirracional"])
def test_claude_skills_is_a_common_name_and_is_not_reported(tmp_path, owner):
    found = _found(("alirezarezvani/claude-skills", 31818), ("Jeffallan/claude-skills", 12858),
                   ("borghei/Claude-Skills", 1453), ("jezweb/claude-skills", 1168))
    fake = Fake(_repo(owner=owner, name="claude-skills", stars=1), {"search": found})
    report = _check(tmp_path, fake, url=f"https://github.com/{owner}/claude-skills")
    assert report["same_name"]["status"] == "common"
    assert report["flags"] == []


@pytest.mark.parametrize("owner,famous,expected", [
    ("anthroplcs", "anthropics", ["owner_lookalike"]),
    ("anthr0plcs", "anthropics", ["owner_lookalike"]),
    ("anthr0plc5", "anthropics", []),  # three characters apart
    ("acma", "acme", []),  # owner name under 5 characters
])
def test_an_owner_name_close_to_a_famous_owner(tmp_path, owner, famous, expected):
    fake = Fake(_repo(owner=owner, stars=100, forks=50), {"search": _found((f"{famous}/tool", 2000))})
    report = _check(tmp_path, fake, url=f"https://github.com/{owner}/tool")
    assert _codes(report) == expected


def test_the_more_starred_repo_is_not_told_it_looks_like_the_smaller_one(tmp_path):
    fake = Fake(_repo(owner="anthropics", stars=9000, forks=900), {"search": _found(("anthroplcs/tool", 1200))})
    assert _check(tmp_path, fake, url="https://github.com/anthropics/tool")["flags"] == []


def test_a_fork_is_shown_as_a_copy(tmp_path):
    fork = _repo(stars=1, fork=True, parent={"full_name": "bigco/tool"})
    report = _check(tmp_path, Fake(fork, {"search": _found(("bigco/tool", 5000))}))
    assert (report["same_name"]["status"], report["same_name"]["other"]) == ("copy", "bigco/tool")
    assert report["flags"] == []


def test_a_search_that_was_cut_short_does_not_report_a_single_match(tmp_path):
    fake = Fake(_repo(stars=1), {"search": _found(("bigco/tool", 5000), total=400)})
    assert _check(tmp_path, fake)["same_name"]["status"] == "common"


# --- cache ------------------------------------------------------------------------------------------

def test_a_successful_answer_is_reused_for_24_hours_and_keeps_its_time(tmp_path):
    first = _check(tmp_path, Fake())
    again = Fake()
    second = _check(tmp_path, again)
    assert again.urls == []
    assert second["cached"] is True and second["fetched_at"] == first["fetched_at"]
    later = Fake()
    checkout = tmp_path / "checkout"
    check_trust("https://github.com/acme-labs/tool", checkout, transport=later, cache_dir=tmp_path / "cache",
                now=datetime(2027, 1, 2, 0, 0, 1, tzinfo=timezone.utc))
    assert later.urls


def test_a_failed_answer_is_not_cached(tmp_path):
    _check(tmp_path, Fake(routes={"advisories": OSError("down")}))
    again = Fake()
    assert _check(tmp_path, again)["advisories"]["status"] == "none"
    assert len(again.urls) == 1


def test_a_broken_cache_file_is_ignored(tmp_path):
    _check(tmp_path, Fake())
    for path in (tmp_path / "cache").iterdir():
        path.write_text("{", encoding="utf-8")
    assert _check(tmp_path, Fake())["repo"]["status"] == "ok"


# --- time limit and stop ----------------------------------------------------------------------------

def test_the_step_ends_at_its_time_limit_with_the_slow_part_unavailable(tmp_path):
    fake = Fake()
    release = threading.Event()

    def slow(url, timeout):
        if "security-advisories" in url:
            release.wait(10)
        return fake(url, timeout)

    started = time.monotonic()
    report = _check(tmp_path, slow, deadline=0.5)
    release.set()
    assert time.monotonic() - started < 3
    assert report["advisories"]["status"] == "unavailable"
    assert report["repo"]["status"] == "ok"


def test_stop_is_seen_while_waiting(tmp_path):
    release = threading.Event()

    class Stop(BaseException):
        pass

    def slow(url, timeout):
        release.wait(10)
        raise OSError("late")

    def cancelled():
        return True

    started = time.monotonic()
    report = _check(tmp_path, slow, cancelled=cancelled)
    release.set()
    assert time.monotonic() - started < 3
    assert report["repo"]["status"] == "unavailable"


# --- the real transport -----------------------------------------------------------------------------

def test_the_transport_refuses_other_hosts_and_plain_http():
    for url in ("https://example.com/x", "http://api.github.com/repos/a/b", "https://api.github.com.evil.io/x"):
        with pytest.raises(ValueError):
            REAL_OPEN_URL(url, 1.0)


def test_a_redirect_is_followed_only_on_the_same_host():
    assert trust_http.same_host_redirect("https://api.github.com/repos/a/b", "https://api.github.com/repositories/1")
    for target in ("https://evil.example/x", "http://api.github.com/repositories/1",
                   "https://www.bestpractices.dev/x"):
        assert not trust_http.same_host_redirect("https://api.github.com/repos/a/b", target)


def test_the_request_names_only_silverneedle():
    request = trust_http.build_request("https://api.github.com/repos/a/b")
    assert dict(request.header_items()) == {"User-agent": "silverneedle", "Accept": "application/json"}


REAL_OPEN_URL = trust_http.open_url  # bound at import, before the autouse fixture replaces it
