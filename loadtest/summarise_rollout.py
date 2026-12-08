"""Rolling-update timings from a burst run plus the autoscaler's log lines for it.

    python loadtest/summarise_rollout.py docs/results/rolling-update/run1

Needs events.csv (e2e/burst.py) and autoscaler.jsonl (the run's autoscaler "scale",
"rollout" and "worker removed" lines). Writes rollout.json next to them and prints it:
  rollout_started        first "rollout" line (autoscaler saw the new version)
  old_workers_gone       last old worker removed (each finished its job first)
  drain_s                rollout_started -> old_workers_gone
  first_new_job_started  first PROCESSING event from the new version
  no_worker_gap_s        old_workers_gone -> first new job (capacity gap at no surge)
  jobs_in_flight_at_rollout   jobs PROCESSING on old workers when the rollout began, and
                              how many of them completed on that first delivery
"""

import argparse
import csv
import json
from datetime import datetime
from pathlib import Path


def ts(text: str) -> datetime:
    return datetime.fromisoformat(text.replace("Z", "+00:00"))


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run_dir", type=Path)
    args = parser.parse_args()

    with (args.run_dir / "events.csv").open(encoding="utf-8") as fh:
        events = list(csv.DictReader(fh))
    lines = [
        json.loads(line)
        for line in (args.run_dir / "autoscaler.jsonl").read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    rollouts = [entry for entry in lines if entry["msg"] == "rollout"]
    if not rollouts:
        raise SystemExit("no rollout lines in autoscaler.jsonl")
    started = min(ts(entry["ts"]) for entry in rollouts)
    retired = {entry["container"] for entry in rollouts}
    new_version = rollouts[0]["to_version"]
    # First removal of each retired name after the rollout: Compose reuses names, so a new
    # worker scaled in later can carry an old worker's name
    first_removal: dict[str, datetime] = {}
    for entry in lines:
        name = entry["msg"].split(": ", 1)[-1]
        when = ts(entry["ts"])
        if entry["msg"].startswith("worker removed") and name in retired and when >= started:
            first_removal[name] = min(when, first_removal.get(name, when))
    gone = max(first_removal.values()) if len(first_removal) == len(retired) else None
    new_starts = [
        ts(e["occurred_at"])
        for e in events
        if e["status"] == "PROCESSING" and e["worker_version"] == new_version
    ]
    first_new = min(new_starts) if new_starts else None
    in_flight = {
        e["video_id"]
        for e in events
        if e["status"] == "PROCESSING"
        and e["worker_version"] != new_version
        and ts(e["occurred_at"]) <= started
    }
    finished_first_try = {
        e["video_id"]
        for e in events
        if e["status"] == "COMPLETED" and e["video_id"] in in_flight and e["delivery_count"] == "0"
    }
    result = {
        "run": args.run_dir.as_posix(),
        "to_version": new_version,
        "workers_retired": len(retired),
        "rollout_started": started.isoformat(),
        "old_workers_gone": gone.isoformat() if gone else None,
        "drain_s": round((gone - started).total_seconds(), 1) if gone else None,
        "first_new_job_started": first_new.isoformat() if first_new else None,
        "no_worker_gap_s": round((first_new - gone).total_seconds(), 1)
        if gone and first_new
        else None,
        "jobs_in_flight_at_rollout": len(in_flight),
        "in_flight_completed_first_delivery": len(finished_first_try),
    }
    text = json.dumps(result, indent=2)
    (args.run_dir / "rollout.json").write_text(text + "\n", encoding="utf-8")
    print(text)  # noqa: T201
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
