"""The guide step: schema, citation gate, the two agents with a scripted model, the workflow and the API.

No network and no claude CLI: the model is a scripted fake, and the source is a folder in tmp_path.
"""

import hashlib
import json
import re
import shutil

import pytest
from fastapi.testclient import TestClient

from apps.api.main import create_app
from core.events import EventStore
from core.guide.brief import GuideInput, GuideResult
from core.guide.loop import run_agent
from core.guide.run import (
    GUIDE_READ_CHARS,
    REVIEWER_FAILED,
    WRITER_FAILED,
    WRITER_LIMITS,
    draft_gate,
    is_judgement,
    record_guide,
    review_gate,
    write_guide,
)
from core.guide.schema import Draft, FormatError, parse_draft_reply, parse_review_reply
from core.harness.actions import parse_action
from core.harness.agent import AGENT_DIR, load_agent_prompt
from core.harness.claude_cli import DEFAULT_MODEL, ModelError, ModelReply
from core.harness.loop import REPEAT_READ_NOTE, Limits, StopReason
from core.harness.tools import ReadOnlyTools
from core.scanners.install_check import InstallCheckScanner
from core.workflow.check import RunRef, run_check
from core.workflow.fetch import SourceInfo

TRACE = "0123456789abcdef0123456789abcdef"
COMMIT = "b" * 40
SKILL_MD = "# Tóm tắt\n\nDùng để tóm tắt văn bản.\n\nChạy: python scripts/run.py\n"

POINT = {
    "section": "what",
    "text": "Skill dùng để tóm tắt văn bản.",
    "citations": [{"file": "SKILL.md", "line": 3, "quote": "Dùng để tóm tắt văn bản."}],
}
DRAFT = {"action": "report", "summary": "Skill tóm tắt văn bản.", "points": [POINT],
         "unknown": ["Các files không nói cách cài đặt."]}
REVIEW_OK = {"action": "report", "summary": "Ý được hỗ trợ.", "verdicts": [{"index": 1, "supported": True, "reason": "đúng dòng"}]}


class Scripted:
    """Returns the scripted replies in order. When they run out, the call fails without a retry."""

    def __init__(self, *replies):
        self.replies = list(replies)
        self.prompts = []

    def ask(self, prompt, system, timeout):
        self.prompts.append((prompt, system))
        if not self.replies:
            raise ModelError("no scripted reply left", transient=False)
        item = self.replies.pop(0)
        text, stop = item if isinstance(item, tuple) else (item, "end_turn")
        return ModelReply(text=text, stop_reason=stop, input_tokens=10, output_tokens=5, cost_usd=0.0,
                          seconds=0.01, models_used=[DEFAULT_MODEL])


def _j(obj):
    return json.dumps(obj, ensure_ascii=False)


@pytest.fixture
def source(tmp_path):
    root = tmp_path / "src"
    root.mkdir()
    (root / "SKILL.md").write_text(SKILL_MD, encoding="utf-8")
    return root


def _inp(source):
    return GuideInput(source=source, kind="skill", commit=COMMIT, scope=".")


def _run(source, tmp_path, model, **limits):
    return write_guide(
        _inp(source), tmp_path / "guide", model,
        writer_limits=Limits(**limits) if limits else WRITER_LIMITS,
        sleep=lambda s: None,
    )


# --- agent definitions -----------------------------------------------------

def test_guide_agent_definitions_load_with_pinned_model_and_read_only_tools():
    writer = load_agent_prompt(AGENT_DIR / "guide-writer.md")
    reviewer = load_agent_prompt(AGENT_DIR / "reviewer.md")
    for agent in (writer, reviewer):
        assert agent.model == DEFAULT_MODEL
        assert agent.tools == ("read_file", "grep", "list_files")  # Read, Grep, Glob in the file
        assert agent.text
    assert writer.name == "guide-writer"
    assert reviewer.name == "reviewer"
    assert writer.file == ".claude/agents/guide-writer.md"
    assert reviewer.file == ".claude/agents/reviewer.md"


# --- schema ----------------------------------------------------------------

def test_draft_reply_is_parsed_and_tool_replies_pass_through():
    kind, draft = parse_draft_reply(_j(DRAFT))
    assert kind == "report" and isinstance(draft, Draft)
    assert draft.points[0].section == "what" and draft.points[0].citations[0].line == 3
    kind, action = parse_draft_reply('{"action":"read_file","path":"SKILL.md"}')
    assert kind == "tool" and action.name == "read_file"


@pytest.mark.parametrize("reply", [
    "not json",
    _j({**DRAFT, "points": [{**POINT, "citations": []}]}),  # a point with no citation
    _j({**DRAFT, "points": [{**POINT, "section": "safety"}]}),  # unknown section
    _j({**DRAFT, "extra": 1}),  # extra key
    _j({**DRAFT, "points": [{**POINT, "citations": [{"file": "SKILL.md", "line": 0, "quote": "x"}]}]}),
    _j({"action": "report", "summary": "x", "points": [], "unknown": ["x" * 400]}),
])
def test_bad_draft_replies_are_format_errors(reply):
    with pytest.raises(FormatError):
        parse_draft_reply(reply)


def test_review_reply_needs_boolean_support():
    with pytest.raises(FormatError):
        parse_review_reply(_j({"action": "report", "summary": "x", "verdicts": [{"index": 1, "supported": "yes"}]}))


# --- citation gate ---------------------------------------------------------

def test_gate_accepts_a_real_citation_and_names_each_problem(source):
    gate = draft_gate(ReadOnlyTools(source))
    _, ok = parse_draft_reply(_j(DRAFT))
    assert gate(ok) is None

    def draft_with(file="SKILL.md", line=3, quote="Dùng để tóm tắt văn bản."):
        obj = {**DRAFT, "points": [{**POINT, "citations": [{"file": file, "line": line, "quote": quote}]}]}
        return parse_draft_reply(_j(obj))[1]

    assert gate(draft_with(line=1, quote="Dùng để tóm tắt văn bản.")) == "the quote is on line 3 of SKILL.md, not line 1"
    assert gate(draft_with(line=99)) == "SKILL.md has 5 lines, so line 99 does not exist"
    assert gate(draft_with(file="missing.md")) == "file does not exist: missing.md"
    assert gate(draft_with(file="../secret.md")).startswith("file is outside the target")
    assert gate(draft_with(line=2, quote="không có trong file")) == "the quote was not found in SKILL.md"


def test_review_gate_needs_one_verdict_per_point():
    gate = review_gate(2)
    _, one = parse_review_reply(_j({"action": "report", "summary": "x", "verdicts": [{"index": 1, "supported": True}]}))
    assert gate(one) == "give exactly one verdict for each point number 1 to 2"


def test_judgement_wording_is_detected_case_insensitively():
    assert is_judgement("Skill này AN TOÀN để cài.")
    assert not is_judgement("Skill dùng để tóm tắt văn bản.")


# --- the two agents with a scripted model ----------------------------------

def test_happy_path_keeps_the_point_and_writes_brief_trace_and_result(source, tmp_path):
    model = Scripted(_j(DRAFT), _j(REVIEW_OK))
    result = _run(source, tmp_path, model)
    assert result.status == "done", result.reason
    assert [p["text"] for p in result.sections["what"]] == ["Skill dùng để tóm tắt văn bản."]
    assert result.unknown == ["Các files không nói cách cài đặt."]
    assert result.agents["writer"] == {"agent": "guide-writer", "stop_reason": "completed", "turns": 1, "detail": ""}
    assert result.agents["reviewer"] == {"agent": "reviewer", "stop_reason": "completed", "turns": 1, "detail": ""}

    rows = [json.loads(line) for line in (tmp_path / "guide" / "trace.jsonl").read_text(encoding="utf-8").splitlines()]
    assert [r["agent"]["name"] for r in rows] == ["guide-writer", "reviewer"]
    writer_file = AGENT_DIR / "guide-writer.md"
    assert rows[0]["agent"]["sha256"] == hashlib.sha256(writer_file.read_bytes()).hexdigest()
    assert rows[0]["agent"]["tools"] == ["read_file", "grep", "list_files"]
    trace_ids = {r["provenance"]["trace_id"] for r in rows}
    assert len(trace_ids) == 1 and re.fullmatch(r"[0-9a-f]{32}", trace_ids.pop())

    brief = json.loads((tmp_path / "guide" / "brief-writer.json").read_text(encoding="utf-8"))
    assert brief["output"] == "guide-draft-v1" and brief["untrusted_input"] is True
    assert "Dùng để tóm tắt" not in (tmp_path / "guide" / "brief-writer.json").read_text(encoding="utf-8")
    # The target folder reaches the model only through tool output, never through the brief.
    assert "<brief>" in model.prompts[0][0] and "Dùng để tóm tắt" not in model.prompts[0][0]


def test_brief_gives_goal_scope_input_tools_output_and_stop_rule(source, tmp_path):
    from core.guide.run import REVIEWER_LIMITS

    model = Scripted(_j(DRAFT), _j(REVIEW_OK))
    _run(source, tmp_path, model, max_turns=7)
    guide = tmp_path / "guide"
    writer = json.loads((guide / "brief-writer.json").read_text(encoding="utf-8"))
    reviewer = json.loads((guide / "brief-reviewer.json").read_text(encoding="utf-8"))

    for brief in (writer, reviewer):
        for key in ("goal", "kind", "scope", "input", "tools", "output", "output_format", "stop"):
            assert brief[key], f"brief has no {key}"
    assert writer["goal"].startswith("Write a beginner guide") and writer["scope"] == "."
    assert writer["tools"] == ["read_file", "grep", "list_files"]
    assert "never file content" in writer["input"]
    assert writer["output_format"].startswith('one JSON object: action "report"')
    # The stop rule holds the limits the loop was given, not the defaults.
    assert writer["stop"]["max_turns"] == 7 and writer["stop"]["done_when"]
    assert reviewer["stop"]["max_turns"] == REVIEWER_LIMITS.max_turns
    assert reviewer["stop"]["max_format_retries"] == REVIEWER_LIMITS.max_format_retries
    # The prompt each agent gets carries the same goal, scope, input, tools, output and stop rule as its brief file.
    writer_prompt, reviewer_prompt = model.prompts[0][0], model.prompts[1][0]
    for brief, prompt in ((writer, writer_prompt), (reviewer, reviewer_prompt)):
        assert "<brief>\n" in prompt and "\n</brief>" in prompt
        block = prompt.split("<brief>\n", 1)[1].split("\n</brief>", 1)[0]
        assert f"Goal: {brief['goal']}" in block
        assert f"Kind: {brief['kind']}" in block
        assert f"Commit: {brief['commit'] or 'unknown'}" in block
        assert f"Scope: {brief['scope']} (the whole target folder)" in block
        assert f"Input: {brief['input']}" in block
        assert f"Tools: {', '.join(brief['tools'])}" in block
        assert f"Output: {brief['output']}. {brief['output_format']}" in block
        assert brief["stop"]["done_when"] in block
        assert f"At most {brief['stop']['max_turns']} turns" in block
        assert f"at most {brief['stop']['max_format_retries']} correction(s)" in block


def test_reviewer_removes_a_point_it_does_not_support(source, tmp_path):
    two = {**DRAFT, "points": [POINT, {**POINT, "section": "when", "text": "Dùng khi cần tóm tắt."}]}
    review = {"action": "report", "summary": "x", "verdicts": [
        {"index": 1, "supported": True, "reason": "đúng"},
        {"index": 2, "supported": False, "reason": "không có trong file"},
    ]}
    result = _run(source, tmp_path, Scripted(_j(two), _j(review)))
    assert result.status == "done"
    assert result.sections["when"] == []
    assert len(result.sections["what"]) == 1
    reviewer_check = next(c for c in result.checks if c["name"] == "reviewer_checked")
    assert reviewer_check["count"] == 1


def test_a_judgement_point_is_removed_before_review(source, tmp_path):
    bad = {**DRAFT, "points": [{**POINT, "text": "Skill này an toàn."}]}
    result = _run(source, tmp_path, Scripted(_j(bad)))
    assert result.status == "failed"
    assert "không có ý nào" in result.reason
    removed = next(c for c in result.checks if c["name"] == "judgement_wording_removed")
    assert removed["count"] == 1


def test_missing_verdict_is_sent_back_once_then_accepted(source, tmp_path):
    two = {**DRAFT, "points": [POINT, {**POINT, "section": "when"}]}
    incomplete = {"action": "report", "summary": "x", "verdicts": [{"index": 1, "supported": True}]}
    complete = {"action": "report", "summary": "x", "verdicts": [
        {"index": 1, "supported": True}, {"index": 2, "supported": True}]}
    model = Scripted(_j(two), _j(incomplete), _j(complete))
    result = _run(source, tmp_path, model)
    assert result.status == "done"
    assert result.agents["reviewer"]["stop_reason"] == "completed"
    assert "give exactly one verdict" in model.prompts[2][0]


def test_writer_that_keeps_failing_to_read_stops_with_a_reason(source, tmp_path):
    loop = [_j({"action": "read_file", "path": f"nope{i}.md"}) for i in range(10)]
    result = _run(source, tmp_path, Scripted(*loop))
    assert result.status == "failed"
    assert result.reason == WRITER_FAILED
    assert result.agents["writer"]["stop_reason"] == "tool_errors"
    assert result.sections["what"] == []


def test_reading_outside_the_target_is_refused_and_the_run_can_still_finish(source, tmp_path):
    outside = _j({"action": "read_file", "path": "../secret.txt"})
    result = _run(source, tmp_path, Scripted(outside, _j(DRAFT), _j(REVIEW_OK)))
    assert result.status == "done"
    rows = [json.loads(line) for line in (tmp_path / "guide" / "trace.jsonl").read_text(encoding="utf-8").splitlines()]
    assert rows[0]["steps"][0]["outcome"] == "tool_error"


def test_model_failure_is_reported_not_raised(source, tmp_path):
    result = _run(source, tmp_path, Scripted())
    assert result.status == "failed"
    assert result.reason == WRITER_FAILED
    assert result.agents["writer"]["stop_reason"] == "model_failed"


def test_turn_limit_stops_the_writer_with_its_reason(source, tmp_path):
    spins = [_j({"action": "list_files", "path": "."}) for _ in range(5)]
    result = _run(source, tmp_path, Scripted(*spins), max_turns=2)
    assert result.status == "failed"
    assert result.agents["writer"]["stop_reason"] == "max_turns"


def test_refusal_stops_without_retry(source, tmp_path):
    model = Scripted(("", "refusal"))
    outcome = run_agent(
        "guide-writer", load_agent_prompt(AGENT_DIR / "guide-writer.md"), ReadOnlyTools(source), model,
        "task", parse_draft_reply, lambda _: None, Limits(), sleep=lambda s: None,
    )
    assert outcome.stop_reason is StopReason.REFUSED
    assert len(model.prompts) == 1


# --- the guide never changes the label -------------------------------------

def test_record_guide_writes_result_json_atomically(tmp_path):
    result = GuideResult(schema_version=1, rules_version=2, status="skipped", reason="test", commit=COMMIT, kind="skill", scope=".")
    record_guide(tmp_path / "guide", result)
    data = json.loads((tmp_path / "guide" / "result.json").read_text(encoding="utf-8"))
    assert data["status"] == "skipped" and data["reason"] == "test"
    assert not (tmp_path / "guide" / "result.json.tmp").exists()


def _workflow_labels(store, tmp_path, src, guide):
    store.append(run_id="run_g", type="run.created", actor="user",
                 data={"source_url": "https://github.com/vi--du/tom-tat", "commit": None, "kind": "skill"},
                 trace_id=TRACE, span_id="0123456789abcdef")
    ref = RunRef(run_id="run_g", trace_id=TRACE, source_url="https://github.com/vi--du/tom-tat", kind="skill")

    def fetch(url, dest):
        shutil.copytree(src, dest, dirs_exist_ok=True)
        return SourceInfo(commit=COMMIT, files=1, total_bytes=1)

    run_check(store, ref, runs_dir=tmp_path / "runs", fetch=fetch, scanners=[InstallCheckScanner()],
              investigator=lambda *a: None, guide=guide)
    return store.run_events("run_g")


def test_a_crashing_guide_is_recorded_and_the_label_is_unchanged(source, tmp_path):
    def crash(inp, guide_dir, observer=None):
        raise RuntimeError("boom")

    with_crash = _workflow_labels(EventStore(tmp_path / "a.sqlite3"), tmp_path, source, crash)
    skipped = _workflow_labels(EventStore(tmp_path / "b.sqlite3"), tmp_path, source,
                               lambda inp, d, o: GuideResult(1, 2, "skipped", "x", COMMIT, "skill", "."))

    def label(events):
        return next(e.data["label"] for e in events if e.type == "verdict.decided")

    assert label(with_crash) == label(skipped)
    guide_step = [e.data for e in with_crash if e.type == "step.finished" and e.data["step"] == "guide"]
    assert guide_step and guide_step[0]["status"] == "failed"
    assert [e.type for e in with_crash][-1] == "run.finished"
    assert next(e.data for e in with_crash if e.type == "run.finished")["status"] == "done"


def test_guide_agents_are_recorded_as_agent_finished_events(source, tmp_path):
    def fake(inp, guide_dir, observer=None):
        return GuideResult(1, 2, "done", "hoàn tất", COMMIT, "skill", ".", agents={
            "writer": {"agent": "guide-writer", "stop_reason": "completed", "turns": 2},
            "reviewer": {"agent": "reviewer", "stop_reason": "completed", "turns": 1},
        })

    events = _workflow_labels(EventStore(tmp_path / "c.sqlite3"), tmp_path, source, fake)
    finished = [(e.actor, e.data["agent"], e.data["turns"]) for e in events if e.type == "agent.finished"]
    assert ("agent:guide-writer", "guide-writer", 2) in finished
    assert ("agent:reviewer", "reviewer", 1) in finished


# --- API -------------------------------------------------------------------

@pytest.fixture
def api(tmp_path, monkeypatch):
    monkeypatch.setenv("SILVERNEEDLE_RUNS", str(tmp_path / "runs"))
    store = EventStore(tmp_path / "events.sqlite3")
    with TestClient(create_app(store, start=None)) as client:
        yield client, store, tmp_path / "runs"


def _seed_run(store, run_id, status=None):
    store.append(run_id=run_id, type="run.created", actor="user",
                 data={"source_url": "https://github.com/vi--du/tom-tat", "commit": None, "kind": "skill"},
                 trace_id=TRACE, span_id="0123456789abcdef")
    if status:
        store.append(run_id=run_id, type="run.finished", actor="workflow",
                     data={"status": status, "reason": "x"}, trace_id=TRACE, span_id="0123456789abcdef")


def test_guide_endpoint_pending_missing_and_present(api):
    client, store, runs = api
    _seed_run(store, "run_p")
    assert client.get("/api/runs/run_p/guide").json()["status"] == "pending"

    _seed_run(store, "run_d", status="done")
    assert client.get("/api/runs/run_d/guide").json()["status"] == "missing"

    _seed_run(store, "run_s", status="stopped")
    stopped = client.get("/api/runs/run_s/guide").json()
    assert stopped["status"] == "missing"
    assert stopped["reason"] == "Bạn đã dừng trước khi hướng dẫn viết xong."

    record_guide(runs / "run_d" / "guide", GuideResult(1, 2, "done", "hoàn tất", COMMIT, "skill", ".",
                                                       sections={"what": [{"text": "a", "citations": []}]}))
    body = client.get("/api/runs/run_d/guide").json()
    assert body["status"] == "done" and body["sections"]["what"][0]["text"] == "a"


def test_guide_endpoint_unknown_or_unsafe_run_is_404(api):
    client, _, _ = api
    assert client.get("/api/runs/no_such_run/guide").status_code == 404
    assert client.get("/api/runs/..%2Fetc/guide").status_code == 404


# --- rules added in the second pass ---------------------------------------

@pytest.mark.parametrize("text", [
    "Skill này vô hại.", "Skill này VO HAI.", "Cài đặt yên tâm.", "Đã được kiểm định.", "Đáng tin cậy.",
    "Tin cậy hoàn toàn.", "Đã được kiểm định bởi bên thứ ba.", "This skill is Safe to run.", "Harmless code.", "Trusted source.",
])
def test_judgement_words_are_caught_with_or_without_accents(text):
    from core.guide.run import is_judgement as check
    assert check(text)


def test_plain_description_is_not_a_judgement():
    from core.guide.run import is_judgement as check
    assert not check("Skill dùng để tóm tắt văn bản.")


def test_a_quote_shorter_than_eight_characters_is_refused_unless_it_is_the_whole_line(source):
    from core.guide.run import draft_gate as gate_for
    gate = gate_for(ReadOnlyTools(source))
    # "Chạy" is the whole of line 5's first word but not the whole line; 4 characters is too short.
    _, short = parse_draft_reply(_j({**DRAFT, "points": [{**POINT, "citations": [
        {"file": "SKILL.md", "line": 5, "quote": "Chạy"}]}]}))
    assert gate(short) == "the quote is too short: at least 8 characters, or the whole line"
    # A quote of eight characters or more is accepted.
    _, long_enough = parse_draft_reply(_j({**DRAFT, "points": [{**POINT, "citations": [
        {"file": "SKILL.md", "line": 5, "quote": "Chạy: python"}]}]}))
    assert gate(long_enough) is None


def test_a_reply_rejected_twice_is_corrected_twice_with_an_example(source, tmp_path):
    from core.guide.schema import DRAFT_EXAMPLE
    bad = _j({**DRAFT, "extra": 1})  # rejected: unexpected key
    model = Scripted(bad, bad, _j(DRAFT), _j(REVIEW_OK))
    result = _run(source, tmp_path, model)
    assert result.status == "done", result.reason
    # The third model call (the second correction) carries the example and the start of the rejected reply.
    third_prompt = model.prompts[2][0]
    assert DRAFT_EXAMPLE in third_prompt
    assert "Your rejected reply began" in third_prompt


def test_example_in_the_code_is_a_valid_reply():
    from core.guide.schema import DRAFT_EXAMPLE, REVIEW_EXAMPLE
    assert parse_draft_reply(DRAFT_EXAMPLE)[0] == "report"
    assert parse_review_reply(REVIEW_EXAMPLE)[0] == "report"


def test_the_writer_and_reviewer_calls_go_through_the_hooks(source, tmp_path):
    seen = []

    class Hooks:
        def wrap_model(self, model, actor):
            seen.append(("model", actor))
            return model

        def wrap_tools(self, tools, actor):
            seen.append(("tools", actor))
            return tools

    from core.guide.run import write_guide as run_write
    result = run_write(_inp(source), tmp_path / "guide", Scripted(_j(DRAFT), _j(REVIEW_OK)), hooks=Hooks(),
                       sleep=lambda s: None)
    assert result.status == "done"
    assert ("model", "agent:guide-writer") in seen and ("model", "agent:reviewer") in seen
    assert ("tools", "agent:guide-writer") in seen and ("tools", "agent:reviewer") in seen


def test_observer_refuses_a_model_call_once_the_run_is_stopped():
    from core.workflow.check import Observer, _Stopped

    class StoppedEmitter:
        def check_stop(self):
            raise _Stopped()

        def event(self, *a, **k):
            raise AssertionError("no event after a stop")

    class Model:
        called = False

        def ask(self, *a):
            Model.called = True

    wrapped = Observer(StoppedEmitter()).wrap_model(Model(), "agent:guide-writer")
    with pytest.raises(_Stopped):
        wrapped.ask("p", "s", 1.0)
    assert Model.called is False


# --- replies that stay invalid, chunked reads, and whole-word judgement -----

BAD_SECOND_POINT = {
    "section": "what",
    "text": "Skill cũng tóm tắt được.",
    "citations": [{"file": "SKILL.md", "line": 3, "quote": "Dùng để tóm tắt văn bản.", "section": "what"}],
}


def test_error_names_the_place_in_the_reply():
    bad = _j({"action": "report", "summary": "x", "points": [POINT, BAD_SECOND_POINT]})
    with pytest.raises(FormatError, match=r"points\[1\]\.citations\[0\]: unexpected keys: \['section'\]"):
        parse_draft_reply(bad)


def test_invalid_point_is_left_out_after_the_retries_and_the_valid_one_is_kept(source, tmp_path):
    bad = _j({"action": "report", "summary": "Skill tóm tắt văn bản.", "points": [POINT, BAD_SECOND_POINT]})
    model = Scripted(bad, bad, bad, _j(REVIEW_OK))
    result = _run(source, tmp_path, model)
    assert result.status == "done", result.reason
    assert [p["text"] for p in result.sections["what"]] == ["Skill dùng để tóm tắt văn bản."]
    dropped = [c for c in result.checks if c["name"] == "points_dropped"]
    assert dropped and dropped[0]["count"] == 1
    assert "points[1].citations[0]: unexpected keys: ['section']" in dropped[0]["detail"]
    assert result.agents["writer"]["stop_reason"] == "completed"


def test_draft_with_no_valid_point_after_the_retries_fails_with_the_plain_reason(source, tmp_path):
    bad = _j({"action": "report", "summary": "x", "points": [BAD_SECOND_POINT]})
    result = _run(source, tmp_path, Scripted(bad, bad, bad))
    assert result.status == "failed"
    assert result.reason == WRITER_FAILED
    assert "points[0].citations[0]" in result.agents["writer"]["detail"]


def test_reviewer_failure_has_its_own_plain_reason(source, tmp_path):
    result = _run(source, tmp_path, Scripted(_j(DRAFT), "not json", "not json", "not json"))
    assert result.status == "failed"
    assert result.reason == REVIEWER_FAILED


def test_long_file_is_read_in_chunks_and_a_quote_past_the_first_chunk_is_accepted(source, tmp_path):
    lines = [f"row {n:03d} " + "x" * 100 for n in range(1, 301)]  # about 31 KB: more than two chunks
    (source / "big.md").write_text("\n".join(lines), encoding="utf-8")
    first = ReadOnlyTools(source, read_chars=GUIDE_READ_CHARS).read_file("big.md")
    assert "[clipped" in first
    continued = int(re.search(r"start_line (\d+)\]", first).group(1))
    assert continued < 300
    far = {"action": "report", "summary": "Tóm tắt.", "points": [{
        "section": "what", "text": "Dòng 300 là phần cuối của file.",
        "citations": [{"file": "big.md", "line": 300, "quote": lines[299][:40]}],
    }]}
    model = Scripted(
        _j({"action": "read_file", "path": "big.md"}),
        _j({"action": "read_file", "path": "big.md", "start_line": continued}),
        _j(far), _j({"action": "report", "summary": "Ý được hỗ trợ.", "verdicts": [{"index": 1, "supported": True}]}),
    )
    result = _run(source, tmp_path, model)
    assert result.status == "done", result.reason
    assert result.sections["what"][0]["citations"][0]["line"] == 300


def test_repeated_chunk_gets_the_reminder_not_the_text(source, tmp_path):
    read = _j({"action": "read_file", "path": "SKILL.md"})
    model = Scripted(read, read, _j(DRAFT), _j(REVIEW_OK))
    result = _run(source, tmp_path, model)
    assert result.status == "done", result.reason
    assert REPEAT_READ_NOTE in model.prompts[2][0]


def test_start_line_must_be_a_positive_whole_number():
    assert parse_action('{"action":"read_file","path":"a.md","start_line":5}').args["start_line"] == 5
    assert parse_action('{"action":"read_file","path":"a.md"}').args["start_line"] == 1
    for bad in ('{"action":"read_file","path":"a.md","start_line":0}', '{"action":"read_file","path":"a.md","start_line":"3"}',
                '{"action":"read_file","path":"a.md","start_line":true}'):
        with pytest.raises(FormatError):
            parse_action(bad)


def test_english_judgement_words_match_only_whole_words():
    assert is_judgement("This skill is safe to run.")
    assert is_judgement("The code is harmless.")
    assert not is_judgement("The format uses safetensors files.")
    assert not is_judgement("The script has unsafe defaults.")
    assert not is_judgement("Untrusted input is read from a file.")


def test_citation_error_says_where_the_point_keys_belong():
    bad = {"file": "SKILL.md", "line": 6, "quote": "x" * 12, "section": "features"}
    with pytest.raises(FormatError, match=r"unexpected keys: \['section'\]; a citation has only file, line and quote"):
        parse_draft_reply(_j({**DRAFT, "points": [{**POINT, "citations": [bad]}]}))


def test_guide_uses_the_trace_id_it_is_given_and_refuses_a_bad_one(source, tmp_path):
    given = "f" * 32
    model = Scripted(_j(DRAFT), _j(REVIEW_OK))
    write_guide(GuideInput(source=source, kind="skill", commit=COMMIT, scope=".", trace_id=given),
                tmp_path / "guide", model, sleep=lambda s: None)
    rows = [json.loads(line) for line in (tmp_path / "guide" / "trace.jsonl").read_text(encoding="utf-8").splitlines()]
    assert {r["provenance"]["trace_id"] for r in rows} == {given}
    with pytest.raises(ValueError, match="trace_id must be 32 lowercase hex chars"):
        GuideInput(source=source, kind="skill", commit=COMMIT, scope=".", trace_id="ABC")


def test_draft_without_a_what_point_is_sent_back_once_and_the_next_reply_is_used(source, tmp_path):
    # A pdf or docx skill can describe its features and leave out what it does. The writer is asked once.
    features_only = {"action": "report", "summary": "Tóm tắt.", "points": [{
        "section": "features", "text": POINT["text"], "citations": POINT["citations"],
    }], "unknown": []}
    model = Scripted(_j(features_only), _j(DRAFT), _j(REVIEW_OK))
    result = _run(source, tmp_path, model)
    assert result.status == "done"
    assert result.sections["what"][0]["text"] == POINT["text"]
    assert any('section "what"' in prompt for prompt, _ in model.prompts)
