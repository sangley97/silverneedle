"""Measure retrieval (recall@k) and groundedness on the 40 questions in evals/rag/questions.json.

Usage (from the repo root; the live part needs the claude CLI logged in; no API key is used):

  python evals/rag/run.py --out evals/results/rag-live.json
  python evals/rag/run.py --no-model --out evals/results/rag-retrieval.json   # retrieval only, no model call

Every question is first run through retrieval (core/retrieval) and the top 5 chunks are recorded, so recall@1,
@3 and @5 come from one ranking. Unless --no-model is given, the question is then answered by the real answerer
and reviewer (core/qa/run.py). Grading is by rule (evals/rag/grade.py). Targets are in questions.json and a run
never changes them. The results file is written by this script only.
"""

from __future__ import annotations

import argparse
import json
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(HERE))

from core.harness.claude_cli import DEFAULT_MODEL, ClaudeCli  # noqa: E402
from core.qa.run import PASSAGES_K, RULES_VERSION, QaInput, answer  # noqa: E402
from core.retrieval.index import build_index  # noqa: E402
from grade import RECALL_KS, grade_answer, grade_no_answer, recall_at, summarize  # noqa: E402

QUESTIONS = HERE / "questions.json"
RESULTS_DEFAULT = ROOT / "evals" / "results" / "rag-live.json"
VN_TZ = timezone(timedelta(hours=7))
DEFAULT_WORKERS = 4
COMMIT = "0" * 40  # the eval has no checked commit; the label text does not depend on it
TOP = max(RECALL_KS)


def run_case(case: dict[str, Any], spec: dict[str, Any], index, work: Path, model: Any | None) -> dict[str, Any]:
    fixture = ROOT / "evals" / "fixtures" / spec["fixture"]
    hits = index.search(case["question"], k=TOP)
    retrieved = [{"file": h.chunk.file, "start": h.chunk.start, "end": h.chunk.end, "score": round(h.score, 3)} for h in hits]
    row: dict[str, Any] = {"id": case["id"], "kind": case["kind"], "batch": case.get("batch", "base"),
                           "question": case["question"],
                           "gold": case["gold"], "retrieved": retrieved, "recall": {}}
    if case["kind"] == "answer":
        row["recall"] = {str(k): recall_at(retrieved, case["gold"], k) for k in RECALL_KS}
    if model is None:
        return row
    inp = QaInput(source=fixture, question=case["question"], commit=COMMIT, label="Cần xem kỹ", label_key="REVIEW", reasons=())
    try:
        result = answer(inp, work / case["id"], model)
    except Exception as exc:  # an error is a failed question, recorded with its name
        result = {"status": "error", "reason": type(exc).__name__, "answer": "", "points": [], "unknown": []}
    row.update(status=result.get("status"), reason=result.get("reason"), answer=result.get("answer", ""),
               points=[{"text": p["text"], "citations": p["citations"]} for p in result.get("points", [])],
               unknown=result.get("unknown", []))
    if case["kind"] == "answer":
        row.update(grade_answer(case, result))
    else:
        row["passed"] = grade_no_answer(result)
    return row


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--out", type=Path, default=RESULTS_DEFAULT)
    parser.add_argument("--workers", type=int, default=DEFAULT_WORKERS)
    parser.add_argument("--no-model", action="store_true", help="retrieval only; no claude CLI call")
    args = parser.parse_args(argv)

    spec = json.loads(QUESTIONS.read_text(encoding="utf-8"))
    fixture = ROOT / "evals" / "fixtures" / spec["fixture"]
    index = build_index(fixture)
    model = None if args.no_model else ClaudeCli(model=DEFAULT_MODEL)
    with tempfile.TemporaryDirectory(prefix="sn-rag-eval-") as tmp:
        work = Path(tmp)
        with ThreadPoolExecutor(max_workers=args.workers) as pool:
            rows = list(pool.map(lambda c: run_case(c, spec, index, work, model), spec["cases"]))
    base = [r for r in rows if r.get("batch") == "base"]
    extra = [r for r in rows if r.get("batch") == "extra"]
    report = {
        "version": spec["version"],
        "model": None if model is None else DEFAULT_MODEL,
        "rules_version": RULES_VERSION,
        "passages_k": PASSAGES_K,
        "chunks_indexed": len(index),
        "run_on": datetime.now(VN_TZ).date().isoformat(),
        "cases": len(rows),
        "summary": summarize(rows, spec["targets"]) if model is not None else {
            **{f"recall_at_{k}": None for k in RECALL_KS}},
        "results": rows,
    }
    if model is None:
        answers = [r for r in rows if r["kind"] == "answer"]
        report["summary"].update({f"recall_at_{k}": round(100 * sum(r["recall"][str(k)] for r in answers) / len(answers), 1)
                                  for k in RECALL_KS})
    if model is not None:
        report["summary_base_40"] = summarize(base, spec["targets"])
        report["summary_extra_12"] = summarize(extra, spec["targets"])
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report["summary"], ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
