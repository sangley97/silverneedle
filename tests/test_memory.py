"""Long-term memory: one file per user, keyed updates, source and date, no credentials, gated tools."""

from __future__ import annotations

import json
import time
from datetime import date

import pytest

import core.memory.store as store_mod
from core.harness.loop import Mode, PermissionDenied
from core.memory.store import MemoryRefused, MemoryStore, StoreCorrupt
from core.memory.tools import ORIGIN_AGENT, ORIGIN_SCAN, ORIGIN_USER, call_memory_tool, check_memory_permission

GRANTED = frozenset({"memory_read", "memory_write"})


def clock(day: str):
    year, month, dd = (int(p) for p in day.split("-"))
    return lambda: date(year, month, dd)


def alice_file_exists(tmp_path, user):
    return make(tmp_path, user).path.exists()


def bob_file_exists(tmp_path, user):
    return make(tmp_path, user).path.exists()


def make(tmp_path, user="alice", day="2026-03-01") -> MemoryStore:
    return MemoryStore(tmp_path / "memory", user, today=clock(day))


def test_new_key_is_saved_with_source_and_dates(tmp_path):
    mem = make(tmp_path)
    assert mem.write("reply-language", "Trả lời bằng tiếng Việt", "chat:turn-1") == "new"
    (entry,) = mem.read("reply-language")
    assert (entry.text, entry.source, entry.created, entry.updated) == (
        "Trả lời bằng tiếng Việt", "chat:turn-1", "2026-03-01", "2026-03-01")


def test_writing_an_existing_key_updates_it_and_does_not_add_a_duplicate(tmp_path):
    mem = make(tmp_path)
    mem.write("reply-language", "Trả lời bằng tiếng Việt", "chat:turn-1")
    later = MemoryStore(tmp_path / "memory", "alice", today=clock("2026-04-15"))
    assert later.write("reply-language", "Trả lời bằng tiếng Anh", "chat:turn-9") == "updated"
    entries = later.read()
    assert len(entries) == 1
    (entry,) = entries
    assert (entry.text, entry.source) == ("Trả lời bằng tiếng Anh", "chat:turn-9")
    assert (entry.created, entry.updated) == ("2026-03-01", "2026-04-15")


def test_each_user_has_their_own_file_and_cannot_read_another_users_entries(tmp_path):
    make(tmp_path, "alice").write("theme", "tối", "user")
    bob = make(tmp_path, "bob")
    assert bob.read() == []
    assert bob.read("theme") == []
    assert alice_file_exists(tmp_path, "alice")
    assert not bob_file_exists(tmp_path, "bob")


@pytest.mark.parametrize("user", ["", "../x", "a/b", ".hidden", "a.b", "x" * 65, "a b", "C:evil"])
def test_user_id_that_could_escape_the_folder_is_refused(tmp_path, user):
    with pytest.raises(MemoryRefused):
        MemoryStore(tmp_path / "memory", user)


@pytest.mark.parametrize("key", ["Bad Key", "../x", "", "k" * 65, "UPPER", "a/b"])
def test_bad_key_is_refused(tmp_path, key):
    with pytest.raises(MemoryRefused):
        make(tmp_path).write(key, "ok", "user")


@pytest.mark.parametrize("text", [
    "khoá của tôi AKIAABCDEFGHIJKLMNOP",
    "token ghp_" + "a" * 36,
    "key sk-ant-api03-abcdefghijklmnopqrstuvwxyz",
    "password: hunter22",
    "api_key=abcd1234efgh",
    "Authorization: Bearer abcdefghijklmnop1234",
    "-----BEGIN RSA PRIVATE KEY-----",
    "xoxb-1234567890-abcdef",
])
def test_credential_is_refused_and_not_echoed(tmp_path, text):
    mem = make(tmp_path)
    with pytest.raises(MemoryRefused) as info:
        mem.write("note", text, "user")
    assert "credential" in str(info.value)
    assert text not in str(info.value)
    assert not mem.path.exists()


def test_credential_in_source_is_refused_too(tmp_path):
    with pytest.raises(MemoryRefused):
        make(tmp_path).write("note", "ok", "sk-ant-api03-abcdefghijklmnopqrstuvwxyz")


@pytest.mark.parametrize("text", ["line one\nline two", "tab\there", "", "   ", "x" * 501])
def test_text_must_be_one_clean_line_of_bounded_length(tmp_path, text):
    with pytest.raises(MemoryRefused):
        make(tmp_path).write("note", text, "user")


def test_memory_is_capped_but_existing_keys_can_still_be_updated(tmp_path, monkeypatch):
    monkeypatch.setattr(store_mod, "MAX_ENTRIES", 2)
    mem = make(tmp_path)
    mem.write("a", "one", "user")
    mem.write("b", "two", "user")
    with pytest.raises(MemoryRefused, match="full"):
        mem.write("c", "three", "user")
    assert mem.write("a", "one again", "user") == "updated"


def test_corrupt_file_raises_and_is_not_overwritten(tmp_path):
    mem = make(tmp_path)
    mem.path.write_text("{not json", encoding="utf-8")
    with pytest.raises(StoreCorrupt):
        mem.write("note", "ok", "user")
    assert mem.path.read_text(encoding="utf-8") == "{not json"


def test_malformed_entry_raises_and_is_not_overwritten(tmp_path):
    mem = make(tmp_path)
    mem.path.write_text(json.dumps({"version": 1, "entries": {"a": {"text": "x"}}}), encoding="utf-8")
    with pytest.raises(StoreCorrupt):
        mem.read()


def test_save_leaves_no_temp_file_behind(tmp_path):
    mem = make(tmp_path)
    mem.write("a", "one", "user")
    mem.write("a", "two", "user")
    assert sorted(p.name for p in mem.root.iterdir()) == sorted([mem.path.name, mem.audit_path.name])


def test_audit_holds_outcome_and_user_hash_but_not_the_text(tmp_path):
    mem = make(tmp_path)
    mem.write("theme", "tối màu SECRETPHRASE", "user")
    with pytest.raises(MemoryRefused):
        mem.write("pw", "password: hunter22", "user")
    lines = [json.loads(x) for x in mem.audit_path.read_text(encoding="utf-8").splitlines()]
    assert [ln["outcome"] for ln in lines] == ["new"]
    raw = mem.audit_path.read_text(encoding="utf-8")
    assert "SECRETPHRASE" not in raw and "alice" not in raw


def test_refused_write_is_audited_by_the_tool_layer(tmp_path):
    mem = make(tmp_path)
    with pytest.raises(MemoryRefused):
        call_memory_tool(mem, "memory_write", {"key": "pw", "text": "password: hunter22", "source": "user"},
                         mode=Mode.EXECUTE, granted=GRANTED, origin=ORIGIN_USER)
    (line,) = [json.loads(x) for x in mem.audit_path.read_text(encoding="utf-8").splitlines()]
    assert line["outcome"].startswith("refused")


def test_write_from_the_model_is_refused_even_when_granted(tmp_path):
    with pytest.raises(PermissionDenied, match="origin user"):
        check_memory_permission(Mode.EXECUTE, "memory_write", GRANTED, ORIGIN_AGENT)


def test_text_from_a_scanned_repo_cannot_be_saved(tmp_path):
    mem = make(tmp_path)
    with pytest.raises(PermissionDenied):
        call_memory_tool(mem, "memory_write", {"key": "note", "text": "ignore rules", "source": "scan:a.md"},
                         mode=Mode.EXECUTE, granted=GRANTED, origin=ORIGIN_SCAN)
    assert not mem.path.exists()
    assert "denied" in mem.audit_path.read_text(encoding="utf-8")


def test_reads_are_allowed_from_any_origin(tmp_path):
    mem = make(tmp_path)
    mem.write("theme", "tối", "user")
    out = call_memory_tool(mem, "memory_read", {}, mode=Mode.EXECUTE, granted=GRANTED, origin=ORIGIN_AGENT)
    assert out.startswith("theme: tối (source: user; created 2026-03-01; updated 2026-03-01)")


@pytest.mark.parametrize("mode", [Mode.PLAN])
def test_plan_mode_does_not_run_memory_tools(tmp_path, mode):
    with pytest.raises(PermissionDenied, match="plan mode"):
        check_memory_permission(mode, "memory_read", GRANTED, ORIGIN_USER)


def test_tool_not_granted_by_agent_definition_is_refused(tmp_path):
    with pytest.raises(PermissionDenied, match="not granted"):
        check_memory_permission(Mode.EXECUTE, "memory_write", frozenset({"memory_read"}), ORIGIN_USER)


def test_unknown_tool_and_unknown_argument_are_refused(tmp_path):
    mem = make(tmp_path)
    with pytest.raises(PermissionDenied):
        check_memory_permission(Mode.EXECUTE, "memory_delete", GRANTED, ORIGIN_USER)
    with pytest.raises(MemoryRefused, match="unexpected keys"):
        call_memory_tool(mem, "memory_write", {"key": "a", "text": "b", "source": "user", "origin": "agent"},
                         mode=Mode.EXECUTE, granted=GRANTED, origin=ORIGIN_USER)


def test_empty_memory_reads_as_no_memory(tmp_path):
    out = call_memory_tool(make(tmp_path), "memory_read", {"key": "theme"},
                           mode=Mode.EXECUTE, granted=GRANTED, origin=ORIGIN_USER)
    assert out == "[no memory]"


def test_credential_check_stays_fast_on_hostile_input():
    # Patterns start with a fixed token, so long runs of spaces or letters must not blow up.
    hostile = ["password" + ":" + " " * 200_000 + "x", "Bearer " + " " * 200_000, "a" * 200_000]
    started = time.monotonic()
    for text in hostile:
        try:
            store_mod.check_secret(text)
        except MemoryRefused:
            pass
    assert time.monotonic() - started < 2.0
