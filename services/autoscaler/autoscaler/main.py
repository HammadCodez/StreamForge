"""Compose autoscaler: worker count follows queue depth, 0 to 3 (A2 §4.2, NFR-7).

Every poll: read the job queue, count running workers, decide, act, log. Scale out uses
`docker compose up --scale`. Scale in stops only idle workers, in background threads, so a
slow stop never freezes the loop (Compose's own scale-down picks busy workers and blocks
for a whole encode; measured 384 s).

Rolling update: when the worker image carries a new version label, workers started from an
older one are sent SIGTERM (they finish their current job and take no new one) and removed;
the normal scale-out replaces them from the new image. Draining workers count against the
cap, so the pool never exceeds max_workers containers.
"""

from __future__ import annotations

import logging
import signal
import sys
import threading
import time
from types import FrameType

from prometheus_client import Counter, Gauge

from autoscaler import control
from autoscaler.policy import Action, Decision, QueueDepth, ScalePolicy, compose_total, outdated
from autoscaler.settings import Settings
from shared.health import Liveness, serve
from shared.logs import configure_logging

log = logging.getLogger("autoscaler")

# /health fails if no poll has completed for this long (several missed 10 s polls)
LIVENESS_STALE_S = 60

QUEUE_MESSAGES = Gauge(
    "streamforge_autoscaler_queue_messages", "Job queue depth seen by the autoscaler", ["state"]
)
WORKERS_RUNNING = Gauge("streamforge_autoscaler_workers_running", "Running worker containers")
WORKERS_DRAINING = Gauge(
    "streamforge_autoscaler_workers_draining", "Workers stopping: finishing a job, taking none"
)
WORKERS_OUTDATED = Gauge(
    "streamforge_autoscaler_workers_outdated", "Running workers not on the current version"
)
WORKERS_DESIRED = Gauge("streamforge_autoscaler_workers_desired", "Target worker count")
SCALE_EVENTS = Counter(
    "streamforge_autoscaler_scale_events_total", "Scale actions taken", ["direction"]
)


class Autoscaler:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.policy = ScalePolicy(settings.max_workers, settings.cooldown_s)
        self.liveness = Liveness(LIVENESS_STALE_S)
        self.stop_event = threading.Event()
        # Names of workers being stopped right now; still "running" to Docker until they
        # exit. Forgotten as soon as the stop ends: Compose gives the name to a replacement
        self.stopping: set[str] = set()
        self.lock = threading.Lock()
        # Held around "remove exited workers, then compose up" so nothing exits in between
        self.compose_lock = threading.Lock()

    def request_stop(self, signum: int, _frame: FrameType | None) -> None:
        log.info("stop requested (signal %s)", signum)
        self.stop_event.set()

    def run(self) -> None:
        log.info(
            "autoscaler started: poll %.0fs, max %d, cooldown %.0fs",
            self.settings.poll_interval_s,
            self.settings.max_workers,
            self.settings.cooldown_s,
        )
        while not self.stop_event.is_set():
            started = time.monotonic()
            try:
                self.poll_once()
                self.liveness.tick()
            except Exception:
                # One bad poll (Docker busy, network blip) must not end the autoscaler
                log.exception("poll failed")
            self.stop_event.wait(
                max(0.0, self.settings.poll_interval_s - (time.monotonic() - started))
            )
        log.info("autoscaler stopped")

    def poll_once(self) -> None:
        depth = control.queue_depth(self.settings)
        # Read before listing: a worker that goes away meanwhile is draining, not active
        with self.lock:
            retired = set(self.stopping)
        containers = control.worker_containers(self.settings)
        stopping = retired & set(containers)
        # Rolling update: retire workers not on the current image version (busy ones finish
        # their job first). Only a known current version triggers it
        current = control.current_worker_version(self.settings)
        versions = control.worker_versions([c for c in containers if c not in stopping])
        stale = outdated(versions, current)
        WORKERS_OUTDATED.set(len(stale))
        if stale:
            for container in stale:
                self.retire(container)
                log.info(
                    "rollout",
                    extra={
                        "container": container,
                        "from_version": versions.get(container),
                        "to_version": current,
                    },
                )
            stopping |= set(stale)
        # Workers being stopped no longer count: they take no new jobs
        active = [c for c in containers if c not in stopping]
        WORKERS_DRAINING.set(len(stopping))

        decision = self.policy.decide(depth, len(active), time.monotonic())
        if depth is not None:
            QUEUE_MESSAGES.labels("ready").set(depth.ready)
            QUEUE_MESSAGES.labels("unacked").set(depth.unacked)
        WORKERS_RUNNING.set(len(active))
        WORKERS_DESIRED.set(decision.target)

        if decision.action == Action.OUT:
            # Compose counts every container of the service, including draining ones, and
            # draining ones count against the cap (no surge on a 5 GB VM)
            total = compose_total(decision.target, len(stopping), self.settings.max_workers)
            after = total - len(stopping)
            if after > len(active):
                with self.compose_lock:
                    control.remove_exited(self.settings)
                    control.scale_out(self.settings, total)
                self.log_scale(decision, depth, len(active), after)
        elif decision.action == Action.IN:
            removed = self.scale_in(active, len(active) - decision.target)
            if removed:
                self.log_scale(decision, depth, len(active), len(active) - len(removed))

    def scale_in(self, active: list[str], count: int) -> list[str]:
        """Stop up to `count` idle workers. Busy ones are skipped; a later poll retries."""
        idle = [c for c in active if not control.is_busy(self.settings, c)]
        chosen = idle[:count]
        for container in chosen:
            self.retire(container)
        return chosen

    def retire(self, container: str) -> None:
        """Stop and remove one worker in the background; it counts as draining until gone."""
        with self.lock:
            self.stopping.add(container)
        threading.Thread(
            target=self._stop, args=(container,), name=f"stop-{container}", daemon=True
        ).start()

    def _stop(self, container: str) -> None:
        try:
            control.stop_and_remove(self.settings, container)
            log.info("worker removed: %s", container)
        except Exception:
            log.exception("could not remove %s", container)
        finally:
            # Also on success: a replacement can reuse the name and must be counted
            with self.lock:
                self.stopping.discard(container)

    def log_scale(
        self, decision: Decision, depth: QueueDepth | None, before: int, after: int
    ) -> None:
        """The elasticity evidence: one line per scale action."""
        SCALE_EVENTS.labels(decision.action.value).inc()
        log.info(
            "scale",
            extra={
                "direction": decision.action.value,
                "reason": decision.reason,
                "queue_ready": depth.ready if depth else None,
                "queue_unacked": depth.unacked if depth else None,
                "workers_before": before,
                "workers_after": after,
            },
        )


def main() -> int:
    configure_logging("autoscaler")
    settings = Settings()  # type: ignore[call-arg]  # required fields come from the environment
    autoscaler = Autoscaler(settings)
    signal.signal(signal.SIGTERM, autoscaler.request_stop)
    signal.signal(signal.SIGINT, autoscaler.request_stop)
    serve(settings.metrics_port, autoscaler.liveness)
    autoscaler.run()
    return 0


if __name__ == "__main__":
    sys.exit(main())
