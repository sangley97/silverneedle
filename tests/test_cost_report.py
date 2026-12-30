"""The cost and token report reads model.called events from a run log, and the cost is kept from the CLI.
No model call, no network: the log is written in tmp_path with the event store itself."""

import sqlite3
import subprocess
import sys
from pathlib import Path

import pytest

from core.events import report
from core.events.store import EventStore

TRACE = "a" * 32
SPAN = "b" * 16
ROOT = Path(__file__).resolve().parent.parent


def _call(store, run_id, actor, **data):
    base = {"model": "claude-haiku-5-5", "input_tokens": 10, "cache_read_tokens": 4, "cache_write_tokens": 2,
            "output_tokens": 3, "duration_ms": 120, "attempt": 1, "cost_usd": 0.002}
    base.update(data)
    return store.append(run_id=run_id, type="model.called", actor=actor, data=base, trace_id=TRACE, span_id=SPAN)


@pytest.fixture
def log(tmp_path):
    path = tmp_path / "events.sqlite3"
    store = EventStore(path)
    _call(store, "run_a", "agent:investigator")
    _call(store, "run_a", "agent:reviewer", cost_usd=None, input_tokens=5, cache_read_tokens=0, cache_write_tokens=0)
    _call(store, "run_b", "agent:investigator", cost_usd=0.5)
    return path


def test_model_called_keeps_the_cost_the_cli_reported_and_accepts_none(tmp_path):
    store = EventStore(tmp_path / "e.sqlite3")
    _call(store, "run_c", "agent:investigator", cost_usd=0.0125)
    _call(store, "run_c", "agent:investigator", cost_usd=None)
    events = store.run_events("run_c")
    assert [e.data["cost_usd"] for e in events] == [0.0125, None]


def test_model_called_without_cost_field_is_still_a_valid_event(tmp_path):
    store = EventStore(tmp_path / "e.sqlite3")
    data = {"model": "m", "input_tokens": 1, "cache_read_tokens": 0, "cache_write_tokens": 0,
            "output_tokens": 1, "duration_ms": 1, "attempt": 1}
    store.append(run_id="run_d", type="model.called", actor="agent:x", data=data, trace_id=TRACE, span_id=SPAN)
    kept = store.run_events("run_d")[0].data
    assert {k: kept[k] for k in data} == data and kept.get("cost_usd") is None


def test_rows_are_one_per_call_in_order_with_tokens_and_cost(log):
    rows = report.rows_for(log)
    assert [(r["run"], r["seq"], r["actor"]) for r in rows] == [
        ("run_a", 1, "agent:investigator"), ("run_a", 2, "agent:reviewer"), ("run_b", 3, "agent:investigator"),
    ]
    first = rows[0]
    assert (first["input"], first["cache_read"], first["cache_write"], first["output"], first["cost_usd"]) == (
        10, 4, 2, 3, 0.002)


def test_totals_add_the_tokens_and_count_the_calls_without_cost(log):
    total = report.totals(report.rows_for(log))
    assert total.calls == 3
    assert (total.input, total.cache_read, total.cache_write, total.output) == (25, 8, 4, 9)
    assert total.cost_usd == pytest.approx(0.502)
    assert total.calls_without_cost == 1


def test_one_run_can_be_chosen(log):
    rows = report.rows_for(log, "run_b")
    assert [r["run"] for r in rows] == ["run_b"]


def test_reading_the_log_never_changes_it(log):
    before = log.read_bytes()
    report.rows_for(log)
    assert log.read_bytes() == before


def test_the_table_prints_each_turn_and_the_totals(log):
    text = report.format_table(report.rows_for(log))
    assert text.splitlines()[0].startswith("run | seq | actor | model | input")
    assert "-" in text.splitlines()[4]  # the call without a cost
    assert "calls 3 | input 25 | cache_read 8 | cache_write 4 | output 9 | cost_usd 0.502000 | calls without cost 1" in text


def test_command_line_prints_the_table_and_json(log):
    out = subprocess.run([sys.executable, "-m", "core.events.report", "--db", str(log)], cwd=ROOT,
                         capture_output=True, text=True, check=True).stdout
    assert "calls 3" in out
    js = subprocess.run([sys.executable, "-m", "core.events.report", "--db", str(log), "--json"], cwd=ROOT,
                        capture_output=True, text=True, check=True).stdout
    assert '"calls_without_cost": 1' in js


def test_missing_log_is_refused_without_creating_a_file(tmp_path):
    missing = tmp_path / "none.sqlite3"
    proc = subprocess.run([sys.executable, "-m", "core.events.report", "--db", str(missing)], cwd=ROOT,
                          capture_output=True, text=True)
    assert proc.returncode == 2 and not missing.exists()


def test_read_only_connection_refuses_writes(log):
    with report._read_only(log) as conn:
        with pytest.raises(sqlite3.OperationalError):
            conn.execute("DELETE FROM events")
