"""ffprobe validation and the A2 §2.2 FFmpeg command. No network, no broker: pure processing."""

import json
import logging
import subprocess  # noqa: S404  # FFmpeg is run as an argument list, never through a shell
from dataclasses import dataclass
from pathlib import Path

from shared.contracts.names import MASTER_PLAYLIST, THUMBNAIL_NAME

log = logging.getLogger("worker.transcode")


@dataclass(frozen=True)
class Rung:
    """One rendition of the ladder."""

    height: int
    bitrate_kbps: int


# The ladder is fixed by A2 §2.2. Changing a rung is a recorded decision, not a tweak.
LADDER: tuple[Rung, ...] = (
    Rung(1080, 5000),
    Rung(720, 2800),
    Rung(480, 1400),
    Rung(360, 800),
)
VIDEO_CODEC = "libx264"
VIDEO_PRESET = "veryfast"
AUDIO_CODEC = "aac"
AUDIO_BITRATE_KBPS = 128
# Stereo out (recorded deviation): A2's 128k spread over a 5.1 source is about 21 kbps per
# channel, and lecture audio gains nothing from surround
AUDIO_CHANNELS = 2
# Uploads without audio get a silent stereo track (recorded deviation, replaces rejecting
# them) so every variant keeps the same video+audio shape the master playlist declares
SILENT_AUDIO_SOURCE = "anullsrc=r=48000:cl=stereo"
# Capped VBR (recorded deviation): A2 sets only the average (-b:v), and measured peaks ran
# 3x the label, which Hls.js reads as the variant's bandwidth. Common HLS practice:
# maxrate 1.07x and VBV buffer 1.5x the target. Targets themselves are unchanged.
MAXRATE_FACTOR = 1.07
BUFSIZE_FACTOR = 1.5
HLS_SEGMENT_SECONDS = 4
# Keyframes every 2 s so 4 s segments line up across renditions for clean ABR switching
KEYFRAME_INTERVAL_SECONDS = 2
VARIANT_PLAYLIST = "index.m3u8"
THUMBNAIL_HEIGHT = 360
# Absolute paths: the Debian ffmpeg package installs here; no PATH lookup
FFMPEG_BIN = "/usr/bin/ffmpeg"
FFPROBE_BIN = "/usr/bin/ffprobe"

# Timeouts. ffprobe reads only headers; an encode gets a multiple of the clip's length,
# with a floor so a short clip on a busy laptop is not killed early. Measured on the demo
# laptop (2 vCPU worker): 1080p ladder encodes at about 5.8x the clip length, so 12x
# leaves room for a loaded host. RabbitMQ's consumer_timeout (4 h) must stay above this.
PROBE_TIMEOUT_S = 60
THUMBNAIL_TIMEOUT_S = 60
ENCODE_TIMEOUT_FLOOR_S = 600
ENCODE_TIMEOUT_PER_MEDIA_SECOND = 12
# How much FFmpeg stderr is kept for the error message; the rest stays on disk
STDERR_TAIL_CHARS = 2000

# Operational flags only (no prompt, quieter log). They do not change the output.
FFMPEG_RUNTIME_FLAGS = ("-nostdin", "-hide_banner", "-loglevel", "warning", "-y")


class InvalidInput(Exception):  # noqa: N818  # reads as a verdict on the upload, not a crash
    """The upload is not a video we can transcode. Deterministic: retrying will not help."""


class SourceMissing(InvalidInput):
    """The raw object is gone from a bucket that exists. Deterministic, like a bad file."""


class TranscodeError(Exception):
    """FFmpeg failed or timed out on a valid input. Retried by the broker."""


@dataclass(frozen=True)
class ProbeResult:
    duration_s: float
    width: int
    height: int
    audio_tracks: int


def probe(source: Path) -> ProbeResult:
    """Validate the upload with ffprobe before any encoding (A2 §2.2, risk R2)."""
    try:
        proc = subprocess.run(  # noqa: S603  # fixed argument list, path built by us
            [
                FFPROBE_BIN,
                "-v",
                "error",
                "-print_format",
                "json",
                "-show_format",
                "-show_streams",
                str(source),
            ],
            capture_output=True,
            text=True,
            timeout=PROBE_TIMEOUT_S,
            check=False,
        )
    except subprocess.TimeoutExpired as exc:
        raise InvalidInput("ffprobe timed out reading the file") from exc
    if proc.returncode != 0:
        raise InvalidInput(f"not a readable media file: {proc.stderr[-300:].strip()}")

    info = json.loads(proc.stdout or "{}")
    streams = info.get("streams", [])
    video = next((s for s in streams if s.get("codec_type") == "video"), None)
    if video is None:
        raise InvalidInput("no video stream")
    # No audio is accepted (a silent track is added at encode); several tracks are fine too
    audio_tracks = sum(1 for s in streams if s.get("codec_type") == "audio")
    try:
        duration = float(info.get("format", {}).get("duration", 0))
    except (TypeError, ValueError):
        duration = 0.0
    if duration <= 0:
        raise InvalidInput("no usable duration")
    return ProbeResult(
        duration_s=duration,
        width=int(video.get("width", 0)),
        height=int(video.get("height", 0)),
        audio_tracks=audio_tracks,
    )


def build_ffmpeg_args(source: Path, info: ProbeResult) -> list[str]:
    """The A2 §2.2 command plus the recorded deltas (first audio track only, stereo, silent
    track when there is no audio, capped VBR). Output paths are relative to the run dir."""
    labels = [chr(ord("a") + i) for i in range(len(LADDER))]
    split = f"[0:v]split={len(LADDER)}" + "".join(f"[{label}]" for label in labels)
    scales = [
        f"[{label}]scale=-2:{rung.height}[v{i}]"
        for i, (label, rung) in enumerate(zip(labels, LADDER, strict=True))
    ]
    args = [FFMPEG_BIN, *FFMPEG_RUNTIME_FLAGS, "-i", str(source)]
    if info.audio_tracks:
        audio = "0:a:0"  # first track only: "0:a" would map every track once per rung
    else:
        # Silence as long as the video; -t bounds the otherwise endless source
        args += ["-f", "lavfi", "-t", f"{info.duration_s:.3f}", "-i", SILENT_AUDIO_SOURCE]
        audio = "1:a:0"
    args += ["-filter_complex", ";".join([split, *scales])]
    for i in range(len(LADDER)):
        args += ["-map", f"[v{i}]"]
    for _ in LADDER:
        args += ["-map", audio]
    args += ["-c:v", VIDEO_CODEC, "-preset", VIDEO_PRESET]
    for i, rung in enumerate(LADDER):
        args += [f"-b:v:{i}", f"{rung.bitrate_kbps}k"]
    for i, rung in enumerate(LADDER):
        args += [f"-maxrate:v:{i}", f"{round(rung.bitrate_kbps * MAXRATE_FACTOR)}k"]
        args += [f"-bufsize:v:{i}", f"{round(rung.bitrate_kbps * BUFSIZE_FACTOR)}k"]
    args += ["-force_key_frames", f"expr:gte(t,n_forced*{KEYFRAME_INTERVAL_SECONDS})"]
    args += ["-c:a", AUDIO_CODEC, "-b:a", f"{AUDIO_BITRATE_KBPS}k", "-ac", str(AUDIO_CHANNELS)]
    args += ["-f", "hls", "-hls_time", str(HLS_SEGMENT_SECONDS)]
    args += ["-hls_playlist_type", "vod", "-master_pl_name", MASTER_PLAYLIST]
    args += ["-var_stream_map", " ".join(f"v:{i},a:{i}" for i in range(len(LADDER)))]
    args += ["-hls_segment_filename", "v%v/seg_%03d.ts", f"v%v/{VARIANT_PLAYLIST}"]
    return args


def encode_timeout_s(duration_s: float) -> float:
    """Upper bound for one encode; a hung FFmpeg must not hold the job forever."""
    return max(ENCODE_TIMEOUT_FLOOR_S, ENCODE_TIMEOUT_PER_MEDIA_SECOND * duration_s)


def _run(args: list[str], cwd: Path, timeout_s: float, stderr_path: Path) -> None:
    """Run FFmpeg with stderr streamed to a file, so memory stays bounded on noisy input."""
    with stderr_path.open("wb") as err:
        try:
            proc = subprocess.run(  # noqa: S603  # fixed argument list, no shell
                args, cwd=cwd, stdout=subprocess.DEVNULL, stderr=err, timeout=timeout_s, check=False
            )
        except subprocess.TimeoutExpired as exc:
            raise TranscodeError(f"{Path(args[0]).name} timed out after {timeout_s:.0f}s") from exc
    if proc.returncode != 0:
        tail = stderr_path.read_text(errors="replace")[-STDERR_TAIL_CHARS:].strip()
        raise TranscodeError(f"{Path(args[0]).name} exited {proc.returncode}: {tail}")


def encode_hls(source: Path, out_dir: Path, info: ProbeResult, scratch: Path) -> None:
    """Single-pass encode of the whole ladder into out_dir (master + v0..v3)."""
    out_dir.mkdir(parents=True, exist_ok=True)
    for i in range(len(LADDER)):
        (out_dir / f"v{i}").mkdir(exist_ok=True)
    timeout_s = encode_timeout_s(info.duration_s)
    _run(build_ffmpeg_args(source, info), out_dir, timeout_s, scratch / "ffmpeg.err")


def make_thumbnail(source: Path, out_dir: Path, duration_s: float, scratch: Path) -> None:
    """One frame near the start (A2 asks for a thumbnail without fixing how; recorded choice)."""
    at = min(1.0, duration_s / 2)
    args = [
        FFMPEG_BIN,
        *FFMPEG_RUNTIME_FLAGS,
        "-ss",
        f"{at:.2f}",
        "-i",
        str(source),
        "-frames:v",
        "1",
        "-vf",
        f"scale=-2:{THUMBNAIL_HEIGHT}",
        THUMBNAIL_NAME,
    ]
    _run(args, out_dir, THUMBNAIL_TIMEOUT_S, scratch / "thumbnail.err")
