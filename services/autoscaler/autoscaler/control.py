"""The autoscaler's view of the world: queue depth from RabbitMQ, workers from Docker."""

import base64
import json
import logging
import subprocess  # noqa: S404  # the docker CLI, with fixed arguments
import urllib.error
import urllib.request

from autoscaler.policy import QueueDepth
from autoscaler.settings import Settings
from shared.contracts.names import JOBS_QUEUE

log = logging.getLogger("autoscaler.control")

DOCKER_BIN = "/usr/local/bin/docker"
# Timeouts for every outside call, so one slow answer cannot stall the loop for long
HTTP_TIMEOUT_S = 5
DOCKER_TIMEOUT_S = 30
COMPOSE_UP_TIMEOUT_S = 180
BUSY_METRIC = "streamforge_worker_busy"
# Set by the worker Dockerfile from WORKER_VERSION. Image IDs cannot stand in: the same
# source built by `docker build` and `docker compose build` gets different IDs here
VERSION_LABEL = "org.opencontainers.image.version"


def queue_depth(settings: Settings) -> QueueDepth | None:
    """Ready and unacked counts of the job queue from the management API; None on failure."""
    url = (
        f"http://{settings.rabbitmq_host}:{settings.rabbitmq_management_port}"
        f"/api/queues/%2F/{JOBS_QUEUE}"
    )
    token = base64.b64encode(
        f"{settings.rabbitmq_default_user}:{settings.rabbitmq_default_pass}".encode()
    ).decode()
    request = urllib.request.Request(url, headers={"Authorization": f"Basic {token}"})  # noqa: S310
    try:
        with urllib.request.urlopen(request, timeout=HTTP_TIMEOUT_S) as resp:  # noqa: S310
            data = json.loads(resp.read())
    except (OSError, ValueError) as exc:
        log.warning("queue poll failed: %s", exc)
        return None
    # Counters can be missing for a moment after a broker restart; treat that as no data
    if "messages_ready" not in data or "messages_unacknowledged" not in data:
        log.warning("queue poll returned no counters yet")
        return None
    return QueueDepth(int(data["messages_ready"]), int(data["messages_unacknowledged"]))


def _docker(args: list[str], timeout_s: float) -> str:
    proc = subprocess.run(  # noqa: S603  # fixed binary and arguments, no shell
        [DOCKER_BIN, *args], capture_output=True, text=True, timeout=timeout_s, check=True
    )
    return proc.stdout


def worker_containers(settings: Settings) -> list[str]:
    """Names of running worker containers of this Compose project."""
    out = _docker(
        [
            "ps",
            "--filter",
            f"label=com.docker.compose.project={settings.compose_project}",
            "--filter",
            f"label=com.docker.compose.service={settings.worker_service}",
            "--filter",
            "status=running",
            "--format",
            "{{.Names}}",
        ],
        DOCKER_TIMEOUT_S,
    )
    return sorted(name for name in out.split() if name)


def _label(value: str) -> str | None:
    """`docker inspect` prints <no value> (or nothing) for a missing label."""
    value = value.strip()
    return None if value in ("", "<no value>") else value


def current_worker_version(settings: Settings) -> str | None:
    """Version label of the worker image new containers would start from; None if unknown."""
    try:
        out = _docker(
            [
                "image",
                "inspect",
                "--format",
                f'{{{{index .Config.Labels "{VERSION_LABEL}"}}}}',
                settings.worker_image,
            ],
            DOCKER_TIMEOUT_S,
        )
    except subprocess.CalledProcessError:
        return None
    return _label(out)


def worker_versions(containers: list[str]) -> dict[str, str | None]:
    """Version label each running worker was started with (image labels carry over)."""
    if not containers:
        return {}
    out = _docker(
        [
            "inspect",
            "--format",
            f'{{{{.Name}}}} {{{{index .Config.Labels "{VERSION_LABEL}"}}}}',
            *containers,
        ],
        DOCKER_TIMEOUT_S,
    )
    versions: dict[str, str | None] = {}
    for line in out.splitlines():
        name, _, version = line.strip().partition(" ")
        if name:
            versions[name.lstrip("/")] = _label(version)
    return versions


def remove_exited(settings: Settings) -> None:
    """Remove worker containers that have exited but are not removed yet. Called right
    before every scale-out: `compose up --scale` would otherwise start them again, on the
    image they were created from (an old version during a rollout)."""
    out = _docker(
        [
            "ps",
            "--all",
            "--filter",
            f"label=com.docker.compose.project={settings.compose_project}",
            "--filter",
            f"label=com.docker.compose.service={settings.worker_service}",
            "--filter",
            "status=exited",
            "--format",
            "{{.Names}}",
        ],
        DOCKER_TIMEOUT_S,
    )
    for name in out.split():
        try:
            _docker(["rm", name], DOCKER_TIMEOUT_S)
        except subprocess.CalledProcessError:
            log.info("exited worker %s already removed", name)


def scale_out(settings: Settings, compose_total: int) -> None:
    """A2's mechanism: `docker compose up --scale worker=N`. Only ever called to grow.

    --no-recreate leaves running workers alone, --no-deps and --no-build touch nothing else.
    """
    _docker(
        [
            "compose",
            "--project-name",
            settings.compose_project,
            "--file",
            settings.compose_file,
            "up",
            "--detach",
            "--no-deps",
            "--no-recreate",
            "--no-build",
            "--scale",
            f"{settings.worker_service}={compose_total}",
            settings.worker_service,
        ],
        COMPOSE_UP_TIMEOUT_S,
    )


def is_busy(settings: Settings, container: str) -> bool:
    """Ask the worker whether it holds a job. Unreachable or unclear counts as busy, so a
    worker is never stopped on a guess."""
    url = f"http://{container}:{settings.worker_metrics_port}/metrics"
    try:
        with urllib.request.urlopen(url, timeout=HTTP_TIMEOUT_S) as resp:  # noqa: S310
            text = resp.read().decode()
    except (OSError, urllib.error.URLError):
        return True
    for line in text.splitlines():
        if line.startswith(BUSY_METRIC + " "):
            return float(line.split()[-1]) != 0.0
    return True


def stop_and_remove(settings: Settings, container: str) -> None:
    """SIGTERM, wait for exit, remove. An idle worker exits in about a second; one that
    picked up a job in the meantime finishes it first (worker's SIGTERM handler)."""
    _docker(
        ["stop", "--time", str(settings.worker_stop_timeout_s), container],
        settings.worker_stop_timeout_s + DOCKER_TIMEOUT_S,
    )
    try:
        _docker(["rm", container], DOCKER_TIMEOUT_S)
    except subprocess.CalledProcessError:
        # remove_exited() before a scale-out may have removed it already
        log.info("worker %s already removed", container)
