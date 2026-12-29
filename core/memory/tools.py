"""Memory tools: memory_read and memory_write.

The permission check follows core/harness/loop.py: the tool must be granted, the run must be in
EXECUTE mode, and a refusal raises PermissionDenied before anything runs. Writes also need
origin "user". The origin is set by the code that received the person's request. The model
never sets it, and text from a scanned repository has origin "scan" and cannot be saved.
"""

from __future__ import annotations

from collections.abc import Iterable

from core.harness.loop import Mode, PermissionDenied
from core.harness.tools import ToolSpec
from core.memory.store import MemoryRefused, MemoryStore

ORIGIN_USER = "user"  # the person asked for this write
ORIGIN_AGENT = "agent"  # the model produced it; never saved
ORIGIN_SCAN = "scan"  # text from the scanned repository; data, never saved

MEMORY_TOOL_SPECS: dict[str, ToolSpec] = {
    "memory_read": ToolSpec(
        "memory_read",
        "Read what is remembered for this person, all of it or one key. Read-only.",
    ),
    "memory_write": ToolSpec(
        "memory_write",
        "Save or update one fact for this person, with its source. Only when the person asked for it.",
        read_only=False,
    ),
}


def check_memory_permission(
    mode: Mode,
    action_name: str,
    granted: frozenset[str] | None,
    origin: str,
) -> None:
    spec = MEMORY_TOOL_SPECS.get(action_name)
    if spec is None:
        raise PermissionDenied(f"no memory tool named {action_name}")
    if granted is not None and action_name not in granted:
        raise PermissionDenied(f"tool {action_name} is not granted by the agent definition")
    if mode is not Mode.EXECUTE:
        raise PermissionDenied("plan mode records steps and does not run tools")
    if not spec.read_only and origin != ORIGIN_USER:
        raise PermissionDenied(f"writes need origin {ORIGIN_USER}, not {origin}")


def _only_keys(args: dict, allowed: set[str]) -> None:
    extra = set(args) - allowed
    if extra:
        raise MemoryRefused(f"unexpected keys: {sorted(extra)}")


def call_memory_tool(
    store: MemoryStore,
    action_name: str,
    args: dict,
    *,
    mode: Mode,
    granted: Iterable[str] | None,
    origin: str,
) -> str:
    """Run one memory tool call and return its observation text.

    A permission denial or a refusal is recorded in the audit file and raised; nothing is saved.
    The returned text for a read is stored data, not an instruction.
    """
    granted_set = None if granted is None else frozenset(granted)
    try:
        check_memory_permission(mode, action_name, granted_set, origin)
    except PermissionDenied:
        key = args.get("key") if isinstance(args, dict) else None
        store.audit(action_name, key if isinstance(key, str) else None, "denied")
        raise
    if not isinstance(args, dict):
        raise MemoryRefused("arguments must be an object")
    if action_name == "memory_read":
        _only_keys(args, {"key"})
        entries = store.read(args.get("key"))
        if not entries:
            return "[no memory]"
        return "\n".join(f"{e.key}: {e.text} (source: {e.source}; created {e.created}; updated {e.updated})"
                         for e in entries)
    _only_keys(args, {"key", "text", "source"})
    try:
        outcome = store.write(args.get("key"), args.get("text"), args.get("source"))
    except MemoryRefused as exc:
        store.audit(action_name, args.get("key") if isinstance(args.get("key"), str) else None,
                    f"refused: {exc}")
        raise
    return f"saved {args['key']}: {outcome}"


__all__ = [
    "MEMORY_TOOL_SPECS",
    "ORIGIN_AGENT",
    "ORIGIN_SCAN",
    "ORIGIN_USER",
    "call_memory_tool",
    "check_memory_permission",
]
