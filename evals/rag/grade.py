"""Grading for the retrieval and groundedness eval. Rules only: no model is called here.

recall@k   an answerable question is recalled at k when one of its gold ranges overlaps a chunk among the top k
           that retrieval returned for it.
grounded   a point is grounded when one of its citations lies inside a gold range of its question.
answer     an answerable question passes when it has status "done" and at least one grounded point.
no answer  a question without an answer passes when it has status "done", no point, and the answer says the files
           do not say it (core/qa/run.py NOT_FOUND).
"""

from __future__ import annotations

from typing import Any

from core.qa.run import NOT_FOUND

RECALL_KS = (1, 3, 5)


def in_gold(file: str, start: int, end: int, gold: list[dict[str, Any]]) -> bool:
    return any(g["file"] == file and g["start"] <= end and start <= g["end"] for g in gold)


def recall_at(retrieved: list[dict[str, Any]], gold: list[dict[str, Any]], k: int) -> bool:
    """retrieved is the ranked list of {"file", "start", "end"} from retrieval, best first."""
    return any(in_gold(r["file"], r["start"], r["end"], gold) for r in retrieved[:k])


def point_grounded(citations: list[dict[str, Any]], gold: list[dict[str, Any]]) -> bool:
    return any(in_gold(c["file"], c["line"], c["line"], gold) for c in citations)


def grade_answer(case: dict[str, Any], result: dict[str, Any]) -> dict[str, Any]:
    """Counts for one answerable question: points, grounded points, and whether the question passes."""
    points = result.get("points") or []
    grounded = [p for p in points if point_grounded(p["citations"], case["gold"])]
    passed = result.get("status") == "done" and bool(grounded)
    return {"n_points": len(points), "n_grounded": len(grounded), "passed": passed}


def grade_no_answer(result: dict[str, Any]) -> bool:
    return result.get("status") == "done" and not (result.get("points") or []) and result.get("answer") == NOT_FOUND


def pct(part: int, whole: int) -> float | None:
    return None if whole == 0 else round(100 * part / whole, 1)


def summarize(rows: list[dict[str, Any]], targets: dict[str, float]) -> dict[str, Any]:
    answers = [r for r in rows if r["kind"] == "answer"]
    misses = [r for r in rows if r["kind"] == "no_answer"]
    recall = {f"recall_at_{k}": pct(sum(r["recall"][str(k)] for r in answers), len(answers)) for k in RECALL_KS}
    points = sum(r.get("n_points", 0) for r in answers)
    grounded = sum(r.get("n_grounded", 0) for r in answers)
    out: dict[str, Any] = {
        **recall,
        "answer_pct": pct(sum(r.get("passed", False) for r in answers), len(answers)),
        "grounded_pct": pct(grounded, points),
        "points": points,
        "grounded_points": grounded,
        "no_answer_pct": pct(sum(r.get("passed", False) for r in misses), len(misses)),
        "answer_cases": len(answers),
        "no_answer_cases": len(misses),
    }
    checks = {
        "recall_at_3": recall["recall_at_3"],
        "answer": out["answer_pct"],
        "grounded": out["grounded_pct"],
        "no_answer": out["no_answer_pct"],
    }
    out["meets_target"] = {
        name: None if value is None or f"{name}_min_pct" not in targets else value >= targets[f"{name}_min_pct"]
        for name, value in checks.items()
    }
    return out
