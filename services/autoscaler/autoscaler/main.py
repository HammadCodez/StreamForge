"""Compose autoscaler: worker count follows queue depth, 0 to 3 (A2 §4.2, NFR-7).

Every poll: read the job queue, count running workers, decide, act, log. Scale out uses
`docker compose up --scale`. Scale in stops only idle workers, in background threads, so a
slow stop never freezes the loop (Compose's own scale-down picks busy workers and blocks
for a whole encode; measured 384 s).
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
from autoscaler.policy import Action, Decision, QueueDepth, ScalePolicy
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
        # Workers being stopped right now; still "running" to Docker until they exit
        self.stopping: set[str] = set()
        self.lock = threading.Lock()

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
        containers = control.worker_containers(self.settings)
        with self.lock:
            stopping = self.stopping & set(containers)
            self.stopping = stopping
        # Workers being stopped no longer count: they take no new jobs
        active = [c for c in containers if c not in stopping]

        decision = self.policy.decide(depth, len(active), time.monotonic())
        if depth is not None:
            QUEUE_MESSAGES.labels("ready").set(depth.ready)
            QUEUE_MESSAGES.labels("unacked").set(depth.unacked)
        WORKERS_RUNNING.set(len(active))
        WORKERS_DESIRED.set(decision.target)

        if decision.action == Action.OUT:
            # Compose counts every container of the service, including ones still stopping
            control.scale_out(self.settings, decision.target + len(stopping))
            self.log_scale(decision, depth, len(active), decision.target)
        elif decision.action == Action.IN:
            removed = self.scale_in(active, len(active) - decision.target)
            if removed:
                self.log_scale(decision, depth, len(active), len(active) - len(removed))

    def scale_in(self, active: list[str], count: int) -> list[str]:
        """Stop up to `count` idle workers. Busy ones are skipped; a later poll retries."""
        idle = [c for c in active if not control.is_busy(self.settings, c)]
        chosen = idle[:count]
        for container in chosen:
            with self.lock:
                self.stopping.add(container)
            threading.Thread(
                target=self._stop, args=(container,), name=f"stop-{container}", daemon=True
            ).start()
        return chosen

    def _stop(self, container: str) -> None:
        try:
            control.stop_and_remove(self.settings, container)
            log.info("worker removed: %s", container)
        except Exception:
            log.exception("could not remove %s", container)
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
