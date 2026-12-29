"""The model kill switch: SILVERNEEDLE_MODEL_OFF stops every model call before the claude command starts."""

from __future__ import annotations

import subprocess

import pytest

from core.harness import claude_cli
from core.harness.claude_cli import MODEL_OFF_ENV, ClaudeCli, ModelError, model_calls_off


@pytest.mark.parametrize("value", ["1", "true", "YES", " on "])
def test_switch_on_values_turn_model_calls_off(monkeypatch, value):
    monkeypatch.setenv(MODEL_OFF_ENV, value)
    assert model_calls_off() is True


@pytest.mark.parametrize("value", ["", "0", "false", "off", "no", "2"])
def test_other_values_keep_model_calls_on(monkeypatch, value):
    monkeypatch.setenv(MODEL_OFF_ENV, value)
    assert model_calls_off() is False


def test_unset_keeps_model_calls_on(monkeypatch):
    monkeypatch.delenv(MODEL_OFF_ENV, raising=False)
    assert model_calls_off() is False


def test_switch_on_fails_before_any_process_starts(monkeypatch, tmp_path):
    monkeypatch.setenv(MODEL_OFF_ENV, "1")

    def no_process(*_args, **_kwargs):
        raise AssertionError("claude must not start while the kill switch is on")

    monkeypatch.setattr(claude_cli.subprocess, "run", no_process)
    cli = ClaudeCli(workdir=tmp_path)
    with pytest.raises(ModelError) as err:
        cli.ask("hỏi", "system", timeout=30)
    assert err.value.transient is False
    assert MODEL_OFF_ENV in str(err.value)


def test_switch_off_is_a_permanent_failure_for_the_loop(monkeypatch, tmp_path):
    # Permanent means the loop does not retry the call: a retry would fail the same way.
    monkeypatch.setenv(MODEL_OFF_ENV, "on")
    monkeypatch.setattr(claude_cli.subprocess, "run", lambda *a, **k: pytest.fail("no process"))
    with pytest.raises(ModelError) as err:
        ClaudeCli(workdir=tmp_path).ask("hỏi", "system", timeout=30)
    assert not err.value.transient


def test_switch_off_leaves_the_call_path_unchanged_when_unset(monkeypatch, tmp_path):
    monkeypatch.delenv(MODEL_OFF_ENV, raising=False)
    started = []

    def fake_run(args, **_kwargs):
        started.append(args)
        return subprocess.CompletedProcess(args, 1, stdout="", stderr="boom")

    monkeypatch.setattr(claude_cli.subprocess, "run", fake_run)
    with pytest.raises(ModelError):
        ClaudeCli(workdir=tmp_path).ask("hỏi", "system", timeout=30)
    assert len(started) == 1
