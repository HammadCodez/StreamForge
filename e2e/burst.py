"""Publish a burst of transcode jobs and record how the worker pool responds.

Stands in for the event-bridge (jobs are published directly) until uploads go through the
API. Writes raw evidence, nothing summarised:
  events.csv    every status event (video, status, worker, delivery, timings)
  scaling.csv   autoscaler view every SAMPLE_S: queue ready/unacked, workers running/desired
  run.json      clip, job count, publish time, end time

    docker compose --profile test run --rm e2e python -m e2e.burst \
        --clip /samples/bbb-10s.mp4 --jobs 6 --out /results/autoscaler-burst/run1
"""

from __future__ import annotations

import argparse
import csv
import json
import logging
import os
import sys
import time
import urllib.request
from pathlib import Path

import pika.exceptions

from e2e import pipeline
from shared.contracts.messages import JobStatus, StatusEvent, TranscodeJob, utc_now

log = logging.getLogger("burst")

AUTOSCALER_METRICS_URL = os.environ.get("AUTOSCALER_METRICS_URL", "http://autoscaler:9101/metrics")
SAMPLE_S = 2.0
METRIC_PREFIX = "streamforge_autoscaler_"
DEFAULT_TIMEOUT_S = 3600


def autoscaler_sample() -> dict[str, float]:
    """Current queue and worker gauges as the autoscaler sees them."""
    with urllib.request.urlopen(AUTOSCALER_METRICS_URL, timeout=5) as resp:  # noqa: S310
        text = resp.read().decode()
    wanted = {
        'queue_messages{state="ready"}': "queue_ready",
        'queue_messages{state="unacked"}': "queue_unacked",
        "workers_running": "workers_running",
        "workers_desired": "workers_desired",
        "workers_draining": "workers_draining",
        "workers_outdated": "workers_outdated",
    }
    sample: dict[str, float] = {}
    for line in text.splitlines():
        if not line.startswith(METRIC_PREFIX):
            continue
        name, _, value = line.removeprefix(METRIC_PREFIX).rpartition(" ")
        if name in wanted:
            sample[wanted[name]] = float(value)
    return sample


def write_event(writer: csv.DictWriter[str], event: StatusEvent) -> None:
    writer.writerow(
        {
            "occurred_at": event.occurred_at.isoformat(),
            "video_id": event.video_id,
            "status": event.status.value,
            "worker_id": event.worker_id,
            "worker_version": event.worker_version or "",
            "delivery_count": event.delivery_count,
            "queue_wait_seconds": event.queue_wait_seconds,
            "transcode_seconds": event.transcode_seconds,
            "job_seconds": event.job_seconds,
            "error": event.error or "",
        }
    )


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    # Several clips are assigned round-robin, so a burst can mix short and long jobs
    parser.add_argument("--clip", type=Path, nargs="+", required=True)
    parser.add_argument("--jobs", type=int, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--timeout", type=float, default=DEFAULT_TIMEOUT_S)
    # Arrival pattern: 0 publishes all at once; N publishes evenly over N seconds
    parser.add_argument("--spread-s", type=float, default=0.0)
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s", stream=sys.stdout)
    for noisy in ("pika", "botocore", "boto3", "s3transfer", "urllib3"):
        logging.getLogger(noisy).setLevel(logging.WARNING)

    args.out.mkdir(parents=True, exist_ok=True)
    pipeline.drain_all()  # leftovers from earlier runs are not part of this one

    jobs: list[TranscodeJob] = []
    for i in range(args.jobs):
        job = pipeline.new_job()
        pipeline.upload_raw(job, args.clip[i % len(args.clip)])
        jobs.append(job)
    log.info("uploaded %d jobs from %s", len(jobs), [c.name for c in args.clip])

    # Job i is published at start + i * spread / jobs; publish() stamps enqueued_at at that
    # moment, so each job's queue wait is its own
    published_at = utc_now()
    start = time.monotonic()
    schedule = [start + i * args.spread_s / len(jobs) for i in range(len(jobs))]
    unpublished = list(zip(schedule, jobs, strict=True))

    def publish_due() -> None:
        while unpublished and unpublished[0][0] <= time.monotonic():
            pipeline.publish(unpublished.pop(0)[1])
        if not unpublished:
            log.info("published %d jobs over %.0fs", len(jobs), args.spread_s)

    publish_due()
    pending = {job.video_id for job in jobs}
    completed_at = None
    deadline = time.monotonic() + args.timeout
    event_fields = [
        "occurred_at",
        "video_id",
        "status",
        "worker_id",
        "worker_version",
        "delivery_count",
        "queue_wait_seconds",
        "transcode_seconds",
        "job_seconds",
        "error",
    ]
    scale_fields = [
        "ts_utc",
        "queue_ready",
        "queue_unacked",
        "workers_running",
        "workers_desired",
        "workers_draining",
        "workers_outdated",
    ]
    try:
        with (
            (args.out / "events.csv").open("w", newline="", encoding="utf-8") as ef,
            (args.out / "scaling.csv").open("w", newline="", encoding="utf-8") as sf,
        ):
            events = csv.DictWriter(ef, fieldnames=event_fields)
            scaling = csv.DictWriter(sf, fieldnames=scale_fields)
            events.writeheader()
            scaling.writeheader()
            # Run until every job finished AND the pool has scaled back to zero
            while time.monotonic() < deadline:
                if unpublished:
                    publish_due()
                try:
                    drained = pipeline.drain_all()
                except pika.exceptions.AMQPError as exc:
                    # Events wait in the durable tap queue, so a missed read loses nothing:
                    # the next loop takes them. A measured run must not die on one slow read.
                    log.warning("status read failed, retrying next loop: %s", exc)
                    drained = []
                for event in drained:
                    write_event(events, event)
                    if event.status in (JobStatus.COMPLETED, JobStatus.FAILED):
                        pending.discard(event.video_id)
                ef.flush()
                try:
                    sample = autoscaler_sample()
                    scaling.writerow({"ts_utc": utc_now().isoformat(), **sample})
                    sf.flush()
                except OSError as exc:
                    log.warning("autoscaler metrics unavailable: %s", exc)
                    sample = {}
                if not pending and completed_at is None:
                    completed_at = utc_now()
                    log.info("all %d jobs finished", len(jobs))
                if completed_at is not None and sample.get("workers_running") == 0:
                    log.info("pool back at zero workers")
                    break
                # Wake early for the next scheduled publish
                next_due = unpublished[0][0] - time.monotonic() if unpublished else SAMPLE_S
                time.sleep(max(0.05, min(SAMPLE_S, next_due)))
            else:
                log.error("timed out with %d jobs pending", len(pending))
    finally:
        for job in jobs:
            pipeline.cleanup(job)
        (args.out / "run.json").write_text(
            json.dumps(
                {
                    "clips": [c.name for c in args.clip],
                    "jobs": len(jobs),
                    "spread_s": args.spread_s,
                    "published_at": published_at.isoformat(),
                    "all_finished_at": completed_at.isoformat() if completed_at else None,
                    "ended_at": utc_now().isoformat(),
                    "unfinished": len(pending),
                    "commit": os.environ.get("GIT_COMMIT", "unknown"),
                },
                indent=2,
            ),
            encoding="utf-8",
        )
    return 0 if not pending else 1


if __name__ == "__main__":
    raise SystemExit(main())
