"""The scaling decision, kept free of Docker and HTTP so its rules can be tested directly."""

from collections import deque
from dataclasses import dataclass
from enum import StrEnum


@dataclass(frozen=True)
class QueueDepth:
    """Jobs in the system: waiting (ready) plus being worked on (unacked)."""

    ready: int
    unacked: int

    @property
    def total(self) -> int:
        return self.ready + self.unacked


class Action(StrEnum):
    OUT = "out"
    IN = "in"
    HOLD = "hold"


@dataclass(frozen=True)
class Decision:
    action: Action
    target: int
    reason: str


def desired_workers(depth: QueueDepth, max_workers: int) -> int:
    """One worker per job in the system, capped. Same target as KEDA's QueueLength value 1
    (A2 Appendix C), so Compose and K3s scale on the same metric."""
    return min(max_workers, depth.total)


class ScalePolicy:
    """Scale out at once. Scale in only to the highest worker count the queue needed over
    the last cooldown window (the scale-down stabilisation window Kubernetes' HPA uses), so
    a short gap between jobs, or one finished job, does not tear workers down."""

    def __init__(self, max_workers: int, cooldown_s: float) -> None:
        self.max_workers = max_workers
        self.cooldown_s = cooldown_s
        # (time, desired) per poll; each value holds until the next poll
        self._history: deque[tuple[float, int]] = deque()

    def _record(self, now: float, desired: int) -> None:
        self._history.append((now, desired))
        # Keep the newest sample that started before the window: its value covers the
        # window's start
        while len(self._history) > 1 and self._history[1][0] <= now - self.cooldown_s:
            self._history.popleft()

    def _stable_target(self, now: float) -> int | None:
        """Highest desired count in the window, or None until a full window was observed."""
        if not self._history or self._history[0][0] > now - self.cooldown_s:
            return None
        return max(desired for _, desired in self._history)

    def decide(self, depth: QueueDepth | None, running: int, now: float) -> Decision:
        if depth is None:
            # Never scale on missing data; the window starts over once data is back
            self._history.clear()
            return Decision(Action.HOLD, running, "no queue data")

        if running > self.max_workers:
            return Decision(Action.IN, self.max_workers, "above cap")

        desired = desired_workers(depth, self.max_workers)
        self._record(now, desired)
        if desired > running:
            return Decision(Action.OUT, desired, f"{depth.total} jobs, {running} workers")
        if desired == running:
            return Decision(Action.HOLD, running, "matched")

        stable = self._stable_target(now)
        if stable is None or stable >= running:
            return Decision(Action.HOLD, running, f"stabilising ({desired} wanted now)")
        return Decision(Action.IN, stable, f"{depth.total} jobs, {self.cooldown_s:.0f}s window")


def compose_total(target: int, draining: int, max_workers: int) -> int:
    """Containers to ask Compose for. Compose counts draining workers (still running until
    their job ends), and they count against the cap too: on a 5 GB laptop VM, 3 draining
    plus 3 new workers would not fit. So replacements start only as old workers exit
    (a rolling update with no surge)."""
    return min(target + draining, max_workers)


def outdated(versions: dict[str, str | None], current: str | None) -> list[str]:
    """Workers not running the current worker image version. No current version known (no
    image, no label) means no rollout: never retire workers on a guess. A worker with no
    label predates versioning, so it is outdated once a version exists."""
    if not current:
        return []
    return sorted(name for name, version in versions.items() if version != current)
