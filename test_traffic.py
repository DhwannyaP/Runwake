from runwake import config
from traffic import compare

def test_comparison():
    m = dict(attempted=120, completed=120, errors=0, timeouts=0, dropped=0, p95_ms=90)
    c = config()
    assert compare(m, c, 80)[0] == "pass"
    assert compare(m | {"p95_ms": 170}, c, 90)[0] == "failure"
    assert compare(m | {"p95_ms": 135}, c, 80)[0] == "pass"
    assert compare(m | {"p95_ms": 350}, c)[0] == "failure"
    assert compare(m | {"dropped": 1}, c)[0] == "inconclusive"
    assert compare(m | {"errors": 1}, c, compatible=False)[0] == "failure"
    assert compare({}, c)[0] == "inconclusive"
    assert compare(m | {"errors": None}, c)[0] == "inconclusive"


def test_missing_runner_preserves_smoke(monkeypatch, tmp_path):
    import traffic
    from runwake import ROOT
    results = []
    monkeypatch.setattr(traffic.shutil, "which", lambda _: None)
    monkeypatch.setattr(traffic, "publish", results.append)
    fixture = tmp_path / "demo.py"
    good = (ROOT / "demo.py").read_bytes()
    fixture.write_bytes(good.replace(b'MODE = "good"', b'MODE = "wrong"'))
    assert traffic.execute("load", config(), fixture) == 1
    assert results[-1]["load"]["verdict"] == "not_run"
    fixture.write_bytes(good)
    assert traffic.execute("load", config(), fixture) == 3
    assert results[-1]["load"]["verdict"] == "infrastructure"
    assert results[-1]["smoke"]["verdict"] == "pass"
