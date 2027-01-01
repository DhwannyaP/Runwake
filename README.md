# Runwake

**Catch regressions while writing code, not after deployment.**

Runwake is a local-first regression supervisor for trusted Python ASGI applications. It captures a declared source snapshot, starts a fresh local service, exercises real HTTP contracts, and turns measured results into a live developer dashboard. A correct response and a fast response are different things: Runwake can catch both a wrong calculation and a concurrency-sensitive slowdown even when every functional check still passes.

> Runs locally, without an API key, cloud inference, or a hosted service. Python 3.11+ required; Python 3.12 tested on Windows and Linux.

## What it does

- **Project contracts:** check response status and exact typed top-level JSON fields across declared Python files.
- **Save supervision:** debounce rapid saves, run one generation at a time, preserve evidence, and label superseded runs instead of treating old results as current.
- **Bounded load:** explicitly exercise a declared GET endpoint with concurrent requests; compare measured p95 with an explicit budget.
- **Evidence console:** inspect individual checks, verdicts, latency, run history and the original recorded demonstration. No invented measurements or autonomous fixes.
- **Offline explanations:** derive warnings from actual report facts, with an optional local-model adapter that validates or falls back.

## Architecture

```mermaid
flowchart LR
    A[Explicit project manifest] --> B[Validate and capture snapshot]
    S[File save] --> W[Debounce and queue latest]
    W --> B
    B --> C[Owned loopback service]
    C --> D[Readiness check]
    D --> E[HTTP contracts]
    E -->|Passed; explicitly requested| F[Bounded concurrent GET load]
    E --> G[Cleanup and atomic report]
    F --> G
    G --> H[Read-only dashboard]
    G --> I[Evidence-based explanation]
```

The watcher captures a new snapshot only for declared sources. The runner checks real HTTP responses from a freshly started service and cleans up its owned listener. Every report carries a source digest, which identifies the bytes exercised but does not locate or prove a bug's cause.

## Quickstart

Clone the repository and enter its directory:

```bash
git clone https://github.com/DhwannyaP/Runwake.git
cd Runwake
```

### Windows (PowerShell)

Use Python 3.11 or newer. If installed via the Windows Python launcher:

```powershell
py -3.12 -m venv .venv
$p = (Resolve-Path .\.venv\Scripts\python.exe).Path
& $p -m pip install -r requirements.txt
& $p -m pip check
& $p -B -m pytest -q -p no:cacheprovider
```

If `py` is unavailable, use your Python 3.11+ executable instead. The optional double-click launchers look for `RUNWAKE_PYTHON`, the local `.venv`, or Python on PATH (in that order). They validate dependencies and never install automatically.

```powershell
.\Launch-Runwake.cmd --check
.\Run-Full-Demo.cmd --check
```

### Linux/macOS (Bash)

```bash
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python -m pip check
python -B -m pytest -q -p no:cacheprovider
```

Linux was tested; macOS commands are provided for portability but have not been verified there.

## Walkthrough: from working service to detected regression

**1. Start the console.** Keep the terminal open.

```bash
python -B runwake.py dashboard
```

Open [http://127.0.0.1:8765](http://127.0.0.1:8765). On Windows, double-click `Launch-Runwake.cmd` or use `& $p -B runwake.py dashboard`. Switch to the live runs view for new reports, or play the original recorded walkthrough to preview the interface. The archive is historical evidence, not fresh measurements.

If port 8765 is occupied, use `python -B runwake.py dashboard --port 8767` (or another free port) and open the printed loopback URL. Use `--port 0` to ask the OS for a free port. This changes only the dashboard listener, not the supervised service.

**2. Trigger the complete eight-stage demonstration.** In another terminal, activate the same environment (or use the full executable path).

```bash
python -B demo_project.py --load
```

Windows users can double-click `Run-Full-Demo.cmd`. The synthetic inventory project uses temporary copies; the example files remain unchanged. To pick a different free port, append `--port 18766`. Omitting `--load` runs the first four stages.

| Stage | Expected CLI result | What Runwake observes |
| :--- | :---: | :--- |
| Good snapshot | 0 | 4/4 contracts pass |
| Pricing change | 1 | Quote contract fails; 3/4 pass |
| Import/startup error | 3 | Infrastructure failure, not a contract mismatch |
| Restored source | 0 | 4/4 pass; original digest restored |
| Load baseline | 0 | p95 within 300 ms budget |
| Slow source, contracts | 0 | All 4 contracts still pass |
| Concurrent load | 1 | Measured p95 exceeds 300 ms |
| Load recovered | 0 | p95 returns within budget |

The script asserts every expected verdict and the source restoration digest. Its own exit is zero only when all requested outcomes are observed. A slow run is detected by measured latency, not by inspecting the name of a function or asking a model to guess.

## Connect your own trusted ASGI project

Use a small isolated development project with synthetic test data. Put a TOML manifest in its directory; paths are relative to that manifest. Declare **all** source inputs needed by the app and its readiness route. Here's an abbreviated, runnable example based on [the bundled inventory service](examples/inventory/scenario.toml):

```toml
name = "inventory"
entrypoint = "app:app"
files = ["app.py", "logic.py"]
port = 18762
readiness = "/ready"
startup_timeout = 8

[[checks]]
id = "stock"
method = "GET"
path = "/inventory/widget"
status = 200
fields = {sku = "widget", available = 7}

[[checks]]
id = "quote"
method = "POST"
path = "/quote"
status = 200
json = {sku = "widget", quantity = 2}
fields = {sku = "widget", quantity = 2, total_minor = 2500}
```

The full manifest also asserts intentional 409 and 404 responses, so correct error handling is not mistaken for a failed check.

### Check once, or watch saves

```bash
python -B runwake.py project-check --manifest examples/inventory/scenario.toml
python -B runwake.py project-watch --manifest examples/inventory/scenario.toml
```

For manual save testing, edit a **copy** of the example in a separate test directory and point watch at its manifest. Save a change, inspect the live console, restore it and save again. Rapid saves collapse into the latest pending generation. Results from outdated snapshots are marked superseded. A manifest change stops watch so you can inspect the new configuration and restart explicitly. Ctrl+C stops the watcher. Do not run overlapping checks on the same service port.

### Test concurrency deliberately

```bash
python -B runwake.py project-load \
  --manifest examples/inventory/scenario.toml \
  --check stock --requests 40 --concurrency 4 --p95-budget-ms 180
```

In PowerShell put the arguments on one line (or use PowerShell's backtick for continuation). Load is opt-in, not triggered by every save. Only a declared GET contract is eligible; failed functional checks suppress load.

The measurement allows 1–200 requests and 1–16 concurrent workers (not more than planned requests), with a 1–5,000 ms p95 budget. At least 20 valid completed requests are needed to pass the nearest-rank p95 gate. Incomplete evidence is not a pass. A local workload is not a production capacity forecast.

## Inspect evidence and explanations

Reports are JSON files under `reports/`, with run ID, timestamp, snapshot digest, generation, verdict and measured contract or workload details. In the dashboard, check the current verdict, expand individual contract results, and use filters to inspect failures and history. Only the four original replay reports are versioned; new local runs are ignored by Git.

```bash
python -B explain.py reports/<run-id>.json
python -B regression.py reports/<run-id>.json
```

Replace `<run-id>` with the ID printed by the CLI. Rule summaries derive facts directly from reports and need no model. Historical relative comparison requires compatible legacy k6 context; generic project digests deliberately omit expected/request values, so generic histories abstain on relative comparisons rather than claiming equivalence. The generic load gate uses the explicit absolute budget.

Optional experiment: if a trusted local GGUF model and `llama-cpp-python` are already installed, pass `--model /path/to/model.gguf` to the explanation CLI. Unsupported output falls back to the rule summary. Live model inference is not verified. Runwake does not train a model, claim causality, or repair code automatically.

| CLI code | Meaning |
| :---: | :--- |
| 0 | Selected checks passed |
| 1 | Observed functional/load failure |
| 2 | Insufficient or inconclusive evidence |
| 3 | Infrastructure or configuration error |
| 130 | Interrupted |

## Measured validation

The same pre-publication source release was tested independently on two platforms on December 29, 2026. Performance numbers are observed local results, not guarantees or cross-platform speed comparisons.

| Platform | Python | Automated tests | Baseline p95 | Slow p95 | Recovery p95 |
| :--- | :--- | :--- | ---: | ---: | ---: |
| Windows | 3.12.14 | 65 passed | 13.52 ms | **578.98 ms** | 14.02 ms |
| Linux | 3.12.16 | 65 passed | 70.94 ms | **603.01 ms** | 63.32 ms |

Each live eight-stage demo's three load runs completed 24/24 requests at concurrency 4, with zero errors, timeouts or drops. The 300 ms gate failed only at the synthetic slowdown. A Windows watch acceptance exercise collapsed 12 quick saves into one additional run, and a manifest change stopped supervision. An isolated browser verification tested the historical replay, live ledger, mismatch/search and narrow viewport layout. See [BUILD_STATUS.md](BUILD_STATUS.md) for scope and caveats.

The checked-in GitHub Actions workflow runs a Python 3.12 Windows/Linux matrix with tests, smoke, an example check and the four-stage functional demo. The [initial hosted workflow](https://github.com/DhwannyaP/Runwake/actions/runs/52479523920) passed both jobs on December 29, 2026; the optional load demo was executed manually on both platforms. [Current CI status](https://github.com/DhwannyaP/Runwake/actions). You can run these same commands locally before pushing.

## Project layout

```text
Runwake/
  runwake.py              CLI and original service runner
  project_runner.py       Manifest validation, snapshots, contracts
  project_watch.py        Debounced multi-file generations
  project_load.py         Bounded concurrent GET measurements
  serve.py                Owned ASGI service process
  dashboard.py            Local report-serving HTTP API
  dashboard.{html,js,css} Developer console
  explain.py              Evidence-bound warning summaries
  regression.py           Compatible historical comparisons
  demo_project.py         Eight-stage reproducible demonstration
  examples/inventory/     Synthetic multi-file application
  reports/                Recorded replay; fresh runs ignored
  test_*.py               Unit and integration tests
  .github/workflows/      Windows/Linux CI configuration
```

The original single-file fixture and k6 workload remain available via `python -B runwake.py smoke` and `demo.ps1`. With Grafana k6 installed on PATH and the Windows fixture idle, run `.\demo.ps1 -Python $p`, or use `-UseExistingBaseline` only for an already compatible baseline. Legacy arrival-rate measurements and generic bounded project loads are different workloads; do not compare them.

## Safety, boundaries and next steps

**Runwake is not a sandbox.** It executes explicitly trusted local Python code with your user permissions. Temporary snapshots isolate declared source files from edit races, not the filesystem, CPU, environment variables, network, external services, descendant processes or application side effects. Use only code you trust and test dependencies you control. Never point the test application at a production database or include credentials/personal records in a manifest. The dashboard binds locally and is read-only; do not expose it or report files publicly.

The manifest supports up to 64 explicit Python/JSON files (256 KiB each; 2 MiB total), 20 checks, 128 KiB response inspection, per-check timeouts of 100–5,000 ms, and startup timeout of 1–30 seconds. Readiness requires 2xx. The runner sends no arbitrary external URL or shell command, query string, redirect-following or proxy traffic; application code itself may still connect externally. Only typed top-level fields and declared contracts are inspected. When a typed-field check requires JSON, duplicate object keys and nonstandard numeric constants fail that check; responses too deeply nested to inspect are inconclusive. Status-only checks do not validate response JSON. Raw request/response values and source bytes are deliberately absent from reports, but project names and paths still appear. Use synthetic identifiers.

The present scope is small trusted Python ASGI projects, not universal code simulation, production monitoring, security scanning or guaranteed bug detection. macOS, real production applications and live local-model inference remain future verification work.

The archived replay reports retain measured values and run IDs; their original machine identity hash has been redacted for repository distribution. They are not a live baseline.
