# Worker memory and CPU (worker unit, 2026-12-08)

Purpose: size the worker's Compose memory limit from a measurement instead of A2's 4 GB, on the demo laptop.

- **Host:** Intel Core i5-8350U (4 cores / 8 threads, 1.7 GHz), 7.9 GB RAM, Docker Desktop on WSL2 capped at 5 GB.
- **Worker:** `services/worker`, FFmpeg 7.1.6 (Debian 13), Compose limits 2.0 CPUs / 1536 MiB, A2 §2.2 ladder (1080/720/480/360, veryfast, 4 s segments).
- **Clips:** Big Buck Bunny, 1080p30, © Blender Foundation, CC-BY 3.0 (`bbb_sunflower_1080p_30fps_normal.mp4` from download.blender.org), cut with stream copy to 30 s (`bbb-30s.mp4`) and 120 s (`bbb-120s.mp4`).
- **Sampling:** `loadtest/sample_container_stats.py`, one `docker stats` snapshot per loop (about every 1.5 to 2.5 s in practice, since each snapshot takes that long).
- **Summary:** `summary.json`, produced by `loadtest/summarise_stats.py` from the CSVs. Nothing in it is hand-entered.

| Folder | What ran |
| --- | --- |
| `e2e-bbb-30s/` | The four worker end-to-end tests, one worker. The 30 s clip encode is the busy stretch. |
| `kill-test-bbb-120s/` | The 120 s clip with two workers; `worker-1` was SIGKILLed mid-encode and `worker-2` finished the redelivered job. The first rows (03:32 to 03:36 UTC) are an aborted attempt where the clip upload failed and an idle worker was killed; ignore them. |

Timings from the workers' COMPLETED events (not from these CSVs): 30 s clip encoded in 173.9 s; 120 s clip in 619.9 s (job 640.5 s including download and upload).

Single runs. A3 asks for three runs per scenario; these size a limit, they are not the scenario results.
