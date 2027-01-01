# Build status

Verified December 29, 2026 on Windows (Python 3.12.14) and Linux (Python 3.12.16). The same pre-publication source ZIP was tested independently on Linux. This repository is a sanitized source checkout with portable launchers and documentation; it intentionally excludes private QA histories, caches and machine-specific paths.

## Automated and live results

- Windows: 65 tests passed in 20.87 seconds; dependency check passed.
- Linux: 65 tests passed in 10.22 seconds using an isolated environment and pinned dependencies.
- Eight-stage live inventory demo passed on both platforms, including distinct functional and startup failures, restored snapshot identity, successful contracts even while concurrency was slow, and load recovery.

| Stage | Windows | Linux |
|---|---:|---:|
| Functional baseline | 4/4 | 4/4 |
| Pricing regression | 3/4 | 3/4 |
| Startup failure | exit 3 | exit 3 |
| Restored | 4/4 | 4/4 |
| Load baseline p95 | 13.52 ms | 70.94 ms |
| Slow contracts | 4/4 | 4/4 |
| Concurrent slowdown p95 | 578.98 ms | 603.01 ms |
| Recovery p95 | 14.02 ms | 63.32 ms |

All three load stages per platform completed 24 attempted requests at concurrency 4: no errors, timeouts or dropped requests. The absolute budget was 300 ms. Both verified slow runs crossed it while the ordinary contracts passed. These are local measurements and may vary with the machine and workload. Owned listeners were released after the demonstration.

## Operational verification

- Windows CLI watch: two declared files; 12 rapid saves collapsed into one additional run. A manifest edit stopped supervision with an infrastructure verdict. Correct project labels verified, owned port released.
- Windows browser acceptance: live ledger, mismatch/search, separate historical replay, recovery and desktop/mobile layout (390 px); temporary profile cleaned up. A subsequent load badge adjustment was HTTP/JS checked, not separately browser-retested.
- Dashboard tests and JavaScript syntax check passed; legacy smoke also passed.
- Historical compatible k6 report comparison tested; no causal claims or live GGUF inference.

## Evidence in this checkout

The four archived original Windows single-file demo runs under `reports/` support the dashboard's recorded replay. Its previously measured p95 was 100.0 ms baseline, 456.3 ms slowdown (above 180 ms budget), and 102.8 ms recovery. Those are older observations and not the generic project results in the table above.

Fresh eight-stage acceptance reports were preserved separately outside the sanitized repository, including the Linux verification pack. Reproduce new evidence locally via `python -B demo_project.py --load`. Fresh reports remain untracked.

## Remaining validation

The [initial hosted GitHub Actions run](https://github.com/DhwannyaP/Runwake/actions/runs/52479523920) passed on Windows and Ubuntu on December 29, 2026 (tests, smoke, example check and four-stage functional demo; not the eight-stage load demo). macOS, other real user projects, production-scale workloads and live optional local-model inference remain unverified. Full legacy k6 workload was not rerun in this revision. Runwake is an evidence-based project prototype, not a sandbox, production service, universal simulator, automatic code repair system or security scanner.

The archived replay reports retain measured values and run IDs; their original machine identity hash has been redacted for repository distribution. They are not a live baseline.

## December 30 maintenance

- Dashboard CLI now accepts a separate loopback port; 69 tests passed on Windows (including four new port-option cases). Legacy smoke, the inventory project check and the four-stage functional demo passed.
- Aftertone on 8765 and Runwake on 8767 ran concurrently and answered health/report queries; both listeners were released.
- The workflow now pins checkout and setup-python to verified v7 commit SHAs. Hosted verification of this maintenance change is tracked on the Actions page.

## December 31 maintenance

- Shared bounded JSON reader rejects oversized and excessively nested report files instead of taking down the dashboard. Invalid UTC timestamps do not become comparison evidence, and non-finite relative p95 changes are explicitly unavailable.
- Added five regression tests covering malformed report input, extreme timestamps/metrics and real dashboard HTTP/CLI behavior. Pinned Python 3.12 suite: 74 passed on Linux (11.02s) and Windows (12.73s); legacy smoke, inventory check and four-stage functional demo passed on Windows.
- These are local report-processing reliability checks, not an expansion of workload or security guarantees.

## January 1 maintenance

- Reproduced false passes when a project response contained contradictory duplicate JSON keys or nonstandard NaN values. Reproduced an excessively nested response that was reported as infrastructure failure. Typed-field checks now fail ambiguous or invalid JSON and report excessive nesting as inconclusive, while later checks continue.
- Six added live regression cases; Linux Python 3.12 suite: 80 passed in 14.30s. CLI duplicate-key and NaN fixtures exit 1, excessive nesting exits 2, and valid nested JSON exits 0. Legacy smoke, inventory project check, and four-stage functional demo passed.
- Windows Python 3.12.14 suite: 80 passed in 33.37s. Legacy smoke, inventory check, four-stage functional demo and duplicate-key/NaN/deep/valid CLI exit-code checks passed.
