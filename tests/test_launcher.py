"""Ports and readiness for start-windows.cmd. Local HTTP servers only; no network."""

import importlib.util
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
