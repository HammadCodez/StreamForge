# Workload scenarios

The measured runs behind the A3 workload table. Every figure in `scenario-table.md` is computed by `loadtest/summarise_scenario.py` from the raw files in each `run<N>/` folder. None is typed by hand.

## Scenarios

Each scenario runs 3 times, and the table reports every run plus the mean and the range.

- **Low:** 2 uploads at once, 10 viewers.
- **Normal:** 10 uploads spread over 5 minutes, 50 viewers.
- **Peak:** 40 uploads over 1 minute, 200 viewers.

Uploads are `samples/bbb-10s.mp4` (Big Buck Bunny, CC-BY, Blender Foundation). Each job is published straight to the transcode queue, the same message the event-bridge publishes after an upload. The upload request itself and the storage webhook are not part of these runs.

Viewers are k6 (`loadtest/viewers.js`). They all watch one `samples/bbb-30s.mp4` stream, uploaded through the API before the first run, through the gateway's edge cache. Each viewer:

- requests each 4-second segment once the previous segment's video time has passed (playback pace);
- stays on one rendition, with viewers spread evenly over 1080p, 720p, 480p and 360p (no adaptive switching).

A segment that takes longer to fetch than its own 4 seconds is counted as late, because a real player would run out of buffer.

## Files in each run

- `run.json`, `events.csv`, `scaling.csv`: the burst: every status event, and the autoscaler's worker gauges over time.
- `stats.csv`: `docker stats` for every stack container, every 2 seconds.
- `host.csv`, `host.json`: the laptop's CPU clock, power source and power plan.
- `viewers.json`: k6 aggregates (no URLs: the playback link is a credential).
- `autoscaler.jsonl`: the autoscaler's scale-out and scale-in log lines for the run.
- `summary.json`, `host-summary.json`: per-run summaries, by script.

Each scenario folder also has `host-conditions-start.txt` and `host-conditions-end.txt`: free memory, the largest processes and any containers from other projects, captured by command before and after its runs.

## Reading the table

- **Columns:** `job_s_*`, `queue_wait_s_*`, `throughput_jobs_per_min`, the CPU and memory columns and the cost columns are defined at the top of `loadtest/summarise_scenario.py`.
- **Cost:** worker-seconds × the A2 §5.1 reference price (Fargate 2 vCPU / 4 GB, $0.0987 per hour). It is a commercial estimate; the prototype itself costs $0.
- **Memory:** `stack_mem_peak_mib` leaves out the k6 container, which is the load, not the system. k6's CPU is reported on its own (`viewers_cpu_mean_pct`), because it still comes from the same laptop.

## Attempts not counted

- **Low, first attempt (2026-12-17, 18:01 UTC).** The laptop's CPU was saturated by other applications. The measurement harness gave up on one slow connection to RabbitMQ, and RabbitMQ was then killed by the kernel for running out of memory.
- **What the failed attempt showed:**
  - The broker sized its memory alarm from the whole Docker VM, not its 512 MB container.
  - It had no restart policy.
  - Its node name changed with each new container, so a recreated broker started empty.
- **What was done:** all three were fixed and the harness now retries. The run was then repeated. The aborted attempt is not in these folders, because it measured a crashed harness, not the system.
- **Peak, first attempt (2026-12-17, 20:19 UTC).** The laptop was restarted from the Windows Start menu at 20:30:47 UTC (System event 1074), about 6 minutes after the 40 jobs were published. Five jobs had completed; the run did not finish, so it is not counted.
- **What the restart showed:**
  - The 35 unfinished jobs were still in the quorum queue after the reboot, and the 40 raw uploads were still in storage. Nothing that was queued was lost.
  - The HLS output of the 5 jobs that had reported COMPLETED in the last 3 minutes before the restart was not in storage afterwards. Their raw uploads, written a few minutes earlier, were. The cause was not established. A likely reading is that recent writes inside the Docker VM were not on disk when Windows restarted. This is why a backup, not the live volume, is the recovery path.
- **What was done:** the leftover jobs were purged, the test objects and tenants deleted, and Peak was run again from the start.

## Notes on the Low runs

- **Commit.** Each run's `run.json` says `be0c2f7-dirty`. The runs used commit `be0c2f7` plus that day's uncommitted fixes: the RabbitMQ memory size, node name and restart policy, and the harness retries. Those fixes were committed afterwards without further changes (see the commit that adds these results).
- **Job time grew across the three runs.** The median job went from 71 s to 178 s to 240 s, with the same clip, the same 2 workers and a steady CPU clock of 2.04 to 2.09 GHz. Inside the Docker VM the workers still showed their full 2 CPUs while busy, but Windows reported 75 to 100 % CPU throughout. The likely reading is that the VM's virtual CPUs were waiting for the host, which the VM's own counters cannot see. This was not proven. The spread is therefore reported as measured, not averaged away.
- **CPU.** `stack_cpu_cores_*` comes from cAdvisor's counters in Prometheus (`prom-cpu.json`). `worker_cpu_busy_pct` comes from `docker stats` samples, which can read above a container's limit on a loaded machine (201.7 to 222.7 % here, against a 200 % cap), so use it only as a rough figure.
- **Run 3 stats tail.** The `docker stats` sampler stopped 73 s before run 3 ended, when one call timed out. Both jobs had finished 16 s earlier, so only the idle scale-in tail is missing from `stats.csv`. `scaling.csv` covers it, and the sampler now skips a slow sample instead of stopping.

## Notes on the Normal runs

- **Two timeouts, both recovered.** In run 1, two jobs hit the worker's 600 s FFmpeg timeout while the host CPU was starved (Windows gave the Docker VM about 2.5 of its 8 cores; Chrome and VS Code were open). The worker rejected them, RabbitMQ redelivered them, and both completed on the second delivery. No job was lost and the dead-letter queue stayed empty. This is visible in `run1/events.csv` (`delivery_count` 1).
- **Spread.** Run 2 ran on a quieter host (job median 53 s, queue wait median 0.2 s). Runs 1 and 3 did not (job medians 135 and 211 s, 95th percentiles near 600 s). The table reports all three; the mean hides this, so read the min-to-max column.

## Notes on the Peak runs

- **The bottleneck is the worker cap.** All 120 jobs completed with no retries, but the pool sat at its cap of 3 for the whole burst and the queue drained at under one job a minute. Jobs waited about 31 minutes in the queue at the median. This is the expected laptop limit: production would add nodes (KEDA on Kubernetes, A2 Appendix C), which was not built here.
- **Viewers kept playing.** 200 viewers were served from the edge cache (100 % hits) with no failed requests while the workers were saturated. Segments arrived later under load (95th percentile fetch 1.7 to 3.2 s, against 4 s segments), so some players would have buffered.
- **Run 2 is the slow one** (job median 397 s against about 185 s in runs 1 and 3), on the same host clock.
- **Interrupted attempts.** Run 2 was first started at 23:09 UTC and stopped after one minute, when the tool running the harness ended it because the laptop was low on memory. Its jobs were purged and its objects deleted, and run 2 was started again from the beginning. The partial attempt is not in these folders.

## Conditions

These runs were made on the development laptop (8 GB RAM, Docker VM limited to 5 GB) with other applications open. See each `host-conditions-*.txt`. Job times on this laptop also depend on the CPU clock, which `host.csv` records for every run. The runs show how the system behaves on this one machine; they are not a benchmark of production hardware.
