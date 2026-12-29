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
