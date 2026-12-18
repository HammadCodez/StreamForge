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
| Web app and API (gateway) | http://localhost:8080     | host              |
| RabbitMQ console | http://127.0.0.1:15672    | this machine only |
| RustFS console   | http://127.0.0.1:9001     | this machine only |
| Grafana          | http://127.0.0.1:3000     | this machine only |
| Prometheus       | http://127.0.0.1:9090     | this machine only |

Stop with `docker compose down`. `docker compose down -v` also deletes all data.

On start, two one-shot containers prepare the stack and exit with code 0:

- `broker-init` declares the RabbitMQ exchanges and queues (job queue with a 3-retry limit and a dead-letter queue, status events).
- `storage-init` creates the `raw-uploads` and `transcoded-streams` buckets and attaches the upload notification.
- `api-migrate` applies the database migrations (Alembic) before the API starts.

## Web app

Open http://localhost:8080 and sign in with an account created as described under API. The app is a Next.js + TypeScript static export (`frontend/`). The gateway image builds it (`infra/nginx/Dockerfile`: type check, lint, `next build`) and serves the files with Nginx, so no Node process runs in the stack.

| Screen | Path | Who |
| --- | --- | --- |
| Library | `/` | everyone: finished videos of their university |
| Watch | `/watch?v=<id>` | everyone: Hls.js player with a Stream panel showing the quality playing, its bitrate, the bandwidth estimate, the buffer, a quality picker and the last switches |
| Studio | `/studio` | creators (own videos) and admins (all): every status, refreshed while anything is in progress |
| Upload | `/studio/upload` | creators, admins: straight to storage with progress |
| Video status | `/studio/video?id=<id>` | owner, admins: live pipeline steps with timings, renditions, retry, rename, delete |
| Users | `/admin/users` | admins: add (temporary password shown once), change role, reset password, deactivate |
| Account | `/account` | everyone: details, password change (forced after a temporary password) |

The app's API types are generated from `frontend/lib/openapi.json`, the API's own OpenAPI schema. An integration test fails if that file falls behind the API. Regenerate it with the command in `tests/integration/test_api_contract.py`.

## API

FastAPI service behind the gateway at `http://localhost:8080/api/v1`. It is the only service that writes to PostgreSQL. Its internal routes and `/metrics` are not reachable through the gateway.

There is no sign-up. An operator creates each university (tenant) and its first admin from the command line. The command prints a temporary password once:

```bash
docker compose exec api python -m api.tenant_cli create --name "NUST" \
  --admin-email admin@nust.edu.pk --admin-name "Admin"
docker compose exec api python -m api.tenant_cli delete --tenant-id <uuid>   # removes the tenant's rows
```

The admin signs in with `POST /api/v1/auth/login`. Until they choose a new password (`POST /api/v1/me/password`), every route except `/me` answers 403 `password_change_required`. Admins then add creators and viewers with `POST /api/v1/admin/users`, and each new user gets a one-time temporary password. Deactivating a user or changing their role takes effect on their next request, not when their token expires.

The gateway limits sign-in to 10 requests a minute per client IP (burst 10) and upload-init to 30 a minute (burst 20).

## Uploads and the event-bridge

1. The browser asks the API for an upload URL with `POST /api/v1/videos/upload-init`. The video is created as `PENDING`, and the response holds a presigned PUT that is valid for 15 minutes.
2. The browser uploads the file straight to storage through the gateway (`/raw-uploads/...`). The file never passes through the API. The file size is part of the signature, so storage refuses a body larger or smaller than the size declared at upload-init. The gateway allows only PUT on that path.
3. RustFS sends an `s3:ObjectCreated` webhook to `event-bridge`, with a bearer token. The bridge asks the API to claim the upload, and the API locks the video's row. Only the first claim of a `PENDING` video is told to publish, so a repeated or replayed webhook still makes one job. The bridge publishes the job with publisher confirms and the video becomes `QUEUED`.
4. The worker's status events are recorded by the API: `PROCESSING`, then `COMPLETED` or `FAILED`. Statuses only move forward.

Safety nets:

- **Bridge or API down:** if the bridge answers 503, RustFS redelivers the webhook (about every 9 s, measured), and it keeps events it could not deliver.
- **Reconciliation:** the API checks every minute.
  - A video stuck in `UPLOADED` for 10 minutes is published again.
  - A `PENDING` video whose file is in storage after its upload URL has expired had its webhook lost, so it is claimed and published.
  - An upload not finished within 24 hours is marked `FAILED`.
- **Dead letters:** a job that exhausts its retries is copied to `api_dead_letters`, and the API marks its video `FAILED`. The creator can retry it with `POST /api/v1/videos/{id}/retry`. Retry is refused for files that are not videos.

## Transcode worker

`worker` takes one job at a time from `video_transcode_queue`, checks the upload with ffprobe, runs the FFmpeg HLS ladder (1080p 5000k, 720p 2800k, 480p 1400k, 360p 800k, peaks capped at 1.07x; stereo AAC 128k; 4 s segments) and writes `master.m3u8`, the variant playlists, segments and a thumbnail to `transcoded-streams/{tenant_id}/{video_id}/hls/`. It reports `PROCESSING`, `COMPLETED` or `FAILED` on the `streamforge.status` exchange and acknowledges the job only after the output is uploaded.

- A failed job has its partial output deleted and is retried; after 1 attempt + 3 retries it goes to `video_transcode_dlq`.
- An upload that is not a valid video is marked `FAILED` at once, without retries.
- An upload without audio gets a silent stereo track; with several audio tracks, the first is used.
- A duplicate job for a finished video is skipped.
- `SIGTERM` lets the current job finish before the worker exits.
- Limits: 2 CPUs, 1536 MiB (sized from measurements in `docs/results/worker-memory/`). Metrics on `:9100/metrics`, health on `:9100/health` (internal network only).

```bash
docker compose logs -f worker           # JSON lines, one per event, with video_id
```

## Playback and the edge cache

1. A signed-in user who can see a `COMPLETED` video asks for `GET /api/v1/videos/{id}/playback`. A video that is not finished gets `409`; another university's video gets `404`.
2. The API answers with a signed link, valid for 4 hours: `/hls/<signature>/<expiry>/<tenant>/<video>/master.m3u8`. The signature is nginx `secure_link` MD5 over the expiry, the video and `HLS_LINK_SECRET`.
3. The gateway checks the signature (tampered `403`, expired `410`) and serves the file from its edge cache (`proxy_cache`, 1 GB, `X-Cache-Status` header). On a miss it reads from `hls-origin`, which is NGINX's open-source S3 gateway, the only reader of `transcoded-streams`. The signature is part of the path, so the playlists' relative URLs (`v0/index.m3u8`, `v0/seg_000.ts`) are covered by one link and need no further API calls.

The cache is keyed on the file, not the link, so every viewer of a video shares one cached copy. Playback lines in the gateway log leave the signature out. A link keeps working until it expires even if the video is deleted; the API stops issuing new links at once.

## Autoscaler

Workers start at 0. `autoscaler` polls the job queue through the RabbitMQ management API every 10 s and keeps one worker per job in the system (waiting + in progress), from 0 up to 3:

- **Scale out** at once, with `docker compose up --scale worker=N`.
- **Scale in** only to the highest count needed during the last 60 s (a stabilisation window), and only by stopping **idle** workers. Each worker reports whether it holds a job on `:9100/metrics`; busy workers are never stopped. (Compose's own scale-down stops the newest container even if it is mid-encode.)
- Every scale action is one JSON log line (`"msg": "scale"`) with the queue depth and the worker count before and after. Gauges on `:9101/metrics`: queue depth, workers running and desired, scale events.

```bash
docker compose logs -f autoscaler       # scale events
```

The autoscaler mounts the Docker socket, which gives it control of the Docker host; no other service has it, and it publishes no port. Settings (`POLL_INTERVAL_S`, `MAX_WORKERS`, `COOLDOWN_S`) are environment variables.

### Rolling worker update

Each worker image carries a version (`WORKER_VERSION` build arg, an OCI label, and `worker_version` in every status event). To roll out a new worker, rebuild it with a new version while jobs keep flowing:

```bash
WORKER_VERSION=v2 docker compose build worker
```

Within one poll the autoscaler sends `SIGTERM` to every worker started from an older version. Each finishes its current job, takes no new one, and is removed; new workers start from the v2 image as the old ones leave. Old and new workers run side by side, draining workers count against the cap of 3, and every retirement is logged as `"msg": "rollout"`. No step needs a job to be retried.

While the autoscaler runs, start or update other services by name (`docker compose up -d gateway`). A bare `docker compose up -d` resets `worker` to its declared 0 replicas (running jobs still finish first).

## Monitoring

`prometheus` scrapes every service's `/metrics` every 10 s: the API, the event-bridge, the autoscaler, each worker (found through the Compose DNS name `worker`, so replicas appear and disappear with scaling), RabbitMQ's Prometheus plugin and `cadvisor` (CPU and memory per container, labelled with the Compose service). `grafana` is provisioned from `infra/grafana/` with the **StreamForge pipeline** dashboard as its home page. Sign in with `GRAFANA_ADMIN_USER` / `GRAFANA_ADMIN_PASSWORD` from `.env` (Grafana keeps the password from its first start, in the `grafanadata` volume).

The dashboard has four rows:

- **Elasticity:** queue depth (waiting, in progress) against workers running, desired and scraped; jobs waiting; workers; dead-lettered jobs; jobs completed.
- **Jobs:** job duration p50/p95, queue wait p50/p95, stage time p95, outcomes, upload events and scale actions.
- **API:** latency p95 by route, requests and 5xx share.
- **Containers:** CPU, memory and container count per service; every queue's depth.

The dashboard and Prometheus config are files in the repo. Grafana reads the dashboard when it starts, so after editing it run `docker compose restart grafana`; after editing `prometheus.yml`, `docker compose restart prometheus`. cAdvisor runs as root with read-only mounts and no `--privileged`; it only keeps series from this Compose project. It takes up to a minute to notice a removed container, so the container-count panel lags; the worker count in the Elasticity row comes from the autoscaler and from Prometheus' own discovery.

Dashboard screenshot (stack up):

```bash
docker compose --profile test run --rm -e GRAFANA_ADMIN_USER -e GRAFANA_ADMIN_PASSWORD     -e FROM=now-30m -v "$PWD/docs/results/monitoring:/out" browser python e2e/browser/grafana_dashboard.py
```

## Test clips

End-to-end checks use Big Buck Bunny (© Blender Foundation, CC-BY 3.0). Download `bbb_sunflower_1080p_30fps_normal.mp4.zip` from https://download.blender.org/demo/movies/BBB/, unzip it, and cut the clips into `samples/` (gitignored) with the worker image's FFmpeg:

```bash
docker run --rm --entrypoint ffmpeg -v "/path/to/unzipped:/in:ro" -v "$PWD/samples:/out" \
  streamforge-worker -y -i /in/bbb_sunflower_1080p_30fps_normal.mp4 -t 30 -c copy /out/bbb-30s.mp4
```

## End-to-end checks

The worker tests drive the worker alone: they publish jobs themselves and read status events from their own queue. They read one worker's metrics, and their jobs have no video in the API (a running API would remove their output as belonging to a deleted video). So pause the autoscaler and the API, and pin one worker first:

```bash
docker compose stop autoscaler api && docker compose up -d --no-deps --scale worker=1 worker
```

Afterwards: `docker compose start api autoscaler`.

Then:

```bash
docker compose --profile test run --rm e2e                  # worker pipeline tests (about 3 min)
docker compose --profile test run --rm e2e python -m e2e.run_clip /samples/bbb-30s.mp4   # one clip, prints status events
```

The tests upload a clip, publish the job the event-bridge will publish, and check: the HLS ladder is produced; a repeated job is skipped; a non-video upload is rejected before FFmpeg runs; a job whose upload is missing (deleted video) fails at once, without retries; a job failing every attempt (its bucket does not exist) reaches the dead-letter queue with partial output deleted. Each test deletes what it created. Killing a worker mid-encode (`docker kill` on the busy worker while a second one runs) shows the job redelivered and completed.

Autoscaling burst (autoscaler running, workers at 0); writes raw CSVs, then summarise:

```bash
GIT_COMMIT=$(git rev-parse --short HEAD) docker compose --profile test run --rm e2e \
  python -m e2e.burst --clip /samples/bbb-10s.mp4 --jobs 6 --out /results/autoscaler-burst/run1
python loadtest/summarise_burst.py docs/results/autoscaler-burst/run1
```

Workload scenarios (A3 table): `run_scenario.py` runs one scenario several times, each run wrapped in the host sampler and `docker stats`; `summarise_scenario.py` builds the table (per run, then mean and range). Low = 2 jobs at once + 10 viewers, Normal = 10 jobs over 5 minutes + 50 viewers, Peak = 40 jobs over 1 minute + 200 viewers, all jobs `bbb-10s.mp4`. Before measured runs, pause Windows Update, close other applications and stay on mains power.

Viewers are k6 (`loadtest/viewers.js`, the `viewers` test service). Before the first run, a temporary tenant uploads `bbb-30s.mp4` through the API and asks for its signed playback link. Each viewer then plays that stream through the gateway's edge cache at playback pace, on one fixed rendition per viewer spread over the ladder (no adaptive switching). The viewers start just before each burst and stop when it ends. Each run's `viewers.json` holds aggregates only: requests, segment fetch times, late segments (slower than the segment's own 4 s, so a player would rebuffer), failures, cache hits and bytes. The link is never logged or written. The video and tenant are deleted after the last run. Use `--no-viewers` for uploads only.

```bash
python loadtest/run_scenario.py --scenario peak --runs 3
python loadtest/summarise_scenario.py docs/results/scenarios/peak
python loadtest/viewer_video.py --viewers 10 --seconds 60 --out docs/results/<dir>   # viewers alone, a quick check
```

Failure recovery: kill a worker mid-transcode during a burst and record what happens:

```bash
python loadtest/kill_scenario.py --out docs/results/worker-kill/run1 -- \
  docker compose --profile test run --rm e2e python -m e2e.burst --clip /samples/bbb-30s.mp4 \
  --jobs 2 --out /results/worker-kill/run1
python loadtest/summarise_kill.py docs/results/worker-kill/run1
```

On a Windows host, wrap a measured run in `loadtest/sample_host.py` to record the CPU clock (performance %, thermal limits) and power source beside the job times. A laptop that slows down under heat makes jobs slower with no change in the system:

```bash
python loadtest/sample_host.py --out docs/results/host-clock/burst6-run1 -- \
  docker compose --profile test run --rm e2e python -m e2e.burst --clip /samples/bbb-10s.mp4 \
  --jobs 6 --out /results/host-clock/burst6-run1
python loadtest/summarise_host.py docs/results/host-clock/burst6-run1   # clock per job
```

On Windows Git Bash, prefix commands that pass container paths (`/samples/...`) with `MSYS_NO_PATHCONV=1`.

## Development checks

```bash
python -m venv .venv && .venv/Scripts/pip install pytest ruff pyyaml pydantic pydantic-settings   # Windows path; bin/ on Linux
.venv/Scripts/python -m ruff check . && .venv/Scripts/python -m ruff format --check .
.venv/Scripts/python -m pytest tests/unit

# Integration tests: need the stack up (docker compose up -d) and the requests package.
# They create test tenants and delete them afterwards. Wait a minute between runs (login rate limit).
.venv/Scripts/python -m pytest tests/integration
# includes the demo path in a real browser (Google Chrome in the `browser` test image):
# set BROWSER_SCREENSHOTS=<dir> to keep its screenshots

# Web app checks without building the gateway image
docker run --rm -v "$PWD/frontend:/app" -w /app node:24.22.3-alpine3.24 sh -c "npm ci && npm run typecheck && npm run lint"

# Type checks run in a container on the services' Python version
docker build -t streamforge-devtools -f infra/devtools/Dockerfile .
docker run --rm -v "$PWD:/src:ro" streamforge-devtools
```

## Status

Infrastructure, transcode worker, Compose autoscaler, API, event-bridge, playback through the edge cache and the web app: a clip uploaded in the browser is transcoded and plays with visible quality switching. Monitoring: Prometheus scrapes every service, cAdvisor and RabbitMQ, and Grafana shows queue depth against worker count, job and queue times, API latency and per-container CPU and memory. Measured scenario runs come next.
