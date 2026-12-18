"""Operational scenario: SIGKILL a worker mid-transcode while a burst runs.

Run on the host (it needs the Docker CLI), wrapping the burst:

    python loadtest/kill_scenario.py --out docs/results/worker-kill/run1 -- \
      docker compose --profile test run --rm e2e python -m e2e.burst \
      --clip /samples/bbb-30s.mp4 --jobs 2 --out /results/worker-kill/run1

Starts the command, watches the worker containers, and SIGKILLs (`docker kill`, no chance
to finish or clean up) the first worker that has held a job for --after-busy-s seconds.
Writes kill.json (container, its hostname = the worker_id in status events, when it was
first seen busy and when it was killed) and docker-events.jsonl (worker container
create/start/kill/die/stop/destroy during the run). Exit code = the command's.
"""

import argparse
import json
import shutil
import subprocess  # noqa: S404  # the docker CLI and the user's own command
import sys
import time
from datetime import UTC, datetime
from pathlib import Path

POLL_S = 1.0
DOCKER_TIMEOUT_S = 20
WORKER_FILTERS = (
    "--filter",
    "label=com.docker.compose.project=streamforge",
    "--filter",
    "label=com.docker.compose.service=worker",
    "--filter",
    "status=running",
)
# Read the busy gauge from inside the worker: its metrics port is on the internal network only
BUSY_PROBE = (
    "import urllib.request as u;"
    "t=u.urlopen('http://localhost:9100/metrics',timeout=3).read().decode();"
    "print([l.split()[-1] for l in t.splitlines() if l.startswith('streamforge_worker_busy ')])"
)


def docker(docker_bin: str, *args: str) -> str:
    proc = subprocess.run(  # noqa: S603  # fixed binary
        [docker_bin, *args], capture_output=True, text=True, timeout=DOCKER_TIMEOUT_S, check=False
    )
    return proc.stdout.strip() if proc.returncode == 0 else ""


def is_busy(docker_bin: str, container: str) -> bool:
    return "'1.0'" in docker(docker_bin, "exec", container, "python", "-c", BUSY_PROBE)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--after-busy-s", type=float, default=30.0)
    parser.add_argument("command", nargs=argparse.REMAINDER, help="-- then the command to run")
    args = parser.parse_args()
    command = args.command[1:] if args.command[:1] == ["--"] else list(args.command)
    if not command:
        parser.error("give the command to run after --")
    command[0] = shutil.which(command[0]) or command[0]
    docker_bin = shutil.which("docker")
    if docker_bin is None:
        parser.error("docker CLI not found")
    args.out.mkdir(parents=True, exist_ok=True)

    # Worker container lifecycle to a file while the run lasts: Docker keeps only the last
    # 256 events, and the busy probes (docker exec) alone push the kill out of that window
    events_file = (args.out / "docker-events.jsonl").open("w", encoding="utf-8")
    lifecycle = [
        arg
        for action in ("create", "start", "kill", "die", "stop", "destroy")
        for arg in ("--filter", f"event={action}")
    ]
    watcher = subprocess.Popen(  # noqa: S603  # fixed binary and filters
        [docker_bin, "events", *WORKER_FILTERS[:4], *lifecycle, "--format", "{{json .}}"],
        stdout=events_file,
    )
    child = subprocess.Popen(command)  # noqa: S603  # the user's command
    busy_since: dict[str, float] = {}
    record: dict[str, object] = {"after_busy_s": args.after_busy_s, "killed": None}
    while child.poll() is None:
        if record["killed"] is None:
            for container in docker(
                docker_bin, "ps", *WORKER_FILTERS, "--format", "{{.Names}}"
            ).split():
                if not is_busy(docker_bin, container):
                    busy_since.pop(container, None)
                    continue
                first = busy_since.setdefault(container, time.monotonic())
                if time.monotonic() - first >= args.after_busy_s:
                    hostname = docker(
                        docker_bin, "inspect", "-f", "{{.Config.Hostname}}", container
                    )
                    killed_at = datetime.now(UTC)
                    docker(docker_bin, "kill", container)  # SIGKILL: no cleanup, no ack
                    record["killed"] = {
                        "container": container,
                        "worker_id": hostname,
                        "busy_for_s": round(time.monotonic() - first, 1),
                        "killed_at": killed_at.isoformat(),
                    }
                    print(f"killed {container} ({hostname}) at {killed_at.isoformat()}", flush=True)  # noqa: T201
                    break
        time.sleep(POLL_S)
    watcher.terminate()
    watcher.wait(timeout=DOCKER_TIMEOUT_S)
    events_file.close()
    record["exit_code"] = child.returncode
    (args.out / "kill.json").write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8")
    return child.returncode


if __name__ == "__main__":
    sys.exit(main())
