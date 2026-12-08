"""Summarise a worker-kill run: what the kill cost and how the job recovered.

    python loadtest/summarise_kill.py docs/results/worker-kill/run1

Needs kill.json (loadtest/kill_scenario.py) and events.csv (e2e/burst.py); uses
autoscaler.jsonl if present. Writes kill-summary.json and prints it:
  killed_video            the job the killed worker held (its worker_id on delivery 0)
  work_lost_s             first PROCESSING -> kill: encode time thrown away
  redelivery_s            kill -> PROCESSING on a later delivery (another worker started it)
  redelivered_count       delivery_count of the delivery that finished
  killed_job_total_s      killed job's first PROCESSING -> its COMPLETED
  other_jobs_job_s        job_seconds of the jobs that were not killed (for comparison)
  completed / failed      over all jobs in the run
  autoscaler_actions      scale lines between the kill and the killed job's completion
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

    kill = json.loads((args.run_dir / "kill.json").read_text(encoding="utf-8"))["killed"]
    if not kill:
        raise SystemExit("no worker was killed in this run")
    killed_at = ts(kill["killed_at"])
    with (args.run_dir / "events.csv").open(encoding="utf-8") as fh:
        events = list(csv.DictReader(fh))

    first = next(
        e
        for e in events
        if e["status"] == "PROCESSING"
        and e["worker_id"] == kill["worker_id"]
        and e["delivery_count"] == "0"
    )
    video = first["video_id"]
    mine = [e for e in events if e["video_id"] == video]
    redelivered = [e for e in mine if e["status"] == "PROCESSING" and e["delivery_count"] != "0"]
    done = next((e for e in mine if e["status"] == "COMPLETED"), None)
    started = ts(first["occurred_at"])

    actions = []
    log = args.run_dir / "autoscaler.jsonl"
    if log.exists() and done:
        for line in log.read_text(encoding="utf-8").splitlines():
            entry = json.loads(line)
            if killed_at <= ts(entry["ts"]) <= ts(done["occurred_at"]):
                actions.append(
                    {
                        "ts": entry["ts"],
                        "msg": entry["msg"],
                        "direction": entry.get("direction"),
                        "workers_before": entry.get("workers_before"),
                        "workers_after": entry.get("workers_after"),
                    }
                )

    result = {
        "run": args.run_dir.as_posix(),
        "killed_container": kill["container"],
        "killed_video": video,
        "work_lost_s": round((killed_at - started).total_seconds(), 1),
        "redelivery_s": round((ts(redelivered[0]["occurred_at"]) - killed_at).total_seconds(), 1)
        if redelivered
        else None,
        "redelivered_to": redelivered[0]["worker_id"] if redelivered else None,
        "redelivered_count": int(done["delivery_count"]) if done else None,
        "killed_job_total_s": round((ts(done["occurred_at"]) - started).total_seconds(), 1)
        if done
        else None,
        "other_jobs_job_s": [
            float(e["job_seconds"])
            for e in events
            if e["status"] == "COMPLETED" and e["video_id"] != video and e["job_seconds"]
        ],
        "completed": sum(1 for e in events if e["status"] == "COMPLETED"),
        "failed": sum(1 for e in events if e["status"] == "FAILED"),
        "autoscaler_actions": actions,
    }
    text = json.dumps(result, indent=2)
    (args.run_dir / "kill-summary.json").write_text(text + "\n", encoding="utf-8")
    print(text)  # noqa: T201
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
