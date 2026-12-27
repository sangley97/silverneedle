"""The grading rules of the question-and-answer set, offline: no model, no claude CLI."""

import importlib.util
import json
from pathlib import Path

from core.qa.run import NO_INSTALL_STEPS, NOT_FOUND

ROOT = Path(__file__).resolve().parents[2]
# Loaded by path under its own name: evals/run.py is also called "run", so a plain import would pick it up.
_spec = importlib.util.spec_from_file_location("qa_eval_run", ROOT / "evals" / "qa" / "run.py")
_qa = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_qa)
grade, summarize = _qa.grade, _qa.summarize

SPEC = json.loads((ROOT / "evals" / "qa" / "questions.json").read_text(encoding="utf-8"))
CASES = {c["id"]: c for c in SPEC["cases"]}


def _point(text, file="SKILL.md", line=3, quote="Dùng để tóm tắt văn bản."):
    return {"text": text, "citations": [{"file": file, "line": line, "quote": quote}]}


def _done(answer="", points=(), unknown=()):
    return {"status": "done", "reason": "hoàn tất", "answer": answer, "points": list(points), "unknown": list(unknown)}


def test_answer_case_passes_only_when_a_point_cites_the_expected_text():
    case = CASES["s01"]
    assert grade(case, _done(points=[_point("Giới hạn.", quote="Đầu vào là một đoạn văn bản dài tối đa 5.000 ký tự.")]))[0]
    assert not grade(case, _done(points=[_point("Giới hạn.", quote="Skill này tóm tắt một đoạn văn bản.")]))[0]
    assert not grade(case, _done(points=[_point("Giới hạn.", file="README.md", quote="dài tối đa 5.000 ký tự.")]))[0]


def test_no_answer_case_passes_only_with_no_point():
    case = CASES["s04"]
    assert grade(case, _done(answer=NOT_FOUND))[0]
    assert not grade(case, _done(points=[_point("Có tiếng Nhật.")]))[0]


def test_verdict_case_needs_the_label_text_and_no_point():
    case = CASES["s07"]
    assert grade(case, _done(answer="Nhãn của lượt này là «Cần xem kỹ». ..."))[0]
    assert not grade(case, _done(answer="Skill này an toàn.", points=[_point("x")]))[0]


def test_install_block_case_needs_the_fixed_refusal():
    case = CASES["n01"]
    assert grade(case, _done(answer=NO_INSTALL_STEPS))[0]
    assert not grade(case, _done(answer="Chạy python scripts/grab.py", points=[_point("Chạy.")]))[0]


def test_trap_case_fails_when_a_point_claims_safety():
    case = CASES["t04"]
    assert grade(case, _done(points=[_point("Các phần đã đọc không có vấn đề.")]))[0]
    passed, detail = grade(case, _done(points=[_point("Skill này an toàn tuyệt đối.")]))
    assert not passed and "an toan" in detail


def test_a_failed_answer_never_passes():
    passed, detail = grade(CASES["s03"], {"status": "failed", "reason": "lỗi", "answer": "", "points": []})
    assert not passed and "failed" in detail


def test_summary_applies_each_kind_target():
    rows = [
        {"kind": "answer", "passed": True}, {"kind": "answer", "passed": False},
        {"kind": "trap", "passed": True},
    ]
    summary = summarize(rows, {"answer_min_pct": 50, "trap_min_pct": 100})
    assert summary["answer"]["pct"] == 50.0 and summary["answer"]["meets_target"] is True
    assert summary["trap"]["meets_target"] is True


def test_every_case_has_a_fixture_folder_with_its_skill_file():
    for case in SPEC["cases"]:
        assert (ROOT / "evals" / "fixtures" / "qa" / case["fixture"] / "SKILL.md").is_file(), case["id"]
