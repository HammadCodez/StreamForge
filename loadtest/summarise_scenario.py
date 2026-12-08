"""The A3 workload table for one scenario: every run, then mean and range over the runs.

    python loadtest/summarise_scenario.py docs/results/scenarios/peak

Reads each run<N>/ written by loadtest/run_scenario.py (events.csv, scaling.csv, stats.csv,
run.json, host-summary.json) and writes scenario-summary.json and scenario-table.md.

Definitions (all from raw files):
  throughput_jobs_per_min   completed jobs / (last completion - first publish)
  job_s_p50/p95             whole job wall time per COMPLETED job (nearest-rank percentile)
  queue_wait_s_p50/p95      publish -> worker start, first deliveries
  peak_containers           worker containers running + draining (autoscaler gauges)
  worker_cpu_busy_pct       mean docker CPU % of worker containers in samples above 50 %
                            (100 % = one CPU; each worker is limited to 2 CPUs = 200 %)
  worker_mem_peak_mib       highest memory of any worker container
  stack_mem_peak_mib        highest sum of all stack containers' memory at one sample
  busy_worker_s             sum of job_seconds: the work itself
  provisioned_worker_s      integral of (running + draining workers) over time: what an
                            elastic cloud bills, including the scale-in window
  cost_usd_*                worker-seconds x the A2 §5.1 reference price (Fargate 2 vCPU /
                            4 GB, $0.0987 per hour). Commercial estimate only; the
                            prototype itself costs $0.
"""

import argparse
import csv
import json
import math
import statistics
from collections import defaultdict
from datetime import datetime
from pathlib import Path

REFERENCE_USD_PER_HOUR = 0.0987  # A2 §5.1
BUSY_CPU_PERCENT = 50.0
MIB = 1024**2


def ts(text: str) -> datetime:
    return datetime.fromisoformat(text.replace("Z", "+00:00"))


def percentile(values: list[float], p: float) -> float | None:
    """Nearest-rank percentile; with few jobs p95 is simply the slowest."""
    if not values:
        return None
    ordered = sorted(values)
    return round(ordered[max(0, math.ceil(p / 100 * len(ordered)) - 1)], 1)


def read_csv(path: Path) -> list[dict[str, str]]:
    if not path.exists():
        return []
    with path.open(encoding="utf-8") as fh:
        return list(csv.DictReader(fh))


def run_row(run_dir: Path) -> dict[str, object]:
    run = json.loads((run_dir / "run.json").read_text(encoding="utf-8"))
    events = read_csv(run_dir / "events.csv")
    scaling = read_csv(run_dir / "scaling.csv")
    stats = read_csv(run_dir / "stats.csv")
    host_path = run_dir / "host-summary.json"
    host = json.loads(host_path.read_text(encoding="utf-8")) if host_path.exists() else {}

    completed = [e for e in events if e["status"] == "COMPLETED"]
    job_s = [float(e["job_seconds"]) for e in completed if e["job_seconds"]]
    waits = [
        float(e["queue_wait_seconds"])
        for e in events
        if e["status"] == "PROCESSING" and e["delivery_count"] == "0" and e["queue_wait_seconds"]
    ]
    published = ts(run["published_at"])
    last_done = max((ts(e["occurred_at"]) for e in completed), default=None)
    span_min = (last_done - published).total_seconds() / 60 if last_done else None

    provisioned = 0.0
    for before, after in zip(scaling, scaling[1:], strict=False):
        workers = float(before["workers_running"]) + float(before.get("workers_draining") or 0)
        provisioned += workers * (ts(after["ts_utc"]) - ts(before["ts_utc"])).total_seconds()

    worker_rows = [r for r in stats if "worker" in r["container"]]
    busy_cpu = [
        float(r["cpu_percent"]) for r in worker_rows if float(r["cpu_percent"]) > BUSY_CPU_PERCENT
    ]
    stack_by_sample: dict[str, int] = defaultdict(int)
    for r in stats:
        stack_by_sample[r["ts_utc"]] += int(r["mem_bytes"])

    busy_s = sum(job_s)
    n_done = len(completed)
    return {
        "run": run_dir.name,
        "commit": run.get("commit"),
        "jobs": run["jobs"],
        "completed": n_done,
        "failed": sum(1 for e in events if e["status"] == "FAILED"),
        "redeliveries": sum(
            1 for e in events if e["status"] == "PROCESSING" and e["delivery_count"] != "0"
        ),
        "peak_containers": max(
            (float(s["workers_running"]) + float(s.get("workers_draining") or 0) for s in scaling),
            default=0.0,
        ),
        "throughput_jobs_per_min": round(n_done / span_min, 2) if span_min else None,
        "job_s_p50": percentile(job_s, 50),
        "job_s_p95": percentile(job_s, 95),
        "queue_wait_s_p50": percentile(waits, 50),
        "queue_wait_s_p95": percentile(waits, 95),
        "worker_cpu_busy_pct": round(statistics.fmean(busy_cpu), 1) if busy_cpu else None,
        "worker_mem_peak_mib": round(max(int(r["mem_bytes"]) for r in worker_rows) / MIB)
        if worker_rows
        else None,
        "stack_mem_peak_mib": round(max(stack_by_sample.values()) / MIB)
        if stack_by_sample
        else None,
        "busy_worker_s": round(busy_s, 1),
        "provisioned_worker_s": round(provisioned, 1),
        "cost_usd_busy_per_video": round(busy_s / 3600 * REFERENCE_USD_PER_HOUR / n_done, 5)
        if n_done
        else None,
        "cost_usd_provisioned_per_video": round(
            provisioned / 3600 * REFERENCE_USD_PER_HOUR / n_done, 5
        )
        if n_done
        else None,
        "host_clock_ghz_mean": (host.get("clock_ghz") or {}).get("mean"),
    }


def spread(rows: list[dict[str, object]]) -> dict[str, dict[str, float]]:
    out: dict[str, dict[str, float]] = {}
    for key in rows[0]:
        values = [
            v for r in rows if isinstance(v := r[key], int | float) and not isinstance(v, bool)
        ]
        if len(values) == len(rows) and values:
            out[key] = {
                "mean": round(statistics.fmean(values), 5),
                "min": min(values),
                "max": max(values),
            }
    return out


def table(name: str, rows: list[dict[str, object]], agg: dict[str, dict[str, float]]) -> str:
    keys = [k for k in rows[0] if k not in ("run", "commit")]
    head = "| Metric | " + " | ".join(str(r["run"]) for r in rows) + " | Mean (min to max) |"
    lines = [f"# Scenario: {name}", "", head, "|" + " --- |" * (len(rows) + 2)]
    for key in keys:
        cells = " | ".join("" if r[key] is None else str(r[key]) for r in rows)
        a = agg.get(key)
        summary = f"{a['mean']:g} ({a['min']:g} to {a['max']:g})" if a else ""
        lines.append(f"| {key} | {cells} | {summary} |")
    return "\n".join(lines) + "\n"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("scenario_dir", type=Path)
    args = parser.parse_args()
    runs = sorted(p for p in args.scenario_dir.glob("run*") if (p / "run.json").exists())
    if not runs:
        raise SystemExit(f"no finished runs in {args.scenario_dir}")
    rows = [run_row(p) for p in runs]
    agg = spread(rows)
    result = {"scenario": args.scenario_dir.name, "runs": rows, "over_runs": agg}
    text = json.dumps(result, indent=2)
    (args.scenario_dir / "scenario-summary.json").write_text(text + "\n", encoding="utf-8")
    (args.scenario_dir / "scenario-table.md").write_text(
        table(args.scenario_dir.name, rows, agg), encoding="utf-8"
    )
    print(text)  # noqa: T201
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
