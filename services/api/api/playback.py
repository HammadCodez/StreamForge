"""Signed playback links (FR-7, gap G4).

The gateway serves /hls/<sig>/<expires>/<tenant>/<video>/<file> only when <sig> matches
nginx secure_link_md5 "$expires$tenant/$video $secret": base64url MD5, no padding. One
link covers every file of one video until it expires, because the playlists' relative
segment URLs inherit the signed path. The API decides who may watch; Nginx only checks
the signature, so no API call is made per segment.
"""

import base64
import hashlib
import uuid
from datetime import datetime, timedelta

from api.models import Video, VideoStatus
from api.settings import get_settings
from shared.contracts.names import MASTER_PLAYLIST, THUMBNAIL_NAME

# A lecture plus margin. A link outlives the video's deletion by at most this long for
# segments already cached at the edge; the API stops issuing links at once (recorded).
PLAYBACK_TTL_S = 4 * 3600
HLS_ROUTE = "/hls"


def signature(tenant_id: uuid.UUID, video_id: uuid.UUID, expires: int, secret: str) -> str:
    """The value nginx secure_link computes for this video and expiry."""
    material = f"{expires}{tenant_id}/{video_id} {secret}".encode()
    # MD5 is what nginx secure_link_md5 supports; the secret makes it a keyed hash
    digest = hashlib.md5(material).digest()  # noqa: S324
    return base64.urlsafe_b64encode(digest).decode().rstrip("=")


def video_base(tenant_id: uuid.UUID, video_id: uuid.UUID, expires_at: datetime) -> str:
    """Signed path prefix for one video's files, relative to the gateway origin."""
    expires = int(expires_at.timestamp())
    sig = signature(tenant_id, video_id, expires, get_settings().hls_link_secret)
    return f"{HLS_ROUTE}/{sig}/{expires}/{tenant_id}/{video_id}/"


def thumbnail_url(video: Video, now: datetime) -> str | None:
    """Signed thumbnail link for list cards; only a COMPLETED video has one."""
    if video.status != VideoStatus.COMPLETED:
        return None
    return links(video.tenant_id, video.id, now)[1]


def links(tenant_id: uuid.UUID, video_id: uuid.UUID, now: datetime) -> tuple[str, str, datetime]:
    """(master playlist URL, thumbnail URL, expiry) for one video."""
    expires_at = now + timedelta(seconds=PLAYBACK_TTL_S)
    base = video_base(tenant_id, video_id, expires_at)
    return base + MASTER_PLAYLIST, base + THUMBNAIL_NAME, expires_at
