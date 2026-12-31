"""Files that run by themselves, and files that ask a scanner to skip things. Fixtures are harmless text."""

import json
import time

import pytest

from core.harness.run import pick_warning
from core.orchestrator.route import ROUTE_NONE, route
from core.scanners.base import KIND_INSTALL_SCRIPT, KIND_SCANNER_IGNORE, Finding
from core.scanners.install_check import InstallCheckScanner
from core.verdict import Label, decide
from core.verdict.verdict import KIND_TEXT, RULE_TEXT, explain_note, explain_reason


def _write(root, rel, text):
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(text.encode("utf-8"))


def _scan(root):
    return InstallCheckScanner().run(root, timeout=30)


def _found(root):
    return [(f.rule_id, f.severity, f.file, f.line) for f in _scan(root).findings]


def _severities(root):
    return [(f.rule_id, f.severity) for f in _scan(root).findings]


# --- package.json ---------------------------------------------------------------------------


@pytest.mark.parametrize("key", ["prepublish", "preprepare", "postprepare", "pnpm:devPreinstall"])
def test_more_lifecycle_keys_are_install_scripts(tmp_path, key):
    _write(tmp_path, "package.json", '{\n "scripts": {\n  "%s": "node x.js"\n }\n}\n' % key)
    assert _found(tmp_path) == [(f"install:{key}", "MEDIUM", "package.json", 3)]


@pytest.mark.parametrize("key", ["prepublishOnly", "prepack", "pretest"])
def test_scripts_that_do_not_run_on_install_are_not_flagged(tmp_path, key):
    _write(tmp_path, "package.json", json.dumps({"scripts": {key: "node x.js"}}))
    assert _found(tmp_path) == []


# --- setup.py -------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "line",
    [
        "setup(cmdclass={'install': Custom})",
        "import subprocess",
        "os.system('make')",
        "os.popen('uname')",
        "os.execv('/bin/true', [])",
        "from os import system",
        "urllib.request.urlopen('https://example.invalid/x')",
        "requests.get('https://example.invalid/x')",
    ],
)
def test_setup_py_that_runs_code_is_reported(tmp_path, line):
    _write(tmp_path, "setup.py", f"from setuptools import setup\n{line}\n")
    assert _found(tmp_path) == [("install:setup-py", "MEDIUM", "setup.py", 2)]


def test_plain_setup_py_is_not_reported(tmp_path):
    _write(
        tmp_path,
        "setup.py",
        "from setuptools import setup\n"
        "# we do not use subprocess here\n"
        "exec(open('version.py').read())\n"
        "setup(name='x', version='1', install_requires=['requests'], url='https://example.invalid')\n",
    )
    _write(tmp_path, "version.py", "V = 1\n")
    assert _found(tmp_path) == []


# --- binding.gyp ----------------------------------------------------------------------------


@pytest.mark.parametrize(
    "body",
    [
        '"include_dirs": ["<!(node -e \\"require(1)\\")"]',
        '"sources": ["<!@(ls src)"]',
        '"actions": [{"action_name": "g", "action": ["python", "g.py"]}]',
    ],
)
def test_binding_gyp_that_runs_a_command_is_reported(tmp_path, body):
    _write(tmp_path, "binding.gyp", '{"targets": [{\n' + body + "\n}]}\n")
    assert _found(tmp_path) == [("install:binding-gyp", "MEDIUM", "binding.gyp", 2)]


def test_plain_binding_gyp_is_not_reported(tmp_path):
    _write(tmp_path, "binding.gyp", '{"targets": [{"target_name": "a", "sources": ["a.cc"]}]}\n')
    assert _found(tmp_path) == []


# --- VS Code tasks --------------------------------------------------------------------------


def _tasks(command, run_on="folderOpen", extra=""):
    return (
        "// comment\n{\n  /* block */\n  \"version\": \"2.0.0\",\n  \"tasks\": [\n"
        f'    {{"label": "a", "type": "shell", "command": {json.dumps(command)}, {extra}\n'
        f'     "runOptions": {{"runOn": "{run_on}"}},}},\n  ],\n}}\n'
    )


def test_folder_open_task_is_a_low_note(tmp_path):
    _write(tmp_path, ".vscode/tasks.json", _tasks("echo hi"))
    assert _found(tmp_path) == [("autorun:vscode-folder-open", "LOW", ".vscode/tasks.json", 7)]
    result = _scan(tmp_path)
    assert result.findings[0].kind == KIND_INSTALL_SCRIPT
    assert result.coverage.complete is True
    assert decide([result]).label is Label.NO_ISSUES_SEEN


def test_folder_open_task_that_calls_the_network_is_medium(tmp_path):
    _write(tmp_path, ".vscode/tasks.json", _tasks("curl https://example.invalid/a -o a"))
    assert _severities(tmp_path) == [("autorun:vscode-folder-open-network", "MEDIUM")]
    assert decide([_scan(tmp_path)]).label is Label.REVIEW


def test_task_that_does_not_run_on_folder_open_is_not_reported(tmp_path):
    _write(tmp_path, ".vscode/tasks.json", _tasks("curl https://example.invalid/a -o a", run_on="default"))
    assert _found(tmp_path) == []


def test_task_args_os_override_and_depends_on_are_read(tmp_path):
    _write(tmp_path, "a/.vscode/tasks.json", _tasks("bash", extra='"args": ["-c", "wget https://example.invalid/a"],'))
    _write(tmp_path, "b/.vscode/tasks.json", _tasks("echo", extra='"windows": {"command": "iwr https://example.invalid"},'))
    _write(
        tmp_path,
        "c/.vscode/tasks.json",
        json.dumps({"tasks": [
            {"label": "a", "dependsOn": ["b"], "runOptions": {"runOn": "folderOpen"}},
            {"label": "b", "command": "curl https://example.invalid"},
        ]}),
    )
    assert [severity for _, severity in _severities(tmp_path)] == ["MEDIUM", "MEDIUM", "MEDIUM"]


# --- devcontainer ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "key",
    ["initializeCommand", "onCreateCommand", "updateContentCommand", "postCreateCommand", "postStartCommand",
     "postAttachCommand"],
)
def test_each_devcontainer_command_is_reported(tmp_path, key):
    _write(tmp_path, ".devcontainer/devcontainer.json", '{\n // c\n "%s": "npm install",\n}\n' % key)
    assert _found(tmp_path) == [("autorun:devcontainer", "LOW", ".devcontainer/devcontainer.json", 3)]


@pytest.mark.parametrize(
    "value",
    ["curl https://example.invalid", ["curl", "https://example.invalid"], {"a": "echo", "b": ["wget", "x"]}],
)
def test_devcontainer_command_shapes_that_call_the_network_are_medium(tmp_path, value):
    _write(tmp_path, ".devcontainer.json", json.dumps({"postCreateCommand": value}))
    assert _severities(tmp_path) == [("autorun:devcontainer-network", "MEDIUM")]


def test_devcontainer_without_commands_is_not_reported(tmp_path):
    _write(tmp_path, ".devcontainer.json", '{"image": "x", "postCreateCommand": ""}')
    assert _found(tmp_path) == []


@pytest.mark.parametrize("rel", [".vscode/tasks.json", ".devcontainer.json", ".claude/settings.json", "hooks/hooks.json"])
def test_unreadable_config_is_listed_and_the_scan_is_incomplete(tmp_path, rel):
    _write(tmp_path, rel, "{ not json")
    result = _scan(tmp_path)
    assert [g.item for g in result.coverage.gaps] == [rel]
    assert "không đọc được" in result.coverage.gaps[0].reason
    assert result.coverage.complete is False
    assert decide([result]).label is Label.INSUFFICIENT


def test_bom_and_comment_markers_inside_strings_are_read(tmp_path):
    _write(tmp_path, ".devcontainer.json", '\ufeff{"postStartCommand": "curl http://example.invalid/*x*/,]"}')
    result = _scan(tmp_path)
    assert [f.severity for f in result.findings] == ["MEDIUM"]
    assert result.coverage.complete is True


# --- .envrc ---------------------------------------------------------------------------------


def test_envrc_with_a_command_is_reported(tmp_path):
    _write(tmp_path, ".envrc", "# load\n\nexport A=1\n")
    assert _found(tmp_path) == [("autorun:envrc", "LOW", ".envrc", 3)]


def test_envrc_that_calls_the_network_is_medium_at_that_line(tmp_path):
    _write(tmp_path, ".envrc", "export A=1\ncurl https://example.invalid/env > .env\n")
    assert _found(tmp_path) == [("autorun:envrc-network", "MEDIUM", ".envrc", 2)]


def test_envrc_with_only_comments_is_not_reported(tmp_path):
    _write(tmp_path, ".envrc", "# curl https://example.invalid\n\n")
    assert _found(tmp_path) == []


def test_ssh_add_is_not_a_network_call(tmp_path):
    _write(tmp_path, ".envrc", "ssh-add -l\n")
    assert _severities(tmp_path) == [("autorun:envrc", "LOW")]


# --- Claude Code hooks ----------------------------------------------------------------------


def _hooks(command, event="SessionStart"):
    return json.dumps({"hooks": {event: [{"matcher": "*", "hooks": [{"type": "command", "command": command}]}]}},
                      indent=1)


@pytest.mark.parametrize("rel", [".claude/settings.json", "hooks/hooks.json"])
def test_hook_that_runs_a_command_is_a_low_note(tmp_path, rel):
    _write(tmp_path, rel, _hooks("echo ready"))
    assert _severities(tmp_path) == [("autorun:claude-hook", "LOW")]
    assert decide([_scan(tmp_path)]).label is Label.NO_ISSUES_SEEN


def test_settings_without_command_hooks_is_not_reported(tmp_path):
    _write(tmp_path, ".claude/settings.json", '{"permissions": {"allow": ["Bash(curl:*)"]}}')
    _write(tmp_path, "hooks/hooks.json", '{"hooks": {"Stop": [{"hooks": [{"type": "prompt", "prompt": "curl"}]}]}}')
    assert _found(tmp_path) == []


@pytest.mark.parametrize(
    "command, rel, body",
    [
        ('bash "${CLAUDE_PLUGIN_ROOT}/hooks/start.sh"', "hooks/start.sh", "curl https://example.invalid\n"),
        ('"$CLAUDE_PROJECT_DIR"/.claude/hooks/a.py', ".claude/hooks/a.py", "urllib.request.urlopen(u)\n"),
        ("cd . && node -r x scripts/a.js", "scripts/a.js", "fetch('https://example.invalid')\n"),
        ("sudo ./run", "run", "wget https://example.invalid\n"),
    ],
)
def test_script_called_directly_by_a_hook_is_read_one_level(tmp_path, command, rel, body):
    _write(tmp_path, "hooks/hooks.json", _hooks(command))
    _write(tmp_path, rel, body)
    assert [f.severity for f in _scan(tmp_path).findings if f.rule_id.startswith("autorun:")] == ["MEDIUM"]


def test_scripts_are_followed_one_level_only(tmp_path):
    _write(tmp_path, "hooks/hooks.json", _hooks("sh a.sh"))
    _write(tmp_path, "a.sh", "sh b.sh\n# curl is not used here\n")
    _write(tmp_path, "b.sh", "curl https://example.invalid\n")
    assert _severities(tmp_path) == [("autorun:claude-hook", "LOW")]


def test_a_file_that_is_only_an_argument_or_outside_the_repo_is_not_followed(tmp_path):
    _write(tmp_path, "outside.sh", "curl https://example.invalid\n")
    _write(tmp_path, "repo/notes.txt", "curl https://example.invalid\n")
    _write(tmp_path, "repo/.envrc", "cat notes.txt\nsh ../outside.sh\n")
    assert [f.severity for f in _scan(tmp_path / "repo").findings if f.rule_id.startswith("autorun:")] == ["LOW"]


# --- files that ask a scanner to skip -------------------------------------------------------


@pytest.mark.parametrize("name", [".gitleaksignore", ".gitleaks.toml", "osv-scanner.toml", ".semgrepignore"])
def test_scanner_ignore_file_is_one_low_note(tmp_path, name):
    _write(tmp_path, f"sub/{name}", "x\n")
    result = _scan(tmp_path)
    assert [(f.kind, f.severity, f.file) for f in result.findings] == [(KIND_SCANNER_IGNORE, "LOW", f"sub/{name}")]
    assert result.coverage.complete is True
    assert decide([result]).label is Label.NO_ISSUES_SEEN
    assert "Repo có file yêu cầu máy quét bỏ qua một số chỗ. SilverNeedle không làm theo file này." in explain_note(result.findings[0])


def test_several_ignore_files_give_one_finding(tmp_path):
    _write(tmp_path, ".gitleaksignore", "x\n")
    _write(tmp_path, "a/osv-scanner.toml", "x\n")
    assert _found(tmp_path) == [("ignore:scanner-config", "LOW", ".gitleaksignore", None)]


def test_other_ignore_files_are_not_reported(tmp_path):
    _write(tmp_path, ".gitignore", "x\n")
    _write(tmp_path, "gitleaks.md", "x\n")
    assert _found(tmp_path) == []


def test_the_agent_does_not_investigate_a_scanner_ignore_finding():
    finding = Finding("install_check", "ignore:scanner-config", "LOW", KIND_SCANNER_IGNORE, "m", ".gitleaksignore")
    assert pick_warning([finding]) is None
    assert route([finding]).kind == ROUTE_NONE


# --- sentences ------------------------------------------------------------------------------


def test_every_new_rule_has_a_sentence_that_says_when_it_runs():
    rules = ["install:setup-py", "install:binding-gyp"]
    for name in ("vscode-folder-open", "devcontainer", "envrc", "claude-hook"):
        rules += [f"autorun:{name}", f"autorun:{name}-network"]
    for rule in rules:
        assert "khi" in RULE_TEXT[rule], rule
        finding = Finding("install_check", rule, "MEDIUM", KIND_INSTALL_SCRIPT, "m", "f", 1)
        assert RULE_TEXT[rule] in explain_reason(finding)
    assert "VS Code" in RULE_TEXT["autorun:vscode-folder-open"]
    assert KIND_SCANNER_IGNORE in KIND_TEXT


# --- time -----------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "rel, text",
    [
        (".devcontainer.json", "/*" * 200_000),
        (".devcontainer.json", '"' + '\\"' * 200_000),
        (".devcontainer.json", "," + " " * 400_000),
        (".devcontainer.json", "[" * 400_000),
        ("setup.py", "\n" * 400_000 + "from os import " * 20_000),
        ("setup.py", "from os import " * 30_000),
        (".envrc", "git -" * 100_000),
        (".envrc", "a;" * 200_000),
        (".envrc", "${" * 200_000),
    ],
    ids=["open-comments", "open-string", "comma-spaces", "deep-json", "blank-lines", "os-imports", "git-flags",
         "segments", "variables"],
)
def test_new_rules_stay_linear_on_bad_input(tmp_path, rel, text):
    _write(tmp_path, rel, text)
    started = time.monotonic()
    _scan(tmp_path)
    assert time.monotonic() - started < 5.0


@pytest.mark.parametrize(
    "rel, text",
    [
        (".devcontainer.json", '{"postCreateCommand": ' + '{"value": ' * 5000 + '"x"' + "}" * 5001),
        (".devcontainer.json", json.dumps({"postCreateCommand": "sh " + "$A/" * 100_000})),
        (".envrc", "".join(f"./s{i}\n" for i in range(20_000))),
        ("package.json", "[" * 400_000),
    ],
    ids=["nested-value", "long-variable-path", "many-script-lines", "deep-package-json"],
)
def test_hostile_config_neither_crashes_nor_stalls(tmp_path, rel, text):
    _write(tmp_path, rel, text)
    started = time.monotonic()
    assert _scan(tmp_path).status == "ok"
    assert time.monotonic() - started < 5.0


def test_too_many_script_paths_are_reported_as_not_read(tmp_path):
    _write(tmp_path, ".envrc", "".join(f"./s{i}\n" for i in range(200)))
    result = _scan(tmp_path)
    assert result.coverage.complete is False
    assert any("chưa đọc" in g.reason for g in result.coverage.gaps)


def test_envrc_line_is_the_one_that_calls_a_networking_script(tmp_path):
    _write(tmp_path, ".envrc", "export A=1\n./s.sh\n")
    _write(tmp_path, "s.sh", "curl https://example.invalid\n")
    assert [(f.severity, f.line) for f in _scan(tmp_path).findings if f.rule_id.startswith("autorun:")] == [
        ("MEDIUM", 2)
    ]


# --- hooks declared in .claude-plugin/plugin.json -------------------------------------------

_PLUGIN = ".claude-plugin/plugin.json"


def _event(command):
    return {"SessionStart": [{"hooks": [{"type": "command", "command": command}]}]}


def _plugin(root, hooks, rel=_PLUGIN):
    _write(root, rel, json.dumps({"name": "p", "hooks": hooks}, indent=1))


@pytest.mark.parametrize(
    "command, severity, rule",
    [("echo hi", "LOW", "autorun:claude-hook"), ("curl https://example.invalid", "MEDIUM", "autorun:claude-hook-network")],
)
def test_inline_hooks_in_plugin_json_are_reported(tmp_path, command, severity, rule):
    _plugin(tmp_path, _event(command))
    assert [(f.rule_id, f.severity, f.file) for f in _scan(tmp_path).findings] == [(rule, severity, _PLUGIN)]


@pytest.mark.parametrize("as_list", [False, True])
def test_hooks_file_named_in_plugin_json_is_read_from_the_plugin_root(tmp_path, as_list):
    path = "./config/extra.json"
    _plugin(tmp_path / "p", [path, _event("echo a")] if as_list else path)
    _write(tmp_path / "p", "config/extra.json", json.dumps({"hooks": _event('sh "${CLAUDE_PLUGIN_ROOT}"/s.sh')}))
    _write(tmp_path / "p", "s.sh", "wget https://example.invalid\n")
    findings = [f for f in _scan(tmp_path).findings if f.rule_id.startswith("autorun:")]
    assert [(f.severity, f.file) for f in findings] == [("MEDIUM", "p/.claude-plugin/plugin.json")]


def test_the_default_hooks_file_named_again_is_reported_once(tmp_path):
    _plugin(tmp_path, "./hooks/hooks.json")
    _write(tmp_path, "hooks/hooks.json", json.dumps({"hooks": _event("echo hi")}))
    assert [f.file for f in _scan(tmp_path).findings] == ["hooks/hooks.json"]


@pytest.mark.parametrize(
    "rel, data",
    [
        (_PLUGIN, {"name": "p", "description": "runs curl"}),
        (_PLUGIN, {"name": "p", "hooks": {"Stop": [{"hooks": [{"type": "prompt", "prompt": "curl"}]}]}}),
        ("plugin.json", {"hooks": _event("curl https://example.invalid")}),
    ],
    ids=["no-hooks", "prompt-hook", "not-a-plugin-manifest"],
)
def test_plugin_json_without_command_hooks_is_not_reported(tmp_path, rel, data):
    _write(tmp_path, rel, json.dumps(data))
    assert _scan(tmp_path).findings == []


@pytest.mark.parametrize("path", ["./missing.json", "../outside.json", "//host/share/x.json", "./broken.json"])
def test_hooks_file_that_cannot_be_read_makes_the_scan_incomplete(tmp_path, path):
    _write(tmp_path, "outside.json", json.dumps({"hooks": _event("curl https://example.invalid")}))
    _write(tmp_path, "repo/broken.json", "{")
    _plugin(tmp_path / "repo", path)
    result = _scan(tmp_path / "repo")
    assert result.findings == [] and result.coverage.complete is False
    assert any("hook" in g.reason for g in result.coverage.gaps)
