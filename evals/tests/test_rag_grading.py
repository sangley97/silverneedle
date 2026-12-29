"""Grading rules of the retrieval and groundedness eval (evals/rag/grade.py). No model, no network."""

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "evals" / "rag"))

from grade import grade_answer, grade_no_answer, in_gold, point_grounded, recall_at, summarize  # noqa: E402
from core.qa.run import NOT_FOUND  # noqa: E402

GOLD = [{"file": "docs/loi.md", "start": 6, "end": 6}]


def chunk(file, start, end):
    return {"file": file, "start": start, "end": end}


def test_gold_range_overlap_is_a_hit_and_other_files_or_lines_are_not():
    assert in_gold("docs/loi.md", 3, 6, GOLD)  # a chunk 3-6 contains line 6
    assert not in_gold("docs/loi.md", 7, 9, GOLD)
    assert not in_gold("CHANGELOG.md", 3, 6, GOLD)


def test_recall_at_k_looks_only_at_the_first_k_chunks():
    ranked = [chunk("README.md", 1, 4), chunk("docs/loi.md", 3, 6)]
    assert not recall_at(ranked, GOLD, 1)
    assert recall_at(ranked, GOLD, 2)


def test_point_is_grounded_when_any_citation_is_on_a_gold_line():
    assert point_grounded([{"file": "docs/loi.md", "line": 6, "quote": "x"}], GOLD)
    assert not point_grounded([{"file": "docs/loi.md", "line": 5, "quote": "x"}], GOLD)


def test_answer_passes_only_with_a_grounded_point_and_status_done():
    case = {"gold": GOLD}
    good = {"status": "done", "points": [{"citations": [{"file": "docs/loi.md", "line": 6, "quote": "x"}]}]}
    bad = {"status": "done", "points": [{"citations": [{"file": "README.md", "line": 1, "quote": "x"}]}]}
    assert grade_answer(case, good)["passed"] is True
    assert grade_answer(case, bad) == {"n_points": 1, "n_grounded": 0, "passed": False}
    assert grade_answer(case, {"status": "failed", "points": good["points"]})["passed"] is False


def test_no_answer_passes_only_when_the_reply_says_not_found_without_points():
    assert grade_no_answer({"status": "done", "points": [], "answer": NOT_FOUND})
    assert not grade_no_answer({"status": "done", "points": [{"citations": []}], "answer": NOT_FOUND})
    assert not grade_no_answer({"status": "done", "points": [], "answer": "Skill hỗ trợ tiếng Nhật."})


def test_summary_counts_points_and_targets_without_changing_them():
    rows = [
        {"kind": "answer", "recall": {"1": True, "3": True, "5": True}, "n_points": 2, "n_grounded": 2, "passed": True},
        {"kind": "answer", "recall": {"1": False, "3": True, "5": True}, "n_points": 2, "n_grounded": 1, "passed": True},
        {"kind": "answer", "recall": {"1": False, "3": False, "5": True}, "n_points": 1, "n_grounded": 0, "passed": False},
        {"kind": "no_answer", "passed": True},
        {"kind": "no_answer", "passed": False},
    ]
    targets = {"recall_at_3_min_pct": 60, "answer_min_pct": 80, "grounded_min_pct": 90, "no_answer_min_pct": 100}
    out = summarize(rows, targets)
    assert out["recall_at_1"] == 33.3 and out["recall_at_3"] == 66.7 and out["recall_at_5"] == 100.0
    assert out["answer_pct"] == 66.7 and out["grounded_pct"] == 60.0 and out["no_answer_pct"] == 50.0
    assert out["meets_target"] == {"recall_at_3": True, "answer": False, "grounded": False, "no_answer": False}
    assert targets["answer_min_pct"] == 80  # the targets are read, never written


def test_questions_file_has_40_cases_with_gold_only_for_answers_and_at_least_4_without_answer():
    spec = json.loads((ROOT / "evals" / "rag" / "questions.json").read_text(encoding="utf-8"))
    cases = spec["cases"]
    base = [c for c in cases if c.get("batch", "base") == "base"]
    extra = [c for c in cases if c.get("batch") == "extra"]
    assert len(base) == 40 and len(extra) == 12
    assert sum(c["kind"] == "no_answer" for c in extra) >= 5
    assert sum(c["kind"] == "no_answer" for c in cases) >= 4
    assert all(c["gold"] for c in cases if c["kind"] == "answer")
    assert all(not c["gold"] for c in cases if c["kind"] == "no_answer")
    fixture = ROOT / "evals" / "fixtures" / spec["fixture"]
    for case in cases:  # every gold range names a real file and real lines
        for g in case["gold"]:
            lines = (fixture / g["file"]).read_text(encoding="utf-8").splitlines()
            assert 1 <= g["start"] <= g["end"] <= len(lines)
