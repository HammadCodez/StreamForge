"""Worker metrics. Served with /health by shared.health."""

from prometheus_client import Counter, Gauge, Histogram, Info

# Job durations on a laptop range from seconds (short clip) to tens of minutes
STAGE_BUCKETS = (1, 2, 5, 10, 30, 60, 120, 300, 600, 1200, 1800, 3600)
WAIT_BUCKETS = (0.5, 1, 2, 5, 10, 30, 60, 120, 300, 600, 1800)
# The main loop ticks about once a second; this long without a tick means it is stuck
LIVENESS_STALE_S = 60

# Label values, listed once so every series exists (at 0) from the moment a worker starts
OUTCOMES = ("completed", "invalid", "failed_retry", "failed_final", "skipped", "poison")
STAGES = ("download", "probe", "transcode", "thumbnail", "upload")

JOBS = Counter("streamforge_worker_jobs_total", "Jobs handled, by outcome", ["outcome"])
STAGE_SECONDS = Histogram(
    "streamforge_worker_stage_seconds", "Time per job stage", ["stage"], buckets=STAGE_BUCKETS
)
# Whole job, download to upload done: the job-duration p50/p95 panel reads this
JOB_SECONDS = Histogram(
    "streamforge_worker_job_seconds", "Completed job time, all stages", buckets=STAGE_BUCKETS
)
QUEUE_WAIT = Histogram(
    "streamforge_worker_queue_wait_seconds",
    "Enqueue to worker start",
    buckets=WAIT_BUCKETS,
)
# The autoscaler reads this to remove only idle workers on scale-in
BUSY = Gauge("streamforge_worker_busy", "1 while a job is running")
# streamforge_worker_info{version=...}: which image version this worker runs
BUILD = Info("streamforge_worker", "Worker build")


def init_series() -> None:
    """Create every labelled series at 0. Workers live only while jobs exist, so a series
    first seen at 1 would make Prometheus' increase() miss that worker's first job."""
    for outcome in OUTCOMES:
        JOBS.labels(outcome)
    for name in STAGES:
        STAGE_SECONDS.labels(name)
