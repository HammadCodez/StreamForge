"""The video the scenario viewers watch: one clip uploaded through the real API path.

Used by run_scenario.py; also runnable on its own for a short viewer check:

    python loadtest/viewer_video.py --viewers 10 --seconds 60 --out docs/results/<dir>

(--out must be under docs/results, which is mounted into the k6 container; a check run on a
busy laptop is not evidence, so move its folder out afterwards.)

A temporary tenant is created with the API's operator CLI, its admin uploads the clip
(upload-init, presigned PUT through the gateway), and once the video is COMPLETED the
admin asks for the signed playback link, as a viewer's browser would. The link is a
credential (CLAUDE §7.5): it is kept in memory and handed to the k6 container through its
environment, never printed or written to a file. Afterwards the video is deleted through
the API (which removes its objects) and the tenant with the CLI.
"""

from __future__ import annotations

import argparse
import json
import os
import secrets
import shutil
import signal
import subprocess  # noqa: S404  # docker compose only, fixed argv
import sys
import time
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parent.parent
GATEWAY = os.environ.get("STREAMFORGE_URL", "http://localhost:8080").rstrip("/")
API = GATEWAY + "/api/v1"
DEFAULT_CLIP = ROOT / "samples" / "bbb-30s.mp4"
TENANT_NAME = "Scenario viewers"
# Every call has a timeout (CLAUDE §6.6)
HTTP_TIMEOUT_S = 15
UPLOAD_TIMEOUT_S = 120
CLI_TIMEOUT_S = 60
# bbb-30s takes a few minutes on a busy laptop; generous so setup does not flake
TRANSCODE_TIMEOUT_S = 900
POLL_S = 3.0
DELETE_ATTEMPTS = 5
# Login is rate limited at the gateway (10/min); a 429 waits and tries again
RATE_LIMIT_WAIT_S = 6.5
RATE_LIMIT_RETRIES = 12
# k6 exits 105 when interrupted; it has still written its summary
K6_INTERRUPTED = 105
K6_STOP_TIMEOUT_S = 60


@dataclass(frozen=True)
class ViewerVideo:
    tenant_id: str
    video_id: str
    token: str
    master_path: str  # signed link: never print or store it


def docker() -> str:
    path = shutil.which("docker")
    if path is None:
        raise SystemExit("docker not found on PATH")
    return path


def tenant_cli(*args: str) -> dict[str, str]:
    out = subprocess.run(  # noqa: S603  # fixed argv, no shell
        [docker(), "compose", "exec", "-T", "api", "python", "-m", "api.tenant_cli", *args],
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=CLI_TIMEOUT_S,
        check=True,
    )
    result: dict[str, str] = json.loads(out.stdout)
    return result


def call(
    method: str, path: str, token: str | None = None, body: Mapping[str, object] | None = None
) -> requests.Response:
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    resp = requests.request(method, API + path, headers=headers, json=body, timeout=HTTP_TIMEOUT_S)
    for _ in range(RATE_LIMIT_RETRIES):
        if resp.status_code != 429:
            break
        time.sleep(RATE_LIMIT_WAIT_S)
        resp = requests.request(
            method, API + path, headers=headers, json=body, timeout=HTTP_TIMEOUT_S
        )
    return resp


def expect(resp: requests.Response, code: int, what: str) -> dict[str, object]:
    if resp.status_code != code:
        # The body is the API's error message; no credential is ever in it
        raise SystemExit(f"{what}: HTTP {resp.status_code} {resp.text[:200]}")
    return resp.json() if resp.content else {}


def create(clip: Path) -> ViewerVideo:
    """Tenant, admin sign-in, upload, wait for COMPLETED, signed link."""
    seeded = tenant_cli(
        "create",
        "--name",
        TENANT_NAME,
        "--admin-email",
        f"viewers-{secrets.token_hex(4)}@example.test",
        "--admin-name",
        TENANT_NAME,
    )
    tenant_id = seeded["tenant_id"]
    try:
        login = expect(
            call(
                "POST",
                "/auth/login",
                body={"email": seeded["admin_email"], "password": seeded["temporary_password"]},
            ),
            200,
            "login",
        )
        token = str(login["access_token"])
        password = secrets.token_urlsafe(18)
        expect(
            call(
                "POST",
                "/me/password",
                token,
                {"current_password": seeded["temporary_password"], "new_password": password},
            ),
            204,
            "password change",
        )
        init = expect(
            call(
                "POST",
                "/videos/upload-init",
                token,
                {
                    "title": f"Scenario viewers ({clip.name})",
                    "filename": clip.name,
                    "size_bytes": clip.stat().st_size,
                    "content_type": "video/mp4",
                },
            ),
            201,
            "upload-init",
        )
        video_id = str(init["video_id"])
        with clip.open("rb") as f:
            put = requests.put(str(init["upload_url"]), data=f, timeout=UPLOAD_TIMEOUT_S)
        if put.status_code != 200:
            raise SystemExit(f"upload: HTTP {put.status_code}")
        deadline = time.monotonic() + TRANSCODE_TIMEOUT_S
        status = ""
        while status not in ("COMPLETED", "FAILED"):
            if time.monotonic() > deadline:
                raise SystemExit(f"viewer video not COMPLETED after {TRANSCODE_TIMEOUT_S}s")
            time.sleep(POLL_S)
            status = str(
                expect(call("GET", f"/videos/{video_id}/status", token), 200, "status")["status"]
            )
        if status != "COMPLETED":
            raise SystemExit("viewer video FAILED")
        playback = expect(call("GET", f"/videos/{video_id}/playback", token), 200, "playback")
        return ViewerVideo(tenant_id, video_id, token, str(playback["master_url"]))
    except BaseException:
        tenant_cli("delete", "--tenant-id", tenant_id)
        raise


def delete(video: ViewerVideo) -> None:
    """Video through the API (removes its objects), then the tenant's rows. Retried, and the
    tenant is removed even if the video delete keeps failing: a loaded laptop timed out the
    first delete on 2026-12-17 and left both behind."""
    try:
        for attempt in range(DELETE_ATTEMPTS):
            try:
                resp = call("DELETE", f"/videos/{video.video_id}", video.token)
            except requests.RequestException as exc:
                sys.stderr.write(f"viewer video delete, attempt {attempt + 1}: {exc}\n")
                time.sleep(POLL_S)
                continue
            if resp.status_code not in (204, 404):
                sys.stderr.write(f"viewer video delete: HTTP {resp.status_code}\n")
            return
        sys.stderr.write(f"viewer video {video.video_id} not deleted: remove its objects\n")
    finally:
        tenant_cli("delete", "--tenant-id", video.tenant_id)


@contextmanager
def viewer_video(clip: Path = DEFAULT_CLIP) -> Iterator[ViewerVideo]:
    video = create(clip)
    try:
        yield video
    finally:
        delete(video)


def start_viewers(
    video: ViewerVideo, viewers: int, out_in_container: str
) -> subprocess.Popen[bytes]:
    """Start the k6 viewers. The link goes in through the environment (`-e MASTER_PATH`
    with no value takes it from this process), so it is not on any command line."""
    env = os.environ | {
        "MASTER_PATH": video.master_path,
        "VIEWERS": str(viewers),
        "VIEWERS_OUT": out_in_container,
        "MSYS_NO_PATHCONV": "1",
    }
    argv = [docker(), "compose", "--profile", "test", "run", "--rm", "--no-deps"]
    argv += ["-e", "MASTER_PATH", "-e", "VIEWERS", "-e", "OUT=" + out_in_container, "viewers"]
    return subprocess.Popen(argv, cwd=ROOT, env=env)  # noqa: S603  # fixed argv


def stop_viewers(proc: subprocess.Popen[bytes]) -> int:
    """Interrupt k6 (it writes its summary on SIGINT) and wait for it."""
    if proc.poll() is None:
        if os.name == "nt":
            # No SIGINT across a Windows process; signal the k6 container directly
            subprocess.run(  # noqa: S603  # fixed argv
                [docker(), "kill", "--signal=INT", *viewer_containers()],
                cwd=ROOT,
                capture_output=True,
                timeout=CLI_TIMEOUT_S,
                check=False,
            )
        else:
            proc.send_signal(signal.SIGINT)
    code = proc.wait(timeout=K6_STOP_TIMEOUT_S)
    return 0 if code == K6_INTERRUPTED else code


def viewer_containers() -> list[str]:
    out = subprocess.run(  # noqa: S603  # fixed argv and filter
        [docker(), "ps", "--quiet", "--filter", "label=com.docker.compose.service=viewers"],
        capture_output=True,
        text=True,
        timeout=CLI_TIMEOUT_S,
        check=True,
    ).stdout
    return out.split()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--viewers", type=int, default=10)
    parser.add_argument("--seconds", type=float, default=60)
    parser.add_argument("--clip", type=Path, default=DEFAULT_CLIP)
    parser.add_argument(
        "--out", type=Path, required=True, help="directory under docs/results for viewers.json"
    )
    args = parser.parse_args()
    results = (ROOT / "docs" / "results").resolve()
    out = args.out.resolve()
    if not out.is_relative_to(results):
        raise SystemExit("--out must be under docs/results (it is mounted into the container)")
    out.mkdir(parents=True, exist_ok=True)
    target = "/results/" + out.relative_to(results).as_posix() + "/viewers.json"
    with viewer_video(args.clip) as video:
        proc = start_viewers(video, args.viewers, target)
        time.sleep(args.seconds)
        code = stop_viewers(proc)
    sys.stdout.write(f"viewers exit {code}; summary in {out / 'viewers.json'}\n")
    raise SystemExit(code)


if __name__ == "__main__":
    main()
