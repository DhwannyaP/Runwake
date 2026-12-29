from pathlib import Path
import tomllib
import pytest
from demo_project import EXAMPLE, GOOD, WRONG, assert_report

def test_manifest_has_four_distinct_checks():
    data = tomllib.loads((EXAMPLE / "scenario.toml").read_text("utf-8"))
    assert set(data["files"]) == {"app.py", "logic.py"}
    assert {x["id"] for x in data["checks"]} == {"stock", "quote", "unavailable", "unknown-item"}
    assert {x["status"] for x in data["checks"]} == {200, 404, 409}
    assert {x["method"] for x in data["checks"]} == {"GET", "POST"}

def test_mutation_targets_exactly_one_formula():
    source = (EXAMPLE / "logic.py").read_bytes()
    assert source.count(GOOD) == 1
    assert source.replace(GOOD, WRONG).replace(WRONG, GOOD) == source

def report(verdict, failed=()):
    return {"verdict": verdict, "checks": [
        {"id": x, "verdict": "failure" if x in failed else "pass"}
        for x in ("stock", "quote", "unavailable", "unknown-item")
    ]}

def test_expected_single_check_failure():
    assert_report(report("failure", {"quote"}), 1, {"quote"})
    with pytest.raises(RuntimeError):
        assert_report(report("failure", {"stock"}), 1, {"quote"})

def test_does_not_accept_missing_or_wrong_verdict():
    with pytest.raises(RuntimeError):
        assert_report({"verdict": "pass", "checks": []}, 0, set())
    with pytest.raises(RuntimeError):
        assert_report(report("pass"), 1, {"quote"})
