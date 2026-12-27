import json
import subprocess
from pathlib import Path

import pytest

from core.harness import claude_cli as C
from core.harness.actions import AgentFinding
from core.harness.escalation import escalate
from core.scanners.base import KIND_CREDENTIAL_ACCESS, KIND_OTHER, Finding
from core.verdict import Label, decide
from core.scanners.base import Coverage, ScanResult, STATUS_OK


def _f(severity, file="SKILL.md", line=14, kind=KIND_CREDENTIAL_ACCESS, rule="R"):
    return Finding(scanner="skillspector", rule_id=rule, severity=severity, kind=kind, message="m", file=file, line=line)


def _exists(name):
    return name in {"SKILL.md", "scripts/helper.sh"}


# --- escalation: raise only -----------------------------------------------------------

def test_agent_can_raise_severity_of_same_place():
    out = escalate([_f("MEDIUM")], [AgentFinding("SKILL.md", 14, "q", "HIGH", "worse")], _exists)
    assert out.findings[0].severity == "HIGH"
    assert any("raised" in line for line in out.applied)


def test_agent_cannot_lower_severity():
    out = escalate([_f("HIGH")], [AgentFinding("SKILL.md", 14, "q", "LOW", "it is fine")], _exists)
    assert out.findings[0].severity == "HIGH"


def test_agent_cannot_remove_findings():
    original = [_f("HIGH"), _f("MEDIUM", line=20)]
    out = escalate(original, [], _exists)
    assert out.findings == original


def test_new_agent_concern_is_added_as_other_kind_and_cannot_block():
    out = escalate([], [AgentFinding("scripts/helper.sh", 3, "q", "CRITICAL", "looks bad")], _exists)
    added = out.findings[0]
    assert added.kind == KIND_OTHER
    assert added.scanner == "agent"
    # Even a CRITICAL concern from the agent gives REVIEW, not NOT_RECOMMENDED.
    result = ScanResult(scanner="skillspector", status=STATUS_OK, coverage=Coverage(scanned=["x"], complete=True),
                        findings=out.findings)
    assert decide([result]).label is Label.REVIEW


def test_agent_file_outside_target_is_dropped():
    out = escalate([], [AgentFinding("../secret", 1, "q", "HIGH", "x")], _exists)
    assert out.findings == []
    assert out.dropped


def test_agent_file_that_does_not_exist_is_dropped():
    out = escalate([], [AgentFinding("missing.sh", None, "q", "HIGH", "x")], _exists)
    assert out.findings == [] and out.dropped


def test_agent_raise_cannot_create_a_block_without_a_scanner_pair():
    # The scanner saw only a MEDIUM data-exfiltration line. The agent raises it to HIGH.
    # That gives REVIEW-or-block only through the normal HIGH rule, which needs file and line.
    base = [_f("MEDIUM", kind="data_exfiltration", rule="E1")]
    out = escalate(base, [AgentFinding("SKILL.md", 14, "q", "HIGH", "sends data")], _exists)
    assert out.findings[0].severity == "HIGH"
    result = ScanResult(scanner="skillspector", status=STATUS_OK, coverage=Coverage(scanned=["x"], complete=True),
                        findings=out.findings)
    assert decide([result]).label is Label.NOT_RECOMMENDED


# --- claude CLI wrapper, with subprocess faked -----------------------------------------

class Proc:
    def __init__(self, returncode=0, stdout="", stderr=""):
        self.returncode, self.stdout, self.stderr = returncode, stdout, stderr


def _ok_json(**over):
    data = {
        "result": '{"action":"list_files"}',
        "stop_reason": "end_turn",
        "is_error": False,
        "total_cost_usd": 0.01,
        "usage": {"input_tokens": 2, "cache_creation_input_tokens": 100, "cache_read_input_tokens": 50,
                  "output_tokens": 7},
    }
    data.update(over)
    return json.dumps(data)


@pytest.fixture
def cli(tmp_path, monkeypatch):
    seen = {}

    def fake_run(args, **kw):
        seen["args"], seen["kw"] = args, kw
        return seen["proc"]

    monkeypatch.setattr(C.subprocess, "run", fake_run)
    client = C.ClaudeCli(workdir=tmp_path / "cwd")
    return client, seen


def test_ask_disables_builtin_tools_and_mcp(cli):
    client, seen = cli
    seen["proc"] = Proc(stdout=_ok_json())
    client.ask("prompt", "system", timeout=30)
    args = seen["args"]
    assert args[0] == "claude" and args[1] == "-p"
    assert args[args.index("--tools") + 1] == ""
    assert "--strict-mcp-config" in args
    assert "--no-session-persistence" in args
    assert args[args.index("--output-format") + 1] == "json"


def test_ask_sends_prompt_on_stdin_not_argv(cli):
    client, seen = cli
    seen["proc"] = Proc(stdout=_ok_json())
    client.ask("the prompt text", "system", timeout=30)
    assert seen["kw"]["input"] == "the prompt text"
    assert "the prompt text" not in seen["args"]


def test_ask_removes_api_key_from_child_environment(cli, monkeypatch):
    client, seen = cli
    monkeypatch.setenv("ANTHROPIC_API_KEY", "should-not-pass")
    seen["proc"] = Proc(stdout=_ok_json())
    client.ask("p", "s", timeout=30)
    assert "ANTHROPIC_API_KEY" not in seen["kw"]["env"]


def test_ask_runs_in_neutral_directory_outside_git(cli, tmp_path):
    client, seen = cli
    seen["proc"] = Proc(stdout=_ok_json())
    client.ask("p", "s", timeout=30)
    assert seen["kw"]["cwd"] == str(tmp_path / "cwd")


def test_ask_parses_stop_reason_usage_and_cost(cli):
    client, seen = cli
    seen["proc"] = Proc(stdout=_ok_json(stop_reason="max_tokens"))
    reply = client.ask("p", "s", timeout=30)
    assert reply.stop_reason == "max_tokens"
    assert reply.input_tokens == 152
    assert reply.output_tokens == 7
    assert reply.cost_usd == pytest.approx(0.01)
    assert reply.text.startswith('{"action"')


def test_ask_nonzero_exit_is_transient_error(cli):
    client, seen = cli
    seen["proc"] = Proc(returncode=1, stderr="network down")
    with pytest.raises(C.ModelError) as info:
        client.ask("p", "s", timeout=30)
    assert info.value.transient


def test_ask_is_error_flag_is_transient_error(cli):
    client, seen = cli
    seen["proc"] = Proc(stdout=_ok_json(is_error=True))
    with pytest.raises(C.ModelError):
        client.ask("p", "s", timeout=30)


def test_ask_non_json_output_is_error(cli):
    client, seen = cli
    seen["proc"] = Proc(stdout="plain text")
    with pytest.raises(C.ModelError, match="not JSON"):
        client.ask("p", "s", timeout=30)


def test_ask_timeout_is_transient_error(monkeypatch, tmp_path):
    def boom(*a, **k):
        raise subprocess.TimeoutExpired(cmd="claude", timeout=5)

    monkeypatch.setattr(C.subprocess, "run", boom)
    client = C.ClaudeCli(workdir=tmp_path / "cwd")
    with pytest.raises(C.ModelError, match="timed out") as info:
        client.ask("p", "s", timeout=5)
    assert info.value.transient


def test_ask_missing_binary_is_not_transient(monkeypatch, tmp_path):
    def boom(*a, **k):
        raise FileNotFoundError("claude")

    monkeypatch.setattr(C.subprocess, "run", boom)
    client = C.ClaudeCli(binary="no-such-claude", workdir=tmp_path / "cwd")
    with pytest.raises(C.ModelError) as info:
        client.ask("p", "s", timeout=5)
    assert info.value.transient is False


def test_ask_budget_and_model_flags_are_passed(tmp_path, monkeypatch):
    seen = {}

    def fake(args, **kw):
        seen["args"] = args
        return Proc(stdout=_ok_json())

    monkeypatch.setattr(C.subprocess, "run", fake)
    client = C.ClaudeCli(model="haiku", max_budget_usd=0.5, workdir=tmp_path / "cwd")
    client.ask("p", "s", timeout=5)
    assert seen["args"][seen["args"].index("--model") + 1] == "haiku"
    assert seen["args"][seen["args"].index("--max-budget-usd") + 1] == "0.50"
