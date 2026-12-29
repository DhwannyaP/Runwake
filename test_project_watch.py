"""Deterministic scheduler and live filesystem burst regression tests."""
import hashlib
from pathlib import Path
from tempfile import TemporaryDirectory
import threading
import time
import unittest

from project_watch import LatestScheduler, Observation, supervise


def obs(key):
    return Observation(key, {"app.py": key.encode()})


class LatestTests(unittest.TestCase):
    def test_debounce_and_duplicate_content(self):
        s = LatestScheduler(.25)
        s.update(obs("A"), 0)
        self.assertIsNone(s.ready(.2))
        s.update(obs("A"), .2)
        self.assertEqual(s.ready(.25), (1, obs("A")))
        s.update(obs("A"), 8)
        self.assertIsNone(s.ready(9))
        self.assertFalse(s.superseded(1))

    def test_burst_supersedes_running_generation(self):
        s = LatestScheduler(.25)
        s.update(obs("A"), 0)
        self.assertEqual(s.ready(.3)[0], 1)
        for i in range(12):
            s.update(obs(str(i)), 1 + i / 100)
        self.assertTrue(s.superseded(1))
        self.assertIsNone(s.ready(1.2))
        self.assertEqual(s.ready(1.5)[1], obs("11"))
        self.assertIsNone(s.ready(2))

    def test_deleted_restored_identical_content_is_new_generation(self):
        s = LatestScheduler(0)
        s.update(obs("A"), 0)
        s.ready(0)
        s.update(Observation("unavailable", None), 1)
        self.assertTrue(s.superseded(1))
        self.assertIsNone(s.ready(1)[1].source)
        s.update(obs("A"), 2)
        self.assertEqual(s.ready(2), (3, obs("A")))

    def test_actual_file_burst_and_restore(self):
        # Real two-file snapshots, injected deterministic runner; no arbitrary project execution.
        with TemporaryDirectory() as d:
            root = Path(d)
            manifest = root / "runwake.toml"
            manifest.write_bytes(b"stable manifest")
            (root / "app.py").write_bytes(b"A")
            data = root / "data.py"
            data.write_bytes(b"0")
            cfg = {"name": "demo", "manifest": manifest, "files": ("app.py", "data.py")}
            started = threading.Event()
            release = threading.Event()
            finished = threading.Event()
            done = threading.Event()
            reports = []
            active = []
            peaks = []
            seen = []
            outcome = []
            def snapshot(c):
                return {n: (root / n).read_bytes() for n in c["files"]}
            def digest(s):
                return hashlib.sha256(repr(sorted(s.items())).encode()).hexdigest()
            def runner(c, s, generation):
                active.append(generation)
                peaks.append(len(active))
                try:
                    seen.append(s["data.py"])
                    if len(seen) == 1:
                        started.set()
                        release.wait(3)
                    return {"generation": generation, "verdict": "pass"}
                finally:
                    active.remove(generation)
            def render(row):
                reports.append(row)
                finished.set()
            def wait_for(predicate, timeout=3):
                start = time.monotonic()
                while time.monotonic() - start < timeout:
                    if predicate():
                        return
                    time.sleep(.01)
                self.fail("timed out waiting for watcher")
            def worker():
                outcome.append(supervise(cfg, snapshot=snapshot, digest=digest, runner=runner,
                                         render=render, debounce_seconds=.08, poll_seconds=.015,
                                         stop=done, max_seconds=8))
            thread = threading.Thread(target=worker)
            thread.start()
            try:
                self.assertTrue(started.wait(3))
                for i in range(1, 13):
                    data.write_bytes(str(i).encode())
                    time.sleep(.02)
                # Old invocation is still active: writes collapse to latest one.
                release.set()
                wait_for(lambda: len(reports) >= 2)
                self.assertEqual(seen, [b"0", b"12"])
                self.assertTrue(reports[0]["superseded"])
                self.assertFalse(reports[1]["superseded"])
                self.assertEqual(max(peaks), 1)
                (root / "ignored.txt").write_text("not watched")
                data.write_bytes(b"12")
                time.sleep(.2)
                self.assertEqual(len(reports), 2)
                data.unlink()
                wait_for(lambda: len(reports) >= 3)
                self.assertEqual(reports[-1]["verdict"], "infrastructure")
                data.write_bytes(b"12")
                wait_for(lambda: len(reports) >= 4)
                self.assertEqual(seen, [b"0", b"12", b"12"])
                self.assertFalse(reports[-1]["superseded"])
                manifest.write_bytes(b"changed")
                thread.join(3)
                self.assertFalse(thread.is_alive())
                self.assertEqual(outcome, [3])
                self.assertIn("Manifest changed", reports[-1]["detail"])
            finally:
                release.set()
                done.set()
                thread.join(3)


if __name__ == "__main__":
    unittest.main()
