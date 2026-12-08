# Autoscaler bursts (2026-12-08)

Purpose: show the Compose autoscaler taking the worker pool from 0 to N and back to 0 with queue depth, and measure scale-out and scale-in latency (A2 NFR-7: scale-out reaction within 2 minutes, scale to zero when idle).

- **Host:** Intel Core i5-8350U (4 cores / 8 threads), 7.9 GB RAM, Docker Desktop on WSL2 capped at 5 GB.
- **Autoscaler:** poll 10 s, max 3 workers, 60 s scale-down window; workers 2 CPUs / 1536 MiB each.
- **Clips:** Big Buck Bunny 1080p30 (© Blender Foundation, CC-BY 3.0), cut to 10 s (`bbb-10s.mp4`) and 30 s (`bbb-30s.mp4`) with stream copy.
- **Jobs** were published straight to the queue by `e2e/burst.py` (the event-bridge does not exist yet), one copy of a clip per job.
- **Raw files per run:** `events.csv` (every worker status event), `scaling.csv` (autoscaler gauges every 2 s), `run.json`. `run1/` also has `stats.csv` (`docker stats` for all containers).
- **Summaries:** `summary.json` per run from `loadtest/summarise_burst.py`; `run1/stats-summary.json` from `loadtest/summarise_stats.py`. Nothing hand-entered.
- **Commit:** the runs were made on uncommitted changes on top of `1b13e9d` (recorded as `1b13e9d-dirty` in `run.json`); the code is the commit that adds this folder.

| Folder | What ran |
| --- | --- |
| `run1/` | 6 × 10 s clip from 0 workers: 0 → 3 → 0. |
| `mixed-before-window-fix/` | 1 × 10 s + 1 × 30 s clip. Scale-in removed only the idle worker while the other was encoding. It also exposed a bug: the last worker was removed 9 s after its job ended instead of after the 60 s window. Kept as the evidence of that bug. |
| `mixed-after-window-fix/` | Same mix after the fix (scale-down stabilisation window): the last worker stayed a full window after the last job. |

Single runs. The A3 Low/Normal/Peak scenarios need three runs each; these prove the mechanism.
