"""Offline, conservative comparisons of Runwake measurements.

A historical observation is not a baseline or a causal diagnosis.
Missing compatibility, ordering or measurement evidence means abstention.
"""
import argparse
from datetime import datetime, timezone
import json
import math
from pathlib import Path
import re

ID = re.compile(r"[a-f0-9]{32}")
SAFE_CHECK = re.compile(r"[a-zA-Z0-9_.-]{1,80}")
VERDICTS = {"pass", "failure", "inconclusive", "infrastructure"}
MAX_REPORT_BYTES = 262144


def valid_number(value):
    return type(value) in (float, int) and 0 <= value <= 1e12 and math.isfinite(value)


def run_id(row):
    value = row.get("run_id")
    return value if isinstance(value, str) and ID.fullmatch(value) else None


def timestamp(row):
    try:
        stamp = datetime.fromisoformat(row["recorded_at"].replace("Z", "+00:00"))
        return stamp.astimezone(timezone.utc) if stamp.tzinfo is not None else None
    except (AttributeError, KeyError, TypeError, ValueError, OverflowError):
        return None


def project_id(row):
    project = row.get("project")
    if project is None:
        return ("demo",)
    if isinstance(project, str) and SAFE_CHECK.fullmatch(project):
        return ("project", project)
    if isinstance(project, dict):
        ident = project.get("id")
        if isinstance(ident, str) and SAFE_CHECK.fullmatch(ident):
            return ("project", ident)
    return None


def context(row):
    c = row.get("context")
    if not isinstance(c, dict):
        return None
    digest = c.get("manifest_sha256") or c.get("config_sha256")
    if not isinstance(digest, str) or not re.fullmatch(r"[a-f0-9]{64}", digest):
        return None
    if not c.get("runner") or not isinstance(c.get("tools"), dict) or not c["tools"]:
        return None
    if project_id(row) == ("demo",) and not isinstance(c.get("workload_sha256"), str):
        return None
    try:
        return json.dumps(c, allow_nan=False, sort_keys=True, separators=(",", ":"))
    except (ValueError, TypeError, RecursionError):
        return None


def check_map(row):
    raw = row.get("checks")
    if raw is None:
        return {}
    if not isinstance(raw, list) or not raw or len(raw) > 100:
        return None
    checks = {}
    for c in raw:
        if not isinstance(c, dict):
            return None
        ident = c.get("id")
        status = c.get("verdict")
        if (not isinstance(ident, str) or not SAFE_CHECK.fullmatch(ident)
                or ident in checks or not isinstance(status, str) or status not in VERDICTS):
            return None
        checks[ident] = c
    if row.get("verdict") == "pass" and any(c["verdict"] != "pass" for c in checks.values()):
        return None
    return checks


def load_p95(row):
    m = row.get("measured")
    if not isinstance(m, dict):
        return None
    keys = ("attempted", "completed", "errors", "timeouts", "dropped")
    if not all(valid_number(m.get(k)) and m[k] == int(m[k]) for k in keys):
        return None
    load = row.get("load")
    workload = load.get("workload") if isinstance(load, dict) else None
    if isinstance(workload, dict):
        expected = workload.get("requests")
        if (workload.get("model") != "closed_loop_get_v1"
                or type(expected) is not int or not 20 <= expected <= 10000
                or m.get("latency_samples") != expected
                or type(m.get("latency_samples")) is not int
                or m["attempted"] != expected or m["completed"] != expected):
            return None
    elif project_id(row) != ("demo",) or m["attempted"] != m["completed"] or m["completed"] < 114:
        return None
    if any(m[k] for k in ("errors", "timeouts", "dropped")):
        return None
    return m["p95_ms"] if valid_number(m.get("p95_ms")) else None


def compare_history(current, reports):
    result = {"state": "unavailable", "reason": "", "reference_run_id": None,
              "checks_changed": [], "latency_changes": [], "source_changed": None,
              "warnings": []}
    if (not isinstance(current, dict) or not run_id(current)
            or not isinstance(current.get("verdict"), str)
            or current["verdict"] not in VERDICTS or check_map(current) is None):
        result.update(state="invalid", reason="Malformed or contradictory current report")
        return result
    if current.get("superseded") is True:
        result["reason"] = "Current report was superseded"
        return result
    now, c, project = timestamp(current), context(current), project_id(current)
    if now is None or c is None or project is None:
        result["reason"] = "Missing proven timestamp or compatible runner context"
        return result
    candidates = []
    for row in reports:
        if not isinstance(row, dict) or row.get("verdict") != "pass":
            continue
        if row.get("superseded") is True or not run_id(row) or run_id(row) == run_id(current):
            continue
        when = timestamp(row)
        if when is None or when >= now:
            continue
        if (project_id(row) != project or context(row) != c
                or check_map(row) is None):
            continue
        # Do not compare different check sets even if a malformed config claims compatibility.
        if set(check_map(row)) != set(check_map(current)):
            continue
        candidates.append((when, row["run_id"], row))
    if not candidates:
        result["reason"] = "No earlier passing compatible report"
        return result
    _, _, reference = max(candidates, key=lambda pair: pair[:2])
    result.update(state="comparable", reason="Latest earlier compatible passing report",
                  reference_run_id=reference["run_id"])
    a, b = reference.get("source_sha256"), current.get("source_sha256")
    if all(isinstance(x, str) and re.fullmatch(r"[a-f0-9]{64}", x) for x in (a, b)):
        result["source_changed"] = a != b
    for ident, check in sorted(check_map(current).items()):
        old = check_map(reference)[ident]["verdict"]
        if old != check["verdict"]:
            result["checks_changed"].append(dict(id=ident, previous=old, current=check["verdict"]))
    # Single-request times are not a distribution, and are not compared as regressions.
    prev, curr = load_p95(reference), load_p95(current)
    if project == ("demo",) and prev is not None and curr is not None and prev > 0:
        percent = 100*(curr-prev)/prev
        if math.isfinite(percent):
            result["latency_changes"].append(dict(id="p95", previous_ms=prev, current_ms=curr,
                            delta_ms=round(curr-prev, 3), percent=round(percent, 2)))
        else:
            result["warnings"].append("Relative p95 change is outside the finite numeric range")
    else:
        result["warnings"].append("No comparable repeated-load p95; endpoint timings are observational only")
    return result


def read_report_json(path):
    """Read a complete, bounded report; treat parser nesting failure as invalid input."""
    with path.open("rb") as file:
        raw = file.read(MAX_REPORT_BYTES + 1)
    if len(raw) > MAX_REPORT_BYTES:
        raise ValueError("Oversized report")
    try:
        return json.loads(raw)
    except RecursionError as exc:
        raise ValueError("Report JSON is too deeply nested") from exc


def read_report(path):
    data = read_report_json(path)
    if not isinstance(data, dict) or run_id(data) != path.stem:
        raise ValueError("Invalid report file")
    return data


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("report", type=Path)
    parser.add_argument("--history", type=Path, default=Path(__file__).resolve().parent/"reports")
    args = parser.parse_args()
    try:
        current = read_report(args.report)
    except (ValueError, OSError) as exc:
        parser.error(f"Cannot read report: {exc}")
    history = []
    for path in sorted(args.history.glob("*.json"))[:2000]:
        if not ID.fullmatch(path.stem) or path.is_symlink():
            continue
        try:
            history.append(read_report(path))
        except (ValueError, OSError):
            continue
    print(json.dumps(compare_history(current, history), indent=2, allow_nan=False))


if __name__ == "__main__":
    main()
