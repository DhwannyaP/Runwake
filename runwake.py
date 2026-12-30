import argparse
from contextlib import contextmanager
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import tomllib
import uuid

import httpx

ROOT = Path(__file__).resolve().parent
REPORTS = ROOT / "reports"
CODES = {"pass": 0, "failure": 1, "inconclusive": 2, "infrastructure": 3}


def config():
    c = tomllib.loads((ROOT / "scenario.toml").read_text("utf8"))
    if set(c) != {"source", "port", "p95_budget_ms", "relative_percent", "minimum_delta_ms"} or c["source"] != "demo.py":
        raise ValueError("Scenario must select the owned demo and known settings")
    for key, limit in (("port", 65535), ("p95_budget_ms", 2000), ("relative_percent", 1000), ("minimum_delta_ms", 2000)):
        if type(c[key]) is not int or not 1 <= c[key] <= limit:
            raise ValueError(f"Invalid {key}")
    return c


def fingerprint(data):
    return hashlib.sha256(data).hexdigest()


@contextmanager
def service(source, port):
    with tempfile.TemporaryDirectory() as folder:
        (Path(folder) / "demo.py").write_bytes(source)
        # Reserve the listener in the child before Uvicorn starts. The parent
        # only sends requests after the child confirms ownership via a file.
        proc = subprocess.Popen([sys.executable, "-I", str(ROOT / "serve.py"), folder, str(port)],
                                cwd=folder, stdout=subprocess.DEVNULL)
        try:
            with httpx.Client(base_url=f"http://127.0.0.1:{port}", trust_env=False,
                              follow_redirects=False, timeout=1) as client:
                deadline = time.monotonic() + 8
                while time.monotonic() < deadline:
                    if proc.poll() is not None:
                        raise RuntimeError("port conflict" if proc.returncode == 42 else "startup failure")
                    if (Path(folder) / "bound").exists():
                        try:
                            ready = client.get("/ready")
                            if ready.status_code == 200 and ready.json() == {"ready": True}:
                                break
                        except (httpx.HTTPError, ValueError):
                            pass
                    time.sleep(0.05)
                else:
                    raise RuntimeError("readiness timeout")
                yield client
        finally:
            if proc.poll() is None:
                proc.terminate()
            try:
                proc.wait(3)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()


def smoke(client):
    try:
        r = client.get("/quote")
    except httpx.TimeoutException:
        return "failure", "request timeout"
    if r.status_code != 200:
        return "failure", f"expected status 200, observed {r.status_code}"
    try:
        body = r.json()
    except ValueError:
        return "failure", "expected JSON response"
    for key, expected in {"sku": "demo", "units": 7}.items():
        if not isinstance(body, dict) or body.get(key) != expected or type(body.get(key)) is not type(expected):
            return "failure", f"response mismatch at {key}, expected {expected!r}"
    return "pass", "GET /quote returned 200 and both expected fields"


def run(c, source, generation=1, extra=None):
    report = dict(schema_version=1, run_id=uuid.uuid4().hex, generation=generation, source_sha256=fingerprint(source))
    report["load"] = {"verdict": "not_run"}
    try:
        with service(source, c["port"]) as client:
            verdict, detail = smoke(client)
            report["smoke"] = dict(verdict=verdict, detail=detail)
            if extra and verdict == "pass":
                report["load"]["verdict"] = "infrastructure"
                verdict, detail = extra(c, report)
                report["load"]["verdict"] = verdict
    except (RuntimeError, OSError, httpx.HTTPError, ValueError) as e:
        verdict, detail = "infrastructure", str(e)
    report.update(verdict=verdict, detail=detail)
    return report


def publish(r):
    r["recorded_at"] = datetime.now(timezone.utc).isoformat()
    REPORTS.mkdir(exist_ok=True)
    path = REPORTS / (r["run_id"] + ".json")
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(r, indent=2), "utf8")
    tmp.replace(path)
    if r.get("superseded"):
        print(f"generation {r['generation']} superseded | {path.name}", flush=True)
    else:
        print(f"{r['verdict'].upper()} | {r['detail']} | {path.name}", flush=True)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=["smoke", "watch", "load", "baseline", "dashboard", "project-check", "project-watch", "project-load"])
    parser.add_argument("--manifest", type=Path)
    parser.add_argument("--check")
    parser.add_argument("--requests", type=int, default=40)
    parser.add_argument("--concurrency", type=int, default=4)
    parser.add_argument("--p95-budget-ms", type=int, default=180)
    parser.add_argument("--port", type=int, help="Dashboard loopback port (default: 8765; 0 selects a free port)")
    args = parser.parse_args()
    if args.port is not None and args.action != "dashboard":
        parser.error("--port is only for dashboard")
    if args.port is not None and not 0 <= args.port <= 65535:
        parser.error("--port must be between 0 and 65535")
    try:
        if args.action in ("project-check", "project-watch", "project-load"):
            if args.manifest is None:
                parser.error("--manifest is required for project actions")
            from project_runner import load_manifest, check_project
            conf = load_manifest(args.manifest)
            if args.action == "project-watch":
                from project_watch import watch_project
                return watch_project(conf)
            extra = None
            if args.action == "project-load":
                from project_load import measure, validate_load
                validate_load(conf, args.check, args.requests, args.concurrency, args.p95_budget_ms)
                extra = lambda client, config, report: measure(client, config, report, args.check, args.requests, args.concurrency, args.p95_budget_ms)
            r = check_project(conf, extra=extra)
            publish(r)
            return CODES[r["verdict"]]
        if args.manifest is not None:
            parser.error("--manifest is only for project actions")
        if args.action == "dashboard":
            from dashboard import main as dashboard
            return dashboard(["--port", str(args.port)] if args.port is not None else [])
        c = config()
        path = ROOT / c["source"]
        if args.action == "watch":
            from trigger import supervise
            return supervise(c, path)
        if args.action in ("load", "baseline"):
            from traffic import execute
            return execute(args.action, c, path)
        r = run(c, path.read_bytes())
        publish(r)
        return CODES[r["verdict"]]
    except (OSError, ValueError, RuntimeError) as e:
        print(f"INFRASTRUCTURE | {e}", file=sys.stderr)
        return 3
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":
    sys.exit(main())
