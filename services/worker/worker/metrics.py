"""Worker metrics. Served with /health by shared.health."""

from prometheus_client import Counter, Gauge, Histogram, Info

# Job durations on a laptop range from seconds (short clip) to tens of minutes
STAGE_BUCKETS = (1, 2, 5, 10, 30, 60, 120, 300, 600, 1200, 1800, 3600)
WAIT_BUCKETS = (0.5, 1, 2, 5, 10, 30, 60, 120, 300, 600, 1800)
# The main loop ticks about once a second; this long without a tick means it is stuck
LIVENESS_STALE_S = 60

JOBS = Counter("streamforge_worker_jobs_total", "Jobs handled, by outcome", ["outcome"])
STAGE_SECONDS = Histogram(
    "streamforge_worker_stage_seconds", "Time per job stage", ["stage"], buckets=STAGE_BUCKETS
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
