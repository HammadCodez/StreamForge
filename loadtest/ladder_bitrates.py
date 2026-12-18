"""Encode one clip with the worker image's own FFmpeg command and measure each rendition.

Runs inside the worker image, so it measures exactly the command that image ships:

    docker run --rm --cpus 2 --memory 1536m --entrypoint python -e PYTHONPATH=/app \
      -v "$PWD/samples:/samples:ro" -v "$PWD/loadtest:/loadtest:ro" \
      -v "$PWD/docs/results:/results" streamforge-worker \
      /loadtest/ladder_bitrates.py /samples/bbb-30s.mp4 /results/bitrate-cap/after

Writes ladder.json to the output dir. Per variant: declared BANDWIDTH and AVERAGE-BANDWIDTH
from FFmpeg's master.m3u8, plus average and peak segment bitrate computed from segment sizes
and EXTINF durations (audio included, as served), and the channel count of each audio
stream. Works on images before and after the build_ffmpeg_args signature change.
"""

import argparse
import json
import re
import subprocess  # noqa: S404  # fixed argument lists, no shell
import sys
import tempfile
import time
from pathlib import Path

from shared.contracts.names import MASTER_PLAYLIST
from worker.transcode import (
    FFPROBE_BIN,
    build_ffmpeg_args,
    probe,
)

ATTR = re.compile(r'([A-Z-]+)=("[^"]*"|[^,]*)')


def variant_attrs(master: Path) -> list[dict[str, str]]:
    """STREAM-INF attributes in playlist order, with the variant URI."""
    lines = master.read_text(encoding="utf-8").splitlines()
    out = []
    for i, line in enumerate(lines):
        if line.startswith("#EXT-X-STREAM-INF:"):
            attrs = {k: v.strip('"') for k, v in ATTR.findall(line.split(":", 1)[1])}
            attrs["URI"] = lines[i + 1].strip()
            out.append(attrs)
    return out


def segment_rates(playlist: Path) -> list[float]:
    """Bits per second of each segment, from file size and EXTINF duration."""
    lines = playlist.read_text(encoding="utf-8").splitlines()
    rates = []
    for i, line in enumerate(lines):
        if line.startswith("#EXTINF:"):
            duration = float(line.split(":", 1)[1].split(",")[0])
            size = (playlist.parent / lines[i + 1].strip()).stat().st_size
            rates.append(size * 8 / duration)
    return rates


def audio_streams(segment: Path) -> list[int]:
    """Channel count of each audio stream. JSON, because csv output lists a .ts file's
    streams twice (under the program and at top level)."""
    proc = subprocess.run(  # noqa: S603
        [
            FFPROBE_BIN,
            "-v",
            "error",
            "-select_streams",
            "a",
            "-show_entries",
            "stream=channels",
            "-of",
            "json",
            str(segment),
        ],
        capture_output=True,
        text=True,
        timeout=60,
        check=True,
    )
    return [int(s["channels"]) for s in json.loads(proc.stdout).get("streams", [])]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("clip", type=Path)
    parser.add_argument("out", type=Path)
    args = parser.parse_args()

    info = probe(args.clip)
    with tempfile.TemporaryDirectory() as tmp:
        run_dir = Path(tmp)
        try:
            cmd = build_ffmpeg_args(args.clip, info)  # type: ignore[call-arg]
        except TypeError:
            cmd = build_ffmpeg_args(args.clip)  # older image: one-argument signature
        for v in range(4):
            (run_dir / f"v{v}").mkdir()
        started = time.monotonic()
        subprocess.run(cmd, cwd=run_dir, check=True, timeout=3600)  # noqa: S603
        encode_s = time.monotonic() - started

        variants = []
        for attrs in variant_attrs(run_dir / MASTER_PLAYLIST):
            playlist = run_dir / attrs["URI"]
            rates = segment_rates(playlist)
            variants.append(
                {
                    "resolution": attrs.get("RESOLUTION"),
                    "declared_bandwidth_kbps": round(int(attrs["BANDWIDTH"]) / 1000),
                    "declared_average_kbps": round(int(attrs["AVERAGE-BANDWIDTH"]) / 1000)
                    if "AVERAGE-BANDWIDTH" in attrs
                    else None,
                    "segment_average_kbps": round(sum(rates) / len(rates) / 1000),
                    "segment_peak_kbps": round(max(rates) / 1000),
                    "segments": len(rates),
                    "audio_channels": audio_streams(playlist.parent / "seg_000.ts"),
                }
            )

    result = {
        "clip": args.clip.name,
        "duration_s": round(info.duration_s, 2),
        "encode_s": round(encode_s, 1),
        "command": cmd[1:],
        "variants": variants,
    }
    args.out.mkdir(parents=True, exist_ok=True)
    (args.out / "ladder.json").write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    json.dump({k: result[k] for k in ("clip", "encode_s", "variants")}, sys.stdout, indent=1)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
