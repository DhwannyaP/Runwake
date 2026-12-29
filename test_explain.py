import pytest
from explain import evidence, validate

MEASURED = {"attempted": 120, "completed": 120, "errors": 0, "timeouts": 0, "dropped": 0, "p95_ms": 190}

@pytest.mark.parametrize("case,identifier", [
    ({"verdict": "failure", "smoke": {"verdict": "failure"}}, "smoke"),
    ({"verdict": "failure", "measured": MEASURED, "p95_budget_ms": 180}, "latency"),
    ({"verdict": "failure", "detail": "p95 exceeds both relative regression thresholds", "measured": {"p95_ms": 175}}, "verdict"),
    ({"verdict": "inconclusive", "detail": "insufficient measured delivery"}, "verdict"),
    ({"verdict": "pass", "smoke": {"verdict": "failure"}}, "consistency"),
    ({"verdict": "pass", "checks": [{"id": "x", "verdict": "failure"}]}, "consistency"),
    ({"verdict": "failure", "checks": [{"id": "x", "verdict": "failure"}]}, "contracts"),
    ({"verdict": "failure", "measured": {"errors": 1}}, "responses"),
    ({"verdict": "failure", "superseded": True, "smoke": {"verdict": "failure"}}, "superseded"),
    ({"verdict": "failure", "measured": {"p95_ms": float("nan")}}, "verdict"),
    ({"verdict": "pass", "measured": MEASURED, "p95_budget_ms": 180}, "consistency"),
])
def test_grounding(case, identifier):
    facts, rule = evidence({"run_id": "a"*32, **case})
    assert facts["evidence_id"] == identifier
    assert validate(rule.copy(), rule)["possible_cause"] == "unknown"
    for alternative in ({"evidence_ids": ["made-up"]}, {"possible_cause": "CPU contention"},
                        {"observed_issue": "Invented attack"}, {"extra": "invented"}):
        with pytest.raises(ValueError):
            validate(rule | alternative, rule)


def test_generic_budget_requires_full_requested_samples():
    measured = MEASURED | {"attempted":20, "completed":20, "latency_samples":20}
    raw = {"run_id":"a"*32, "verdict":"failure", "project":"test",
           "load":{"workload":{"requests":20,"model":"closed_loop_get_v1"}},
           "measured":measured, "p95_budget_ms":180}
    assert evidence(raw)[0]["evidence_id"] == "latency"
    raw["measured"] = measured | {"latency_samples":19}
    assert evidence(raw)[0]["evidence_id"] == "verdict"
