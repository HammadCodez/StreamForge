"""The ladder and HLS settings are fixed by A2 §2.2; the worker must run that command, changed
only by the recorded deviations listed here (audio track choice, stereo, silent track for
uploads without audio, capped VBR)."""

import shlex
from pathlib import Path

from worker.transcode import FFMPEG_BIN, FFMPEG_RUNTIME_FLAGS, ProbeResult, build_ffmpeg_args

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

# The recorded deviations, as text edits on A2's command
FIRST_AUDIO_TRACK = ("-map 0:a ", "-map 0:a:0 ")
CAPPED_VBR = (
    "-b:v:3 800k ",
    "-b:v:3 800k -maxrate:v:0 5350k -bufsize:v:0 7500k -maxrate:v:1 2996k -bufsize:v:1 4200k "
    "-maxrate:v:2 1498k -bufsize:v:2 2100k -maxrate:v:3 856k -bufsize:v:3 1200k ",
)
STEREO = ("-b:a 128k ", "-b:a 128k -ac 2 ")
SILENT_TRACK = ("-i in.mp4 ", "-i in.mp4 -f lavfi -t 12.500 -i anullsrc=r=48000:cl=stereo ")


def expected(*edits: tuple[str, str]) -> list[str]:
    command = A2_COMMAND
    for old, new in edits:
        assert old in command
        command = command.replace(old, new)
    return shlex.split(command)


def args_for(audio_tracks: int) -> list[str]:
    info = ProbeResult(duration_s=12.5, width=1920, height=1080, audio_tracks=audio_tracks)
    args = build_ffmpeg_args(Path("in.mp4"), info)
    # Runtime flags (no prompt, log level, overwrite) sit before -i and do not change output
    assert args[0] == FFMPEG_BIN
    assert args[1 : 1 + len(FFMPEG_RUNTIME_FLAGS)] == list(FFMPEG_RUNTIME_FLAGS)
    return ["ffmpeg", *args[1 + len(FFMPEG_RUNTIME_FLAGS) :]]


def test_worker_runs_the_a2_command_with_only_the_recorded_changes() -> None:
    assert args_for(audio_tracks=1) == expected(FIRST_AUDIO_TRACK, CAPPED_VBR, STEREO)


def test_several_audio_tracks_still_give_one_audio_stream_per_rung() -> None:
    assert args_for(audio_tracks=2) == args_for(audio_tracks=1)


def test_upload_without_audio_gets_a_silent_track_as_long_as_the_video() -> None:
    silent = ("-map 0:a ", "-map 1:a:0 ")
    assert args_for(audio_tracks=0) == expected(SILENT_TRACK, silent, CAPPED_VBR, STEREO)


def test_runtime_flags_do_not_touch_encoding() -> None:
    encoding_options = {"-c:v", "-b:v", "-preset", "-hls_time", "-f", "-vf", "-r", "-crf"}
    assert not encoding_options & set(FFMPEG_RUNTIME_FLAGS)
