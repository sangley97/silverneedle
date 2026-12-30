"""git must not inherit the stdin of the API. When another program starts start-windows.cmd with an open
stdin pipe, a clone stalled until the 120 s limit. A double-clicked console window did not show this."""
import os
import shutil
import subprocess

import pytest

from core.workflow import fetch as fetch_mod
from core.workflow.fetch import fetch_source


@pytest.mark.skipif(shutil.which("git") is None, reason="git not installed")
def test_every_git_call_gets_stdin_devnull(tmp_path, monkeypatch):
    origin = tmp_path / "origin"
    origin.mkdir()
    (origin / "SKILL.md").write_text("# demo", encoding="utf-8")
    git_env = {**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.invalid",
               "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.invalid", "HOME": str(tmp_path)}
    subprocess.run(["git", "init", "-q", str(origin)], check=True)
    subprocess.run(["git", "-C", str(origin), "add", "."], check=True)
    subprocess.run(["git", "-C", str(origin), "-c", "commit.gpgsign=false", "commit", "-q", "-m", "init"],
                   check=True, env=git_env)

    seen = []
    real_run = subprocess.run

    def recording_run(*args, **kwargs):
        seen.append(kwargs.get("stdin", "missing"))
        return real_run(*args, **kwargs)

    monkeypatch.setattr(fetch_mod.subprocess, "run", recording_run)
    info = fetch_source("https://github.com/vi--du/demo", tmp_path / "dest",
                        allow_protocols="file", clone_url=str(origin))
    assert info.files >= 1
    assert len(seen) >= 2  # clone and rev-parse at least
    for stdin in seen:
        assert stdin is subprocess.DEVNULL, seen
