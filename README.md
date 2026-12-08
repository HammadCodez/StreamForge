# StreamForge

Distributed cloud-native video transcoding and adaptive streaming pipeline. Raw lecture videos are uploaded straight to S3-compatible object storage, transcoded by an elastic pool of FFmpeg workers into an HLS ladder (1080p, 720p, 480p, 360p), and played back through an Nginx edge cache.

SE-315 Cloud Computing, NUST, Fall 2026. Track B: Solutions on Cloud.

## Stack

All free and open source: Python (FastAPI), PostgreSQL 16, RustFS (S3-compatible), RabbitMQ 4, FFmpeg, Nginx, Hls.js, Docker Compose, Prometheus, Grafana.

## Prerequisites

- Docker Desktop (or Docker Engine) with Compose v2
- At least 4 CPUs and 5 GB of memory assigned to Docker (infrastructure plus 3 workers at 1.5 GB each). On Windows, Docker's memory is set by `memory=` in `%USERPROFILE%\.wslconfig`.

## Quick start

```bash
cp .env.example .env      # then replace every change-me value
docker compose up -d
docker compose ps         # every service should be healthy
```

| Service          | URL                       | Exposed to        |
| ---------------- | ------------------------- | ----------------- |
| Gateway (Nginx)  | http://localhost:8080     | host              |
| RabbitMQ console | http://127.0.0.1:15672    | this machine only |
| RustFS console   | http://127.0.0.1:9001     | this machine only |

Stop with `docker compose down`. `docker compose down -v` also deletes all data.

On start, two one-shot containers prepare the stack and exit with code 0:

- `broker-init` declares the RabbitMQ exchanges and queues (job queue with a 3-retry limit and a dead-letter queue, status events).
- `storage-init` creates the `raw-uploads` and `transcoded-streams` buckets and attaches the upload notification.

## Transcode worker

`worker` takes one job at a time from `video_transcode_queue`, checks the upload with ffprobe, runs the FFmpeg HLS ladder (1080p 5000k, 720p 2800k, 480p 1400k, 360p 800k, AAC 128k, 4 s segments) and writes `master.m3u8`, the variant playlists, segments and a thumbnail to `transcoded-streams/{tenant_id}/{video_id}/hls/`. It reports `PROCESSING`, `COMPLETED` or `FAILED` on the `streamforge.status` exchange and acknowledges the job only after the output is uploaded.

- A failed job has its partial output deleted and is retried; after 1 attempt + 3 retries it goes to `video_transcode_dlq`.
- An upload that is not a valid video (or has no audio track) is marked `FAILED` at once, without retries.
- A duplicate job for a finished video is skipped.
- `SIGTERM` lets the current job finish before the worker exits.
- Limits: 2 CPUs, 1536 MiB (sized from measurements in `docs/results/worker-memory/`). Metrics on `:9100/metrics`, health on `:9100/health` (internal network only).

```bash
docker compose up -d --scale worker=2   # more workers (max 3 on a laptop)
docker compose logs -f worker           # JSON lines, one per event, with video_id
```

## Test clips

End-to-end checks use Big Buck Bunny (© Blender Foundation, CC-BY 3.0). Download `bbb_sunflower_1080p_30fps_normal.mp4.zip` from https://download.blender.org/demo/movies/BBB/, unzip it, and cut the clips into `samples/` (gitignored) with the worker image's FFmpeg:

```bash
docker run --rm --entrypoint ffmpeg -v "/path/to/unzipped:/in:ro" -v "$PWD/samples:/out" \
  streamforge-worker -y -i /in/bbb_sunflower_1080p_30fps_normal.mp4 -t 30 -c copy /out/bbb-30s.mp4
```

## End-to-end checks

With the stack up and exactly one worker:

```bash
docker compose --profile test run --rm e2e                  # worker pipeline tests (about 3 min)
docker compose --profile test run --rm e2e python -m e2e.run_clip /samples/bbb-30s.mp4   # one clip, prints status events
```

The tests upload a clip, publish the job the event-bridge will publish, and check: the HLS ladder is produced; a repeated job is skipped; a non-video upload is rejected before FFmpeg runs; a job failing every attempt reaches the dead-letter queue with partial output deleted. Each test deletes what it created. Killing a worker mid-encode (`docker kill` on the busy worker while a second one runs) shows the job redelivered and completed.

On Windows Git Bash, prefix commands that pass container paths (`/samples/...`) with `MSYS_NO_PATHCONV=1`.

## Development checks

```bash
python -m venv .venv && .venv/Scripts/pip install pytest ruff pyyaml pydantic pydantic-settings   # Windows path; bin/ on Linux
.venv/Scripts/python -m ruff check . && .venv/Scripts/python -m ruff format --check .
.venv/Scripts/python -m pytest tests/unit

# Type checks run in a container on the services' Python version
docker build -t streamforge-devtools -f infra/devtools/Dockerfile .
docker run --rm -v "$PWD:/src:ro" streamforge-devtools
```

## Status

Infrastructure and transcode worker. API, event-bridge, autoscaler and frontend are being added.
