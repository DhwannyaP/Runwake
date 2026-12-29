from concurrent.futures import ThreadPoolExecutor
from watchfiles import watch
from runwake import run, publish


def coordinate(c, path, events, runner=run, render=publish):
    # The main thread owns generation and every publication decision.
    with ThreadPoolExecutor(max_workers=1) as pool:
        source = path.read_bytes()
        generation = 1
        running = 1
        future = pool.submit(runner, c, source, running)
        for changes in events:
            try:
                newest = path.read_bytes()
            except FileNotFoundError:
                newest = None
            if changes or newest != source:
                generation += 1
                source = newest
            if future and future.done():
                report = future.result()
                report["superseded"] = running != generation
                render(report)
                future = None
            if future is None and running != generation and source is not None:
                running = generation
                future = pool.submit(runner, c, source, running)


def supervise(c, path):
    print(f"Watching {path.name} | Ctrl+C to stop", flush=True)
    events = watch(path.parent, recursive=False, watch_filter=lambda _, p: p == str(path),
                   debounce=120, step=40, rust_timeout=150, yield_on_timeout=True)
    try:
        coordinate(c, path, events)
    finally:
        events.close()
    return 0
