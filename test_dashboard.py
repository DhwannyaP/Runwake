import json
from http.server import ThreadingHTTPServer
from threading import Thread

import httpx
import pytest

from dashboard import Dashboard, reports


@pytest.mark.parametrize(("fields", "expected"), [
    ({"smoke": {"verdict": "failure"}}, "not_run"),
    ({"measured": {"p95_ms": 210}}, "failure"),
    ({"baseline_runs": [], "verdict": "infrastructure"}, "infrastructure"),
    ({"load": {"verdict": "inconclusive"}}, "inconclusive"),
])
def test_report_history(tmp_path, fields, expected):
    ident = "a" * 32
    stamp = "2026-01-01T17:45:00+00:00"
    data = dict(schema_version=1, run_id=ident, verdict="failure", recorded_at=stamp)
    (tmp_path / (ident + ".json")).write_text(json.dumps(data | fields))
    (tmp_path / ("b"*32 + ".json")).write_text("{")
    (tmp_path / "in-progress.tmp").write_text("{")
    feed = reports(tmp_path)
    row, = feed["runs"]
    assert (row["load"], row["time"], feed["unreadable"]) == (expected, stamp, 1)


def test_dashboard_routes(tmp_path):
    with ThreadingHTTPServer(("127.0.0.1", 0), Dashboard) as server:
        server.report_folder = tmp_path
        thread = Thread(target=server.serve_forever)
        thread.start()
        try:
            with httpx.Client(base_url=f"http://127.0.0.1:{server.server_port}", trust_env=False) as client:
                assert client.get("/api/runs").json() == {"runs": [], "demo": [], "unreadable": 0}
                for url in ("/", "/dashboard.css", "/dashboard.js"):
                    assert client.get(url).status_code == 200
                assert client.get("/runwake.py").status_code == 404
                assert client.get("/", headers={"Host": "example.invalid"}).status_code == 400
                assert client.post("/api/runs").status_code == 501
        finally:
            server.shutdown()
            thread.join()



def test_contract_feed_allowlist(tmp_path):
    ident = "c" * 32
    data = dict(schema_version=1, run_id=ident, verdict="failure", project="inventory",
                project_context_sha256="a"*64, recorded_at="2026-01-01T17:45:00+00:00",
                checks=[dict(id="health", method="GET", path="/health?key=PRIVATE",
                             verdict="pass", detail="okay", duration_ms=4.5,
                             request_headers={"Authorization": "SECRET"},
                             response_body={"secret": "SECRET"}),
                        dict(id="quote", method="GET", path="/quote", verdict="failure",
                             detail="status mismatch", duration_ms=8.0)])
    (tmp_path / (ident + ".json")).write_text(json.dumps(data), encoding="utf8")
    row, = reports(tmp_path)["runs"]
    assert row["project"] == "inventory" and row["mode"] == "Contracts"
    assert row["checks"][0]["path"] == "/health"
    assert row["checks"][0]["duration_ms"] == 4.5
    assert row["checks"][1]["verdict"] == "failure"
    assert row["comparison_key"] is None
    assert row["comparison"]["state"] == "unavailable"
    assert row["explanation"]["observed_issue"] == "One or more HTTP contracts failed"
    assert "SECRET" not in json.dumps(row) and "PRIVATE" not in json.dumps(row)


def test_oversized_report_ignored(tmp_path):
    (tmp_path / ("d" * 32 + ".json")).write_bytes(b" " * 262145)
    assert reports(tmp_path)["unreadable"] == 1


def test_dashboard_cli_port():
    # Use an OS-assigned loopback port to avoid a race with other services.
    import queue
    import subprocess
    import sys
    from pathlib import Path

    root = Path(__file__).resolve().parent
    proc = subprocess.Popen(
        [sys.executable, "-B", str(root / "runwake.py"), "dashboard", "--port", "0"],
        cwd=root, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
        text=True,
    )
    lines = queue.Queue()
    reader = Thread(target=lambda: lines.put(proc.stdout.readline()), daemon=True)
    reader.start()
    try:
        line = lines.get(timeout=15).strip()
        assert line.startswith("Runwake dashboard: http://127.0.0.1:"), line
        url = line.split("Runwake dashboard: ", 1)[1]
        with httpx.Client(base_url=url, trust_env=False, timeout=3) as client:
            assert client.get("/").status_code == 200
            assert "runs" in client.get("/api/runs").json()
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=5)
        reader.join(timeout=5)
        proc.stdout.close()


@pytest.mark.parametrize("args", [("smoke", "8767"), ("dashboard", "-1"), ("dashboard", "65536")])
def test_dashboard_cli_rejects_invalid_port(args):
    import subprocess
    import sys
    from pathlib import Path

    root = Path(__file__).resolve().parent
    result = subprocess.run(
        [sys.executable, "-B", str(root / "runwake.py"), args[0], "--port", args[1]],
        cwd=root, capture_output=True, text=True, timeout=10,
    )
    assert result.returncode == 2
    assert "--port" in result.stderr


def test_dashboard_cli_malformed_reports_do_not_break_feed(tmp_path):
    import queue
    import subprocess
    import sys
    from pathlib import Path
    from test_regression import row, METRICS
    root = Path(__file__).resolve().parent
    # Deliberate extreme numbers, an unrepresentable timestamp, and a
    # size-bounded JSON file that exceeds the standard parser recursion depth.
    current = row("c",20,schema_version=1,measured=METRICS | {"p95_ms":1e12})
    prior = row("a",5,schema_version=1,measured=METRICS | {"p95_ms":5e-324})
    bad_stamp = row("b",15,schema_version=1,recorded_at="0001-01-01T00:00:00+01:00")
    for r in (current,prior,bad_stamp):
        (tmp_path/(r["run_id"]+".json")).write_text(json.dumps(r))
    (tmp_path/("d"*32+".json")).write_bytes(b"["*10000+b"0"+b"]"*10000)
    proc = subprocess.Popen(
        [sys.executable,"-B",str(root/"dashboard.py"),"--port","0","--reports",str(tmp_path)],
        stdout=subprocess.PIPE,stderr=subprocess.STDOUT,text=True,cwd=root,
    )
    lines = queue.Queue()
    reader = Thread(target=lambda: lines.put(proc.stdout.readline()),daemon=True)
    reader.start()
    try:
        line = lines.get(timeout=15).strip()
        assert line.startswith("Runwake dashboard: http://127.0.0.1:"),line
        url = line.split("Runwake dashboard: ",1)[1]
        with httpx.Client(base_url=url,trust_env=False,timeout=3) as client:
            response = client.get("/api/runs")
            assert response.status_code == 200
            feed = response.json()
            assert feed["unreadable"] == 1
            runs = {r["id"]:r for r in feed["runs"]}
            assert set(runs)=={current["run_id"],prior["run_id"],bad_stamp["run_id"]}
            assert runs[bad_stamp["run_id"]]["comparison_key"] is None
            assert runs[bad_stamp["run_id"]]["comparison"]["state"] == "unavailable"
            comp = runs[current["run_id"]]["comparison"]
            assert comp["reference_run_id"] == prior["run_id"]
            assert comp["latency_changes"] == []
            assert "finite numeric range" in comp["warnings"][0]
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=5)
        reader.join(timeout=5)
        proc.stdout.close()
