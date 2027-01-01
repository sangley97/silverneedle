"""Memory in the question step: save on a clear request, read back for presentation only.

Saving. Code looks for a remember phrase in the person's own question. Only then does the model
propose a key and a text. Code accepts the proposal only when the text is a verbatim part of that
question. Nothing is written here: the proposal waits for the person's approval (core/memory/proposal.py),
with source "chat:<qid>". The proposal prompt holds the question and nothing else, so text from a
checked skill or repo cannot reach the write.

Reading. The saved entries are given to the answerer as data, to choose how the answer is worded.
They never change the label, a finding, a citation, or a rule. The reader's question is never
rewritten from memory.
"""

from __future__ import annotations

import json
import re

from core.guide.run import _escape, plain_text
from core.harness.claude_cli import ModelError
from core.harness.loop import Mode, ModelCaller, PermissionDenied
from core.memory.proposal import Proposal
from core.memory.store import MemoryRefused, MemoryStore, StoreBusy, StoreCorrupt, check_entry
from core.memory.tools import ORIGIN_AGENT, call_memory_tool

CHAT_GRANTED = frozenset({"memory_read", "memory_write"})
PROPOSE_TIMEOUT = 60.0
PROPOSE_SYSTEM = "Chỉ trả lời đúng một đối tượng JSON, không giải thích thêm."
_REMEMBER_RE = re.compile(r"\b(?:ghi nho|nho giup|nho dum|hay nho|nho rang)\b")


def asks_to_remember(question: str) -> bool:
    """True when the person's own question asks to keep something. Only the question is checked."""
    return _REMEMBER_RE.search(plain_text(question)) is not None


def propose_prompt(question: str, existing_keys: list[str]) -> str:
    keys = ", ".join(existing_keys) if existing_keys else "chưa có"
    return "\n".join([
        "Người dùng yêu cầu ghi nhớ trong câu hỏi dưới đây. Trả về đúng một JSON dạng:",
        '{"key": "<khoá ngắn, chữ thường, không dấu, nối bằng dấu gạch ngang>", '
        '"text": "<nội dung cần nhớ, chép nguyên văn một đoạn trong câu hỏi>"}',
        "Chỉ dùng nội dung trong câu hỏi. Không thêm gì từ bên ngoài.",
        f"Các khoá đã nhớ: {keys}. Nếu nội dung cùng chủ đề với một khoá đã có, dùng lại đúng khoá đó.",
        "<question>",
        _escape(question, "question"),
        "</question>",
    ])


def parse_proposal(question: str, raw: str) -> tuple[str, str] | None:
    """(key, text) when the reply is one JSON object and its text is a verbatim part of the question."""
    start, end = raw.find("{"), raw.rfind("}")
    if start < 0 or end < start:
        return None
    try:
        obj = json.loads(raw[start:end + 1])
    except ValueError:
        return None
    if not isinstance(obj, dict) or set(obj) != {"key", "text"}:
        return None
    key, text = obj["key"], obj["text"]
    if not isinstance(key, str) or not isinstance(text, str):
        return None
    text = text.strip()
    if not text or text not in question:
        return None
    return key, text


def remember_request(
    store: MemoryStore, question: str, qid: str, model: ModelCaller | None
) -> tuple[str, Proposal | None]:
    """What the question asks to keep, as a proposal to show the person. Nothing is saved.

    Returns ("proposed", proposal), or (refusal text, None), or ("", None) when nothing was asked.
    """
    if model is None or not asks_to_remember(question):
        return "", None
    try:
        existing = [e.key for e in store.read()]
        raw = model.ask(propose_prompt(question, existing), PROPOSE_SYSTEM, PROPOSE_TIMEOUT).text
    except ModelError:
        return "refused: model call failed", None
    proposal = parse_proposal(question, raw)
    if proposal is None:
        store.audit("memory_write", None, "refused: proposal is not a verbatim part of the question")
        return "refused: proposal is not a verbatim part of the question", None
    try:
        # The same checks a write makes, so a credential is refused before it is stored or shown.
        key, text, source = check_entry(proposal[0], proposal[1], f"chat:{qid}")
    except MemoryRefused as exc:
        store.audit("memory_write", proposal[0], f"refused: {exc}")
        return f"refused: {exc}", None
    return "proposed", Proposal(key, text, source)


def memory_for_answer(store: MemoryStore) -> str:
    """The saved entries as lines for the answerer. Empty when there are none or the file cannot be read."""
    try:
        text = call_memory_tool(store, "memory_read", {}, mode=Mode.EXECUTE, granted=CHAT_GRANTED,
                                origin=ORIGIN_AGENT)
    except (StoreBusy, StoreCorrupt, MemoryRefused, PermissionDenied):
        return ""
    return "" if text == "[no memory]" else text


__all__ = ["CHAT_GRANTED", "asks_to_remember", "memory_for_answer", "parse_proposal", "remember_request"]
