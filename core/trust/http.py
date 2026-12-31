"""Read JSON from the three hosts the source-trust step may call, in parallel, with limits and a 24-hour cache.

Nothing about the user is sent: no token, no cookie, no credential of this machine; the User-Agent is "silverneedle".
A redirect is followed only to the same host over https. A response past MAX_BYTES is refused.

Only successful answers of the expected shape are cached, one file per address.
"""

from __future__ import annotations

import hashlib
import json
import os
import threading
import time
import urllib.error
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

GITHUB_API = "api.github.com"
SCORECARD_API = "api.securityscorecards.dev"
BEST_PRACTICES = "www.bestpractices.dev"
HOSTS = (GITHUB_API, SCORECARD_API, BEST_PRACTICES)
USER_AGENT = "silverneedle"
CALL_TIMEOUT = 5.0
MAX_BYTES = 2 * 1024 * 1024
CACHE_FOR = timedelta(hours=24)
POLL_SECONDS = 0.1

REASON_TEXT = {
    "rate_limit": "máy chủ báo hết lượt gọi",
    "not_found": "máy chủ không trả về dữ liệu (404)",
    "network": "không kết nối được",
    "bad_data": "dữ liệu trả về không đọc được",
    "http": "máy chủ trả lỗi",
    "timeout": "quá thời gian cho phép",
    "stopped": "đã dừng",
}


@dataclass(frozen=True)
class Response:
    status: int
    body: bytes
    headers: dict[str, str] = field(default_factory=dict)  # names in lower case


Transport = Callable[[str, float], Response]


@dataclass(frozen=True)
class Request:
    url: str
    valid: Callable[[Any], bool]  # the shape an answer must have to be used and cached
    missing_ok: bool = False  # 404 is an answer ("there is none"), not a failure


@dataclass(frozen=True)
class Result:
    reason: str | None  # None means the answer was read
    data: Any = None
    more: bool = False  # the server says there is a next page
    at: datetime | None = None
    cached: bool = False

    @property
    def ok(self) -> bool:
        return self.reason is None


def same_host_redirect(url: str, target: str) -> bool:
    new = urlsplit(target)
    return new.scheme == "https" and new.netloc == urlsplit(url).netloc


class _SameHost(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if not same_host_redirect(req.full_url, newurl):
            return None  # the 3xx itself is returned to the caller
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def build_request(url: str) -> urllib.request.Request:
    return urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": "application/json"})


def open_url(url: str, timeout: float) -> Response:
    """The one place that touches the network. Raises OSError when no answer arrives in time."""
    parts = urlsplit(url)
    if parts.scheme != "https" or parts.netloc not in HOSTS:
        raise ValueError("host not allowed")
    end = time.monotonic() + timeout
    opener = urllib.request.build_opener(_SameHost)
    try:
        response = opener.open(build_request(url), timeout=timeout)
    except urllib.error.HTTPError as exc:
        response = exc  # a 4xx or 5xx is an answer too
    with response:
        chunks: list[bytes] = []
        size = 0
        while chunk := response.read1(65536):
            size += len(chunk)
            if size > MAX_BYTES:
                raise ValueError("response too large")
            if time.monotonic() > end:
                raise TimeoutError("response too slow")
            chunks.append(chunk)
        headers = {k.lower(): v for k, v in response.headers.items()}
        return Response(response.code, b"".join(chunks), headers)


def fetch_all(
    requests: list[Request],
    *,
    transport: Transport,
    cache_dir: Path,
    now: datetime,
    end: float,
    cancelled: Callable[[], bool],
) -> dict[str, Result]:
    """One Result per address. Waits until all answered, `end` (time.monotonic) passed, or cancelled() is true."""
    results: dict[str, Result] = {}
    answers: dict[str, Result] = {}
    threads: list[threading.Thread] = []
    for request in requests:
        hit = _cached(cache_dir, request, now)
        if hit is not None:
            results[request.url] = hit
            continue
        thread = threading.Thread(target=lambda r=request: answers.__setitem__(r.url, _call(r, transport, now)),
                                  daemon=True)
        thread.start()
        threads.append(thread)
    stopped = False
    for thread in threads:
        while thread.is_alive() and time.monotonic() < end:
            if cancelled():
                stopped = True
                break
            thread.join(POLL_SECONDS)
    for request in requests:
        if request.url in results:
            continue
        result = answers.get(request.url) or Result("stopped" if stopped else "timeout")
        results[request.url] = result
        if result.ok:
            _store(cache_dir, request.url, result)
    return results


def _call(request: Request, transport: Transport, now: datetime) -> Result:
    try:
        response = transport(request.url, CALL_TIMEOUT)
    except ValueError:
        return Result("bad_data")
    except Exception:  # any failure to get an answer, including a broken connection half way
        return Result("network")
    status = response.status
    if status == 404 and request.missing_ok:
        return Result(None, None, at=now)
    if status == 429 or (status == 403 and response.headers.get("x-ratelimit-remaining") == "0"):
        return Result("rate_limit")
    if status == 404:
        return Result("not_found")
    if status != 200:
        return Result("http")
    try:
        data = json.loads(response.body.decode("utf-8"))
        valid = request.valid(data)
    except Exception:  # not JSON, or nested so deep that reading it fails
        return Result("bad_data")
    if not valid:
        return Result("bad_data")
    return Result(None, data, more='rel="next"' in response.headers.get("link", ""), at=now)


def _cache_path(cache_dir: Path, url: str) -> Path:
    return cache_dir / f"{hashlib.sha256(url.lower().encode('utf-8')).hexdigest()}.json"


def _cached(cache_dir: Path, request: Request, now: datetime) -> Result | None:
    try:
        row = json.loads(_cache_path(cache_dir, request.url).read_text(encoding="utf-8"))
        at = datetime.fromisoformat(row["at"])
        if not timedelta(0) <= now - at < CACHE_FOR:
            return None
        data = row["data"]
        if not (data is None and request.missing_ok) and not request.valid(data):
            return None
        return Result(None, data, more=bool(row["more"]), at=at, cached=True)
    except Exception:  # no file, or one that cannot be used: ask again
        return None


def _store(cache_dir: Path, url: str, result: Result) -> None:
    path = _cache_path(cache_dir, url)
    part = path.with_suffix(f".{os.getpid()}.{threading.get_ident()}.tmp")
    try:
        cache_dir.mkdir(parents=True, exist_ok=True)
        row = {"at": result.at.isoformat(), "data": result.data, "more": result.more}
        part.write_text(json.dumps(row), encoding="utf-8")
        os.replace(part, path)
    except OSError:  # the cache only saves calls; the run goes on without it
        part.unlink(missing_ok=True)
