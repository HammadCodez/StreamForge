"""Summarise a burst run written by e2e/burst.py: scaling latencies, worker peak, job times.

    python loadtest/summarise_burst.py docs/results/autoscaler-burst/run1

Writes summary.json next to the raw files and prints it. Definitions:
  scale_out_latency_s   jobs published -> first job started on a worker (A2: "enqueue to
                        worker running"; NFR-7 asks for <= 120 s)
  scale_in_latency_s    last job finished -> autoscaler reports 0 running workers
  queue_wait_s          per job, from the worker's PROCESSING event on first delivery
  job_s                 per job, whole job wall time from the COMPLETED event
  peak_containers       workers running + draining (rolling update: must stay <= cap)
  completed_by_version  COMPLETED events per worker_version (rolling update runs)
"""

import argparse
import csv
import json
import statistics
from collections import Counter
from datetime import datetime
from pathlib import Path


def ts(text: str) -> datetime:
    return datetime.fromisoformat(text)


def spread(values: list[float]) -> dict[str, float]:
    if not values:
        return {}
    return {
        "n": len(values),
        "min": round(min(values), 2),
        "median": round(statistics.median(values), 2),
        "max": round(max(values), 2),
    }


def summarise(run_dir: Path) -> dict[str, object]:
    run = json.loads((run_dir / "run.json").read_text(encoding="utf-8"))
    with (run_dir / "events.csv").open(encoding="utf-8") as fh:
        events = list(csv.DictReader(fh))
    with (run_dir / "scaling.csv").open(encoding="utf-8") as fh:
        scaling = list(csv.DictReader(fh))

    published = ts(run["published_at"])
    starts = [ts(e["occurred_at"]) for e in events if e["status"] == "PROCESSING"]
    finishes = [ts(e["occurred_at"]) for e in events if e["status"] in ("COMPLETED", "FAILED")]
    last_finish = max(finishes) if finishes else None
    zero_after = [
        ts(s["ts_utc"])
        for s in scaling
        if last_finish and ts(s["ts_utc"]) > last_finish and float(s["workers_running"]) == 0
    ]
    first_delivery = [
        e for e in events if e["status"] == "PROCESSING" and e["delivery_count"] == "0"
    ]
    completed = [e for e in events if e["status"] == "COMPLETED"]
    return {
        "run": run_dir.as_posix(),
        "clips": run.get("clips", run.get("clip")),
        "jobs": run["jobs"],
        "completed": len(completed),
        "failed": sum(1 for e in events if e["status"] == "FAILED"),
        "redeliveries": sum(
            1 for e in events if e["status"] == "PROCESSING" and e["delivery_count"] != "0"
        ),
        "peak_workers": max((float(s["workers_running"]) for s in scaling), default=0),
        "peak_containers": max(
            (float(s["workers_running"]) + float(s.get("workers_draining") or 0) for s in scaling),
            default=0,
        ),
        "completed_by_version": dict(
            Counter(e.get("worker_version") or "unversioned" for e in completed)
        ),
        "scale_out_latency_s": round((min(starts) - published).total_seconds(), 1)
        if starts
        else None,
        "burst_duration_s": round((last_finish - published).total_seconds(), 1)
        if last_finish
        else None,
        "scale_in_latency_s": round((min(zero_after) - last_finish).total_seconds(), 1)
        if zero_after
        else None,
        "queue_wait_s": spread(
            [float(e["queue_wait_seconds"]) for e in first_delivery if e["queue_wait_seconds"]]
        ),
        "job_s": spread([float(e["job_seconds"]) for e in completed if e["job_seconds"]]),
        "commit": run.get("commit"),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run_dir", nargs="+", type=Path)
    args = parser.parse_args()
    for run_dir in args.run_dir:
        summary = summarise(run_dir)
        text = json.dumps(summary, indent=2)
        (run_dir / "summary.json").write_text(text + "\n", encoding="utf-8")
        print(text)  # noqa: T201
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
