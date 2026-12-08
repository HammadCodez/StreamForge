# Operational scenario: rolling worker update, v1 to v2 (2026-12-08 UTC)

Software update while jobs are flowing: in-flight jobs finish on v1, new jobs run on v2, no job lost.

- **v1:** worker at commit `51a4356` (A2 FFmpeg command as written, built before workers carried a version label, so its events show no `worker_version`). **v2:** the commit that adds this folder, built with `WORKER_VERSION=v2` (capped bitrates, stereo audio, version label).
- **Host and settings:** as in `../autoscaler-burst/README.md` (i5-8350U, Docker capped at 5 GB, poll 10 s, max 3 workers, 60 s window).
- **Run:** autoscaler running, workers at 0, worker image = v1. `e2e/burst.py` published 9 jobs of `bbb-10s.mp4` (Big Buck Bunny, © Blender Foundation, CC-BY 3.0). Once 3 v1 workers were encoding, `WORKER_VERSION=v2 docker compose build worker` was the only action taken.
- **Raw files (`run1/`):** `events.csv` (every status event, with `worker_version`), `scaling.csv` (autoscaler gauges every 2 s, including `workers_draining` and `workers_outdated`), `autoscaler.jsonl` (the run's `scale`, `rollout` and `worker removed` log lines), `run.json`.
- **Summaries:** `summary.json` from `loadtest/summarise_burst.py`; `rollout.json` from `loadtest/summarise_rollout.py`. Nothing hand-entered.

## What happened (from the files above)

The autoscaler saw the v2 label on its next poll and sent SIGTERM to all 3 v1 workers. Each finished its current job (on the first delivery), took no new job, and was removed. Workers then started from the v2 image and took the remaining 6 jobs. `summary.json`: 9 completed, 0 failed, 0 redeliveries, `completed_by_version` 3 unversioned (v1) + 6 v2, `peak_containers` (running + draining) 3. `rollout.json`: drain 168 s (the rest of the in-flight v1 jobs), then 15.5 s with no worker before the first v2 job started.

## Impact (A3 §3.4)

- **Availability:** uploads and playback were not touched (only workers changed). Transcoding capacity fell to 0 for 15.5 s after the last v1 worker left: replacements start at the next 10 s poll, and draining workers count against the cap of 3, so no new worker starts while 3 are draining. Jobs waited in the queue; none were refused.
- **Reliability:** 0 lost, 0 failed, 0 retried. No worker was killed mid-job, so no encode was wasted. If one had been killed, the unacked job would have been redelivered (see the worker kill test).
- **Security:** no new access. The rollout uses the Docker socket the autoscaler already holds; v2 images are built locally from the repository, with the same non-root user and limits.
- **Cost:** no extra worker-seconds from the update itself: no surge containers and no re-encoded jobs. The 15.5 s gap adds delay, not cost.

## Findings

- **Encode speed varied about 5x on the host during this run.** Same clip and CPU limit: v1 jobs 204 s of transcoding (while the v2 image was also being built), the first v2 wave 279 s, the second v2 wave 56 s (`events.csv`, `transcode_seconds`). Not explained by the rollout. The host was slow until about 20:07 UTC and fast afterwards, matching an unexplained slowdown in `../autoscaler-burst/run1`. Host CPU clock sampling is needed before the scenario runs.
- **Worker health checks timed out (5 s) while the CPU was saturated** (3 encodes plus an image build). Compose takes no action on health status. A Kubernetes liveness probe would restart such workers, so the K3s level needs a longer probe timeout.
- Single run.
