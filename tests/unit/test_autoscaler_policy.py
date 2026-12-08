"""Elasticity rules from A2 §4.2 / NFR-7: cap 3, scale out at once, scale in after a cooldown,
down to 0 when idle, and never act on missing data."""

from autoscaler.policy import Action, QueueDepth, ScalePolicy, compose_total, outdated

CAP = 3
COOLDOWN = 60.0


def policy() -> ScalePolicy:
    return ScalePolicy(max_workers=CAP, cooldown_s=COOLDOWN)


def test_burst_scales_out_immediately_but_never_above_cap() -> None:
    decision = policy().decide(QueueDepth(ready=40, unacked=0), running=0, now=0.0)
    assert decision.action == Action.OUT
    assert decision.target == CAP


def test_running_jobs_keep_their_workers() -> None:
    # Three jobs being encoded, none waiting: all three workers are needed
    decision = policy().decide(QueueDepth(ready=0, unacked=3), running=3, now=0.0)
    assert decision.action == Action.HOLD


def test_no_scale_in_before_the_cooldown_has_passed() -> None:
    p = policy()
    idle = QueueDepth(ready=0, unacked=0)
    assert p.decide(idle, running=2, now=0.0).action == Action.HOLD
    assert p.decide(idle, running=2, now=COOLDOWN - 1).action == Action.HOLD


def test_idle_queue_scales_to_zero_after_the_cooldown() -> None:
    p = policy()
    idle = QueueDepth(ready=0, unacked=0)
    p.decide(idle, running=2, now=0.0)
    decision = p.decide(idle, running=2, now=COOLDOWN)
    assert decision.action == Action.IN
    assert decision.target == 0


def test_new_work_during_the_cooldown_cancels_it() -> None:
    p = policy()
    p.decide(QueueDepth(0, 0), running=2, now=0.0)
    p.decide(QueueDepth(0, 2), running=2, now=30.0)  # jobs arrived: back to matched
    # The queue empties again: a full cooldown is needed from here
    assert p.decide(QueueDepth(0, 0), running=2, now=40.0).action == Action.HOLD
    assert p.decide(QueueDepth(0, 0), running=2, now=40.0 + COOLDOWN - 1).action == Action.HOLD


def test_last_worker_is_kept_a_full_cooldown_after_the_last_job_even_after_a_scale_in() -> None:
    # Found live: after stepping 2 -> 1, the last worker was removed 9 s after its job ended
    p = policy()
    one_job = QueueDepth(ready=0, unacked=1)
    p.decide(one_job, running=2, now=0.0)  # one of two workers finished
    assert p.decide(one_job, running=2, now=COOLDOWN).target == 1  # step down to 1
    p.decide(QueueDepth(0, 0), running=1, now=COOLDOWN + 10)  # last job finishes
    assert p.decide(QueueDepth(0, 0), running=1, now=COOLDOWN + 20).action == Action.HOLD
    assert p.decide(QueueDepth(0, 0), running=1, now=2 * COOLDOWN + 9).action == Action.HOLD
    assert p.decide(QueueDepth(0, 0), running=1, now=2 * COOLDOWN + 11).action == Action.IN


def test_missing_queue_data_never_scales() -> None:
    p = policy()
    p.decide(QueueDepth(0, 0), running=2, now=0.0)
    decision = p.decide(None, running=2, now=COOLDOWN * 2)
    assert decision.action == Action.HOLD
    # and the cooldown starts over once data is back
    assert p.decide(QueueDepth(0, 0), running=2, now=COOLDOWN * 2 + 1).action == Action.HOLD


def test_workers_above_cap_are_brought_back_to_cap() -> None:
    decision = policy().decide(QueueDepth(ready=10, unacked=3), running=5, now=0.0)
    assert decision.action == Action.IN
    assert decision.target == CAP


# Rolling update rules: no job is lost or killed (draining workers finish theirs), and the
# pool never exceeds the cap, draining workers included


def test_draining_workers_count_against_the_cap() -> None:
    assert compose_total(target=3, draining=3, max_workers=CAP) == CAP  # no new worker yet
    assert compose_total(target=3, draining=1, max_workers=CAP) == CAP  # one replacement
    assert compose_total(target=1, draining=1, max_workers=CAP) == 2


def test_rollout_retires_only_workers_not_on_the_current_version() -> None:
    versions = {"w1": "v1", "w2": "v2", "w3": None}
    assert outdated(versions, "v2") == ["w1", "w3"]  # no label = built before versioning


def test_no_rollout_when_the_current_version_is_unknown() -> None:
    assert outdated({"w1": "v1", "w2": None}, None) == []
