"""The OSV-Scanner adapter. The program is faked here, except in the tests marked real."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import time
import urllib.request
from pathlib import Path

import pytest

from core.harness.run import pick_warning
from core.scanners import osv
from core.scanners.base import (
    KIND_MALICIOUS_PACKAGE,
    KIND_VULNERABLE_DEPENDENCY,
    STATUS_ERROR,
    STATUS_OK,
    STATUS_TIMEOUT,
    CommandOutput,
    Finding,
)
from core.verdict import Label, decide

MARKER = "sn-outside-marker"


def write(root: Path, rel: str, text: str) -> Path:
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8", newline="\n")
    return path


def npm_lock(**packages: str) -> str:
    entries = {"": {"name": "x", "version": "1.0.0"}}
    entries.update({f"node_modules/{name}": {"version": version} for name, version in packages.items()})
    return json.dumps({"name": "x", "lockfileVersion": 3, "packages": entries}, indent=2)


def package(name: str, version: str, *vulns: tuple[str, str]) -> dict:
    """An entry of OSV's JSON. vulns are (id, max_severity) pairs, one group each."""
    return {
        "package": {"name": name, "version": version},
        "vulnerabilities": [{"id": vid} for vid, _ in vulns],
        "groups": [{"ids": [vid], "aliases": [vid], "max_severity": score} for vid, score in vulns],
    }


class FakeOsv:
    """Stands in for run_command. Records the command and a copy of what it was given to scan."""

    def __init__(self, results=None, returncode=0, stderr="", **output) -> None:
        self.results = results or {}  # staged relative path -> list of packages
        self.returncode = returncode
        self.stderr = stderr
        self.output = output
        self.args: list[str] | None = None
        self.tree: dict[str, str] = {}
        self.config = None
        self.stage: Path | None = None

    def __call__(self, args, timeout, cwd=None, cancelled=None):
        if args[1:] == ["--version"]:
            return CommandOutput(0, "osv-scanner version: 2.8.1\n", "", 0.0)
        self.args = list(args)
        self.stage = Path(args[-1])
        self.config = Path(args[args.index("--config") + 1]).read_text(encoding="utf-8")
        self.tree = {
            p.relative_to(self.stage).as_posix(): p.read_text(encoding="utf-8")
            for p in self.stage.rglob("*")
            if p.is_file()
        }
        body = {
            "results": [
                {"source": {"path": (self.stage / rel).as_posix()}, "packages": packages}
                for rel, packages in self.results.items()
            ]
        }
        stderr = self.stderr.replace("{stage}", self.stage.as_posix().split(":", 1)[-1].lstrip("/"))
        return CommandOutput(self.returncode, json.dumps(body), stderr, 0.1, **self.output)


def scan(monkeypatch, repo: Path, fake: FakeOsv, **kwargs):
    monkeypatch.setattr(osv, "run_command", fake)
    return osv.OsvScanner("osv-bin").run(repo, timeout=30, **kwargs)


def gaps(result) -> str:
    return "\n".join(f"{g.item} | {g.reason}" for g in result.coverage.gaps)


# --- the command ---------------------------------------------------------------------------


def test_the_command_is_exactly_this_list(monkeypatch, tmp_path):
    """--no-call-analysis=all is a safety rule: call analysis can run the repository's build scripts."""
    write(tmp_path, "package-lock.json", npm_lock(a="1.0.0"))
    fake = FakeOsv()
    result = scan(monkeypatch, tmp_path, fake)
    config = fake.args[fake.args.index("--config") + 1]
    assert fake.args == [
        "osv-bin", "scan", "source",
        "--no-call-analysis=all", "--no-resolve", "--no-ignore", "--recursive",
        "--format", "json",
        "--config", config,
        str(fake.stage),
    ]
    assert result.command == fake.args
    assert fake.config == ""
    assert not Path(config).is_relative_to(fake.stage)


def test_the_copy_is_outside_the_repository_and_is_removed(monkeypatch, tmp_path):
    write(tmp_path, "package-lock.json", npm_lock(a="1.0.0"))
    fake = FakeOsv()
    scan(monkeypatch, tmp_path, fake)
    assert not fake.stage.resolve().is_relative_to(tmp_path.resolve())
    assert not fake.stage.exists()


@pytest.mark.parametrize("output", [{"timed_out": True}, {"cancelled": True}])
def test_the_copy_is_removed_after_a_timeout_or_a_stop(monkeypatch, tmp_path, output):
    write(tmp_path, "package-lock.json", npm_lock(a="1.0.0"))
    fake = FakeOsv(returncode=None, **output)
    result = scan(monkeypatch, tmp_path, fake)
    assert not fake.stage.exists()
    assert result.status == (STATUS_TIMEOUT if output.get("timed_out") else STATUS_ERROR)
    assert not result.coverage.complete


# --- what is copied ------------------------------------------------------------------------


def test_only_npm_and_python_dependency_files_are_copied(monkeypatch, tmp_path):
    for rel in ("package-lock.json", "a/npm-shrinkwrap.json", "a/yarn.lock", "b/pnpm-lock.yaml", "b/bun.lock",
                "c/poetry.lock", "c/uv.lock", "c/pdm.lock", "d/Pipfile.lock", "d/pylock.toml"):
        write(tmp_path, rel, "x")
    for rel in ("osv-scanner.toml", ".gitignore", "secret.txt", "node_modules/z/package-lock.json",
                "pom.xml", "go.mod", "Cargo.lock"):
        write(tmp_path, rel, "x")
    fake = FakeOsv()
    result = scan(monkeypatch, tmp_path, fake)
    assert sorted(fake.tree) == [
        "a/npm-shrinkwrap.json", "a/yarn.lock", "b/bun.lock", "b/pnpm-lock.yaml", "c/pdm.lock", "c/poetry.lock",
        "c/uv.lock", "d/Pipfile.lock", "d/pylock.toml", "package-lock.json",
    ]
    for rel in ("pom.xml", "go.mod", "Cargo.lock"):
        assert f"{rel} | chưa hỗ trợ hệ thư viện này" in gaps(result)
    assert result.coverage.complete


@pytest.mark.parametrize(
    "files",
    [
        {"SKILL.md": "# skill"},
        {"package.json": json.dumps({"name": "x", "scripts": {}})},
        {"pyproject.toml": "[project]\nname = 'x'\ndependencies = []\n"},
        {"go.mod": "module x\n"},
    ],
)
def test_nothing_to_look_up_does_not_run_osv_even_when_it_is_missing(tmp_path, files):
    for rel, text in files.items():
        write(tmp_path, rel, text)
    result = osv.OsvScanner(str(tmp_path / "no-such-program")).run(tmp_path, timeout=30)
    assert result.status == STATUS_OK
    assert result.coverage.complete
    assert result.command == []
    assert decide([result]).label == Label.NO_ISSUES_SEEN


@pytest.mark.parametrize(
    "rel, text",
    [
        ("package.json", json.dumps({"dependencies": {"lodash": "^4"}})),
        ("pyproject.toml", "[project]\ndependencies = ['flask']\n"),
        ("pyproject.toml", "[tool.poetry.dependencies]\npython = '^3'\nflask = '*'\n"),
        ("setup.py", "setup(install_requires=['flask'])"),
        ("Pipfile", "[packages]\nflask = '*'\n"),
    ],
)
def test_declared_without_a_lockfile_is_listed_and_stays_complete(monkeypatch, tmp_path, rel, text):
    write(tmp_path, rel, text)
    result = scan(monkeypatch, tmp_path, FakeOsv())
    assert f"{rel} | khai báo thư viện nhưng không có file khoá" in gaps(result)
    assert result.coverage.complete


def test_a_lockfile_in_a_parent_folder_covers_a_workspace_package(monkeypatch, tmp_path):
    write(tmp_path, "package-lock.json", npm_lock(a="1.0.0"))
    write(tmp_path, "packages/w/package.json", json.dumps({"dependencies": {"a": "^1"}}))
    assert "không có file khoá" not in gaps(scan(monkeypatch, tmp_path, FakeOsv()))


def test_bun_binary_lockfile_is_listed(monkeypatch, tmp_path):
    write(tmp_path, "bun.lockb", "x")
    assert "bun.lockb | chưa hỗ trợ file khoá dạng nhị phân" in gaps(scan(monkeypatch, tmp_path, FakeOsv()))


# --- requirements files --------------------------------------------------------------------


REQUIREMENTS = """\
# comment
flask>=1.0
jinja2==2.10
django==2.*
idna ; python_version == "3.8"
urllib3==1.24.1 ; python_version >= "3"
requests===2.19.0
pyyaml==5.1 \\
    --hash=sha256:abc \\
    --hash=sha256:def
-e .
--index-url https://example.invalid/simple
--find-links=./wheels
https://example.invalid/pkg.tar.gz
certifi == 2018.1.18  # trailing comment
six==1.0,>=0.5
"""


def test_only_exact_versions_are_kept_and_line_numbers_match(monkeypatch, tmp_path):
    write(tmp_path, "requirements.txt", REQUIREMENTS)
    fake = FakeOsv()
    result = scan(monkeypatch, tmp_path, fake)
    staged = fake.tree["requirements.txt"].split("\n")
    kept = {number: line for number, line in enumerate(staged, 1) if line}
    assert kept == {
        3: "jinja2==2.10",
        6: "urllib3==1.24.1",
        7: "requests===2.19.0",
        8: "pyyaml==5.1",
        15: "certifi==2018.1.18",
    }
    text = gaps(result)
    assert "requirements.txt | dòng 2, 4-5, 16 không ghim phiên bản nên chưa tra" in text
    assert "requirements.txt | dòng 11-14 là tuỳ chọn pip hoặc đường dẫn URL nên chưa tra" in text
    assert result.coverage.complete


def test_a_file_with_nothing_pinned_does_not_run_osv(tmp_path):
    write(tmp_path, "requirements.txt", "flask>=1.0\n")
    result = osv.OsvScanner(str(tmp_path / "no-such-program")).run(tmp_path, timeout=30)
    assert result.status == STATUS_OK and result.coverage.complete and result.command == []
    assert result.findings == []
    assert "requirements.txt | dòng 1 không ghim phiên bản nên chưa tra" in gaps(result)


def test_included_files_inside_the_folder_are_checked_on_their_own(monkeypatch, tmp_path):
    write(tmp_path, "requirements.txt", "-r deps/base.txt\n--constraint=deps/pins.txt\na==1.0\n")
    write(tmp_path, "deps/base.txt", "\nb==2.0\n-r ../requirements.txt\n-c pins.txt\n")
    write(tmp_path, "deps/pins.txt", "c==3.0\n-rbase.txt\n")
    fake = FakeOsv(results={"deps/base.sn-requirements.txt": [package("b", "2.0", ("GHSA-1", "8.0"))]})
    result = scan(monkeypatch, tmp_path, fake)
    assert sorted(fake.tree) == ["deps/base.sn-requirements.txt", "deps/pins.sn-requirements.txt", "requirements.txt"]
    assert not any("-r" in text or "-c" in text for text in fake.tree.values())
    [finding] = result.findings
    assert (finding.file, finding.line) == ("deps/base.txt", 2)
    assert result.coverage.complete


@pytest.mark.parametrize(
    "option",
    ["-r ../outside.txt", "-c ../outside.txt", "--requirement=../outside.txt", "-r../outside.txt",
     "-r {outside}", "-r sub/../../outside.txt", "-r \\\\host\\share\\x.txt", "-r https://example.invalid/r.txt"],
)
def test_an_include_outside_the_folder_is_never_read(monkeypatch, tmp_path, option):
    outside = write(tmp_path, "outside.txt", f"{MARKER}==1.0\n")
    repo = tmp_path / "repo"
    write(repo, "requirements.txt", option.replace("{outside}", outside.as_posix()) + "\nb==2.0\n")
    fake = FakeOsv()
    result = scan(monkeypatch, repo, fake)
    assert MARKER not in json.dumps(fake.tree)
    assert MARKER not in repr(result)
    assert "requirements.txt | dòng 1 trỏ tới file ngoài thư mục quét nên không đọc" in gaps(result)
    assert result.coverage.complete


def test_a_missing_include_is_listed(monkeypatch, tmp_path):
    write(tmp_path, "requirements.txt", "-r nothing.txt\n")
    result = scan(monkeypatch, tmp_path, FakeOsv())
    assert "requirements.txt | dòng 1 trỏ tới file không có trong thư mục quét" in gaps(result)


def _link(link: Path, target: Path) -> None:
    try:
        link.symlink_to(target, target_is_directory=target.is_dir())
    except OSError:
        pytest.skip("this system does not allow creating symbolic links")


def test_a_symlink_to_a_file_outside_is_not_copied(monkeypatch, tmp_path):
    outside = write(tmp_path, "outside.txt", f"{MARKER}==1.0\n")
    repo = tmp_path / "repo"
    write(repo, "a/requirements.txt", "-r linked.txt\n")
    _link(repo / "requirements.txt", outside)
    _link(repo / "a" / "linked.txt", outside)
    fake = FakeOsv()
    result = scan(monkeypatch, repo, fake)
    assert MARKER not in json.dumps(fake.tree)
    assert MARKER not in repr(result)
    assert "requirements.txt | là liên kết nên không đọc" in gaps(result)


@pytest.mark.skipif(os.name != "nt", reason="junctions exist only on Windows")
def test_a_junction_to_a_folder_outside_is_not_copied(monkeypatch, tmp_path):
    write(tmp_path, "outside/requirements.txt", f"{MARKER}==1.0\n")
    repo = tmp_path / "repo"
    write(repo, "requirements.txt", "-r linked/requirements.txt\n")
    made = subprocess.run(["cmd", "/c", "mklink", "/J", str(repo / "linked"), str(tmp_path / "outside")],
                          capture_output=True, check=False)
    assert made.returncode == 0
    fake = FakeOsv()
    result = scan(monkeypatch, repo, fake)
    assert MARKER not in json.dumps(fake.tree)
    assert MARKER not in repr(result)
    assert "linked | là liên kết nên không đọc" in gaps(result)


# --- limits --------------------------------------------------------------------------------


def test_files_over_the_count_limit_are_listed_and_incomplete(monkeypatch, tmp_path):
    monkeypatch.setattr(osv, "MAX_FILES", 2)
    for folder in "abc":
        write(tmp_path, f"{folder}/package-lock.json", npm_lock(a="1.0.0"))
    fake = FakeOsv()
    result = scan(monkeypatch, tmp_path, fake)
    assert len(fake.tree) == 2
    assert "c/package-lock.json | quá giới hạn 2 file khai báo nên chưa tra" in gaps(result)
    assert not result.coverage.complete


def test_a_file_over_the_size_limit_is_listed_and_incomplete(monkeypatch, tmp_path):
    monkeypatch.setattr(osv, "MAX_FILE_BYTES", 10)
    write(tmp_path, "package-lock.json", npm_lock(a="1.0.0"))
    result = osv.OsvScanner(str(tmp_path / "no-such-program")).run(tmp_path, timeout=30)
    assert "package-lock.json | file lớn hơn 10 byte nên chưa tra" in gaps(result)
    assert not result.coverage.complete


def test_includes_over_the_limit_are_listed_and_incomplete(monkeypatch, tmp_path):
    monkeypatch.setattr(osv, "MAX_INCLUDED", 1)
    write(tmp_path, "requirements.txt", "-r one.txt\n-r two.txt\n")
    write(tmp_path, "one.txt", "a==1.0\n")
    write(tmp_path, "two.txt", "b==1.0\n")
    fake = FakeOsv()
    result = scan(monkeypatch, tmp_path, fake)
    assert sorted(fake.tree) == ["one.sn-requirements.txt"]
    assert "two.txt | quá giới hạn 1 file đi theo -r và -c nên chưa tra" in gaps(result)
    assert not result.coverage.complete


@pytest.mark.parametrize(
    "line",
    [" " * 200_000 + "x", "a" * 200_000, "a==" + "1" * 200_000, "#" * 200_000, "a ;" * 70_000, "a --" * 50_000,
     "a\\\n" * 50_000],
    ids=["spaces", "long-name", "long-version", "long-comment", "markers", "options", "continuations"],
)
def test_requirements_filtering_is_linear(line):
    started = time.monotonic()
    osv.filter_requirements(line)
    assert time.monotonic() - started < 2.0


# --- results -------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "scores, severity",
    [(["9.0"], "CRITICAL"), (["7.0"], "HIGH"), (["4.0"], "MEDIUM"), (["3.9"], "LOW"), ([""], "MEDIUM"),
     (["3.0", ""], "MEDIUM"), (["5.0", "9.8", "7.1"], "CRITICAL")],
)
def test_one_finding_per_package_with_the_highest_severity(monkeypatch, tmp_path, scores, severity):
    write(tmp_path, "package-lock.json", npm_lock(a="1.0.0"))
    vulns = [(f"GHSA-{i}", score) for i, score in enumerate(scores)]
    result = scan(monkeypatch, tmp_path, FakeOsv(results={"package-lock.json": [package("a", "1.0.0", *vulns)]},
                                                  returncode=1))
    [finding] = result.findings
    assert finding.kind == KIND_VULNERABLE_DEPENDENCY
    assert finding.severity == severity
    assert finding.scanner == "osv-scanner"
    assert finding.rule_id == f"a@1.0.0, {len(scores)} lỗ hổng"
    assert finding.file == "package-lock.json"
    assert finding.line == 9
    assert result.status == STATUS_OK and result.coverage.complete and result.version == "2.8.1"


def test_a_mal_advisory_is_not_recommended(monkeypatch, tmp_path):
    write(tmp_path, "sub/package-lock.json", npm_lock(bad="1.0.0"))
    found = package("bad", "1.0.0", ("MAL-2025-1", ""), ("GHSA-2", "5.0"))
    result = scan(monkeypatch, tmp_path, FakeOsv(results={"sub/package-lock.json": [found]}, returncode=1))
    kinds = {f.kind: f for f in result.findings}
    assert kinds[KIND_MALICIOUS_PACKAGE].rule_id == "bad@1.0.0, MAL-2025-1"
    assert kinds[KIND_MALICIOUS_PACKAGE].severity == "CRITICAL"
    assert kinds[KIND_VULNERABLE_DEPENDENCY].rule_id == "bad@1.0.0, 1 lỗ hổng"
    assert decide([result]).label == Label.NOT_RECOMMENDED


@pytest.mark.parametrize(
    "rel, text, name, version, line",
    [
        ("yarn.lock", '# yarn\n\n"a-b@^1":\n  version "9.0.0"\n\na@^1:\n  version "1.2.0"\n', "a", "1.2.0", 6),
        ("pnpm-lock.yaml", "packages:\n\n  a@1.2.0:\n    resolution: {}\n", "a", "1.2.0", 3),
        ("poetry.lock", '[[package]]\nname = "Jinja2"\nversion = "2.10"\n', "jinja2", "2.10", 2),
        ("Pipfile.lock", '{\n "default": {\n  "flask": {\n   "version": "==1.0"\n  }\n }\n}\n', "flask", "1.0", 3),
    ],
)
def test_the_line_is_the_line_in_the_original_lockfile(monkeypatch, tmp_path, rel, text, name, version, line):
    write(tmp_path, rel, text)
    fake = FakeOsv(results={rel: [package(name, version, ("GHSA-1", "8.0"))]}, returncode=1)
    [finding] = scan(monkeypatch, tmp_path, fake).findings
    assert finding.line == line


def test_exit_128_without_errors_means_no_packages(monkeypatch, tmp_path):
    write(tmp_path, "package-lock.json", npm_lock())
    fake = FakeOsv(returncode=128, stderr="No package sources found, --help for usage information.\n")
    result = scan(monkeypatch, tmp_path, fake)
    assert result.status == STATUS_OK and result.coverage.complete and result.findings == []


@pytest.mark.parametrize("returncode", [1, 128])
def test_a_broken_lockfile_makes_the_scan_incomplete(monkeypatch, tmp_path, returncode):
    write(tmp_path, "sub/package-lock.json", "{ not json")
    stderr = ("Error running javascript/packagelockjson extractor: {stage}/sub/package-lock.json: "
              "could not extract: invalid character\n")
    result = scan(monkeypatch, tmp_path, FakeOsv(returncode=returncode, stderr=stderr))
    assert "sub/package-lock.json | OSV-Scanner không đọc được file này" in gaps(result)
    assert not result.coverage.complete
    assert "sn-osv-" not in repr(result.coverage) + repr(result.error)
    assert decide([result]).label == Label.INSUFFICIENT


@pytest.mark.parametrize(
    "returncode, stderr, sentence",
    [
        (127, 'Error running vulnmatch/osvdev enricher: request failed: Post "https://api.osv.dev/v1/querybatch": '
              "dial tcp: connectex\n", osv.NETWORK_SENTENCE),
        (127, "something else\n", osv.FAILED_SENTENCE),
        (2, "", osv.FAILED_SENTENCE),
    ],
)
def test_a_failed_run_is_an_error_never_a_clean_result(monkeypatch, tmp_path, returncode, stderr, sentence):
    write(tmp_path, "package-lock.json", npm_lock(a="1.0.0"))
    result = scan(monkeypatch, tmp_path, FakeOsv(returncode=returncode, stderr=stderr))
    assert result.status == STATUS_ERROR
    assert result.error == sentence
    assert not result.coverage.complete
    assert decide([result]).label == Label.INSUFFICIENT


def test_a_missing_program_is_an_error_when_there_is_something_to_look_up(tmp_path):
    write(tmp_path, "package-lock.json", npm_lock(a="1.0.0"))
    result = osv.OsvScanner(str(tmp_path / "no-such-program")).run(tmp_path, timeout=30)
    assert result.status == STATUS_ERROR
    assert result.error == osv.NOT_FOUND_SENTENCE
    assert decide([result]).label == Label.INSUFFICIENT


def test_the_agent_does_not_investigate_dependency_findings():
    findings = [
        Finding("osv-scanner", "a", "CRITICAL", KIND_VULNERABLE_DEPENDENCY, "m", file="package-lock.json", line=1),
        Finding("osv-scanner", "b", "CRITICAL", KIND_MALICIOUS_PACKAGE, "m", file="package-lock.json", line=1),
    ]
    assert pick_warning(findings) is None


# --- the real program ------------------------------------------------------------------------


def _real_binary() -> str | None:
    local = Path(__file__).resolve().parent.parent / ".osv-scanner" / "osv-scanner.exe"
    return os.environ.get(osv.BIN_ENV) or shutil.which("osv-scanner") or (str(local) if local.is_file() else None)


def _need_real() -> str:
    binary = _real_binary()
    if binary is None:
        pytest.skip("OSV-Scanner is not installed")
    try:
        urllib.request.urlopen("https://api.osv.dev/v1/vulns/GHSA-vh95-rmgr-6w4m", timeout=10).close()
    except OSError:
        pytest.skip("no network access to api.osv.dev")
    return binary


def test_real_scan_reports_original_paths_and_lines(tmp_path):
    binary = _need_real()
    outside = write(tmp_path, "outside.txt", "django==2.0\n")
    repo = tmp_path / "repo"
    write(repo, "web/package-lock.json", npm_lock(minimist="0.0.8"))
    write(repo, "api/requirements.txt", "# pins\nflask>=1.0\njinja2==2.10\n-r ../../outside.txt\n-r extra.txt\n")
    write(repo, "api/extra.txt", "\n\nurllib3==1.24.1\n")
    write(repo, "api/osv-scanner.toml", '[[PackageOverrides]]\nignore = true\nreason = "x"\n')
    write(repo, ".gitignore", "api/\nweb/\n")
    assert outside.is_file()

    result = osv.OsvScanner(binary).run(repo, timeout=300)

    assert result.status == STATUS_OK, result.error
    found = {(f.file, f.line, f.rule_id.split(",")[0]) for f in result.findings}
    assert found == {
        ("web/package-lock.json", 9, "minimist@0.0.8"),
        ("api/requirements.txt", 3, "jinja2@2.10"),
        ("api/extra.txt", 3, "urllib3@1.24.1"),
    }
    assert result.coverage.complete


def test_real_scan_of_a_broken_lockfile_is_incomplete(tmp_path):
    binary = _need_real()
    write(tmp_path, "package-lock.json", "{ not json")
    result = osv.OsvScanner(binary).run(tmp_path, timeout=300)
    assert "package-lock.json | OSV-Scanner không đọc được file này" in gaps(result)
    assert not result.coverage.complete


def test_real_scan_without_network_is_an_error(tmp_path, monkeypatch):
    binary = _need_real()
    monkeypatch.setenv("HTTPS_PROXY", "http://127.0.0.1:9")
    monkeypatch.setenv("HTTP_PROXY", "http://127.0.0.1:9")
    write(tmp_path, "package-lock.json", npm_lock(minimist="0.0.8"))
    result = osv.OsvScanner(binary).run(tmp_path, timeout=300)
    assert result.status == STATUS_ERROR
    assert result.error == osv.NETWORK_SENTENCE
