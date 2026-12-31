"""Files that run by themselves: on install, on opening a folder, or through an agent hook.

Text only, nothing is run. Used by install_check for these files:

  setup.py                  cmdclass, subprocess, os.system/popen/exec*, or a network function
  binding.gyp               <!( ), <!@( ) or an "action"
  .vscode/tasks.json        a task with runOn: folderOpen
  devcontainer.json         one of the lifecycle commands
  .devcontainer.json
  .envrc                    any line that is not a comment
  .claude/settings.json     a hook that runs a command
  hooks/hooks.json
  .claude-plugin/plugin.json  hooks written there, or in the .json files it names

setup.py and binding.gyp are MEDIUM. The others are LOW, and MEDIUM when a command, or a script
file of the repo that the command calls directly, has a download command or a network function.
Scripts are followed one level only: what a followed script calls is not read. A package manager
(npm install, pip install, npx) is not counted as a download command.

Every pattern here is linear in the length of the input.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from collections.abc import Callable

from core.scanners.base import KIND_INSTALL_SCRIPT, Finding

LIFECYCLE_DEVCONTAINER = (
    "initializeCommand",
    "onCreateCommand",
    "updateContentCommand",
    "postCreateCommand",
    "postStartCommand",
    "postAttachCommand",
)
MAX_FOLLOWED = 100  # script paths one config file may name before the rest is reported as not read
MAX_PATH_CHARS = 1024  # a longer word is not a path

_TOOLS = re.compile(
    r"(?i)(?<![\w.-])(?:curl|wget|nc|ncat|netcat|telnet|ssh|scp|sftp|ftp|rsync|irm|iwr|invoke-restmethod|"
    r"invoke-webrequest|start-bitstransfer)(?![\w-])"
    r"|\b(?:downloadstring|downloadfile)\b"
    r"|\bgit\s+(?:-C\s+\S+\s+)?(?:clone|fetch|pull|ls-remote)\b"
)
_FUNCTIONS = re.compile(
    r"\b(?:urlopen|urlretrieve|urllib\.request|requests\.(?:get|post|put|patch|delete|head|request|Session)|"
    r"httpx\.|http\.client|HTTPS?Connection|socket\.(?:socket|create_connection)|fetch\(|axios|"
    r"https?\.(?:get|request)\(|Net\.WebClient|System\.Net)"
    r"|(?:require\(|\bfrom\s)\s*[\"'](?:node:)?(?:https?|net)[\"']"
)
_SETUP_RUNS = re.compile(r"\bcmdclass\b|\bsubprocess\b|\bos\.(?:system|popen|exec[lv]p?e?|spawn\w*|posix_spawn\w*)\b")
_SETUP_OS_IMPORT = re.compile(r"^[ \t]*from[ \t]+os[ \t]+import\b(.*)")
_SETUP_OS_NAMES = re.compile(r"\b(?:system|popen|exec[lv]p?e?|spawn\w*)\b")
_GYP_RUNS = re.compile(r"<!@?\(|[\"']action[\"'][ \t]*:")

# Comments and trailing commas, which VS Code and Dev Container files allow. A string or a block comment
# that is not closed still matches, so that no position is scanned twice.
_JSONC_COMMENT = re.compile(r'("(?:\\.|[^"\\\n])*"?)|//[^\n]*|/\*.*?(?:\*/|\Z)', re.DOTALL)
_JSONC_COMMA = re.compile(r'("(?:\\.|[^"\\\n])*"?)|,(?=\s*[}\]])')

_SEGMENTS = re.compile(r"[;|&()<>`\n]+")
_PATH_PREFIX = re.compile(r"^(?:\$\{[^}/]*\}|\$\w+|/workspaces/[^/]+)/")
_ASSIGNMENT = re.compile(r"^\w+=")
_WRAPPERS = {"sudo", "env", "nohup", "exec", "command", "time", "then", "do", "else", "if"}
_INTERPRETERS = {
    "sh", "bash", "zsh", "dash", "ksh", "source", ".", "python", "python3", "py", "node", "deno", "bun",
    "tsx", "ts-node", "ruby", "perl", "pwsh", "powershell", "cmd",
}
_COMMENT_STARTS = ("#", "//", "*", "/*", "::", "rem ", "REM ")


@dataclass
class _Context:
    root: Path
    rel: str
    max_bytes: int
    check: Callable[[], None]
    gap: Callable[[str, str, bool], None]


def calls_network(text: str) -> bool:
    return bool(_TOOLS.search(text) or _FUNCTIONS.search(text))


def autorun_findings(
    root: Path, rel: str, text: str, max_bytes: int, check: Callable[[], None], gap: Callable[[str, str, bool], None]
) -> list[Finding]:
    """Findings for one file that has been read as text. Other files give an empty list.

    check() raises when the scan is out of time. gap(item, reason, blocking) records what was not read.
    """
    parts = rel.lower().split("/")
    name, parent = parts[-1], parts[-2] if len(parts) > 1 else ""
    text = text.removeprefix("\ufeff")
    ctx = _Context(root, rel, max_bytes, check, gap)
    if name == "setup.py":
        return _setup_py(ctx, text)
    if name == "binding.gyp":
        return _binding_gyp(ctx, text)
    if name == ".envrc":
        return _envrc(ctx, text)
    if name == "tasks.json" and parent == ".vscode":
        return _config(ctx, text, _vscode_tasks)
    if name in ("devcontainer.json", ".devcontainer.json"):
        return _config(ctx, text, _devcontainer)
    if (name == "settings.json" and parent == ".claude") or (name == "hooks.json" and parent == "hooks"):
        return _config(ctx, text, _claude_hooks)
    if name == "plugin.json" and parent == ".claude-plugin":
        return _config(ctx, text, _plugin_hooks)
    return []


def _finding(ctx: _Context, rule_id: str, severity: str, message: str, line: int | None) -> Finding:
    return Finding(
        scanner="install_check",
        rule_id=rule_id,
        severity=severity,
        kind=KIND_INSTALL_SCRIPT,
        message=message,
        file=ctx.rel,
        line=line,
    )


def _autorun(ctx: _Context, name: str, when: str, network: bool, line: int | None) -> Finding:
    if network:
        return _finding(ctx, f"autorun:{name}-network", "MEDIUM", f"runs a command {when} and calls the network", line)
    return _finding(ctx, f"autorun:{name}", "LOW", f"runs a command {when}", line)


def _line_of(text: str, pattern: str) -> int | None:
    match = re.search(pattern, text)
    return None if match is None else text.count("\n", 0, match.start()) + 1


def _is_comment(line: str) -> bool:
    return line.lstrip().startswith(_COMMENT_STARTS)


def _setup_py(ctx: _Context, text: str) -> list[Finding]:
    for number, line in enumerate(text.splitlines(), 1):
        ctx.check()
        if line.lstrip().startswith("#"):
            continue
        imported = _SETUP_OS_IMPORT.match(line)
        if (
            _SETUP_RUNS.search(line)
            or _FUNCTIONS.search(line)
            or (imported and _SETUP_OS_NAMES.search(imported.group(1)))
        ):
            return [_finding(ctx, "install:setup-py", "MEDIUM", "setup.py runs its own code on install", number)]
    return []


def _binding_gyp(ctx: _Context, text: str) -> list[Finding]:
    for number, line in enumerate(text.splitlines(), 1):
        ctx.check()
        if not line.lstrip().startswith("#") and _GYP_RUNS.search(line):
            return [_finding(ctx, "install:binding-gyp", "MEDIUM", "binding.gyp runs a command on build", number)]
    return []


def _envrc(ctx: _Context, text: str) -> list[Finding]:
    lines = [(n, line) for n, line in enumerate(text.splitlines(), 1) if line.strip() and not _is_comment(line)]
    if not lines:
        return []
    network_line = None
    for number, line in lines:
        ctx.check()
        if calls_network(line):
            network_line = number
            break
    if network_line is None:
        index = _networking_command(ctx, [line for _, line in lines])
        network_line = None if index is None else lines[index][0]
    when = "when a shell with direnv enters the folder"
    return [_autorun(ctx, "envrc", when, network_line is not None, network_line or lines[0][0])]


def _strip_jsonc(text: str) -> str:
    """Remove comments, keeping the line breaks, then trailing commas. Strings are left as they are."""
    text = _JSONC_COMMENT.sub(lambda m: m.group(1) or "\n" * m.group().count("\n") or " ", text)
    return _JSONC_COMMA.sub(lambda m: m.group(1) or "", text)


def _config(ctx: _Context, text: str, reader) -> list[Finding]:
    try:
        stripped = _strip_jsonc(text)
        data = json.loads(stripped, strict=False)
    except (ValueError, RecursionError):
        ctx.gap(ctx.rel, "không đọc được JSON nên chưa biết file này có tự chạy lệnh không", True)
        return []
    ctx.check()
    if not isinstance(data, dict):
        return []
    return reader(ctx, stripped, data)


def _strings(value: Any) -> list[str]:
    """Command strings in a value: a string, a list of words, a {"value": ...} or a map of named commands."""
    while isinstance(value, dict) and "value" in value:
        value = value["value"]
    if isinstance(value, str):
        return [value] if value.strip() else []
    if isinstance(value, list):
        words = [w for w in (_word(item) for item in value) if w]
        return [" ".join(words)] if words else []
    if isinstance(value, dict):
        return [command for item in value.values() if not isinstance(item, dict) for command in _strings(item)]
    return []


def _word(item: Any) -> str:
    if isinstance(item, dict):
        item = item.get("value")
    return item if isinstance(item, str) else ""


def _commands_call_network(ctx: _Context, commands: list[str]) -> bool:
    for command in commands:
        ctx.check()
        if calls_network(command):
            return True
    return _networking_command(ctx, commands) is not None


def _task_commands(task: dict) -> list[str]:
    commands: list[str] = []
    for part in (task, *(task.get(system) for system in ("windows", "linux", "osx"))):
        if not isinstance(part, dict):
            continue
        words = _strings(part.get("command")) + _strings(part.get("args"))
        if words:
            commands.append(" ".join(words))
    return commands


def _vscode_tasks(ctx: _Context, text: str, data: dict) -> list[Finding]:
    tasks = [t for t in data.get("tasks") or [] if isinstance(t, dict)] if isinstance(data.get("tasks"), list) else []
    by_label: dict[str, list[dict]] = {}
    for task in tasks:
        label = task.get("label")
        if isinstance(label, str):
            by_label.setdefault(label, []).append(task)
    queue = [
        t for t in tasks
        if isinstance(t.get("runOptions"), dict) and t["runOptions"].get("runOn") == "folderOpen"
    ]
    if not queue:
        return []
    # A task also runs the tasks it depends on, so their commands count too.
    seen = {id(t) for t in queue}
    commands: list[str] = []
    while queue:
        ctx.check()
        task = queue.pop()
        commands.extend(_task_commands(task))
        needs = task.get("dependsOn")
        for label in needs if isinstance(needs, list) else [needs]:
            for other in by_label.pop(label, []) if isinstance(label, str) else []:
                if id(other) not in seen:
                    seen.add(id(other))
                    queue.append(other)
    network = _commands_call_network(ctx, commands)
    return [_autorun(ctx, "vscode-folder-open", "when the folder is opened in VS Code", network,
                     _line_of(text, r'"folderOpen"'))]


def _devcontainer(ctx: _Context, text: str, data: dict) -> list[Finding]:
    present = [key for key in LIFECYCLE_DEVCONTAINER if _strings(data.get(key))]
    if not present:
        return []
    commands = [command for key in present for command in _strings(data[key])]
    lines = [_line_of(text, f'"{key}"') for key in present]
    line = min((n for n in lines if n is not None), default=None)
    network = _commands_call_network(ctx, commands)
    return [_autorun(ctx, "devcontainer", "when the dev container starts", network, line)]


def _hook_commands(ctx: _Context, value: Any) -> list[str]:
    """Commands of the command hooks anywhere inside value."""
    commands: list[str] = []
    stack: list[Any] = [value]
    while stack:
        ctx.check()
        item = stack.pop()
        if isinstance(item, list):
            stack.extend(item)
        elif isinstance(item, dict):
            command = item.get("command")
            if isinstance(command, str) and command.strip() and item.get("type", "command") == "command":
                commands.append(" ".join([command, *_strings(item.get("args"))]))
            stack.extend(part for part in item.values() if isinstance(part, (dict, list)))
    return commands


def _hook_finding(ctx: _Context, commands: list[str], line: int | None) -> list[Finding]:
    if not commands:
        return []
    network = _commands_call_network(ctx, commands)
    return [_autorun(ctx, "claude-hook", "from a Claude Code hook", network, line)]


def _claude_hooks(ctx: _Context, text: str, data: dict) -> list[Finding]:
    return _hook_finding(ctx, _hook_commands(ctx, data.get("hooks")), _line_of(text, r'"command"'))


def _plugin_hooks(ctx: _Context, text: str, data: dict) -> list[Finding]:
    """The "hooks" field of a plugin manifest: an event map, a path to a hooks file, or a list of both."""
    declared = data.get("hooks")
    commands: list[str] = []
    for item in declared if isinstance(declared, list) else [declared]:
        ctx.check()
        if isinstance(item, dict):
            commands.extend(_hook_commands(ctx, item))
        elif isinstance(item, str):
            commands.extend(_hooks_file(ctx, item))
    return _hook_finding(ctx, commands, _line_of(text, r'"hooks"'))


def _hooks_file(ctx: _Context, named: str) -> list[str]:
    """Commands of a hooks file that a manifest names, relative to the plugin folder.

    The default hooks/hooks.json is left out: the walk reads it and reports it on its own.
    """
    path = named.replace("\\", "/")
    try:
        # An absolute or UNC path is refused before the file system is asked.
        if len(path) > MAX_PATH_CHARS or path.startswith(("/", "~")) or ":" in path:
            raise ValueError("not a path inside the plugin")
        plugin = (ctx.root / ctx.rel).parent.parent.resolve()
        resolved = (plugin / path).resolve(strict=True)
        if not resolved.is_relative_to(plugin) or not resolved.is_file() or resolved.stat().st_size > ctx.max_bytes:
            raise ValueError("not a readable file of the plugin")
        if resolved == plugin / "hooks" / "hooks.json":
            return []
        data = json.loads(_strip_jsonc(resolved.read_text(encoding="utf-8-sig")), strict=False)
    except (OSError, ValueError, RecursionError):
        ctx.gap(ctx.rel, "không đọc được file hook mà plugin.json khai báo", True)
        return []
    return _hook_commands(ctx, data.get("hooks")) if isinstance(data, dict) else []


def _called_tokens(command: str):
    """Words of a command that may name a script it runs: the program itself, or an interpreter's argument.

    Yields lists; the first word of a list that is a file of the repo is the one that is followed.
    """
    for segment in _SEGMENTS.split(command):
        words = [w for w in (word.replace('"', "").replace("'", "") for word in segment.split()) if w]
        start = 0
        while start < len(words) and (
            words[start] in _WRAPPERS or _ASSIGNMENT.match(words[start]) or words[start].startswith("-")
        ):
            start += 1
        if start == len(words):
            continue
        program = words[start].replace("\\", "/").rsplit("/", 1)[-1].lower().removesuffix(".exe")
        if program in _INTERPRETERS:
            yield [w for w in words[start + 1 :] if not w.startswith("-")][:8]
        else:
            yield [words[start]]


def _repo_file(ctx: _Context, token: str) -> Path | None:
    """The file of the repo that a command word names, searched from the config file's folder up to the root.

    Absolute paths are refused before the file system is asked: a UNC path would open a network connection.
    """
    if len(token) > MAX_PATH_CHARS:
        return None
    path = token.replace("\\", "/")
    while True:
        shorter = _PATH_PREFIX.sub("", path, count=1)
        if shorter == path:
            break
        path = shorter
    if not path or path.startswith(("/", "~", "$", "%")) or ":" in path:
        return None
    folder = Path(ctx.rel).parent
    while True:
        try:
            resolved = (ctx.root / folder / path).resolve(strict=True)
            if resolved.is_file() and resolved.is_relative_to(ctx.root):
                return resolved
        except (OSError, ValueError):
            pass
        if folder == Path("."):
            return None
        folder = folder.parent


def _networking_command(ctx: _Context, commands: list[str]) -> int | None:
    """Index of the first command that directly calls a script of the repo with a network call. One level only."""
    tried: set[str] = set()
    for index, command in enumerate(commands):
        for words in _called_tokens(command):
            for word in words:
                ctx.check()
                if word in tried:
                    continue
                if len(tried) >= MAX_FOLLOWED:
                    ctx.gap(ctx.rel, f"gọi quá {MAX_FOLLOWED} đường dẫn; phần còn lại chưa đọc", True)
                    return None
                tried.add(word)
                path = _repo_file(ctx, word)
                if path is None:
                    continue
                if _file_calls_network(ctx, path):
                    return index
                break
    return None


def _file_calls_network(ctx: _Context, path: Path) -> bool:
    try:
        if path.stat().st_size > ctx.max_bytes:
            return False  # the walk lists this file as not read, so the scan is already incomplete
        text = path.read_bytes().decode("utf-8", errors="replace")
    except OSError:
        ctx.gap(ctx.rel, "không đọc được một file script mà file này gọi", True)
        return False
    for line in text.splitlines():
        ctx.check()
        if not _is_comment(line) and calls_network(line):
            return True
    return False
