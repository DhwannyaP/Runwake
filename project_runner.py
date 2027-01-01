"""Explicitly trusted, bounded local ASGI project checks. Not a sandbox."""
from datetime import datetime, timezone
import hashlib
import httpx
import json
from pathlib import Path, PurePosixPath
import re
import stat
import subprocess
import sys
import tempfile
import time
import tomllib
import uuid

ROOT = Path(__file__).resolve().parent
MAX_FILES = 64
MAX_FILE_BYTES = 256 * 1024
MAX_SOURCE_BYTES = 2 * 1024 * 1024
MAX_RESPONSE_BYTES = 128 * 1024
NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,47}")
ENTRY = re.compile(r"[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*:[A-Za-z_]\w*", re.ASCII)
PATH = re.compile(r"/(?:[A-Za-z0-9_.~-]+/)*[A-Za-z0-9_.~-]*")
METHODS = {"GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS"}

def _bounded_int(value, low, high, label):
    if type(value) is not int or not low <= value <= high:
        raise ValueError(f"Invalid {label}")
    return value

def _route(value):
    if not isinstance(value, str) or len(value) > 200 or not PATH.fullmatch(value) or any(p in (".", "..") for p in value.split("/")):
        raise ValueError("Invalid path: use literal loopback URL paths without query, fragments, or dot segments")
    return value

def _file(value):
    if not isinstance(value, str) or len(value) > 160 or "\\" in value:
        raise ValueError("Invalid source filename")
    parts = value.split("/")
    if not all(re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_.-]{0,79}", p) and not p.endswith(".") for p in parts):
        raise ValueError("Invalid source filename")
    if PurePosixPath(value).suffix.lower() not in {".py", ".json"}:
        raise ValueError("Sources must be explicitly listed Python or JSON files")
    if any(p.lower().split(".")[0] in {"con", "prn", "aux", "nul", *(f"com{i}" for i in range(1,10)), *(f"lpt{i}" for i in range(1,10))} for p in parts):
        raise ValueError("Reserved filename")
    return value

def _no_links(root, parts):
    cur = root
    for part in parts:
        cur = cur / part
        info = cur.lstat()
        if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & 0x400:
            raise ValueError("Source symlink or junction rejected")
    if not cur.resolve().is_relative_to(root):
        raise ValueError("Source outside project")
    if not cur.is_file():
        raise ValueError("Source must be a regular file")
    return cur

def _json(value, label):
    try:
        raw = json.dumps(value, allow_nan=False).encode("utf-8")
    except (TypeError, ValueError, OverflowError) as exc:
        raise ValueError(f"Invalid {label} JSON value") from exc
    if len(raw) > 8192:
        raise ValueError(f"{label} exceeds 8 KiB")
    return json.loads(raw)

def load_manifest(path):
    path = Path(path).absolute()
    for parent in (path, *path.parents):
        info = parent.lstat()
        if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & 0x400:
            raise ValueError("Manifest symlink or junction rejected")
    path = path.resolve()
    with path.open("rb") as f:
        raw = f.read(65537)
    if len(raw) > 65536:
        raise ValueError("Manifest exceeds 64 KiB")
    value = tomllib.loads(raw.decode("utf-8"))
    required = {"name", "entrypoint", "files", "port", "readiness", "checks"}
    if not required <= set(value) or set(value) - required - {"startup_timeout"}:
        raise ValueError("Missing or unknown project manifest setting")
    name, entry = value["name"], value["entrypoint"]
    if not isinstance(name, str) or not NAME.fullmatch(name):
        raise ValueError("Invalid project name")
    if not isinstance(entry, str) or len(entry) > 120 or not ENTRY.fullmatch(entry):
        raise ValueError("Invalid ASGI entrypoint: use module:attribute")
    if not isinstance(value["files"], list) or not 1 <= len(value["files"]) <= MAX_FILES:
        raise ValueError("Manifest must list 1-64 source files")
    files = tuple(_file(f) for f in value["files"])
    if len({f.casefold() for f in files}) != len(files):
        raise ValueError("Duplicate source file")
    prefixes = {}
    for source_name in files:
        parts = source_name.split("/")
        for i in range(1, len(parts)+1):
            prefix = "/".join(parts[:i])
            if prefix.casefold() in prefixes and prefixes[prefix.casefold()] != prefix:
                raise ValueError("Ambiguous case-insensitive source path")
            prefixes[prefix.casefold()] = prefix
    module = entry.split(":")[0].replace(".", "/")
    if module + ".py" not in files and module + "/__init__.py" not in files:
        raise ValueError("Entrypoint module must be listed in files")
    port = _bounded_int(value["port"], 1024, 65535, "port")
    readiness = _route(value["readiness"])
    startup_timeout = _bounded_int(value.get("startup_timeout", 8), 1, 30, "startup_timeout")
    if not isinstance(value["checks"], list) or not 1 <= len(value["checks"]) <= 20:
        raise ValueError("Manifest must list 1-20 checks")
    checks = []
    seen = set()
    for c in value["checks"]:
        required = {"id", "method", "path", "status"}
        if not isinstance(c, dict) or not required <= set(c) or set(c) - required - {"fields", "json", "timeout_ms"}:
            raise ValueError("Invalid check settings")
        ident = c["id"]
        if not isinstance(ident, str) or not NAME.fullmatch(ident) or ident in seen:
            raise ValueError("Invalid or duplicate check ID")
        seen.add(ident)
        method = c["method"]
        if not isinstance(method, str) or method not in METHODS:
            raise ValueError("Invalid HTTP method")
        status = _bounded_int(c["status"], 100, 599, "status")
        fields = c.get("fields", {})
        if not isinstance(fields, dict) or len(fields) > 24 or any(not isinstance(k,str) or not NAME.fullmatch(k) for k in fields):
            raise ValueError("Fields must be a mapping of safe top-level JSON keys")
        check = dict(id=ident, method=method, path=_route(c["path"]), status=status, fields=_json(fields,"fields"),
                     timeout_ms=_bounded_int(c.get("timeout_ms",1000),100,5000,"timeout_ms"))
        if "json" in c:
            if method in {"GET","HEAD","OPTIONS"}:
                raise ValueError("JSON request bodies require a write method")
            check["json"] = _json(c["json"],"request")
        checks.append(check)
    return dict(root=path.parent, manifest=path, name=name, entrypoint=entry, files=files,
                port=port, readiness=readiness, startup_timeout=startup_timeout, checks=checks, manifest_sha256=hashlib.sha256(raw).hexdigest())

def snapshot(config):
    result = {}
    total = 0
    for name in config["files"]:
        p = _no_links(config["root"], name.split("/"))
        with p.open("rb") as f:
            data = f.read(MAX_FILE_BYTES + 1)
        total += len(data)
        if len(data) > MAX_FILE_BYTES or total > MAX_SOURCE_BYTES:
            raise ValueError("Source snapshot exceeds size limit")
        result[name] = data
    return result

def source_digest(source):
    h = hashlib.sha256()
    for name, data in sorted(source.items()):
        h.update(len(name.encode()).to_bytes(4,"big"))
        h.update(name.encode())
        h.update(len(data).to_bytes(8,"big"))
        h.update(data)
    return h.hexdigest()

def _context(config):
    data = {k:config[k] for k in ("name","entrypoint","files","port","readiness","startup_timeout","checks")}
    # Do not publish a reversible digest of low-entropy secret values.
    data["checks"] = [{**{k:c[k] for k in ("id","method","path","status","timeout_ms")},
                       "fields":sorted(c["fields"]), "has_json":"json" in c} for c in config["checks"]]
    return hashlib.sha256(json.dumps(data,sort_keys=True).encode()).hexdigest()

def _typed_equal(a,b):
    if type(a) is not type(b):
        return False
    if isinstance(a,dict):
        return a.keys() == b.keys() and all(_typed_equal(a[k], v) for k,v in b.items())
    if isinstance(a,list):
        return len(a)==len(b) and all(_typed_equal(x,y) for x,y in zip(a,b))
    return a == b

def _unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("Duplicate JSON object key")
        result[key] = value
    return result


def _reject_constant(_):
    raise ValueError("Nonstandard JSON numeric constant")


def _one(client, check):
    start = time.perf_counter()
    verdict, detail = "failure", "Contract failed"
    completed = timed_out = False
    try:
        kwargs = {"json":check["json"]} if "json" in check else {}
        timeout = check["timeout_ms"] / 1000
        deadline = start + timeout
        with client.stream(check["method"],check["path"], timeout=timeout, **kwargs) as r:
            if r.status_code != check["status"]:
                completed = True
                detail = f"Expected HTTP {check['status']}, observed {r.status_code}"
            elif not check["fields"]:
                completed = True
                verdict, detail = "pass", f"HTTP {r.status_code} matched"
            else:
                data = bytearray()
                for chunk in r.iter_raw():
                    if time.perf_counter() > deadline:
                        raise httpx.ReadTimeout("deadline")
                    data.extend(chunk)
                    if len(data)>MAX_RESPONSE_BYTES:
                        break
                if len(data)>MAX_RESPONSE_BYTES:
                    verdict, detail = "inconclusive", "Response exceeds 128 KiB inspection limit"
                else:
                    completed = True
                    try:
                        body = json.loads(data, object_pairs_hook=_unique_object,
                                          parse_constant=_reject_constant)
                        mismatch = [k for k,v in check["fields"].items() if not isinstance(body,dict) or k not in body or not _typed_equal(body[k],v)]
                    except RecursionError:
                        verdict, detail = "inconclusive", "Response JSON is too deeply nested to inspect"
                    except (ValueError, UnicodeError):
                        detail = "Response is invalid or ambiguous JSON"
                    else:
                        if mismatch:
                            detail = f"Expected typed JSON fields did not match ({len(mismatch)} of {len(check['fields'])})"
                        else:
                            verdict, detail = "pass", f"HTTP {r.status_code} and {len(check['fields'])} typed JSON field(s) matched"
    except httpx.TimeoutException:
        timed_out = True
        detail = "Request timed out"
    except (httpx.HTTPError, OSError, ValueError):
        detail = "Request transport or response error"
    if time.perf_counter() - start > check["timeout_ms"]/1000 and verdict=="pass":
        verdict, detail = "failure", "Request exceeded check timeout"
        timed_out = True
    return dict(id=check["id"],method=check["method"],path=check["path"],verdict=verdict,detail=detail,
                duration_ms=round((time.perf_counter()-start)*1000,2),completed=completed,timed_out=timed_out)

def check_project(config, source=None, generation=1, extra=None):
    report = dict(schema_version=1,run_id=uuid.uuid4().hex,generation=generation,
                  project=config["name"],project_context_sha256=_context(config), checks=[],
                  source_sha256="",load={"verdict":"not_run"},smoke={"verdict":"not_run"},
                  verdict="infrastructure",detail="Snapshot could not be read")
    try:
        if source is None:
            source = snapshot(config)
        if set(source) != set(config["files"]) or any(type(v) is not bytes or len(v)>MAX_FILE_BYTES for v in source.values()) or sum(map(len,source.values()))>MAX_SOURCE_BYTES:
            raise ValueError("Invalid snapshot")
        report["source_sha256"] = source_digest(source)
        with tempfile.TemporaryDirectory(prefix="runwake-project-") as folder:
            root = Path(folder)
            for name,data in source.items():
                p = root.joinpath(*name.split("/"))
                p.parent.mkdir(parents=True,exist_ok=True)
                p.write_bytes(data)
            proc = subprocess.Popen([sys.executable,"-I",str(ROOT/"serve.py"),folder,str(config["port"]),config["entrypoint"]],
                                    cwd=folder,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
            try:
                with httpx.Client(base_url=f"http://127.0.0.1:{config['port']}",trust_env=False,follow_redirects=False,timeout=0.5,headers={"Accept-Encoding":"identity"}) as client:
                    deadline = time.monotonic()+config["startup_timeout"]
                    while time.monotonic()<deadline:
                        if proc.poll() is not None:
                            report["detail"] = "port conflict" if proc.returncode==42 else "Project startup failed"
                            return report
                        if (root/"bound").exists():
                            try:
                                with client.stream("GET",config["readiness"]) as ready:
                                    if 200<=ready.status_code<300:
                                        break
                            except httpx.HTTPError:
                                pass
                        time.sleep(0.05)
                    else:
                        report["detail"]="Project readiness timeout"
                        return report
                    for check in config["checks"]:
                        report["checks"].append(_one(client,check))
                    counts = {v:sum(c["verdict"]==v for c in report["checks"]) for v in ("pass","failure","inconclusive")}
                    verdict = "failure" if counts["failure"] else "inconclusive" if counts["inconclusive"] else "pass"
                    detail = f"{counts['pass']}/{len(config['checks'])} contracts passed; {counts['failure']} failed; {counts['inconclusive']} inconclusive"
                    report.update(verdict=verdict,detail=detail,smoke={"verdict":verdict,"detail":detail})
                    if extra is not None and verdict == "pass":
                        report["load"]["verdict"] = "infrastructure"
                        verdict, detail = extra(client, config, report)
                        report["load"]["verdict"] = verdict
                        report.update(verdict=verdict, detail=detail)
            finally:
                if proc.poll() is None:
                    proc.terminate()
                try:
                    proc.wait(3)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait()
    except (OSError,RuntimeError,ValueError,httpx.HTTPError):
        report.update(verdict="infrastructure",detail="Project snapshot, process, or transport could not be verified")
    return report
