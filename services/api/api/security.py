"""Password hashing and access tokens (FR-1, A2 §2.5)."""

import secrets
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

import bcrypt
import jwt
from starlette.concurrency import run_in_threadpool

from api.models import Role
from api.settings import get_settings

# bcrypt work factor: ~0.25 s per check on the laptop. Slows password guessing; login is
# not on a latency target (NFR-1 is upload-init)
BCRYPT_ROUNDS = 12
# bcrypt ignores (bcrypt 5: rejects) input past 72 bytes, so longer passwords are refused
BCRYPT_MAX_BYTES = 72
# S03: "at least 10 characters"
MIN_PASSWORD_CHARS = 10
# Temporary passwords from an admin (D1): 16 URL-safe characters
TEMP_PASSWORD_BYTES = 12
JWT_ALGORITHM = "HS256"


def _hash_sync(password: str) -> str:
    return bcrypt.hashpw(password.encode(), bcrypt.gensalt(BCRYPT_ROUNDS)).decode()


def _verify_sync(password: str, password_hash: str) -> bool:
    encoded = password.encode()
    if len(encoded) > BCRYPT_MAX_BYTES:
        return False
    return bcrypt.checkpw(encoded, password_hash.encode())


# Checked when the email is unknown, so a missing account takes as long as a wrong
# password and response time does not reveal which emails exist
_DUMMY_HASH = _hash_sync(secrets.token_urlsafe(16))


async def hash_password(password: str) -> str:
    """bcrypt is CPU-bound for ~0.25 s, so it runs in a thread, off the event loop."""
    return await run_in_threadpool(_hash_sync, password)


async def verify_password(password: str, password_hash: str | None) -> bool:
    """True if the password matches. `None` (unknown user) still costs one bcrypt check."""
    ok = await run_in_threadpool(_verify_sync, password, password_hash or _DUMMY_HASH)
    return ok and password_hash is not None


def temporary_password() -> str:
    return secrets.token_urlsafe(TEMP_PASSWORD_BYTES)


@dataclass(frozen=True)
class TokenClaims:
    user_id: uuid.UUID
    tenant_id: uuid.UUID
    role: Role


def issue_token(user_id: uuid.UUID, tenant_id: uuid.UUID, role: Role) -> str:
    now = datetime.now(UTC)
    payload = {
        "sub": str(user_id),
        "tid": str(tenant_id),
        "role": role.value,
        "iat": now,
        "exp": now + timedelta(seconds=get_settings().jwt_ttl_s),
    }
    return jwt.encode(payload, get_settings().api_jwt_secret, algorithm=JWT_ALGORITHM)


def decode_token(token: str) -> TokenClaims | None:
    """Claims of a valid, unexpired token signed by us; None for anything else."""
    try:
        payload = jwt.decode(
            token,
            get_settings().api_jwt_secret,
            # Pin the algorithm: never accept "none" or a key-confusion swap
            algorithms=[JWT_ALGORITHM],
            options={"require": ["sub", "tid", "role", "exp"]},
        )
        return TokenClaims(
            uuid.UUID(payload["sub"]), uuid.UUID(payload["tid"]), Role(payload["role"])
        )
    except (jwt.PyJWTError, ValueError, KeyError):
        return None
