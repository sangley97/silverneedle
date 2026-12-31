"""Ports, readiness and install markers for start-windows.cmd. Standard library only; it runs before any dependency is installed.

  python scripts/launcher.py get-gitleaks
      Downloads Gitleaks from its official GitHub release into .gitleaks/, only when the SHA-256 is the
      pinned one. Exit 1 with a warning when it could not; the app still starts.

  python scripts/launcher.py pick
      Prints KEY=VALUE lines for the batch file:
        API_PORT, API_RUNNING (1 if a SilverNeedle API already answers there), WEB_PORT, WEB_RUNNING.
      A port held by another program is skipped, never stopped. Exit 1 if no port is free.
  python scripts/launcher.py wait <api_port> <web_port> [seconds]
      Exit 0 once both servers answer as SilverNeedle; exit 1 on timeout.
  python scripts/launcher.py claude-check
      Prints one line on whether Claude Code is installed and logged in. Always exits 0.
      Uses `claude auth status --json` (local, no model call); its output is never printed.
  python scripts/launcher.py installed <marker> <manifest>
      Exit 0 if the marker records the current hash of the manifest; exit 1 if packages must be installed.
  python scripts/launcher.py mark <marker> <manifest>
      Records the manifest hash in the marker. Run only after the install succeeded.
  python scripts/launcher.py osv <path>
      Download OSV-Scanner to <path> from its GitHub release, pinned by version and SHA-256. A file
      that is already there is checked too. Exit 0 when <path> holds the pinned file, else exit 1.
"""

from __future__ import annotations

import hashlib
import io
import json
import os
import shutil
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
import zipfile
from collections.abc import Callable, Iterable
from pathlib import Path

HOST = "127.0.0.1"
API_PORTS = range(8765, 8775)
WEB_PORTS = range(5173, 5183)
WEB_TITLE = b"<title>SilverNeedle</title>"
PROBE_TIMEOUT = 1.0

GITLEAKS_VERSION = "8.30.1"
GITLEAKS_URL = (
    "https://github.com/gitleaks/gitleaks/releases/download/"
    f"v{GITLEAKS_VERSION}/gitleaks_{GITLEAKS_VERSION}_windows_x64.zip"
)
GITLEAKS_SHA256 = "d29144deff3a68aa93ced33dddf84b7fdc26070add4aa0f4513094c8332afc4e"
DOWNLOAD_TIMEOUT = 120.0
DOWNLOAD_MAX_BYTES = 100 * 1024 * 1024


# Programs that start-windows.cmd downloads: official release file and its SHA-256.
TOOLS = {
    "osv": (
        "https://github.com/google/osv-scanner/releases/download/v2.8.1/osv-scanner_windows_amd64.exe",
        "aa70d283726977941ff7a0f227601f763b359b68d81f24e8514e7fe7b90809af",
    ),
}


class LaunchError(Exception):
    """No port can be used. The message is shown to the user as is."""


def _get(port: int, path: str) -> tuple[int, bytes] | None:
    url = f"http://{HOST}:{port}{path}"
    try:
        with urllib.request.urlopen(url, timeout=PROBE_TIMEOUT) as resp:
            return resp.status, resp.read(65536)
    except urllib.error.HTTPError as exc:
        return exc.code, b""
    except (OSError, ValueError):
        return None


def is_api(port: int) -> bool:
    reply = _get(port, "/api/health")
    if reply is None or reply[0] != 200:
        return False
    try:
        return json.loads(reply[1]).get("app") == "silverneedle"
    except (ValueError, AttributeError):
        return False


def is_web(port: int) -> bool:
    reply = _get(port, "/")
    return reply is not None and reply[0] == 200 and WEB_TITLE in reply[1]


def port_free(port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        try:
            sock.bind((HOST, port))
        except OSError:
            return False
    return True


def choose(ports: Iterable[int], answers_as_ours: Callable[[int], bool], what: str) -> tuple[int, bool]:
    """A port where our server already runs (reuse it), else the first free port. Other programs are skipped."""
    ports = list(ports)
    # A free port is never probed: probing costs up to PROBE_TIMEOUT per port.
    for port in ports:
        if not port_free(port) and answers_as_ours(port):
            return port, True
    for port in ports:
        if port_free(port):
            return port, False
    raise LaunchError(f"không còn cổng trống cho {what} trong khoảng {ports[0]}-{ports[-1]}. "
                      "Đóng chương trình đang dùng các cổng đó rồi chạy lại.")


def pick(api_ports: Iterable[int] = API_PORTS, web_ports: Iterable[int] = WEB_PORTS) -> dict[str, str]:
    api_port, api_running = choose(api_ports, is_api, "API")
    web_port, web_running = choose(web_ports, is_web, "giao diện")
    return {
        "API_PORT": str(api_port),
        "API_RUNNING": "1" if api_running else "0",
        "WEB_PORT": str(web_port),
        "WEB_RUNNING": "1" if web_running else "0",
    }


def wait(api_port: int, web_port: int, seconds: float = 60.0) -> bool:
    deadline = time.monotonic() + seconds
    while True:
        if is_api(api_port) and is_web(web_port):
            return True
        if time.monotonic() >= deadline:
            return False
        time.sleep(0.5)


def manifest_hash(manifest: Path) -> str:
    return hashlib.sha256(manifest.read_bytes()).hexdigest()


def installed(marker: Path, manifest: Path) -> bool:
    """False for a missing marker, another manifest, or the empty marker written by older versions."""
    try:
        recorded = marker.read_bytes().strip()
    except OSError:
        return False
    return recorded == manifest_hash(manifest).encode("ascii")


def mark(marker: Path, manifest: Path) -> None:
    marker.write_text(manifest_hash(manifest), encoding="ascii")


CLAUDE_TIMEOUT = 15.0
CLAUDE_DOCS = "https://code.claude.com/docs/en/setup"

# States of claude_status. The app runs in every state; only the agent step needs a login.
CLAUDE_OK = "ok"
CLAUDE_NOT_INSTALLED = "not_installed"
CLAUDE_NOT_LOGGED_IN = "not_logged_in"
CLAUDE_UNKNOWN = "unknown"

CLAUDE_MESSAGES = {
    CLAUDE_OK: "Claude Code đã cài và đã đăng nhập.",
    CLAUDE_NOT_INSTALLED: (
        "CHƯA CÀI Claude Code. App vẫn mở và quét được, nhưng điều tra, hướng dẫn và hỏi đáp sẽ không chạy. "
        f"Cài theo hướng dẫn chính thức: {CLAUDE_DOCS} . Cài xong, mở cửa sổ mới rồi chạy lại file này."
    ),
    CLAUDE_NOT_LOGGED_IN: (
        "CHƯA ĐĂNG NHẬP Claude Code. App vẫn mở và quét được, nhưng điều tra, hướng dẫn và hỏi đáp sẽ không chạy. "
        "Cách sửa: mở cửa sổ lệnh mới, chạy 'claude auth login' và làm theo hướng dẫn."
    ),
    CLAUDE_UNKNOWN: (
        "Chưa kiểm tra được trạng thái đăng nhập Claude Code. Nếu điều tra, hướng dẫn hoặc hỏi đáp bị lỗi, "
        "chạy 'claude auth login' để đăng nhập lại."
    ),
}


def claude_status(binary: str | None, run: Callable[..., object] | None = None) -> str:
    """Login state from `claude auth status --json`. Local command: it makes no model call and
    its output is never printed, so account details stay out of the window."""
    if binary is None:
        return CLAUDE_NOT_INSTALLED
    run = run or subprocess.run
    try:
        proc = run([binary, "auth", "status", "--json"], capture_output=True, text=True, encoding="utf-8",
                   timeout=CLAUDE_TIMEOUT, check=False)
    except subprocess.TimeoutExpired:
        return CLAUDE_UNKNOWN
    except OSError:
        return CLAUDE_UNKNOWN
    try:
        info = json.loads(proc.stdout)
    except (ValueError, TypeError):
        return CLAUDE_UNKNOWN
    if not isinstance(info, dict) or not isinstance(info.get("loggedIn"), bool):
        return CLAUDE_UNKNOWN
    return CLAUDE_OK if info["loggedIn"] else CLAUDE_NOT_LOGGED_IN


def _sha256(path: Path) -> str:
    with path.open("rb") as handle:
        return hashlib.file_digest(handle, "sha256").hexdigest()


def ensure_tool(url: str, sha256: str, dest: Path, opener: Callable[..., object] | None = None) -> bool:
    """True when dest holds the file with this hash, downloading it if needed. A file with another
    hash is removed, so it is never run."""
    opener = opener or urllib.request.urlopen
    part = dest.with_name(dest.name + ".part")
    try:
        if dest.is_file():
            if _sha256(dest) == sha256:
                return True
            dest.unlink()
        dest.parent.mkdir(parents=True, exist_ok=True)
        with opener(url, timeout=DOWNLOAD_TIMEOUT) as response, part.open("wb") as out:
            shutil.copyfileobj(response, out)
        if _sha256(part) != sha256:
            part.unlink()
            return False
        os.replace(part, dest)
    except (OSError, ValueError):
        part.unlink(missing_ok=True)
        return False
    return True


def _download(url: str) -> bytes:
    with urllib.request.urlopen(url, timeout=DOWNLOAD_TIMEOUT) as resp:
        return resp.read(DOWNLOAD_MAX_BYTES + 1)


def get_gitleaks(folder: Path, download: Callable[[str], bytes] = _download) -> bool:
    """Put gitleaks.exe in folder. The archive is checked before anything in it is used; only the program
    is taken out of it. The marker file is written last."""
    print(f"Dang tai Gitleaks {GITLEAKS_VERSION} tu GitHub Releases (chi lan dau)...")
    try:
        data = download(GITLEAKS_URL)
        if hashlib.sha256(data).hexdigest() != GITLEAKS_SHA256:
            print("Canh bao: file Gitleaks tai ve khong khop ma SHA-256 da ghim, nen khong dung.")
            return False
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            program = archive.read("gitleaks.exe")
        folder.mkdir(parents=True, exist_ok=True)
        (folder / ".sn-installed").unlink(missing_ok=True)
        (folder / "gitleaks.exe").write_bytes(program)
        (folder / ".sn-installed").write_text(GITLEAKS_VERSION, encoding="ascii")
    except (OSError, ValueError, KeyError, zipfile.BadZipFile) as exc:
        print(f"Canh bao: chua tai duoc Gitleaks ({type(exc).__name__}). Ket qua se bao \"Chua du thong tin\".")
        return False
    return True


def main(argv: list[str]) -> int:
    if argv[:1] == ["claude-check"]:
        state = claude_status(shutil.which("claude"))
        print(CLAUDE_MESSAGES[state])
        return 0  # a missing or logged-out Claude Code is reported, never a reason to stop the app
    if argv[:1] == ["installed"] and len(argv) == 3:
        return 0 if installed(Path(argv[1]), Path(argv[2])) else 1
    if argv[:1] == ["mark"] and len(argv) == 3:
        mark(Path(argv[1]), Path(argv[2]))
        return 0
    if argv[:1] == ["get-gitleaks"]:
        return 0 if get_gitleaks(Path(__file__).resolve().parent.parent / ".gitleaks") else 1
    if len(argv) == 2 and argv[0] in TOOLS:
        url, sha256 = TOOLS[argv[0]]
        dest = Path(argv[1])
        if not dest.is_file():
            print(f"Đang tải {url} (chỉ lần đầu) ...", flush=True)
        if ensure_tool(url, sha256, dest):
            return 0
        print("Cảnh báo: không tải được hoặc mã SHA-256 không khớp. App vẫn chạy, nhưng repo có khai báo "
              "thư viện sẽ ra \"Chưa đủ thông tin\" cho đến khi tải được.")
        return 1
    if argv[:1] == ["pick"]:
        try:
            values = pick()
        except LaunchError as exc:
            print(exc, file=sys.stderr)
            return 1
        for key, value in values.items():
            print(f"{key}={value}")
        return 0
    if argv[:1] == ["wait"] and len(argv) in (3, 4):
        seconds = float(argv[3]) if len(argv) == 4 else 60.0
        return 0 if wait(int(argv[1]), int(argv[2]), seconds) else 1
    print(__doc__, file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
