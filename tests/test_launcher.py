"""Ports and readiness for start-windows.cmd. Local HTTP servers only; no network."""

import hashlib
import importlib.util
import io
import json
import socket
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest

SPEC = importlib.util.spec_from_file_location(
    "launcher", Path(__file__).resolve().parent.parent / "scripts" / "launcher.py"
)
L = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(L)


class _Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path == "/api/health":
            body, ctype = json.dumps({"app": "silverneedle"}).encode(), "application/json"
        elif self.path == "/":
            body, ctype = b"<html><head><title>SilverNeedle</title></head></html>", "text/html"
        else:
            self.send_response(404)
            self.end_headers()
            return
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


@pytest.fixture
def ours():
    server = HTTPServer(("127.0.0.1", 0), _Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield server.server_address[1]
    server.shutdown()
    server.server_close()


def _free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def test_our_api_and_page_are_recognised(ours):
    assert L.is_api(ours)
    assert L.is_web(ours)


def test_foreign_program_on_the_port_is_not_ours():
    class Other(BaseHTTPRequestHandler):  # another program: answers 200 with no SilverNeedle body
        def do_GET(self):
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b"hi")

        def log_message(self, *args):
            pass

    other = HTTPServer(("127.0.0.1", 0), Other)
    threading.Thread(target=other.serve_forever, daemon=True).start()
    try:
        assert not L.is_api(other.server_address[1])
        assert not L.is_web(other.server_address[1])
    finally:
        other.shutdown()
        other.server_close()


def test_port_held_by_another_program_is_skipped_not_stopped():
    held = socket.socket()
    held.bind(("127.0.0.1", 0))
    held.listen(1)
    busy = held.getsockname()[1]
    free = _free_port()
    try:
        port, running = L.choose([busy, free], lambda p: False, "API")
        assert (port, running) == (free, False)
        assert not L.port_free(busy)  # still held by the other program: nothing was closed
    finally:
        held.close()


def test_running_silverneedle_is_reused(ours):
    port, running = L.choose([_free_port(), ours], L.is_api, "API")
    assert (port, running) == (ours, True)


def test_no_free_port_is_an_error():
    held = socket.socket()
    held.bind(("127.0.0.1", 0))
    held.listen(1)
    busy = held.getsockname()[1]
    try:
        with pytest.raises(L.LaunchError, match="không còn cổng trống"):
            L.choose([busy], lambda p: False, "API")
    finally:
        held.close()


def test_wait_returns_when_both_answer_and_false_on_timeout(ours):
    assert L.wait(ours, ours, seconds=2)
    assert not L.wait(_free_port(), _free_port(), seconds=0.6)


def test_free_ports_are_not_probed():
    probed = []
    free = _free_port()

    def probe(port):
        probed.append(port)
        return False

    port, running = L.choose([free], probe, "API")
    assert (port, running) == (free, False)
    assert probed == []  # a free port needs no HTTP request


# claude-check: the fake binary and run() below stand in for Claude Code. No real claude runs here.

FAKE_EMAIL = "tester@example.invalid"


def _fake_run(stdout="", returncode=0, exc=None):
    def run(args, **kwargs):
        assert args[1:] == ["auth", "status", "--json"]  # local status command, nothing else
        if exc is not None:
            raise exc
        return type("Proc", (), {"stdout": stdout, "returncode": returncode})()
    return run


def test_claude_missing_is_reported_as_not_installed():
    assert L.claude_status(None) == L.CLAUDE_NOT_INSTALLED


def test_logged_in_is_ok():
    run = _fake_run(json.dumps({"loggedIn": True, "email": FAKE_EMAIL}))
    assert L.claude_status("claude", run) == L.CLAUDE_OK


def test_logged_out_is_not_logged_in():
    run = _fake_run(json.dumps({"loggedIn": False}), returncode=1)
    assert L.claude_status("claude", run) == L.CLAUDE_NOT_LOGGED_IN


def test_unreadable_output_is_unknown_not_ok():
    assert L.claude_status("claude", _fake_run("not json")) == L.CLAUDE_UNKNOWN
    assert L.claude_status("claude", _fake_run(json.dumps({"loggedIn": "yes"}))) == L.CLAUDE_UNKNOWN
    assert L.claude_status("claude", _fake_run("[]")) == L.CLAUDE_UNKNOWN


def test_timeout_and_os_error_are_unknown():
    import subprocess as sp
    assert L.claude_status("claude", _fake_run(exc=sp.TimeoutExpired("claude", 1))) == L.CLAUDE_UNKNOWN
    assert L.claude_status("claude", _fake_run(exc=OSError("boom"))) == L.CLAUDE_UNKNOWN


def test_claude_check_prints_fixed_message_and_never_account_data(monkeypatch, capsys):
    monkeypatch.setattr(L.shutil, "which", lambda name: "fake-claude")
    monkeypatch.setattr(L.subprocess, "run", _fake_run(json.dumps({"loggedIn": True, "email": FAKE_EMAIL})))
    assert L.main(["claude-check"]) == 0
    out = capsys.readouterr().out
    assert out.strip() == L.CLAUDE_MESSAGES[L.CLAUDE_OK]
    assert FAKE_EMAIL not in out and "fake-claude" not in out


def test_claude_check_always_exits_zero_even_when_missing(monkeypatch, capsys):
    monkeypatch.setattr(L.shutil, "which", lambda name: None)
    assert L.main(["claude-check"]) == 0
    assert "CHƯA CÀI" in capsys.readouterr().out


# Install markers: the marker records the hash of the manifest it was installed from.


def _manifest(tmp_path, text="one"):
    manifest = tmp_path / "package-lock.json"
    manifest.write_text(text, encoding="utf-8")
    return manifest, tmp_path / ".sn-installed"


def test_no_marker_means_not_installed(tmp_path):
    manifest, marker = _manifest(tmp_path)
    assert L.main(["installed", str(marker), str(manifest)]) == 1


def test_marked_install_is_skipped_while_the_manifest_is_unchanged(tmp_path):
    manifest, marker = _manifest(tmp_path)
    assert L.main(["mark", str(marker), str(manifest)]) == 0
    assert L.main(["installed", str(marker), str(manifest)]) == 0


def test_changed_manifest_needs_a_new_install(tmp_path):
    manifest, marker = _manifest(tmp_path)
    L.main(["mark", str(marker), str(manifest)])
    manifest.write_text("two", encoding="utf-8")
    assert L.main(["installed", str(marker), str(manifest)]) == 1


def test_empty_marker_from_an_older_version_needs_a_new_install(tmp_path):
    manifest, marker = _manifest(tmp_path)
    marker.write_bytes(b"")
    assert L.main(["installed", str(marker), str(manifest)]) == 1


# --- getting Gitleaks ---------------------------------------------------------------------------


def _zip(*names):
    import io
    import zipfile

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as archive:
        for name in names:
            archive.writestr(name, b"program " + name.encode())
    return buf.getvalue()


def test_the_pinned_release_is_the_one_in_the_specification():
    assert L.GITLEAKS_URL == (
        "https://github.com/gitleaks/gitleaks/releases/download/v8.30.1/gitleaks_8.30.1_windows_x64.zip"
    )
    assert L.GITLEAKS_SHA256 == "d29144deff3a68aa93ced33dddf84b7fdc26070add4aa0f4513094c8332afc4e"


def test_a_download_with_the_right_hash_installs_only_the_program(tmp_path, monkeypatch, capsys):
    import hashlib

    data = _zip("gitleaks.exe", "README.md", "../evil.exe")
    monkeypatch.setattr(L, "GITLEAKS_SHA256", hashlib.sha256(data).hexdigest())
    assert L.get_gitleaks(tmp_path / ".gitleaks", download=lambda url: data) is True
    assert sorted(p.name for p in (tmp_path / ".gitleaks").iterdir()) == [".sn-installed", "gitleaks.exe"]
    assert not (tmp_path / "evil.exe").exists()


def test_a_download_with_the_wrong_hash_is_not_used(tmp_path, capsys):
    assert L.get_gitleaks(tmp_path / ".gitleaks", download=lambda url: _zip("gitleaks.exe")) is False
    assert not (tmp_path / ".gitleaks" / "gitleaks.exe").exists()
    assert "SHA-256" in capsys.readouterr().out


def test_a_failed_download_is_a_warning_not_a_crash(tmp_path, capsys):
    def offline(url):
        raise OSError("no network")

    assert L.get_gitleaks(tmp_path / ".gitleaks", download=offline) is False
    assert "Canh bao" in capsys.readouterr().out


def test_start_script_sets_the_path_and_keeps_an_outside_one():
    text = (Path(__file__).resolve().parent.parent / "start-windows.cmd").read_text(encoding="utf-8")
    assert "if defined SILVERNEEDLE_GITLEAKS_BIN goto :eof" in text
    assert "launcher.py get-gitleaks" in text


# --- tools downloaded by start-windows.cmd ---------------------------------------------------


class _Body:
    def __init__(self, data):
        self.data = data

    def __enter__(self):
        return io.BytesIO(self.data)

    def __exit__(self, *exc):
        return False


def _opener(data, asked):
    def open_url(url, timeout):
        asked.append(url)
        return _Body(data)

    return open_url


def test_a_tool_with_the_pinned_hash_is_kept_and_not_downloaded_again(tmp_path):
    dest, asked = tmp_path / "d" / "tool.exe", []
    sha = hashlib.sha256(b"good").hexdigest()
    assert L.ensure_tool("https://x.invalid/t", sha, dest, _opener(b"good", asked)) is True
    assert L.ensure_tool("https://x.invalid/t", sha, dest, _opener(b"good", asked)) is True
    assert dest.read_bytes() == b"good"
    assert asked == ["https://x.invalid/t"]


@pytest.mark.parametrize("before", [None, b"tampered"])
def test_a_tool_with_the_wrong_hash_is_never_left_in_place(tmp_path, before):
    dest = tmp_path / "tool.exe"
    if before:
        dest.write_bytes(before)
    sha = hashlib.sha256(b"good").hexdigest()
    assert L.ensure_tool("https://x.invalid/t", sha, dest, _opener(b"bad", [])) is False
    assert list(tmp_path.iterdir()) == []


def test_a_failed_download_is_reported_and_not_fatal(tmp_path):
    def offline(url, timeout):
        raise OSError("offline")

    assert L.ensure_tool("https://x.invalid/t", "0" * 64, tmp_path / "tool.exe", offline) is False


def test_osv_is_pinned_to_the_release_and_hash():
    url, sha = L.TOOLS["osv"]
    assert url == "https://github.com/google/osv-scanner/releases/download/v2.8.1/osv-scanner_windows_amd64.exe"
    assert sha == "aa70d283726977941ff7a0f227601f763b359b68d81f24e8514e7fe7b90809af"
