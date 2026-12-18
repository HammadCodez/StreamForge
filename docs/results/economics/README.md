# Economic validation

A3 §3.5 asks for the A2 economic model to be checked against the built system. This folder holds the measurements and the computed result. Every figure is in `economics-summary.md` and `economics.json`, both written by `loadtest/economics.py`; none is typed by hand. The only typed values are the A1 and A2 reference figures, which the script names and cites.

## What is measured

- **Clip lengths:** `clip-probe-bbb-10s.json` and `clip-probe-bbb-120s.json`, from ffprobe in the worker image. Both clips are 1080p Big Buck Bunny (CC-BY, Blender Foundation).
- **Transcode effort:** `overhead/<clip>-run<N>/`. Single jobs on an empty queue, alternating the 10 s and 120 s clips, three of each. Each job is timed by the worker itself (`job_seconds` covers download, ffprobe, FFmpeg, thumbnail and upload). A straight line through the six points separates a fixed cost per job from a cost per second of video.
- **Scenario runs:** the Low, Normal and Peak results in `../scenarios/`. These are reported as measured, but they are not used to price a lecture. They used 10 s clips with up to three workers and up to 200 viewers sharing the laptop, so each job ran slower than it would alone.

## How the cost is derived

1. Worker-minutes for a 15-minute lecture = fixed cost + 900 x cost per source second.
2. Priced at the A2 reference rate for a Fargate worker with 2 vCPU and 4 GB (A2 §5.1). This is a commercial estimate. The prototype itself ran on owned hardware and cost $0.
3. The compute line of A2's normal month (8 Campus tenants, 1,000 videos each, A2 Table 3) is replaced with the measured value, and the month's total, cost per video and profit are recomputed. Every other line of A2's month is kept as A2 stated it.
4. **Self-check:** fed A2's own assumption of 9 worker-minutes, the script reproduces A2's month to within A2's rounding of the worker price.

The summary gives three cases: the fastest run pair, the fit over all runs, and the slowest run pair. All three are reported because one 120 s job ran twice as slowly as the other two, at a time when the laptop was short of memory.

## The three parties

- **Cloud provider (AWS, as a price list).** The provider's charge for compute rises in proportion to the measured effort. Storage, network and operations are unchanged, because the prototype did not measure them differently from A2.
- **StreamForge (application provider).** Revenue is the Campus subscription, which does not depend on the effort. A higher transcode effort therefore comes out of StreamForge's margin.
- **University (customer).** The price per tenant, and so the price per video, does not change. The customer bears the cost only if StreamForge raises the price or charges overage. A2 §5.3 already prices overage per source minute.

## What the result means

- **A2's effort assumption did not hold on this hardware.** One second of 1080p video took several worker-seconds to transcode, against A2's 0.6. The fixed cost per job was small: almost all the effort is the FFmpeg encode itself.
- **The model still works; the margin is what moves.** The summary shows how much of A2's normal-month profit is left in each case. A2 Table 5 ran this kind of sensitivity for other inputs; this is the same test applied to transcode effort.
- **What would close the gap,** for the report to discuss rather than for this folder to measure:
  - faster cores than a laptop's (a 2 GHz mobile CPU shared with the Docker VM, the browser and the editor);
  - Fargate Spot or Savings Plans (A2 §5.2);
  - a faster preset, which would be a ladder change requiring a recorded decision.

## Caveats

- A laptop core is not a Fargate vCPU. The host clock is recorded in each scenario run's `host.csv`. The effort here is this laptop's, not AWS's.
- The laptop was not quiet: other applications were open. Each run's timing is reported as measured.
- Only the compute line is measured. Storage, delivery and operations are A2's figures, not measurements.
