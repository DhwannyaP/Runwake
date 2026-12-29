"""Latest-content watcher for explicitly opted-in trusted local projects.

Only manifest-declared files are read. The frozen manifest is never reloaded
while watching. Work is sequential with at most one pending snapshot; reports
from obsolete generations are flagged superseded before publication.
"""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
import hashlib
from pathlib import Path
import time
import stat
import uuid


@dataclass(frozen=True)
class Observation:
    key: str
    source: dict | None


def observe(config, snapshot, digest):
    try:
        source = snapshot(config)
        return Observation(digest(source), source)
    except (OSError, ValueError):
        # Do not publish raw filesystem paths or exception text.
        return Observation("unavailable", None)


def unavailable_report(config, generation, detail="A declared source file is missing, unsafe, or unreadable"):
    return {
        "schema_version": 1,
        "run_id": uuid.uuid4().hex,
        "project": config["name"],
        "generation": generation,
        "source_sha256": None,
        "checks": [],
        "smoke": {"verdict": "not_run", "detail": detail},
        "load": {"verdict": "not_run"},
        "verdict": "infrastructure",
        "detail": detail,
    }


class LatestScheduler:
    """Deterministic state machine; the caller owns the clock and single worker."""

    def __init__(self, debounce_seconds=0.3):
        if not 0 <= debounce_seconds <= 5:
            raise ValueError("Invalid debounce")
        self.debounce = debounce_seconds
        self.observed = None
        self.generation = 0
        self.dispatched = 0
        self.changed_at = 0.0

    def update(self, observation, now):
        if self.observed is None or observation.key != self.observed.key:
            self.observed = observation
            self.generation += 1
            self.changed_at = now

    def ready(self, now):
        if self.generation != self.dispatched and now - self.changed_at >= self.debounce:
            self.dispatched = self.generation
            return self.generation, self.observed
        return None

    def superseded(self, generation):
        return generation != self.generation


def _manifest_digest(path):
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode) or getattr(info, "st_file_attributes", 0) & 0x400:
        raise OSError("Manifest is no longer a regular file")
    with path.open("rb") as f:
        data = f.read(65537)
    if len(data) > 65536:
        raise OSError("Manifest exceeds 64 KiB")
    return hashlib.sha256(data).hexdigest()


def supervise(config, *, snapshot, digest, runner, render,
              debounce_seconds=0.3, poll_seconds=0.1, stop=None,
              max_seconds=None):
    """Poll bounded declared snapshots; never execute a partially read snapshot.

    The production runner bounds startup and each check, and is responsible
    for cleaning up the owned child process. Ctrl+C stops new work and waits
    for that one owned invocation to finish.
    """
    if poll_seconds <= 0:
        raise ValueError("Invalid poll interval")
    scheduler = LatestScheduler(debounce_seconds)
    manifest = Path(config["manifest"])
    try:
        manifest_hash = config.get("manifest_sha256") or _manifest_digest(manifest)
    except OSError:
        return 3
    start = time.monotonic()
    future = None
    running = None
    manifest_changed = False
    with ThreadPoolExecutor(max_workers=1, thread_name_prefix="runwake-watch") as pool:
        try:
            while True:
                now = time.monotonic()
                if (stop is not None and stop.is_set()) or (max_seconds is not None and now - start >= max_seconds):
                    break
                try:
                    changed = _manifest_digest(manifest) != manifest_hash
                except OSError:
                    changed = True
                if changed:
                    # Freeze config and stop, rather than silently accepting new opt-ins.
                    manifest_changed = True
                    scheduler.update(Observation("manifest-changed", None), now)
                else:
                    scheduler.update(observe(config, snapshot, digest), now)
                # Reconcile current bytes before deciding whether a completed run is stale.
                if future is not None and future.done():
                    try:
                        report = future.result()
                    except Exception:
                        report = unavailable_report(config, running, "Project check worker failed")
                    report["superseded"] = scheduler.superseded(running) or manifest_changed
                    render(report)
                    future = None
                if manifest_changed:
                    if future is None:
                        render(unavailable_report(config, scheduler.generation,
                                                  "Manifest changed; restart watch to approve the new configuration"))
                        return 3
                elif future is None:
                    pending = scheduler.ready(now)
                    if pending is not None:
                        running, observation = pending
                        if observation.source is None:
                            report = unavailable_report(config, running)
                            report["superseded"] = False
                            render(report)
                        else:
                            future = pool.submit(runner, config, observation.source, generation=running)
                if stop is not None:
                    stop.wait(poll_seconds)
                else:
                    time.sleep(poll_seconds)
        except KeyboardInterrupt:
            print("Stopping watch; waiting for the owned check to exit...", flush=True)
            return 130
    return 0


def watch_project(config):
    from project_runner import snapshot, source_digest, check_project
    from runwake import publish
    print(f"Watching {config['name']} ({len(config['files'])} declared files) | Ctrl+C to stop", flush=True)
    return supervise(config, snapshot=snapshot, digest=source_digest,
                     runner=check_project, render=publish)
