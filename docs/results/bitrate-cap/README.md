# HLS bitrates before and after the rate cap (2026-12-09)

Purpose: measure what each rendition actually delivers, before and after adding `-maxrate` / `-bufsize` (1.07x / 1.5x of each rung's target) and the stereo downmix to the worker's FFmpeg command.

- **Clip:** `bbb-30s.mp4`, Big Buck Bunny 1080p30 (© Blender Foundation, CC-BY 3.0), first 30 s, stream copy; one AC-3 5.1 audio track.
- **How:** `loadtest/ladder_bitrates.py`, run inside the worker image with the same limits as a worker (2 CPUs, 1536 MiB). It imports the image's own `build_ffmpeg_args`, so it measures exactly the command that image ships. Command line in the script's docstring.
- **`before/`:** worker image at `51a4356` (A2 command, uncapped). **`after/`:** the commit that adds this folder.
- **`ladder.json`** per run: full FFmpeg command, encode time, and per variant the BANDWIDTH and AVERAGE-BANDWIDTH FFmpeg wrote into `master.m3u8`, average and peak segment bitrate from segment sizes and EXTINF durations (audio included, as served), and audio channels.
- Single runs. The uncapped encode was run twice and gave identical bitrates, so x264 output is deterministic here; encode time varies with host load.
