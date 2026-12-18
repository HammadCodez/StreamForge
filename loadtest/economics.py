"""Economic validation (A3 §3.5): measured transcode effort against the A2 cost model.

Inputs, all raw files in docs/results/:
  economics/clip-probe-<clip>.json   ffprobe of each clip (duration)
  economics/overhead/<clip>-run<N>/  single-job runs on an idle queue (events.csv)
  scenarios/<scenario>/scenario-summary.json   the Low/Normal/Peak runs

Output: economics/economics.json. The only typed numbers are the A1/A2 constants below,
each with the section it comes from; everything else is computed from the files.

    python loadtest/economics.py
"""

import argparse
import csv
import json
import statistics
from pathlib import Path

RESULTS = Path("docs/results")
# A2 §5.1: Fargate 2 vCPU / 4 GB worker, per hour
WORKER_USD_PER_HOUR = 0.0987
# A2 §5.1: transcoding effort assumed, 9 worker-minutes per 15-minute video
A2_VIDEO_S = 15 * 60
A2_WORKER_S_PER_VIDEO = 9 * 60
# A2 §5.3 Table 3, normal month, 8 Campus tenants (1,000 videos each, Table A2)
A2_TENANTS = 8
A2_VIDEOS_PER_TENANT = 1000
A2_C_COMPUTE = 118.49
A2_C_MONTHLY = 2282.28
A2_REVENUE = 3192.00
A2_PROFIT = 909.72
A2_INFRA_PER_VIDEO = 0.229
A2_TOTAL_PER_VIDEO = 0.285
A2_PRICE_PER_VIDEO = 0.399
# A1 §5.5: cost per video
A1_COST_PER_VIDEO = 0.085

SCENARIOS = ("low", "normal", "peak")
SCENARIO_CLIP = "bbb-10s"


def clip_seconds(clip: str) -> float:
    probe = json.loads((RESULTS / "economics" / f"clip-probe-{clip}.json").read_text("utf-8"))
    return float(probe["format"]["duration"])


def overhead_points() -> list[dict[str, object]]:
    """One point per single-job run: clip duration and the worker's own timers."""
    points: list[dict[str, object]] = []
    for run_dir in sorted((RESULTS / "economics" / "overhead").glob("*-run*")):
        clip = run_dir.name.rsplit("-run", 1)[0]
        with (run_dir / "events.csv").open(encoding="utf-8") as fh:
            done = [r for r in csv.DictReader(fh) if r["status"] == "COMPLETED"]
        for r in done:
            points.append(
                {
                    "run": run_dir.name,
                    "duration_s": clip_seconds(clip),
                    "job_s": float(r["job_seconds"]),
                    "transcode_s": float(r["transcode_seconds"]),
                }
            )
    return points


def fit(xs: list[float], ys: list[float]) -> tuple[float, float]:
    """Least squares y = a + b x: a is the fixed cost per job, b the cost per source second."""
    b, a = statistics.linear_regression(xs, ys)
    return a, b


def month(worker_s_per_video: float) -> dict[str, float]:
    """A2's normal month with a measured effort per 15-minute video in place of 9 minutes."""
    videos = A2_TENANTS * A2_VIDEOS_PER_TENANT
    c_compute = videos * worker_s_per_video / 3600 * WORKER_USD_PER_HOUR
    c_monthly = A2_C_MONTHLY - A2_C_COMPUTE + c_compute
    return {
        "worker_minutes_per_15min_video": round(worker_s_per_video / 60, 2),
        "x_a2_effort": round(worker_s_per_video / A2_WORKER_S_PER_VIDEO, 2),
        "compute_usd_per_video": round(c_compute / videos, 4),
        "c_compute_month": round(c_compute, 2),
        "c_monthly": round(c_monthly, 2),
        "total_cost_per_video": round(c_monthly / videos, 4),
        "profit_month": round(A2_REVENUE - c_monthly, 2),
        "margin_pct": round((A2_REVENUE - c_monthly) / A2_REVENUE * 100, 1),
    }


def scenario_rows(clip_s: float) -> dict[str, object]:
    """Literal effort from the scenario runs: busy worker-seconds per source second."""
    out: dict[str, object] = {}
    for name in SCENARIOS:
        path = RESULTS / "scenarios" / name / "scenario-summary.json"
        if not path.exists():
            continue
        runs = json.loads(path.read_text(encoding="utf-8"))["runs"]
        per_s = [float(r["busy_worker_s"]) / (float(r["completed"]) * clip_s) for r in runs]
        mean = statistics.fmean(per_s)
        out[name] = {
            "busy_worker_s_per_source_s": [round(v, 3) for v in per_s],
            "mean": round(mean, 3),
            "cost_usd_busy_per_clip": [r["cost_usd_busy_per_video"] for r in runs],
            "if_taken_literally_for_15min": month(mean * A2_VIDEO_S),
        }
    return out


def render(result: dict[str, object]) -> str:
    """economics-summary.md: the figures in prose lists (no tables), all from `result`."""
    ref: dict[str, object] = result["reference"]  # type: ignore[assignment]
    ob: dict[str, object] = result["overhead_benchmark"]  # type: ignore[assignment]
    sc: dict[str, dict[str, object]] = result["scenarios_literal"]  # type: ignore[assignment]
    a2: dict[str, float] = ref["a2_month_reproduced"]  # type: ignore[assignment]

    def case(title: str, m: dict[str, float]) -> list[str]:
        return [
            f"- **{title}:** {m['worker_minutes_per_15min_video']} worker-minutes per "
            f"15-minute video ({m['x_a2_effort']} x A2); compute ${m['compute_usd_per_video']} "
            f"per video; total cost ${m['total_cost_per_video']} per video; A2 normal month "
            f"cost ${m['c_monthly']}, profit ${m['profit_month']} ({m['margin_pct']} % margin).",
        ]

    lines = [
        "# Economic validation: generated summary",
        "",
        "Written by `loadtest/economics.py` from `economics.json`. Do not edit by hand.",
        "",
        "## Reference (A1, A2)",
        "",
        f"- Worker price (A2 §5.1, Fargate 2 vCPU / 4 GB): ${ref['worker_usd_per_hour']} per hour.",
        f"- A2 effort: {ref['a2_worker_minutes_per_15min_video']} worker-minutes per 15-minute "
        f"video. Fed back into this script it gives compute ${a2['compute_usd_per_video']} per "
        f"video, month ${a2['c_monthly']}, profit ${a2['profit_month']} (A2 Table 3: compute "
        f"${ref['a2_c_compute_month']}, profit ${ref['a2_profit_month']}).",
        f"- A2 infrastructure cost per video ${ref['a2_infra_per_video']}, total "
        f"${ref['a2_total_per_video']}, price to the customer ${ref['a2_price_per_video']}. "
        f"A1 cost per video ${ref['a1_cost_per_video']}.",
        "",
        "## Measured effort (single jobs, idle queue)",
        "",
        f"- Fixed cost per job: {ob['job_fixed_s']} s. Cost per source second: "
        f"{ob['job_worker_s_per_source_s']} worker-seconds (A2 assumed "
        f"{ob['a2_worker_s_per_source_s']}).",
        f"- Per run pair: {ob['per_run_pair_worker_s_per_source_s']} worker-seconds per "
        "source second.",
        "",
        "## A2's normal month with the measured effort",
        "",
        *case("Fastest pair", ob["fastest_pair_15min_video"]),  # type: ignore[arg-type]
        *case("Fitted over all runs", ob["fitted_15min_video"]),  # type: ignore[arg-type]
        *case("Slowest pair", ob["slowest_pair_15min_video"]),  # type: ignore[arg-type]
        "",
        "## Scenario runs, 10 s clips under load (literal, not used for the month)",
        "",
    ]
    for name, row in sc.items():
        lines.append(
            f"- **{name}:** {row['mean']} busy worker-seconds per source second "
            f"(runs {row['busy_worker_s_per_source_s']})."
        )
    return "\n".join(lines) + "\n"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=RESULTS / "economics" / "economics.json")
    args = parser.parse_args()

    points = overhead_points()
    xs = [float(p["duration_s"]) for p in points]  # type: ignore[arg-type]
    a_job, b_job = fit(xs, [float(p["job_s"]) for p in points])  # type: ignore[arg-type]
    a_tc, b_tc = fit(xs, [float(p["transcode_s"]) for p in points])  # type: ignore[arg-type]
    fitted_15min = a_job + b_job * A2_VIDEO_S
    # Spread: the slope from each run's 10 s and 120 s jobs alone (runs alternate clips)
    by_run: dict[str, dict[float, float]] = {}
    for p in points:
        n = str(p["run"]).rsplit("-run", 1)[1]
        by_run.setdefault(n, {})[float(p["duration_s"])] = float(p["job_s"])  # type: ignore[arg-type]
    pair_slopes = [
        (d[max(d)] - d[min(d)]) / (max(d) - min(d)) for d in by_run.values() if len(d) == 2
    ]
    result: dict[str, object] = {
        "reference": {
            "worker_usd_per_hour": WORKER_USD_PER_HOUR,
            "a2_worker_minutes_per_15min_video": A2_WORKER_S_PER_VIDEO / 60,
            "a2_month_reproduced": month(A2_WORKER_S_PER_VIDEO),
            "a2_c_compute_month": A2_C_COMPUTE,
            "a2_profit_month": A2_PROFIT,
            "a2_infra_per_video": A2_INFRA_PER_VIDEO,
            "a2_total_per_video": A2_TOTAL_PER_VIDEO,
            "a2_price_per_video": A2_PRICE_PER_VIDEO,
            "a1_cost_per_video": A1_COST_PER_VIDEO,
        },
        "overhead_benchmark": {
            "points": points,
            "job_fixed_s": round(a_job, 1),
            "job_worker_s_per_source_s": round(b_job, 3),
            "transcode_fixed_s": round(a_tc, 1),
            "transcode_worker_s_per_source_s": round(b_tc, 3),
            "a2_worker_s_per_source_s": A2_WORKER_S_PER_VIDEO / A2_VIDEO_S,
            "per_run_pair_worker_s_per_source_s": [round(s, 3) for s in pair_slopes],
            "fitted_15min_video": month(fitted_15min),
            "fastest_pair_15min_video": month(a_job + min(pair_slopes) * A2_VIDEO_S),
            "slowest_pair_15min_video": month(a_job + max(pair_slopes) * A2_VIDEO_S),
        },
        "scenarios_literal": scenario_rows(clip_seconds(SCENARIO_CLIP)),
    }
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    summary = args.out.with_name("economics-summary.md")
    summary.write_bytes(render(result).encode("utf-8"))
    print(json.dumps(result["overhead_benchmark"], indent=2))  # noqa: T201  # CLI output
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
