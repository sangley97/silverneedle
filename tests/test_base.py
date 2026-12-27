import sys

from core.scanners.base import run_command


def test_stdout_and_stderr_are_kept_apart():
    out = run_command(
        [sys.executable, "-c", "import sys; print('data'); print('noise', file=sys.stderr)"],
        timeout=30,
    )
    assert out.returncode == 0
    assert out.stdout == "data\n"
    assert "noise" in out.stderr


def test_nonzero_exit_code_is_returned_not_raised():
    out = run_command([sys.executable, "-c", "raise SystemExit(7)"], timeout=30)
    assert out.returncode == 7
    assert not out.timed_out


def test_timeout_is_reported_and_not_raised():
    out = run_command([sys.executable, "-c", "import time; time.sleep(30)"], timeout=0.5)
    assert out.timed_out is True
    assert out.returncode is None


def test_missing_program_is_reported_and_not_raised():
    out = run_command(["silverneedle-no-such-program"], timeout=5)
    assert out.not_found is True
    assert out.returncode is None
