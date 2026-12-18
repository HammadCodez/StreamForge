"""Sample `docker stats` for matching containers into a raw CSV, once per interval.

Raw evidence for A3 §3.3 (CPU, memory per container). Summaries are computed from the CSV
by `summarise_stats.py`, never typed in by hand.

    python loadtest/sample_container_stats.py --match worker --duration 600 \
        --out docs/results/worker-memory/run1/stats.csv
"""

import argparse
import csv
import json
import subprocess  # noqa: S404  # runs the local docker CLI with fixed arguments
import sys
import time
from datetime import UTC, datetime
from pathlib import Path

DOCKER_TIMEOUT_S = 15
UNITS = {"B": 1, "KiB": 1024, "MiB": 1024**2, "GiB": 1024**3, "kB": 1000, "MB": 1000**2}


def to_bytes(text: str) -> int:
    """'512.3MiB' -> bytes."""
    text = text.strip()
    for unit in sorted(UNITS, key=len, reverse=True):
        if text.endswith(unit):
            return int(float(text[: -len(unit)]) * UNITS[unit])
    return int(float(text))


def sample(match: str) -> list[dict[str, str]]:
    out = subprocess.run(  # noqa: S603
        ["docker", "stats", "--no-stream", "--format", "{{json .}}"],  # noqa: S607
        capture_output=True,
        text=True,
        timeout=DOCKER_TIMEOUT_S,
        check=True,
    ).stdout
    rows = [json.loads(line) for line in out.splitlines() if line.strip()]
    return [r for r in rows if match in r["Name"]]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--match", required=True, help="substring of container names")
    parser.add_argument("--duration", type=float, required=True, help="seconds to sample")
    parser.add_argument("--interval", type=float, default=1.0)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()

    args.out.parent.mkdir(parents=True, exist_ok=True)
    deadline = time.monotonic() + args.duration
    with args.out.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.writer(fh)
        writer.writerow(["ts_utc", "container", "cpu_percent", "mem_bytes", "mem_limit_bytes"])
        while time.monotonic() < deadline:
            started = time.monotonic()
            ts = datetime.now(UTC).isoformat()
            try:
                rows = sample(args.match)
            except (subprocess.TimeoutExpired, subprocess.CalledProcessError) as exc:
                # One slow `docker stats` on a loaded laptop must not end the sampling: it
                # did twice in the Low runs (2026-12-17). The missed sample is just a gap.
                sys.stderr.write(f"stats sample skipped: {type(exc).__name__}\n")
                continue
            for row in rows:
                used, limit = row["MemUsage"].split(" / ")
                cpu = row["CPUPerc"].rstrip("%")
                writer.writerow([ts, row["Name"], cpu, to_bytes(used), to_bytes(limit)])
            fh.flush()
            time.sleep(max(0.0, args.interval - (time.monotonic() - started)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
