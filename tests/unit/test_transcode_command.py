"""The ladder and HLS settings are fixed by A2 §2.2; the worker must run that command."""

import shlex
from pathlib import Path

from worker.transcode import FFMPEG_BIN, FFMPEG_RUNTIME_FLAGS, build_ffmpeg_args

# A2 §2.2, verbatim (line breaks from the PDF removed)
A2_COMMAND = (
    'ffmpeg -i in.mp4 -filter_complex "[0:v]split=4[a][b][c][d];[a]scale=-2:1080[v0];'
    '[b]scale=-2:720[v1];[c]scale=-2:480[v2];[d]scale=-2:360[v3]" -map [v0] -map [v1] '
    "-map [v2] -map [v3] -map 0:a -map 0:a -map 0:a -map 0:a -c:v libx264 -preset veryfast "
    "-b:v:0 5000k -b:v:1 2800k -b:v:2 1400k -b:v:3 800k "
    '-force_key_frames "expr:gte(t,n_forced*2)" -c:a aac -b:a 128k -f hls -hls_time 4 '
    "-hls_playlist_type vod -master_pl_name master.m3u8 "
    '-var_stream_map "v:0,a:0 v:1,a:1 v:2,a:2 v:3,a:3" '
    "-hls_segment_filename v%v/seg_%03d.ts v%v/index.m3u8"
)


def test_worker_runs_the_a2_command() -> None:
    args = build_ffmpeg_args(Path("in.mp4"))
    # Runtime flags (no prompt, log level, overwrite) sit before -i and do not change output
    assert args[1 : 1 + len(FFMPEG_RUNTIME_FLAGS)] == list(FFMPEG_RUNTIME_FLAGS)
    assert args[0] == FFMPEG_BIN
    without_runtime_flags = ["ffmpeg", *args[1 + len(FFMPEG_RUNTIME_FLAGS) :]]
    assert without_runtime_flags == shlex.split(A2_COMMAND)


def test_runtime_flags_do_not_touch_encoding() -> None:
    encoding_options = {"-c:v", "-b:v", "-preset", "-hls_time", "-f", "-vf", "-r", "-crf"}
    assert not encoding_options & set(FFMPEG_RUNTIME_FLAGS)
