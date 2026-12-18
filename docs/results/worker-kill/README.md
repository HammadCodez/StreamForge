# Operational scenario: worker killed mid-transcode (2026-12-08 UTC)

Failure recovery under the autoscaler: a worker is SIGKILLed while encoding (no chance to finish, clean up or acknowledge), and the job must still complete.

- **Host and settings:** as in `../autoscaler-burst/README.md`; on mains power, no thermal limit during either run (`host-summary.json`).
- **Run:** autoscaler running, workers at 0. `e2e/burst.py` published 2 jobs of `bbb-30s.mp4` (Big Buck Bunny, © Blender Foundation, CC-BY 3.0). `loadtest/kill_scenario.py` ran `docker kill` on the first worker that had held a job for 30 s. The whole run was wrapped in `loadtest/sample_host.py`.
- **Raw files per run:** `kill.json` (container, its `worker_id`, kill time), `events.csv`, `scaling.csv`, `autoscaler.jsonl`, `host.csv` / `host.json`, `run.json`. Run 2 also has `docker-events.jsonl` (worker container lifecycle). In run 1, Docker's 256-event buffer had already dropped the kill, because the busy probes are `docker exec` calls; the lifecycle file was added for run 2.
- **Summaries:** `kill-summary.json` (`loadtest/summarise_kill.py`), `summary.json`, `host-summary.json`. Nothing hand-entered.
- **Code:** uncommitted on top of `a12fb3c` (recorded as `a12fb3c-dirty`); the code is the commit that adds this folder.

## What happened (from the files above)

The killed worker's AMQP connection dropped, so RabbitMQ put its unacknowledged job back in the queue. On its next poll the autoscaler saw 2 jobs and 1 worker. It removed the dead container (in run 2, `docker-events.jsonl`: `die` exit 137, then `destroy` 9 s later, then a new container `create`; the dead one was not restarted) and started a replacement. The replacement took the job as delivery 1 and completed it. The other job ran on undisturbed.

| | run 1 | run 2 |
| --- | --- | --- |
| Encoding thrown away (start to kill) | 34.1 s | 32.5 s |
| Kill to job restarted on another worker | 12.2 s | 16.3 s |
| Killed job, first start to COMPLETED | 153.8 s | 168.7 s |
| Undisturbed job, whole job | 124.3 s | 151.4 s |
| Completed / failed / in DLQ | 2 / 0 / 0 | 2 / 0 / 0 |

## Impact (A3 §3.4)

- **Availability:** uploads and playback were unaffected; transcoding capacity dropped by one worker for one poll (about 10 s) plus container start. The killed job finished about 30 to 45 s later than an undisturbed one.
- **Reliability:** no job lost. Acknowledging only after upload (A2 §2.4) makes the kill a redelivery, not a loss. The kill used one of the job's 3 retries (quorum queue delivery limit). A job that kept killing its worker would reach the dead-letter queue after 4 deliveries instead of looping.
- **Security:** nothing new. A crashed worker leaves no credentials or partial output behind: output is uploaded only after the encode, and local scratch is cleared when a worker starts.
- **Cost:** the wasted encode, about 33 s of worker time per kill, is about $0.0009 at the A2 reference price ($0.0987 per worker-hour).

Two runs. This scenario proves a mechanism; it is not part of the Low/Normal/Peak averages.
