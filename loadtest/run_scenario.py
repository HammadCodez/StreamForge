"""Run one workload scenario several times and keep the raw evidence of every run.

Run on the Windows host from the repo root, with the stack up and the autoscaler running:

    python loadtest/run_scenario.py --scenario peak --runs 3

Per run, into docs/results/scenarios/<scenario>/run<N>/:
  events.csv, scaling.csv, run.json   from e2e/burst.py (jobs published straight to the queue
                                      until uploads go through the API)
  host.csv, host.json                 from loadtest/sample_host.py (CPU clock, who used it)
  stats.csv                           docker stats of every stack container, every 2 s
  autoscaler.jsonl                    the autoscaler's scale/rollout/removal lines for the run
  viewers.json                        k6 viewers (loadtest/viewers.js) watching one COMPLETED
                                      video through the gateway while the burst runs
  summary.json, host-summary.json     per-run summaries (scripts, never by hand)
Each run starts only when no worker container is left from the previous one. The viewers'
video is uploaded through the API once, before the first run, and deleted after the last.

Before measured runs: pause Windows Update, close other applications, stay on mains power.
Then `python loadtest/summarise_scenario.py docs/results/scenarios/<scenario>`.
"""

import argparse
import json
import os
import shutil
import subprocess  # noqa: S404  # docker, git and this repo's own scripts
import sys
import time
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from viewer_video import ViewerVideo, start_viewers, stop_viewers, viewer_video

ROOT = Path(__file__).resolve().parent.parent
RESULTS = ROOT / "docs" / "results" / "scenarios"


@dataclass(frozen=True)
class Scenario:
    jobs: int
    spread_s: float  # 0 = all at once
    timeout_s: float
    viewers: int  # k6 viewers watching while the uploads transcode


# Master plan: Low = 2 uploads + 10 viewers, Normal = 10 + 50, Peak = 40 in one minute + 200,
# "tuned to the laptop".
# Normal spreads its 10 over 5 minutes so steady arrivals show, not just one burst.
SCENARIOS = {
    "low": Scenario(jobs=2, spread_s=0, timeout_s=1800, viewers=10),
    "normal": Scenario(jobs=10, spread_s=300, timeout_s=3600, viewers=50),
    "peak": Scenario(jobs=40, spread_s=60, timeout_s=7200, viewers=200),
}
DEFAULT_CLIP = "/samples/bbb-10s.mp4"
STATS_INTERVAL_S = 2
IDLE_WAIT_S = 900
DOCKER_TIMEOUT_S = 30
LOG_MARKERS = ('"msg": "scale"', '"msg": "rollout"', "worker removed", "exited worker")


def tool(name: str) -> str:
    path = shutil.which(name)
    if path is None:
        raise SystemExit(f"{name} not found on PATH")
    return path


def worker_count(docker_bin: str) -> int:
    out = subprocess.run(  # noqa: S603  # fixed binary and filters
        [
            docker_bin,
            "ps",
            "--all",
            "--quiet",
            "--filter",
            "label=com.docker.compose.service=worker",
        ],
        capture_output=True,
        text=True,
        timeout=DOCKER_TIMEOUT_S,
        check=True,
    ).stdout
    return len(out.split())


def commit() -> str:
    git = tool("git")
    head = subprocess.run(  # noqa: S603
        [git, "rev-parse", "--short", "HEAD"], capture_output=True, text=True, check=True
    ).stdout.strip()
    dirty = subprocess.run(  # noqa: S603
        [git, "status", "--porcelain", "--untracked-files=no"],
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip()
    return f"{head}-dirty" if dirty else head


def save_autoscaler_log(docker_bin: str, since: datetime, out: Path) -> None:
    logs = subprocess.run(  # noqa: S603  # fixed binary and service
        [
            docker_bin,
            "compose",
            "logs",
            "autoscaler",
            "--no-log-prefix",
            "--since",
            since.isoformat(),
        ],
        capture_output=True,
        text=True,
        timeout=DOCKER_TIMEOUT_S,
        check=False,
        cwd=ROOT,
    ).stdout
    lines = [line for line in logs.splitlines() if any(m in line for m in LOG_MARKERS)]
    (out / "autoscaler.jsonl").write_text("".join(f"{line}\n" for line in lines), encoding="utf-8")


def run_once(name: str, scenario: Scenario, run: int, clip: str, video: ViewerVideo | None) -> int:
    docker_bin, python = tool("docker"), sys.executable
    out = RESULTS / name / f"run{run}"
    if out.exists() and any(out.iterdir()):
        raise SystemExit(f"{out} already has files; pick another --start-run")
    out.mkdir(parents=True)

    waited = time.monotonic()
    while worker_count(docker_bin):
        if time.monotonic() - waited > IDLE_WAIT_S:
            raise SystemExit("workers from an earlier run are still there; is the autoscaler up?")
        time.sleep(5)

    env = os.environ | {"MSYS_NO_PATHCONV": "1", "GIT_COMMIT": commit()}
    stats = subprocess.Popen(  # noqa: S603  # this repo's sampler
        [python, str(ROOT / "loadtest" / "sample_container_stats.py"), "--match", "streamforge"]
        + [
            "--duration",
            "86400",
            "--interval",
            str(STATS_INTERVAL_S),
            "--out",
            str(out / "stats.csv"),
        ],
        cwd=ROOT,
    )
    viewers = None
    if video is not None and scenario.viewers:
        # Started before the burst so the stream is being watched while the uploads arrive
        target = f"/results/scenarios/{name}/run{run}/viewers.json"
        viewers = start_viewers(video, scenario.viewers, target)
    started = datetime.now(UTC)
    burst = [docker_bin, "compose", "--profile", "test", "run", "--rm", "e2e"]
    burst += ["python", "-m", "e2e.burst", "--clip", clip, "--jobs", str(scenario.jobs)]
    burst += ["--spread-s", str(scenario.spread_s), "--timeout", str(scenario.timeout_s)]
    burst += ["--out", f"/results/scenarios/{name}/run{run}"]
    try:
        code = subprocess.run(  # noqa: S603  # this repo's host sampler wrapping the burst
            [python, str(ROOT / "loadtest" / "sample_host.py"), "--out", str(out), "--", *burst],
            cwd=ROOT,
            env=env,
            check=False,
        ).returncode
    finally:
        if viewers is not None:
            viewer_code = stop_viewers(viewers)
            if viewer_code:
                print(f"viewers exited {viewer_code}", flush=True)  # noqa: T201
        stats.terminate()
        stats.wait(timeout=DOCKER_TIMEOUT_S)
        save_autoscaler_log(docker_bin, started, out)

    for script in ("summarise_burst.py", "summarise_host.py"):
        subprocess.run(  # noqa: S603  # this repo's summarisers
            # Repo-relative: the summaries record this path and are committed publicly
            [python, str(ROOT / "loadtest" / script), out.relative_to(ROOT).as_posix()],
            cwd=ROOT,
            check=False,
            stdout=subprocess.DEVNULL,
        )
    meta = json.loads((out / "host.json").read_text(encoding="utf-8"))
    on_ac = all(meta.get(k, {}).get("on_ac_power") for k in ("start", "end"))
    print(f"{name} run{run}: exit {code}, on AC power: {on_ac}", flush=True)  # noqa: T201
    return code


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--scenario", choices=sorted(SCENARIOS), required=True)
    parser.add_argument("--runs", type=int, default=3)
    parser.add_argument("--start-run", type=int, default=1)
    parser.add_argument("--clip", default=DEFAULT_CLIP)
    parser.add_argument("--no-viewers", action="store_true", help="uploads only")
    args = parser.parse_args()
    scenario = SCENARIOS[args.scenario]
    runs = range(args.start_run, args.start_run + args.runs)
    if args.no_viewers:
        return 1 if any(run_once(args.scenario, scenario, r, args.clip, None) for r in runs) else 0
    with viewer_video() as video:
        for run in runs:
            if run_once(args.scenario, scenario, run, args.clip, video) != 0:
                return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
