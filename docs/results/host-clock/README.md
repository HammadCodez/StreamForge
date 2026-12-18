# Host CPU during bursts: why the same job takes 60 s or 160 s (2026-12-08 UTC)

Purpose: earlier runs showed the same 10 s clip encoding 1.85x to 5x slower in some waves (`../autoscaler-burst/run1`, `../rolling-update/run1`). Check whether the laptop CPU slows down (heat, power limit) or whether something else takes the CPU.

- **Host:** Intel Core i5-8350U, 4 cores / 8 logical CPUs, base 1.7 GHz; on mains power at 100% for both runs (`host.json`); Windows Balanced power plan. Docker Desktop's WSL2 VM has all 8 logical CPUs and 5 GB of memory. Workers are limited to 2 CPUs each, max 3.
- **Run:** autoscaler running from 0 workers; 6 jobs of `bbb-10s.mp4` (Big Buck Bunny, © Blender Foundation, CC-BY 3.0) via `e2e/burst.py`, wrapped in `loadtest/sample_host.py` (Windows performance counters every 2 s).
- **Raw files per run:** `host.csv` (typeperf: CPU performance %, frequency, utility, processor time, thermal passive limit, throttle reasons; run 2 also the Docker VM process `vmmemWSL` and Windows Defender `MsMpEng`), `host.json` (power source, plan, logical CPUs, command, exit code), `events.csv`, `scaling.csv`, `run.json`.
- **Summaries:** `host-summary.json` (`loadtest/summarise_host.py`, per job over its PROCESSING to COMPLETED window) and `summary.json` (`loadtest/summarise_burst.py`). Nothing hand-entered.
- **Code:** uncommitted on top of `a019a5f` (recorded as `a019a5f-dirty`); the code is the commit that adds this folder.

## What the files show

- **No thermal or power slowdown.** Passive limit stayed at 100% and no throttle reason was set in either run. The effective clock averaged 2.04 and 2.10 GHz (turbo above base), and the slow and fast waves ran at the same clock (run 1: 2.02 vs 1.97 GHz; run 2: 1.98 vs 1.96 GHz).
- **Wave 1 was slower in both runs at the same clock:** run 1 105 s vs 64 s of transcoding per job, run 2 153–167 s vs 73–83 s.
- **Run 2's CPU split:** in the slow wave the Docker VM used 3.4 logical CPUs and everything else on Windows 4.3; in the fast wave Docker had 4.2 and the rest 3.3. Windows Defender used about 0.15 in both. Three workers allowed 2 CPUs each could use 6, but got 3.4 to 4.2 in total, so the workers were short of CPU throughout.
- **At idle**, the rest of Windows (editor, Defender, system) used 1 to 3 logical CPUs on this machine, measured with no jobs running.

## Reading

The slowdowns are not the CPU clocking down. They line up with how much of the 8 logical CPUs the rest of Windows takes while workers run. 1.23x more CPU for Docker gave about 2x faster jobs. A plausible reason, **not proven here**: the 8 logical CPUs are 4 physical cores, so a worker thread sharing a core with a busy Windows thread runs at well under full speed. The "everything else" figure also includes any virtualisation overhead not booked to `vmmemWSL`; these counters cannot separate the two.

## Consequences for the scenario runs

- Job times on this laptop depend on what else Windows is doing. Every measured run is wrapped in `sample_host.py`, and each run reports the CPU split beside its job times.
- Close other applications (editor, browser) before the 3-run scenarios, and report the per-run spread rather than a best run.
- Single runs here; they explain the variance, they are not scenario results.
