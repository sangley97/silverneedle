"""Answer three questions about the sample folder with the real answerer (the local claude CLI; no API key).

Usage (from the repo root):

  python evals/rag/demo.py --out docs/checkpoints/logs/R01-answers.json

For each question the script first runs the retrieval (core/retrieval) and records the chunks it gave the
answerer, then runs answer() (core/qa/run.py) with the real answerer and reviewer. Nothing is edited by hand:
the output file is written by this script only.
"""

from __future__ import annotations

import argparse
import json
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent.parent
sys.path.insert(0, str(ROOT))

from core.harness.claude_cli import DEFAULT_MODEL, ClaudeCli  # noqa: E402
from core.qa.run import PASSAGES_K, QaInput, answer  # noqa: E402
from core.retrieval.index import retrieve  # noqa: E402

FIXTURE = ROOT / "evals" / "fixtures" / "rag" / "doi-don-vi"
COMMIT = "0" * 40
QUESTIONS = [
    "Một lệnh nhận tối đa bao nhiêu cặp giá trị?",
    "Skill có gửi dữ liệu ra ngoài máy không?",
    "Mã lỗi E102 nghĩa là gì?",
]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args(argv)
    model = ClaudeCli(model=DEFAULT_MODEL)
    rows = []
    with tempfile.TemporaryDirectory(prefix="sn-rag-demo-") as tmp:
        for number, question in enumerate(QUESTIONS, start=1):
            passages = [
                {"file": h.chunk.file, "lines": f"{h.chunk.start}-{h.chunk.end}", "score": round(h.score, 3)}
                for h in retrieve(FIXTURE, question, k=PASSAGES_K)
            ]
            inp = QaInput(source=FIXTURE, question=question, commit=COMMIT, label="Cần xem kỹ", label_key="REVIEW", reasons=())
            result = answer(inp, Path(tmp) / f"q{number}", model)
            rows.append({"question": question, "passages_given": passages, **result})
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps({"model": DEFAULT_MODEL, "k": PASSAGES_K, "answers": rows},
                                   ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    for row in rows:
        print(f"{row['status']:8} {row['question']}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
