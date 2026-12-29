import unittest
from unittest.mock import patch
import threading
import time
import httpx

from project_load import validate_load, _summarize, _verdict, measure


class LoadTests(unittest.TestCase):
    def setUp(self):
        self.c = {"port": 18771, "checks": [
            {"id": "quote", "method": "GET", "path": "/quote", "timeout_ms": 1000, "status": 200},
            {"id": "change", "method": "POST", "path": "/change", "timeout_ms": 1000, "status": 200},
        ]}

    def test_explicit_bounds(self):
        for args in [("change", 20, 4, 180), ("missing", 20, 4, 180),
                     ("quote", True, 1, 180), ("quote", 201, 4, 180),
                     ("quote", 2, 3, 180), ("quote", 20, 17, 180),
                     ("quote", 20, 2, 5001)]:
            with self.assertRaises(ValueError):
                validate_load(self.c, *args)
        self.assertEqual(validate_load(self.c, "quote", 20, 4, 180)["path"], "/quote")

    def test_p95_failure_and_small_sample(self):
        rows = [{"verdict": "pass", "duration_ms": k, "completed": True} for k in range(1, 21)]
        metrics = _summarize(rows, 20, 1)
        self.assertEqual(metrics["p95_ms"], 19)
        self.assertEqual(metrics["p50_ms"], 10.5)
        self.assertEqual(_verdict(metrics, 20, 19, rows)[0], "pass")
        self.assertEqual(_verdict(metrics, 20, 18, rows)[0], "failure")
        self.assertEqual(_verdict(_summarize(rows[:10], 10, 1), 10, 180, rows[:10])[0], "inconclusive")

    def test_failure_vs_inconclusive(self):
        rows = [{"verdict": "pass", "duration_ms": 10, "completed": True} for _ in range(20)]
        rows[0] = {"verdict": "failure", "completed": True, "duration_ms": 20}
        rows[1] = {"verdict": "failure", "timed_out": True, "completed": False}
        m = _summarize(rows, 20, 1)
        self.assertEqual((m["errors"], m["timeouts"], m["completed"]), (1, 1, 19))
        self.assertEqual(_verdict(m, 20, 180, rows)[0], "failure")
        invalid = [{"verdict": "inconclusive", "completed": False}] * 20
        self.assertEqual(_verdict(_summarize(invalid, 20, 1), 20, 180, invalid)[0], "inconclusive")

    def test_concurrency_and_load_guard(self):
        lock = threading.Lock()
        active = peak = calls = 0
        def run(client, check):
            nonlocal active, peak, calls
            with lock:
                active += 1
                peak = max(peak, active)
                calls += 1
            try:
                time.sleep(.015)
                return {"verdict": "pass", "duration_ms": 15, "completed": True}
            finally:
                with lock:
                    active -= 1
        report = {"load": {}}
        with patch("project_runner._one", side_effect=run):
            with httpx.Client(base_url="http://127.0.0.1:18771", trust_env=False, follow_redirects=False) as client:
                self.assertEqual(measure(client, self.c, report, "quote", 24, 4, 180)[0], "pass")
            for url in ("https://127.0.0.1:18771", "http://localhost:18771", "http://127.0.0.1:18772"):
                with httpx.Client(base_url=url, trust_env=False, follow_redirects=False) as client:
                    with self.assertRaises(ValueError):
                        measure(client, self.c, {"load": {}}, "quote", 20, 4, 180)
        self.assertEqual(calls, 24)
        self.assertGreater(peak, 1)
        self.assertLessEqual(peak, 4)
        self.assertEqual(report["measured"]["completed"], 24)
        self.assertEqual(report["load"]["workload"]["model"], "closed_loop_get_v1")


if __name__ == "__main__":
    unittest.main()
