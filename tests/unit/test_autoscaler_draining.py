"""Draining bookkeeping across a rolling update. Compose reuses container names, so a
replacement worker can carry the name of one that was just retired. It must be counted
(cap) and scaled in again (A2 §4.2: down to 0 when idle)."""

from unittest.mock import patch

import pytest

from autoscaler import control
from autoscaler.main import WORKERS_DRAINING, WORKERS_RUNNING, Autoscaler
from autoscaler.policy import QueueDepth
from autoscaler.settings import Settings

NAME = "streamforge-worker-1"
ONE_JOB = QueueDepth(ready=0, unacked=1)


@pytest.fixture
def autoscaler() -> Autoscaler:
    return Autoscaler(Settings(rabbitmq_default_user="u", rabbitmq_default_pass="p"))  # noqa: S106


def poll(autoscaler: Autoscaler, containers: list[str]) -> None:
    """One poll with one job in the system and every worker on the current version."""
    with (
        patch.object(control, "queue_depth", return_value=ONE_JOB),
        patch.object(control, "worker_containers", return_value=containers),
        patch.object(control, "current_worker_version", return_value="v2"),
        patch.object(control, "worker_versions", side_effect=lambda c: dict.fromkeys(c, "v2")),
        patch.object(control, "remove_exited"),
        patch.object(control, "scale_out"),
    ):
        autoscaler.poll_once()


def counts() -> tuple[float, float]:
    return WORKERS_RUNNING._value.get(), WORKERS_DRAINING._value.get()


def test_replacement_with_a_retired_workers_name_is_counted(autoscaler: Autoscaler) -> None:
    autoscaler.stopping.add(NAME)
    with patch.object(control, "stop_and_remove"):
        autoscaler._stop(NAME)
    poll(autoscaler, [NAME])  # the replacement, same name
    assert counts() == (1, 0)


def test_worker_still_finishing_its_job_counts_as_draining(autoscaler: Autoscaler) -> None:
    autoscaler.stopping.add(NAME)
    poll(autoscaler, [NAME])
    assert counts() == (0, 1)


def test_worker_that_could_not_be_stopped_is_counted_again(autoscaler: Autoscaler) -> None:
    autoscaler.stopping.add(NAME)
    with patch.object(control, "stop_and_remove", side_effect=OSError("docker busy")):
        autoscaler._stop(NAME)
    poll(autoscaler, [NAME])
    assert counts() == (1, 0)


def test_worker_removed_during_the_listing_stays_draining_for_that_poll(
    autoscaler: Autoscaler,
) -> None:
    # Listed as running, then gone: inspecting it as an active worker would fail the poll
    autoscaler.stopping.add(NAME)

    def listing(_settings: Settings) -> list[str]:
        with patch.object(control, "stop_and_remove"):
            autoscaler._stop(NAME)
        return [NAME]

    with (
        patch.object(control, "queue_depth", return_value=ONE_JOB),
        patch.object(control, "worker_containers", side_effect=listing),
        patch.object(control, "current_worker_version", return_value="v2"),
        patch.object(control, "worker_versions", return_value={}) as versions,
        patch.object(control, "remove_exited"),
        patch.object(control, "scale_out"),
    ):
        autoscaler.poll_once()
    versions.assert_called_once_with([])
    assert counts() == (0, 1)
