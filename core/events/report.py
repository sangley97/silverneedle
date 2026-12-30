"""Cost and token report per model call (one turn each), read from the run log. No model call, no network.

  python -m core.events.report --db <run-log.sqlite>                 every run in the log
  python -m core.events.report --db <run-log.sqlite> --run <run_id>  one run
  add --json for the rows as JSON

Each row is one model.called event: the step's actor, the model, the input tokens without cache, the cache reads and
writes, the output tokens, and cost_usd as the claude CLI reported it. A cost the CLI did not report is shown as "-"
and is left out of the cost total, which counts how many calls had no cost. Totals are sums over the rows shown.
"""

from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any

COLUMNS = ("run", "seq", "actor", "model", "input", "cache_read", "cache_write", "output", "cost_usd")


@dataclass(frozen=True)
class Totals:
    calls: int
    input: int
    cache_read: int
    cache_write: int
    output: int
    cost_usd: float
    calls_without_cost: int


def rows_for(db: Path, run_id: str | None = None) -> list[dict[str, Any]]:
    """One dict per model.called event, oldest first. run_id None means every run in the log. The file is opened
    read-only, so reading a log never changes it."""
    with _read_only(db) as conn:
        query = "SELECT run_id, seq, actor, data FROM events WHERE type = 'model.called'"
        params: tuple[Any, ...] = ()
        if run_id:
            query += " AND run_id = ?"
            params = (run_id,)
        found = conn.execute(query + " ORDER BY run_id, seq", params).fetchall()
    rows: list[dict[str, Any]] = []
    for row in found:
        data = json.loads(row["data"])
        rows.append({
            "run": row["run_id"],
            "seq": row["seq"],
            "actor": row["actor"],
            "model": data.get("model", ""),
            "input": int(data.get("input_tokens", 0)),
            "cache_read": int(data.get("cache_read_tokens", 0)),
            "cache_write": int(data.get("cache_write_tokens", 0)),
            "output": int(data.get("output_tokens", 0)),
            "cost_usd": data.get("cost_usd"),
        })
    return rows


def totals(rows: list[dict[str, Any]]) -> Totals:
    costs = [r["cost_usd"] for r in rows if r["cost_usd"] is not None]
    return Totals(
        calls=len(rows),
        input=sum(r["input"] for r in rows),
        cache_read=sum(r["cache_read"] for r in rows),
        cache_write=sum(r["cache_write"] for r in rows),
        output=sum(r["output"] for r in rows),
        cost_usd=round(sum(costs), 6),
        calls_without_cost=len(rows) - len(costs),
    )


def format_table(rows: list[dict[str, Any]]) -> str:
    total = totals(rows)
    header = " | ".join(COLUMNS)
    lines = [header, "-" * len(header)]
    for r in rows:
        cost = "-" if r["cost_usd"] is None else f"{r['cost_usd']:.6f}"
        lines.append(" | ".join(str(v) for v in (
            r["run"], r["seq"], r["actor"], r["model"], r["input"], r["cache_read"], r["cache_write"], r["output"], cost,
        )))
    lines.append("")
    lines.append(
        f"calls {total.calls} | input {total.input} | cache_read {total.cache_read} | cache_write {total.cache_write} | "
        f"output {total.output} | cost_usd {total.cost_usd:.6f} | calls without cost {total.calls_without_cost}"
    )
    return "\n".join(lines)


@contextmanager
def _read_only(db: Path) -> Iterator[sqlite3.Connection]:
    conn = sqlite3.connect(f"{Path(db).resolve().as_uri()}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    try:
        yield conn
    finally:
        conn.close()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--db", type=Path, required=True, help="the run log (SQLite) to read")
    parser.add_argument("--run", default=None, help="one run id; default is every run in the log")
    parser.add_argument("--json", action="store_true", help="print the rows as JSON")
    args = parser.parse_args(argv)
    if not args.db.is_file():
        print("run log not found", file=sys.stderr)
        return 2
    rows = rows_for(args.db, args.run)
    if args.json:
        print(json.dumps({"rows": rows, "totals": totals(rows).__dict__}, ensure_ascii=False, indent=2))
    else:
        print(format_table(rows))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
