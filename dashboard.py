"""Read-only Runwake dashboard. No runner subprocesses or write endpoints."""
import argparse
import hashlib
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import math
from pathlib import Path
import re

ROOT = Path(__file__).resolve().parent
ID = re.compile(r"[0-9a-f]{32}")
ASSETS = {
    "/": ("dashboard.html", "text/html; charset=utf-8"),
    "/dashboard.js": ("dashboard.js", "text/javascript; charset=utf-8"),
    "/dashboard.css": ("dashboard.css", "text/css; charset=utf-8"),
}
VERDICTS = {"pass", "failure", "inconclusive", "infrastructure"}
CASE_FILES = (
    "06aeff20ee5645abb2a942a45c5b3842",
    "6f3c3c0b2fdf468486c4abb602404c20",
    "02edb7cab5a34f209b901f0ecd34d18a",
    "3653c30211db46baa890e0e1305c5d57",
)

def number(val):
    return val if type(val) in (int, float) and 0 <= val <= 1e12 and math.isfinite(val) else None

def clean_text(val, limit=300):
    return "".join(ch if ch.isprintable() else " " for ch in val[:limit]) if isinstance(val, str) else ""


def read_report(path):
    with path.open("rb") as file:
        raw = file.read(262145)
    if len(raw) > 262144:
        raise ValueError("Oversized report")
    return json.loads(raw)


def contract_checks(value):
    raw = value.get("checks")
    if not isinstance(raw, list):
        return []
    out = []
    for check in raw[:100]:
        if not isinstance(check, dict):
            continue
        ident = clean_text(check.get("id"), 80)
        method = clean_text(check.get("method"), 12)
        route = clean_text(check.get("path"), 200)
        # Only display the route, never query values, headers or bodies.
        route = route.split("?", 1)[0].split("#", 1)[0]
        if not route.startswith("/") or route.startswith("//"):
            route = "(route unavailable)"
        verdict = check.get("verdict")
        if not isinstance(verdict, str) or verdict not in VERDICTS | {"not_run"}:
            verdict = "unknown"
        out.append({"id": ident or "(unlabelled)", "method": method, "path": route,
                    "verdict": verdict, "detail": clean_text(check.get("detail")),
                    "duration_ms": number(check.get("duration_ms"))})
    return out

def report(path, value=None):
    if value is None:
        value = read_report(path)
    modified = path.stat().st_mtime
    if not isinstance(value, dict) or value.get("schema_version") != 1 or value.get("run_id") != path.stem:
        return None
    verdict = value.get("verdict")
    verdict = verdict if isinstance(verdict, str) and verdict in VERDICTS else "unknown"
    metrics = value.get("measured")
    smoke = value.get("smoke")
    smoke = smoke if isinstance(smoke, dict) else {}
    reference = number(value.get("reference_p95_ms"))
    explanation = None
    if verdict in VERDICTS:
        from explain import evidence
        _, explanation = evidence(value)
    from regression import context as compatibility_context, load_p95, timestamp
    context = compatibility_context(value)
    comparison_key = hashlib.sha256(context.encode()).hexdigest() if context else None
    project_context = value.get("project_context_sha256")
    if isinstance(project_context, str) and re.fullmatch(r"[0-9a-f]{64}", project_context):
        display_context = project_context
    else:
        display_context = comparison_key
    project = clean_text(value.get("project"), 80) or "Demo fixture"
    checks = contract_checks(value)
    keys = ("p95_ms", "attempted", "completed", "errors", "timeouts", "dropped", "requests_per_second")
    load = value.get("load")
    load_status = load.get("verdict") if isinstance(load, dict) else None
    if not isinstance(load_status, str) or load_status not in VERDICTS | {"not_run"}:
        load_status = verdict if isinstance(metrics, dict) or "baseline_runs" in value else "not_run"
    recorded = datetime.fromtimestamp(modified, timezone.utc)
    if isinstance(value.get("recorded_at"), str):
        try:
            parsed = datetime.fromisoformat(value["recorded_at"])
            if parsed.tzinfo:
                recorded = parsed.astimezone(timezone.utc)
        except ValueError:
            pass
    return {
        "id": path.stem,
        "time": recorded.isoformat(),
        "generation": number(value.get("generation")),
        "verdict": verdict,
        "superseded": value.get("superseded") is True,
        "mode": ("Project load" if load_status != "not_run" else "Contracts") if value.get("project") else ("Load" if load_status != "not_run" else "Smoke"),
        "project": project,
        "checks": checks,
        "context_key": display_context,
        "comparison_key": comparison_key if timestamp(value) is not None and load_p95(value) is not None else None,
        "load": load_status,
        "budget": number(value.get("p95_budget_ms")),
        "source": clean_text(value.get("source_sha256"), 12),
        "smoke": clean_text(smoke.get("verdict"), 24),
        "smoke_detail": clean_text(smoke.get("detail")),
        "detail": clean_text(value.get("detail")),
        "measured": {key: number(metrics.get(key)) for key in keys} if isinstance(metrics, dict) else {},
        "reference_p95_ms": reference,
        "explanation": explanation,
    }

def reports(folder):
    rows = []
    unreadable = 0
    raw_rows = {}
    try:
        candidates = [
            (p.stat().st_mtime, p) for p in folder.glob("*.json")
            if ID.fullmatch(p.stem) and p.is_file() and not p.is_symlink()
        ]
    except OSError:
        candidates = []
        unreadable += 1
    for _, p in sorted(candidates, reverse=True)[:200]:
        try:
            raw = read_report(p)
            row = report(p, raw)
            if row is not None:
                rows.append(row)
                raw_rows[p.stem] = raw
            else:
                unreadable += 1
        except (OSError, ValueError, KeyError, TypeError):
            unreadable += 1
    from regression import compare_history
    for row in rows:
        comparison = compare_history(raw_rows[row["id"]], raw_rows.values())
        row["comparison"] = {
            "state": comparison["state"], "reason": comparison["reason"],
            "reference_run_id": comparison["reference_run_id"],
            "checks_changed": comparison["checks_changed"],
            "latency_changes": comparison["latency_changes"],
            "warnings": comparison["warnings"],
        }
    rows.sort(key=lambda row: row["time"], reverse=True)
    available = {r["id"]: r for r in rows}
    for ident in CASE_FILES:
        if ident not in available:
            p = folder / (ident + ".json")
            if p.is_file() and not p.is_symlink():
                try:
                    entry = report(p)
                    if entry is not None:
                        available[ident] = entry
                except (OSError, ValueError, KeyError, TypeError):
                    pass
    return {"runs": rows, "demo": [available[i] for i in CASE_FILES if i in available], "unreadable": unreadable}

class Dashboard(BaseHTTPRequestHandler):
    def payload(self, data, kind, code=200):
        self.send_response(code)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Content-Security-Policy",
                         "default-src 'none'; script-src 'self'; style-src 'self'; "
                         "connect-src 'self'; img-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'")
        self.end_headers()
        try:
            self.wfile.write(data)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def do_GET(self):
        port = self.server.server_port
        if self.headers.get("Host") not in (f"127.0.0.1:{port}", f"localhost:{port}"):
            return self.payload(b"Loopback host required.", "text/plain", 400)
        if self.path == "/api/runs":
            data = json.dumps(reports(self.server.report_folder), allow_nan=False).encode()
            return self.payload(data, "application/json; charset=utf-8")
        if self.path == "/favicon.ico":
            return self.payload(b"", "image/x-icon", 204)
        if self.path not in ASSETS:
            return self.payload(b"Not found.", "text/plain", 404)
        name, kind = ASSETS[self.path]
        return self.payload((ROOT / name).read_bytes(), kind)

    def log_message(self, fmt, *args):
        pass

def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--reports", type=Path, default=ROOT / "reports")
    args = parser.parse_args(argv)
    try:
        with ThreadingHTTPServer(("127.0.0.1", args.port), Dashboard) as server:
            server.report_folder = args.reports.resolve()
            print(f"Runwake dashboard: http://127.0.0.1:{server.server_port}", flush=True)
            server.serve_forever()
    except KeyboardInterrupt:
        pass
    except OSError as exc:
        parser.exit(1, f"Could not start dashboard: {exc}\n")

if __name__ == "__main__":
    main()
