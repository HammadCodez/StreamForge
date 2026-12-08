"""Decode a finished video's HLS output the way a player would, until Nginx can serve it.

Downloads the HLS prefix, prints the master playlist, decodes every rendition through
master.m3u8 with FFmpeg, and reports segment durations. Runs in the worker image (it has
FFmpeg and boto3):
    docker compose run --rm --no-deps worker python -m e2e.verify_hls <tenant_id> <video_id>
"""

import argparse
import json
import logging
import subprocess  # noqa: S404  # local ffmpeg/ffprobe with fixed arguments
import sys
import tempfile
from pathlib import Path
from uuid import UUID

from shared.contracts.messages import hls_prefix
from shared.contracts.names import HLS_BUCKET
from worker.settings import Settings
from worker.storage import Storage
from worker.transcode import AUDIO_CHANNELS, FFMPEG_BIN, FFPROBE_BIN, LADDER, MASTER_PLAYLIST

log = logging.getLogger("verify_hls")
DECODE_TIMEOUT_S = 600


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("tenant_id", type=UUID)
    parser.add_argument("video_id", type=UUID)
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(message)s", stream=sys.stdout)
    for noisy in ("botocore", "boto3", "s3transfer", "urllib3"):
        logging.getLogger(noisy).setLevel(logging.WARNING)

    storage = Storage(Settings())  # type: ignore[call-arg]  # from the environment
    prefix = hls_prefix(args.tenant_id, args.video_id)
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        pages = storage.s3.get_paginator("list_objects_v2").paginate(
            Bucket=HLS_BUCKET, Prefix=prefix
        )
        keys = [o["Key"] for page in pages for o in page.get("Contents", []) if "Key" in o]
        for key in keys:
            dest = root / key.removeprefix(prefix)
            dest.parent.mkdir(parents=True, exist_ok=True)
            storage.download(HLS_BUCKET, key, dest)
        log.info("downloaded %d objects", len(keys))
        log.info("--- %s ---\n%s", MASTER_PLAYLIST, (root / MASTER_PLAYLIST).read_text())

        failures = 0
        for i in range(len(LADDER)):
            # Decode the whole rendition, selected through the master playlist
            proc = subprocess.run(  # noqa: S603
                [FFMPEG_BIN, "-v", "error", "-i", str(root / MASTER_PLAYLIST)]
                + ["-map", f"0:p:{i}", "-f", "null", "-"],
                capture_output=True,
                text=True,
                timeout=DECODE_TIMEOUT_S,
                check=False,
            )
            probe = subprocess.run(  # noqa: S603
                [FFPROBE_BIN, "-v", "error", "-select_streams", "v:0"]
                + ["-show_entries", "stream=width,height", "-of", "csv=p=0"]
                + [str(root / f"v{i}" / "seg_000.ts")],
                capture_output=True,
                text=True,
                timeout=DECODE_TIMEOUT_S,
                check=False,
            )
            # Each rendition must carry exactly one audio stream, stereo. JSON: csv output
            # lists a .ts file's streams twice (program and top level)
            audio = subprocess.run(  # noqa: S603
                [FFPROBE_BIN, "-v", "error", "-select_streams", "a"]
                + ["-show_entries", "stream=channels", "-of", "json"]
                + [str(root / f"v{i}" / "seg_000.ts")],
                capture_output=True,
                text=True,
                timeout=DECODE_TIMEOUT_S,
                check=False,
            )
            channels = [s["channels"] for s in json.loads(audio.stdout or "{}").get("streams", [])]
            playlist = (root / f"v{i}" / "index.m3u8").read_text()
            durations = [
                float(line.split(":")[1].rstrip(","))
                for line in playlist.splitlines()
                if line.startswith("#EXTINF:")
            ]
            ok = proc.returncode == 0 and not proc.stderr.strip() and channels == [AUDIO_CHANNELS]
            failures += 0 if ok else 1
            log.info(
                "v%d %s: audio channels %s, decode %s, %d segments, durations %s",
                i,
                (probe.stdout.split() or ["?"])[0],
                channels,
                "ok" if ok else f"FAILED {proc.stderr[-300:]}",
                len(durations),
                [round(d, 2) for d in durations],
            )
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
