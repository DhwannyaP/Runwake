import pytest
from regression import compare_history

METRICS = dict(attempted=120, completed=120, errors=0, timeouts=0, dropped=0, p95_ms=100)
CONTEXT = dict(config_sha256="f"*64, workload_sha256="e"*64, runner=["Windows"], tools={"python":"3.12"})
def row(ident, minute, **extra):
    return dict(run_id=ident*32, verdict="pass", source_sha256="a"*64, context=CONTEXT,
                recorded_at=f"2026-12-01T00:{minute:02d}:00+00:00", measured=METRICS) | extra

def test_compare_latest_compatible():
    current = row("c", 20, verdict="failure", measured=METRICS | {"p95_ms":400}, source_sha256="b"*64)
    result = compare_history(current, [row("a", 5), row("b", 10), row("d", 15, superseded=True),
                                       row("e", 25), row("f", 19, context=CONTEXT | {"runner":["Linux"]})])
    assert result["state"] == "comparable"
    assert result["reference_run_id"] == "b"*32
    assert result["source_changed"]
    assert result["latency_changes"][0]["percent"] == 300

@pytest.mark.parametrize("extra", [{"context":{}}, {"recorded_at":None}, {"superseded":True}])
def test_abstain(extra):
    assert compare_history(row("c", 20, **extra), [row("a", 5)])["state"] == "unavailable"

@pytest.mark.parametrize("extra", [{"completed":119}, {"dropped":1}, {"errors":1}, {"p95_ms":float("nan")}, {"attempted":True}])
def test_reject_bad_delivery(extra):
    result = compare_history(row("c", 20, measured=METRICS | extra), [row("a", 5)])
    assert result["latency_changes"] == []
    assert result["warnings"]

def test_contract_diff_and_no_single_request_latency():
    checks = [{"id":"health", "verdict":"pass", "duration_ms":1}]
    current = row("c", 20, project="fixture", verdict="failure", checks=[{"id":"health","verdict":"failure","duration_ms":200}])
    result = compare_history(current,[row("a", 5, project="fixture", checks=checks)])
    assert result["checks_changed"] == [{"id":"health","previous":"pass","current":"failure"}]
    assert result["latency_changes"] == []

def test_contradiction_rejected():
    result = compare_history(row("b",15,checks=[{"id":"health","verdict":"failure"}]),[])
    assert result["state"] == "invalid"


def test_generic_absolute_budget_and_history_abstention():
    workload = dict(model="closed_loop_get_v1", requests=20)
    metrics = dict(attempted=20, completed=20, errors=0, timeouts=0, dropped=0, latency_samples=20, p95_ms=400)
    current = row("c",20, project="test", context=None, load={"workload":workload}, measured=metrics)
    from regression import load_p95
    assert load_p95(current) == 400
    assert compare_history(current, [row("a", 5, project="test", context=None)])["state"] == "unavailable"
    for extra in ({"latency_samples":19}, {"completed":19}, {"attempted":19}, {"timeouts":1},
                  {"p95_ms":float("inf")}, {"latency_samples":20.0}):
        assert load_p95(current | {"measured":metrics | extra}) is None
