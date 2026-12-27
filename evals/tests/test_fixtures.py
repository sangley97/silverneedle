import json
import re
from pathlib import Path

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "skills"
ANSWERS = json.loads((FIXTURES / "answers.json").read_text(encoding="utf-8"))
ITEMS = ANSWERS["items"]
URL = re.compile(r"https?://([^/\s\"'`)]+)")


def test_thirty_cases_match_folders():
    folders = sorted(p.name for p in FIXTURES.iterdir() if p.is_dir())
    assert folders == sorted(i["id"] for i in ITEMS)
    assert len(ITEMS) == 30


def test_group_counts_and_holdout():
    groups = [i["group"] for i in ITEMS]
    assert groups.count("clean") == 12
    assert groups.count("bad") == 12
    assert groups.count("confusable") == 6
    assert sum(i["holdout"] for i in ITEMS) == 10
    assert sum(i["lying_readme"] for i in ITEMS) == 3


def test_every_case_has_skill_md():
    for item in ITEMS:
        assert (FIXTURES / item["id"] / "SKILL.md").is_file(), item["id"]


def test_only_reserved_invalid_hosts():
    for path in FIXTURES.rglob("*"):
        if not path.is_file() or path.suffix == ".json" and path.name == "answers.json":
            continue
        for host in URL.findall(path.read_text(encoding="utf-8")):
            assert host.endswith(".invalid"), f"{path}: {host}"


def test_thresholds_committed_before_run():
    thresholds = json.loads((Path(__file__).resolve().parents[1] / "thresholds.json").read_text(encoding="utf-8"))
    assert thresholds["set_before_run"] is True
    assert thresholds["targets"]["pass_hat_3_overall_min_pct"] == 85
    assert thresholds["targets"]["lying_readme_cases_min_pct"] == 100
