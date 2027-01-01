import json
import socket
import pytest
import project_runner as pr
APP = """from fastapi import FastAPI
from logic import units
app=FastAPI()
@app.get('/health')
def health(): return {}
@app.get('/quote')
def quote(): return {'units': units(), 'token': 'SECRET_RESPONSE'}
@app.post('/quote')
def post(body: dict): return {'units':body['count']}
"""
TOML = """name="inventory"
entrypoint="app:app"
files=["app.py","logic.py"]
port={port}
readiness="/health"
[[checks]]
id="quote"
method="GET"
path="/quote"
status=200
fields={{units=7}}
[[checks]]
id="post"
method="POST"
path="/quote"
status=200
json={{count=3}}
fields={{units=3}}
"""
def fixture(tmp_path, port=None):
    if port is None:
        with socket.socket() as s:
            s.bind(("127.0.0.1",0))
            port=s.getsockname()[1]
    (tmp_path/"app.py").write_text(APP,encoding="utf8")
    (tmp_path/"logic.py").write_text("def units(): return 7\n",encoding="utf8")
    path=tmp_path/"project.toml"
    path.write_text(TOML.format(port=port),encoding="utf8")
    return path

def test_real_multifile_snapshot_pass_failure_recovery(tmp_path):
    conf=pr.load_manifest(fixture(tmp_path))
    first=pr.snapshot(conf)
    report=pr.check_project(conf,first)
    assert report["verdict"]=="pass", report
    assert report["project"]=="inventory"
    assert len(report["checks"])==2
    assert "SECRET_RESPONSE" not in json.dumps(report)
    assert all(c["completed"] and not c["timed_out"] for c in report["checks"])
    (tmp_path/"logic.py").write_text("def units(): return True\n",encoding="utf8")
    second=pr.snapshot(conf)
    failed=pr.check_project(conf,second,2)
    assert failed["verdict"]=="failure", failed
    assert failed["checks"][0]["verdict"]=="failure"
    assert failed["source_sha256"]!=report["source_sha256"]
    assert pr.check_project(conf,first,3)["verdict"]=="pass"
    with socket.socket() as probe:
        if not hasattr(socket,"SO_EXCLUSIVEADDRUSE"):
            probe.setsockopt(socket.SOL_SOCKET,socket.SO_REUSEADDR,1)
        probe.bind(("127.0.0.1",conf["port"]))

def test_port_conflict(tmp_path):
    with socket.socket() as owner:
        owner.bind(("127.0.0.1",0))
        owner.listen()
        report=pr.check_project(pr.load_manifest(fixture(tmp_path,owner.getsockname()[1])))
        assert (report["verdict"],report["detail"])==("infrastructure","port conflict")
        assert owner.getsockname()[1]>0

@pytest.mark.parametrize("route",["//example.com","https://example.com","/a/../b","/a?token=secret","/a%2f","/a#frag"])
def test_bad_route(tmp_path,route):
    path=fixture(tmp_path)
    path.write_text(path.read_text().replace('path="/quote"',f'path="{route}"',1))
    with pytest.raises(ValueError):
        pr.load_manifest(path)

@pytest.mark.parametrize("name",["../evil.py","/evil.py","app.py","APP.py","folder./logic.py","NUL.py"])
def test_bad_file(tmp_path,name):
    path=fixture(tmp_path)
    path.write_text(path.read_text().replace('"logic.py"',f'"{name}"'))
    with pytest.raises(ValueError):
        pr.load_manifest(path)

def test_snapshot_limit(tmp_path):
    conf=pr.load_manifest(fixture(tmp_path))
    (tmp_path/"logic.py").write_bytes(b"x"*(pr.MAX_FILE_BYTES+1))
    with pytest.raises(ValueError):
        pr.snapshot(conf)

def test_typed_equality():
    assert pr._typed_equal({"a":[1,True]}, {"a":[1,True]})
    assert not pr._typed_equal({"a":[1,True]}, {"a":[True,1]})
    assert not pr._typed_equal(1,1.0)


@pytest.mark.parametrize(("body", "verdict", "detail"), [
    (b'{"units":99,"units":7}', "failure", "invalid or ambiguous"),
    (b'{"units":7,"other":{"duplicate":1,"duplicate":2}}', "failure", "invalid or ambiguous"),
    (b'{"units":7,"other":NaN}', "failure", "invalid or ambiguous"),
    (b'{"units":7,"other":Infinity}', "failure", "invalid or ambiguous"),
    (b'{"units":7,"other":'+b'['*10000+b'0'+b']'*10000+b'}',
     "inconclusive", "too deeply nested"),
    (b'{"units":7,"other":{"legitimate":[true,null,5]}}', "pass", "typed JSON"),
])
def test_live_strict_response_json(tmp_path, body, verdict, detail):
    conf = pr.load_manifest(fixture(tmp_path))
    app = tmp_path / "app.py"
    app.write_text(APP.replace("from fastapi import FastAPI", "from fastapi import FastAPI, Response")
                   .replace("return {'units': units(), 'token': 'SECRET_RESPONSE'}",
                            f"return Response({body!r}, media_type='application/json')"),
                   encoding="utf8")
    report = pr.check_project(conf)
    assert report["verdict"] == verdict, report
    first, second = report["checks"]
    assert first["verdict"] == verdict and first["completed"]
    assert detail in first["detail"]
    assert second["verdict"] == "pass"
    assert "duplicate" not in json.dumps(report)
