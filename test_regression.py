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


def test_timestamp_utc_overflow_abstains():
    current = row("c",20)
    overflow = row("b",15,recorded_at="0001-01-01T00:00:00+01:00")
    assert compare_history(overflow,[row("a",5)])["state"] == "unavailable"
    assert compare_history(current,[overflow])["state"] == "unavailable"


def test_nonfinite_relative_change_abstains():
    import json
    current = row("c",20, measured=METRICS | {"p95_ms":1e12})
    prior = row("a",5, measured=METRICS | {"p95_ms":5e-324})
    result = compare_history(current,[prior])
    assert result["state"] == "comparable"
    assert result["reference_run_id"] == prior["run_id"]
    assert result["latency_changes"] == []
    assert "finite numeric range" in result["warnings"][0]
    json.dumps(result,allow_nan=False)


def test_read_report_bounds_and_nesting(tmp_path):
    import json
    from regression import read_report, MAX_REPORT_BYTES
    current = row("c",20)
    path = tmp_path/(current["run_id"]+".json")
    encoded = json.dumps(current).encode()
    path.write_bytes(encoded+b" "*(MAX_REPORT_BYTES-len(encoded)))
    assert read_report(path) == current
    # Valid prefix across the reader's entire old bounded read, followed by junk.
    path.write_bytes(encoded+b" "*(MAX_REPORT_BYTES+1-len(encoded))+b"x")
    with pytest.raises(ValueError,match="Oversized report"):
        read_report(path)
    path.write_bytes(b"["*10000+b"0"+b"]"*10000)
    with pytest.raises(ValueError):
        read_report(path)


def test_regression_cli_bad_history_and_current(tmp_path):
    import json
    import subprocess
    import sys
    from pathlib import Path
    from regression import MAX_REPORT_BYTES
    root = Path(__file__).resolve().parent
    current = row("c",20)
    current_path = tmp_path/(current["run_id"]+".json")
    current_path.write_text(json.dumps(current))
    prior = row("a",5)
    (tmp_path/(prior["run_id"]+".json")).write_text(json.dumps(prior))
    oversized = row("b",19)
    raw = json.dumps(oversized).encode()
    bad_path = tmp_path/(oversized["run_id"]+".json")
    bad_path.write_bytes(raw+b" "*(MAX_REPORT_BYTES+1-len(raw))+b"x")
    (tmp_path/("d"*32+".json")).write_bytes(b"["*10000+b"0"+b"]"*10000)
    args = [sys.executable,"-B",str(root/"regression.py")]
    result = subprocess.run(args+[str(current_path),"--history",str(tmp_path)],
                            capture_output=True,text=True,timeout=10)
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout)["reference_run_id"] == prior["run_id"]
    result = subprocess.run(args+[str(bad_path),"--history",str(tmp_path)],
                            capture_output=True,text=True,timeout=10)
    assert result.returncode == 2
    assert "Cannot read report: Oversized report" in result.stderr
    assert "Traceback" not in result.stderr
