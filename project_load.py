"""Bounded, explicit closed-loop GET load checks for an owned local project."""
from concurrent.futures import ThreadPoolExecutor
import hashlib
import math
import platform
import statistics
import time

import httpx


def validate_load(config, check_id, requests, concurrency, p95_budget_ms):
    for value, lo, hi, label in (
        (requests, 1, 200, "requests"),
        (concurrency, 1, 16, "concurrency"),
        (p95_budget_ms, 1, 5000, "p95 budget"),
    ):
        if type(value) is not int or not lo <= value <= hi:
            raise ValueError(f"Invalid {label}: expected integer {lo}-{hi}")
    if concurrency > requests:
        raise ValueError("Concurrency cannot exceed requests")
    matches = [c for c in config["checks"] if c["id"] == check_id and c["method"] == "GET"]
    if len(matches) != 1:
        raise ValueError("Load requires one explicitly selected manifest GET check")
    return matches[0]


def _summarize(results, planned, elapsed):
    completed = errors = timeouts = 0
    latencies = []
    for row in results:
        detail = row.get("detail", "")
        timeout = row.get("timed_out", detail in {"Request timed out", "Request exceeded check timeout"}) is True
        complete = row.get("completed", not timeout and detail not in {"Request transport or response error", "Load worker failed"}) is True
        if complete:
            completed += 1
        if timeout:
            timeouts += 1
        elif row.get("verdict") == "failure":
            errors += 1
        value = row.get("duration_ms")
        if complete and type(value) in (int, float) and math.isfinite(value) and value >= 0:
            latencies.append(value)
    latencies.sort()
    p95 = latencies[math.ceil(.95 * len(latencies)) - 1] if latencies else None
    return {
        "attempted": len(results),
        "completed": completed,
        "errors": errors,
        "timeouts": timeouts,
        "dropped": planned - len(results),
        "p95_ms": p95,
        "p50_ms": statistics.median(latencies) if latencies else None,
        "latency_samples": len(latencies),
        "requests_per_second": round(len(results)/elapsed, 3) if elapsed > 0 else None,
        "elapsed_ms": round(elapsed * 1000, 2),
    }


def _verdict(metrics, planned, budget, results):
    if metrics["errors"] or metrics["timeouts"]:
        return "failure", "Measured GET contract failures or timeouts"
    if (metrics["attempted"] != planned or metrics["completed"] != planned or
            metrics["dropped"] or metrics["latency_samples"] != planned or
            any(r.get("verdict") != "pass" for r in results)):
        return "inconclusive", "Incomplete or invalid measured responses"
    if planned < 20:
        return "inconclusive", "Too few GET responses for the p95 gate (minimum 20)"
    p95 = metrics["p95_ms"]
    if p95 > budget:
        return "failure", f"p95 {p95:.1f} ms exceeds {budget} ms budget"
    return "pass", f"p95 {p95:.1f} ms across {planned} completed GET requests"


def measure(client, config, report, check_id, requests, concurrency, p95_budget_ms):
    """Call only inside check_project's owned IPv4 loopback service context.

    All requests use the explicit GET contract, no retries or redirects.
    A fixed worker pool executes at most 200 requests with closed-loop demand,
    not arrival-rate traffic, a capacity prediction, or an external load test.
    """
    from project_runner import _one
    check = validate_load(config, check_id, requests, concurrency, p95_budget_ms)
    base = client.base_url
    if base.scheme != "http" or base.host != "127.0.0.1" or base.port != config["port"] or client.follow_redirects or client.trust_env:
        raise ValueError("Load runner requires the owned loopback client with redirects and proxy disabled")
    workload = {
        "model": "closed_loop_get_v1",
        "check_id": check_id,
        "path": check["path"],
        "timeout_ms": check["timeout_ms"],
        "requests": requests,
        "concurrency": concurrency,
        "p95_budget_ms": p95_budget_ms,
        "p95_method": "nearest_rank",
        "warmup": "preceding project contract checks",
        "contract_context": report.get("project_context_sha256"),
    }
    report["p95_budget_ms"] = p95_budget_ms
    report["load"].update(workload=workload, runner={
        "system": platform.system(), "release": platform.release(),
        "machine": platform.machine(), "python": platform.python_version(),
        "httpx": httpx.__version__,
        "host_sha256": hashlib.sha256(platform.node().encode()).hexdigest(),
    })
    def run_one(_):
        try:
            return _one(client, check)
        except Exception:
            # Never dump payloads, exceptions, local paths or secrets.
            return {"verdict": "infrastructure", "detail": "Load worker failed",
                    "completed": False, "timed_out": False}
    started = time.monotonic()
    with ThreadPoolExecutor(max_workers=concurrency, thread_name_prefix="runwake-load") as pool:
        results = list(pool.map(run_one, range(requests)))
    metrics = _summarize(results, requests, time.monotonic() - started)
    report["measured"] = metrics
    verdict, detail = _verdict(metrics, requests, p95_budget_ms, results)
    report["load"]["verdict"] = verdict
    return verdict, detail
