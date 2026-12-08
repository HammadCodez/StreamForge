"""Summarise a stats CSV from sample_container_stats.py: peak memory and busy CPU per container.

python loadtest/summarise_stats.py docs/results/worker-memory/*/stats.csv
"""

import argparse
import csv
import json
import statistics
from collections import defaultdict
from pathlib import Path

# A sample counts as "busy" above this CPU percentage (an idle worker sits near 0-1%)
BUSY_CPU_PERCENT = 50.0
MIB = 1024**2


def summarise(path: Path) -> dict[str, dict[str, float | int | str]]:
    by_container: dict[str, list[dict[str, str]]] = defaultdict(list)
    with path.open(encoding="utf-8") as fh:
        for row in csv.DictReader(fh):
            by_container[row["container"]].append(row)
    out: dict[str, dict[str, float | int | str]] = {}
    for name, rows in sorted(by_container.items()):
        mem = [int(r["mem_bytes"]) for r in rows]
        busy = [float(r["cpu_percent"]) for r in rows if float(r["cpu_percent"]) > BUSY_CPU_PERCENT]
        out[name] = {
            "samples": len(rows),
            "first_ts": rows[0]["ts_utc"],
            "last_ts": rows[-1]["ts_utc"],
            "peak_mem_mib": round(max(mem) / MIB, 1),
            "mem_limit_mib": round(int(rows[0]["mem_limit_bytes"]) / MIB, 1),
            "busy_samples": len(busy),
            "busy_cpu_percent_median": round(statistics.median(busy), 1) if busy else 0.0,
            "busy_cpu_percent_max": round(max(busy), 1) if busy else 0.0,
        }
    return out


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("csv", nargs="+", type=Path)
    args = parser.parse_args()
    for path in args.csv:
        print(json.dumps({"file": path.as_posix(), "containers": summarise(path)}, indent=2))  # noqa: T201
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
