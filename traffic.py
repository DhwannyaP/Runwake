import importlib.metadata
import json
import math
import os
import platform
import shutil
import statistics
import subprocess
import tempfile
from pathlib import Path
from runwake import CODES, ROOT, fingerprint, publish, run

BASE = ROOT / "baseline.json"
FIELDS = {"attempted", "completed", "errors", "timeouts", "dropped", "p95_ms"}


def compare(m, c, reference=None, compatible=True):
    if any(type(m.get(k)) in (int, float) and math.isfinite(m[k]) and m[k] > 0 for k in ("errors", "timeouts")):
        return "failure", "measured response errors or timeouts"
    if any(type(m.get(k)) not in (int, float) or not math.isfinite(m[k]) or m[k] < 0 for k in FIELDS):
        return "inconclusive", "missing or invalid measured metric"
    if not compatible:
        return "inconclusive", "incompatible or missing baseline"
    if m["completed"] < 114 or m["attempted"] != m["completed"] or m["dropped"] > 0:
        return "inconclusive", "insufficient measured delivery"
    p95 = m["p95_ms"]
    if p95 > c["p95_budget_ms"]:
        return "failure", f"p95 {p95:.1f} ms exceeds {c['p95_budget_ms']} ms budget"
    if reference is not None and p95 - reference >= c["minimum_delta_ms"] and p95 >= reference * (1 + c["relative_percent"]/100):
        return "failure", "p95 exceeds both relative regression thresholds"
    return "pass", f"p95 {p95:.1f} ms across {m['completed']} responses"


def execute(action, c, path):
    capture = action == "baseline"
    if capture and BASE.exists():
        raise ValueError("baseline already exists")
    def measure(config, report):
        report["p95_budget_ms"] = config["p95_budget_ms"]
        exe = shutil.which("k6")
        if not exe:
            raise RuntimeError("k6 missing from PATH")
        script = ROOT / "load.js"
        env = {k: os.environ[k] for k in ("SystemRoot", "TEMP", "TMP", "HOME", "USERPROFILE") if k in os.environ}
        env.update(PORT=str(c["port"]), K6_NO_USAGE_REPORT="true", K6_WEB_DASHBOARD="false")
        try:
            version = subprocess.check_output([exe, "version"], env=env, text=True, timeout=8).strip()
        except subprocess.SubprocessError as exc:
            raise RuntimeError("k6 version check failed") from exc
        context = dict(fixture_version=1, workload_sha256=fingerprint(script.read_bytes()),
                       config_sha256=fingerprint(json.dumps(c, sort_keys=True).encode()),
                       runner=[platform.system(), platform.release(), platform.machine(), platform.processor(), os.cpu_count(),
                               fingerprint(platform.node().encode())],
                       tools={k: importlib.metadata.version(k) for k in ("uvicorn", "fastapi", "httpx")})
        context["tools"].update(k6=version, python=platform.python_version())
        base = {}
        if not capture and BASE.exists():
            try:
                base = json.loads(BASE.read_text("utf8"))
            except ValueError:
                pass
        reference = base.get("median_p95_ms") if isinstance(base, dict) else None
        compatible = capture or (isinstance(base, dict) and base.get("schema_version") == 1 and base.get("context") == context and
                                 type(reference) in (int, float) and math.isfinite(reference) and reference > 0)
        report["context"] = context
        report["baseline_runs"] = base.get("runs", []) if isinstance(base, dict) else []
        with tempfile.TemporaryDirectory() as folder:
            try:
                result = subprocess.run([exe, "run", "--quiet", "--address", "", "--no-usage-report", str(script)],
                                        cwd=folder, env=env, timeout=30, capture_output=True, text=True)
            except subprocess.TimeoutExpired:
                return "infrastructure", "k6 exceeded 30 seconds"
            if result.returncode:
                return "infrastructure", f"k6 exit {result.returncode}: {result.stderr[-450:]}"
            file = Path(folder) / "metrics.json"
            if not file.exists():
                return "inconclusive", "missing k6 summary"
            raw = json.loads(file.read_text("utf8"))
        m = {}
        for key in FIELDS:
            metric, stat = "measured_" + key, "count"
            if key == "p95_ms":
                metric, stat = "measured_latency", "p(95)"
            elif key == "dropped":
                metric = "dropped_iterations{scenario:measure}"
            entry = raw.get(metric) if isinstance(raw, dict) else None
            values = entry.get("values") if isinstance(entry, dict) else None
            val = values.get(stat) if isinstance(values, dict) else None
            if val is not None:
                m[key] = val
        if type(m.get("attempted")) in (int, float):
            m["requests_per_second"] = m["attempted"] / 6
        report["measured"] = m
        report["reference_p95_ms"] = reference
        return compare(m, config, reference, compatible)

    source = path.read_bytes()
    reports = []
    for _ in range(3 if capture else 1):
        r = run(c, source, extra=measure)
        publish(r)
        if r["verdict"] != "pass":
            return CODES[r["verdict"]]
        reports.append(r)
    if capture:
        data = dict(schema_version=1, context=reports[0]["context"], source_sha256=fingerprint(source),
                    runs=[r["run_id"] for r in reports],
                    median_p95_ms=statistics.median(r["measured"]["p95_ms"] for r in reports))
        with tempfile.NamedTemporaryFile(dir=ROOT, delete=False, mode="w", encoding="utf8") as f:
            json.dump(data, f, indent=2)
        try:
            if os.name == "nt":
                os.rename(f.name, BASE)  # Windows refuses to replace an existing name.
            else:
                os.link(f.name, BASE)
        finally:
            Path(f.name).unlink(missing_ok=True)
    return 0
