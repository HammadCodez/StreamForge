"""Join host CPU samples with job times: was a slow job a slow CPU?

    python loadtest/summarise_host.py docs/results/<scenario>/<run>

Needs host.csv (loadtest/sample_host.py) and events.csv (e2e/burst.py) in the run dir.
Writes host-summary.json and prints it. Per COMPLETED job, over [PROCESSING, COMPLETED]:
  effective_ghz      mean of frequency x performance % (the clock the cores actually ran)
  utility_pct        mean CPU utility (work done relative to nominal capacity)
  min_passive_limit  lowest thermal passive limit (below 100 = the firmware capped the CPU)
  throttled          any non-zero thermal throttle reason
  docker_cpus        mean logical CPUs used by the Docker Desktop VM (vmmemWSL)
  other_cpus         mean logical CPUs used by everything else on Windows
  defender_cpus      mean logical CPUs used by Windows Defender (part of other_cpus)
Plus the run's clock spread. No correlation figure: with a handful of jobs in two waves it
comes out near +-1 from noise (tried; 0.92 from clocks 0.01 GHz apart), so compare the
per-job rows instead.
"""

import argparse
import csv
import json
import os
import re
import statistics
from datetime import UTC, datetime, timedelta
from pathlib import Path

# typeperf header: "(PDH-CSV 4.0) (<zone name>)(<bias minutes>)"; UTC = local + bias
BIAS = re.compile(r"\((-?\d+)\)\s*$")


def number(text: str) -> float | None:
    try:
        return float(text)
    except ValueError:
        return None


def load_host(path: Path, logical_cpus: int) -> list[dict[str, object]]:
    with path.open(encoding="utf-8") as fh:
        rows = list(csv.reader(fh))
    header, data = rows[0], rows[1:]
    match = BIAS.search(header[0])
    bias = timedelta(minutes=int(match.group(1)) if match else 0)

    def col(name: str) -> list[int]:
        return [i for i, h in enumerate(header) if h.endswith(name)]

    perf, freq = col("% Processor Performance"), col("Processor Frequency")
    utility, passive, throttle = (
        col("% Processor Utility"),
        col("% Passive Limit"),
        col("Throttle Reasons"),
    )
    busy, docker, defender = (
        col(r"Processor Information(_Total)\% Processor Time"),
        col(r"Process(vmmemWSL)\% Processor Time"),
        col(r"Process(MsMpEng)\% Processor Time"),
    )
    samples = []
    for row in data:
        local = datetime.strptime(row[0], "%m/%d/%Y %H:%M:%S.%f")  # noqa: DTZ007  # bias below
        values = {
            "perf": number(row[perf[0]]) if perf else None,
            "freq": number(row[freq[0]]) if freq else None,
            "utility": number(row[utility[0]]) if utility else None,
            "passive": min((v for i in passive if (v := number(row[i])) is not None), default=None),
            "throttle": max(
                (v for i in throttle if (v := number(row[i])) is not None), default=None
            ),
        }
        # Process counters are in units of one logical CPU; the processor total is 0-100
        busy_pct = number(row[busy[0]]) if busy else None
        docker_cpus = (
            (v / 100 if (v := number(row[docker[0]])) is not None else None) if docker else None
        )
        values["docker"] = docker_cpus
        values["defender"] = (
            (v / 100 if (v := number(row[defender[0]])) is not None else None) if defender else None
        )
        values["other"] = (
            max(0.0, busy_pct / 100 * logical_cpus - docker_cpus)
            if busy_pct is not None and docker_cpus is not None
            else None
        )
        samples.append({"at": (local + bias).replace(tzinfo=UTC), **values})
    return samples


def ghz(sample: dict[str, object]) -> float | None:
    perf, freq = sample["perf"], sample["freq"]
    if isinstance(perf, float) and isinstance(freq, float):
        return freq * perf / 100 / 1000
    return None


def mean(values: list[float]) -> float | None:
    return round(statistics.fmean(values), 2) if values else None


def summarise(run_dir: Path) -> dict[str, object]:
    meta_path = run_dir / "host.json"
    meta = json.loads(meta_path.read_text(encoding="utf-8")) if meta_path.exists() else {}
    samples = load_host(run_dir / "host.csv", int(meta.get("logical_cpus") or os.cpu_count() or 1))
    with (run_dir / "events.csv").open(encoding="utf-8") as fh:
        events = list(csv.DictReader(fh))
    started = {
        e["video_id"]: datetime.fromisoformat(e["occurred_at"])
        for e in events
        if e["status"] == "PROCESSING"
    }
    jobs = []
    for e in events:
        if e["status"] != "COMPLETED" or e["video_id"] not in started:
            continue
        begin, end = started[e["video_id"]], datetime.fromisoformat(e["occurred_at"])
        window = [s for s in samples if begin <= s["at"] <= end]  # type: ignore[operator]
        clocks = [c for s in window if (c := ghz(s)) is not None]
        jobs.append(
            {
                "video_id": e["video_id"],
                "started": begin.isoformat(),
                "transcode_s": number(e["transcode_seconds"]),
                "samples": len(window),
                "effective_ghz": mean(clocks),
                "utility_pct": mean([u for s in window if isinstance(u := s["utility"], float)]),
                "min_passive_limit": min(
                    (p for s in window if isinstance(p := s["passive"], float)), default=None
                ),
                "throttled": any(isinstance(t := s["throttle"], float) and t > 0 for s in window),
                "docker_cpus": mean([v for s in window if isinstance(v := s["docker"], float)]),
                "other_cpus": mean([v for s in window if isinstance(v := s["other"], float)]),
                "defender_cpus": mean([v for s in window if isinstance(v := s["defender"], float)]),
            }
        )
    all_clocks = [c for s in samples if (c := ghz(s)) is not None]
    return {
        "run": run_dir.as_posix(),
        "samples": len(samples),
        "clock_ghz": {
            "min": round(min(all_clocks), 2) if all_clocks else None,
            "mean": mean(all_clocks),
            "max": round(max(all_clocks), 2) if all_clocks else None,
        },
        "min_passive_limit": min(
            (p for s in samples if isinstance(p := s["passive"], float)), default=None
        ),
        "any_throttle_reason": any(
            isinstance(t := s["throttle"], float) and t > 0 for s in samples
        ),
        "jobs": jobs,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run_dir", type=Path)
    args = parser.parse_args()
    summary = summarise(args.run_dir)
    text = json.dumps(summary, indent=2)
    (args.run_dir / "host-summary.json").write_text(text + "\n", encoding="utf-8")
    print(text)  # noqa: T201
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
