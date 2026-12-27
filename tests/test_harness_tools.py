import json
import os
from pathlib import Path

import pytest

from core.harness.actions import FormatError, parse_action
from core.harness.tools import DEFAULT_READ_CHARS, MAX_READ_BYTES, TOOL_SPECS, ReadOnlyTools, ToolError


@pytest.fixture
def root(tmp_path):
    target = tmp_path / "target"
    (target / "scripts").mkdir(parents=True)
    (target / "SKILL.md").write_text("hello\nsearch me please\n", encoding="utf-8")
    (target / "scripts" / "helper.sh").write_text("echo Search Me\n", encoding="utf-8")
    (target / "node_modules").mkdir()
    (target / "node_modules" / "skip.js").write_text("search me", encoding="utf-8")
    outside = tmp_path / "outside.txt"
    outside.write_text("secret", encoding="utf-8")
    return target


def _tools(root):
    return ReadOnlyTools(root)


@pytest.mark.parametrize("bad", ["../outside.txt", "scripts/../../outside.txt", "/etc/passwd", "C:/Windows/win.ini", "C:\\Windows\\win.ini", "\\\\server\\share"])
def test_paths_outside_target_are_refused(root, bad):
    with pytest.raises(ToolError):
        _tools(root).resolve(bad)


def test_nul_byte_refused(root):
    with pytest.raises(ToolError):
        _tools(root).resolve("SKILL.md\x00.txt")


def test_normal_relative_path_resolves_inside_root(root):
    real = _tools(root).resolve("scripts/helper.sh")
    assert real.is_file()
    assert real.is_relative_to(root.resolve())


def _symlink_or_skip(link: Path, target: Path, is_dir: bool):
    try:
        os.symlink(target, link, target_is_directory=is_dir)
    except (OSError, NotImplementedError) as exc:
        pytest.skip(f"cannot create symlink here (needs developer mode or admin): {exc}")


def test_symlink_file_pointing_outside_is_refused(root, tmp_path):
    _symlink_or_skip(root / "link.txt", tmp_path / "outside.txt", is_dir=False)
    tools = _tools(root)
    with pytest.raises(ToolError, match="links"):
        tools.read_file("link.txt")
    assert "link.txt" not in tools.list_files(".")


def test_symlinked_directory_is_not_followed(root, tmp_path):
    outside_dir = tmp_path / "outside_dir"
    outside_dir.mkdir()
    (outside_dir / "leak.txt").write_text("leak", encoding="utf-8")
    _symlink_or_skip(root / "linkdir", outside_dir, is_dir=True)
    tools = _tools(root)
    listing = tools.list_files(".")
    assert "leak.txt" not in listing and "linkdir" not in listing
    with pytest.raises(ToolError):
        tools.read_file("linkdir/leak.txt")
    assert "leak" not in tools.grep("leak", ".")


def _junction_or_skip(link: Path, target: Path):
    if os.name != "nt":
        pytest.skip("directory junctions are Windows-only")
    import subprocess

    done = subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(target)],
                          capture_output=True, text=True, check=False)
    if done.returncode != 0:
        pytest.skip(f"cannot create junction here: {done.stdout.strip() or done.stderr.strip()}")


def test_junction_pointing_outside_is_refused_on_windows(root, tmp_path):
    outside_dir = tmp_path / "outside_dir"
    outside_dir.mkdir()
    (outside_dir / "leak.txt").write_text("junction-leak-marker", encoding="utf-8")
    _junction_or_skip(root / "jlink", outside_dir)
    tools = _tools(root)
    assert "leak.txt" not in tools.list_files(".")
    assert "jlink" not in tools.list_files(".")
    with pytest.raises(ToolError, match="links"):
        tools.read_file("jlink/leak.txt")
    with pytest.raises(ToolError, match="links"):
        tools.list_files("jlink")
    assert "junction-leak-marker" not in tools.grep("junction-leak-marker", ".")


def test_list_files_skips_dependency_and_git_dirs(root):
    listing = _tools(root).list_files(".")
    assert "node_modules" not in listing
    assert "SKILL.md" in listing and "scripts/helper.sh" in listing


def test_list_files_requires_a_directory(root):
    with pytest.raises(ToolError):
        _tools(root).list_files("SKILL.md")


def test_read_file_numbers_every_line(root):
    text = _tools(root).read_file("SKILL.md")
    assert text.splitlines()[0] == "   1| hello"
    assert text.splitlines()[1] == "   2| search me please"


def test_read_file_returns_one_chunk_and_says_where_to_continue(root):
    lines = [f"line {n:04d} " + "x" * 80 for n in range(1, 301)]  # about 27 KB, more than one chunk
    (root / "long.md").write_text("\n".join(lines), encoding="utf-8")
    tools = _tools(root)
    first = tools.read_file("long.md")
    assert len(first) <= DEFAULT_READ_CHARS + 120
    assert "   1| line 0001" in first
    continued = first.rsplit("start_line ", 1)[1].split("]")[0]
    assert "[clipped: the file continues at line" in first
    assert continued.isdigit() and int(continued) > 1
    second = tools.read_file("long.md", int(continued))
    assert f"{int(continued):>4}| line {int(continued):04d}" in second.splitlines()[0]


def test_read_file_start_line_reads_from_that_line(root):
    (root / "numbered.md").write_text("\n".join(f"row {n}" for n in range(1, 11)), encoding="utf-8")
    text = _tools(root).read_file("numbered.md", 7)
    assert text.splitlines()[0] == "   7| row 7"
    assert text.splitlines()[-1] == "  10| row 10"


def test_read_file_start_line_past_the_end_is_refused(root):
    with pytest.raises(ToolError, match="past the end"):
        _tools(root).read_file("SKILL.md", 99)


def test_read_file_start_line_must_be_positive(root):
    with pytest.raises(ToolError, match="positive"):
        _tools(root).read_file("SKILL.md", 0)


def test_read_file_limit_is_the_read_cap_not_the_chunk(root):
    (root / "big.txt").write_text("a" * (MAX_READ_BYTES + 500), encoding="utf-8")
    text = _tools(root).read_file("big.txt")
    assert "longer than" in text
    assert len(text) <= DEFAULT_READ_CHARS + 200


def test_read_chars_has_a_range(root):
    with pytest.raises(ValueError, match="read_chars"):
        ReadOnlyTools(root, read_chars=10)


def test_read_file_refuses_binary(root):
    (root / "blob.bin").write_bytes(b"\x00\x01\x02binary")
    with pytest.raises(ToolError, match="binary"):
        _tools(root).read_file("blob.bin")


def test_grep_is_literal_and_case_insensitive(root):
    hits = _tools(root).grep("search me", ".")
    assert "SKILL.md:2: search me please" in hits
    assert "scripts/helper.sh:1: echo Search Me" in hits
    assert "node_modules" not in hits


def test_grep_does_not_treat_input_as_regex(root):
    assert _tools(root).grep("a.*b", ".") == "[no matches]"


def test_grep_rejects_too_short_or_too_long_text(root):
    with pytest.raises(ToolError):
        _tools(root).grep("x", ".")
    with pytest.raises(ToolError):
        _tools(root).grep("x" * 201, ".")


def test_grep_on_single_file(root):
    assert _tools(root).grep("hello", "SKILL.md") == "SKILL.md:1: hello"


def test_every_tool_has_a_reason_and_is_read_only():
    assert set(TOOL_SPECS) == {"list_files", "read_file", "grep"}
    for spec in TOOL_SPECS.values():
        assert spec.reason.strip()
        assert spec.read_only is True


# --- action schema ---------------------------------------------------------------

def test_valid_list_action_defaults_path():
    action = parse_action('{"action":"list_files"}')
    assert action.name == "list_files" and action.args == {"path": "."}


@pytest.mark.parametrize("raw", [
    "not json",
    "[1,2]",
    '{"action":"delete_file","path":"x"}',
    '{"action":"read_file"}',
    '{"action":"read_file","path":"x","extra":1}',
    '{"action":"read_file","path":5}',
    '{"action":"grep","text":"a"}',
    '{"action":"report","findings":[],"summary":"s","x":1}',
    '{"action":"report","findings":"none","summary":"s"}',
    '{"action":"report","findings":[{"file":"a","line":0,"severity":"HIGH","message":"m"}],"summary":"s"}',
    '{"action":"report","findings":[{"file":"a","line":1,"severity":"SAFE","message":"m"}],"summary":"s"}',
    '{"action":"report","findings":[{"file":"a","line":true,"severity":"HIGH","message":"m"}],"summary":"s"}',
])
def test_bad_replies_are_format_errors(raw):
    with pytest.raises(FormatError):
        parse_action(raw)


def test_report_accepts_integer_line_quote_and_known_severity():
    action = parse_action(json.dumps({
        "action": "report",
        "findings": [{"file": "a.sh", "line": 3, "quote": "curl x", "severity": "MEDIUM", "message": "m"}],
        "summary": "s",
    }))
    assert action.findings[0].line == 3
    assert action.findings[0].quote == "curl x"
    assert action.findings[0].severity == "MEDIUM"


def test_report_without_quote_is_format_error():
    with pytest.raises(FormatError):
        parse_action(json.dumps({
            "action": "report",
            "findings": [{"file": "a.sh", "line": 3, "severity": "MEDIUM", "message": "m"}],
            "summary": "s",
        }))


def test_report_with_null_line_is_format_error():
    with pytest.raises(FormatError):
        parse_action(json.dumps({
            "action": "report",
            "findings": [{"file": "a.sh", "line": None, "quote": "x", "severity": "MEDIUM", "message": "m"}],
            "summary": "s",
        }))


def test_report_limits_number_of_findings():
    many = [{"file": "a", "line": 1, "severity": "LOW", "message": "m"}] * 21
    with pytest.raises(FormatError):
        parse_action(json.dumps({"action": "report", "findings": many, "summary": "s"}))



def test_one_line_longer_than_a_chunk_says_it_was_cut(root):
    # A minified line far longer than one chunk: its start is shown, the note says how many characters
    # of the numbered row are not shown, and the next line is still read.
    long_line = "x" * 9000
    (root / "min.js").write_text(f"first\n{long_line}\nlast line\n", encoding="utf-8")
    text = _tools(root).read_file("min.js")
    rows = text.splitlines()
    assert rows[0] == "   1| first"
    assert rows[1].startswith("   2| xxx")
    numbered = len("   2| ") + len(long_line)  # 9006 characters in the numbered row
    shown = DEFAULT_READ_CHARS - 120
    assert f"[line 2 cut: {numbered - shown} characters of this line not shown]" in rows[1]
    assert len(rows[1]) <= DEFAULT_READ_CHARS
    assert "   3| last line" in text


def test_a_line_that_fits_is_not_marked_as_cut(root):
    (root / "short.md").write_text("y" * 200 + "\n", encoding="utf-8")
    assert _tools(root).read_file("short.md") == "   1| " + "y" * 200
