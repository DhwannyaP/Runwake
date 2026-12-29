import threading
from trigger import coordinate


def test_burst_during_run(tmp_path):
    path = tmp_path / "demo.py"
    path.write_bytes(b"first")
    release = threading.Event()
    started = threading.Event()
    reports = []
    seen = []

    def runner(config, data, generation):
        seen.append(data)
        started.set()
        assert release.wait(3)
        return {"generation": generation}

    def events():
        assert started.wait(3)
        for n in range(20):
            path.write_bytes(str(n).encode())
            yield {"save"}
        release.set()
        for _ in range(300):
            threading.Event().wait(0.01)
            yield set()
            if len(reports) == 2:
                return

    coordinate({}, path, events(), runner, reports.append)
    assert seen == [b"first", b"19"]
    assert reports == [{"generation": 1, "superseded": True}, {"generation": 21, "superseded": False}]
