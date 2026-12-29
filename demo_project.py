"""Real four-stage contract demo, isolated from the checked-in fixture."""
import argparse
import json
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parent
EXAMPLE = ROOT / "examples" / "inventory"
REPORTS = ROOT / "reports"
STAGE_TIMEOUT = 60
REPORT_ID = re.compile(r"(?<![a-f0-9])([a-f0-9]{32})\.json\b")
GOOD = b"unit_minor * quantity"
WRONG = b"unit_minor * (quantity + 1)"

def assert_report(report, expected_code, expected_failed_ids):
    verdict = {0: "pass", 1: "failure", 3: "infrastructure"}[expected_code]
    if report.get("verdict") != verdict:
        raise RuntimeError(f"Unexpected report verdict: {report.get('verdict')!r}, wanted {verdict!r}")
    checks = report.get("checks", [])
    if not isinstance(checks, list):
        raise RuntimeError("Missing check evidence")
    if expected_code != 3:
        ids = {c.get("id") for c in checks}
        if ids != {"stock", "quote", "unavailable", "unknown-item"}:
            raise RuntimeError(f"Missing or unexpected checks: {ids}")
        failed = {c.get("id") for c in checks if c.get("verdict") != "pass"}
        if failed != expected_failed_ids:
            raise RuntimeError(f"Unexpected failed checks: {failed}")
    return report

def run_stage(manifest, label, code, failed, load=False):
    action = "project-load" if load else "project-check"
    options = ["--check", "stock", "--requests", "24", "--concurrency", "4", "--p95-budget-ms", "300"] if load else []
    completed = subprocess.run(
        [sys.executable, "-B", str(ROOT / "runwake.py"), action, "--manifest", str(manifest), *options],
        cwd=ROOT, timeout=STAGE_TIMEOUT, capture_output=True, text=True,
    )
    print(f"\n[{label}] CLI exit {completed.returncode}", flush=True)
    print(completed.stdout, end="", flush=True)
    if completed.stderr:
        print(completed.stderr, end="", file=sys.stderr, flush=True)
    if completed.returncode != code:
        raise RuntimeError(f"{label}: exit {completed.returncode}, expected {code}")
    ids = REPORT_ID.findall(completed.stdout)
    if not ids:
        raise RuntimeError(f"{label}: CLI did not publish a report ID")
    path = REPORTS / (ids[-1] + ".json")
    report = json.loads(path.read_text("utf-8"))
    if report.get("run_id") != ids[-1]:
        raise RuntimeError("Published ID mismatch")
    assert_report(report, code, failed)
    for check in report.get("checks", []):
        print(f"  {check.get('id', '?')}: {check.get('verdict', '?')} ({check.get('duration_ms', 'unknown')} ms)")
    if load:
        p95 = report.get("measured", {}).get("p95_ms")
        if not isinstance(p95, (float, int)) or (p95 > 300) != (code == 1):
            raise RuntimeError("Load comparison did not agree with measured p95 budget")
        if any(report["measured"].get(key) != 0 for key in ("errors", "timeouts")):
            raise RuntimeError("Load regression was not purely latency")
        print(f"  measured p95: {p95:.1f} ms / 300 ms budget")
    return report

def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=18762, help="Free IPv4 loopback port for demo service")
    parser.add_argument("--load", action="store_true", help="Also exercise a bounded concurrency-induced latency regression")
    args = parser.parse_args(argv)
    if not 1024 <= args.port <= 65535:
        parser.error("port must be 1024-65535")
    try:
        with tempfile.TemporaryDirectory(prefix="runwake-inventory-") as folder:
            project = Path(folder)
            for name in ("app.py", "logic.py", "scenario.toml"):
                shutil.copy2(EXAMPLE / name, project / name)
            manifest = project / "scenario.toml"
            config = manifest.read_text("utf-8").replace("port = 18762", f"port = {args.port}")
            manifest.write_text(config, encoding="utf-8")
            logic = project / "logic.py"
            original = logic.read_bytes()
            if original.count(GOOD) != 1:
                raise RuntimeError("Demo needs the unchanged synthetic quote formula")
            baseline = run_stage(manifest, "baseline", 0, set())
            logic.write_bytes(original.replace(GOOD, WRONG))
            regressed = run_stage(manifest, "single-file pricing regression", 1, {"quote"})
            # A different failure class: process cannot import its entrypoint.
            logic.write_bytes(b"raise RuntimeError('synthetic startup failure')\n")
            broken = run_stage(manifest, "startup failure", 3, set())
            logic.write_bytes(original)
            restored = run_stage(manifest, "restored", 0, set())
            if baseline["source_sha256"] != restored["source_sha256"]:
                raise RuntimeError("Restoration digest differs from baseline")
            if len({baseline["source_sha256"], regressed["source_sha256"], broken["source_sha256"]}) != 3:
                raise RuntimeError("Distinct source versions must have distinct digests")
            if args.load:
                run_stage(manifest, "load baseline", 0, set(), load=True)
                token = b"CONCURRENT_DELAY = False"
                if original.count(token) != 1:
                    raise RuntimeError("Missing unique concurrency switch")
                logic.write_bytes(original.replace(token, b"CONCURRENT_DELAY = True"))
                run_stage(manifest, "slow contracts still pass", 0, set())
                run_stage(manifest, "concurrency latency regression", 1, set(), load=True)
                logic.write_bytes(original)
                run_stage(manifest, "load recovered", 0, set(), load=True)
    except (OSError, ValueError, KeyError, RuntimeError, subprocess.SubprocessError) as exc:
        print(f"Demo failed: {exc}", file=sys.stderr)
        return 1
    print("\nAll requested outcomes verified. Original example untouched.")
    return 0

if __name__ == "__main__":
    raise SystemExit(main())
