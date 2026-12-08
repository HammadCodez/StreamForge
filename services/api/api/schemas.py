"""HTTP request and response bodies (Pydantic at every boundary, CLAUDE §6.1)."""

import re
import uuid
from datetime import datetime
from typing import Annotated

from pydantic import AfterValidator, BaseModel, ConfigDict, Field

from api.models import Role
from api.security import BCRYPT_MAX_BYTES, MIN_PASSWORD_CHARS

# Deliberately loose: one @, a dot in the domain, no spaces. Real proof is the admin's
_EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
MAX_EMAIL_CHARS = 320


def _email(value: str) -> str:
    value = value.strip().lower()
    if not _EMAIL.fullmatch(value):
        raise ValueError("not an email address")
    return value


def _new_password(value: str) -> str:
    if len(value) < MIN_PASSWORD_CHARS:
        raise ValueError(f"at least {MIN_PASSWORD_CHARS} characters")
    if len(value.encode()) > BCRYPT_MAX_BYTES:
        raise ValueError(f"at most {BCRYPT_MAX_BYTES} bytes")
    return value


Email = Annotated[str, Field(max_length=MAX_EMAIL_CHARS), AfterValidator(_email)]
NewPassword = Annotated[str, AfterValidator(_new_password)]
Name = Annotated[str, Field(min_length=1, max_length=200)]


class _Body(BaseModel):
    # Unknown fields are refused, so a client cannot slip in tenant_id or role
    model_config = ConfigDict(extra="forbid")


class LoginRequest(_Body):
    email: Email
    password: str = Field(max_length=1000)


class TokenResponse(BaseModel):
    access_token: str
    # OAuth2 token type name, not a credential
    token_type: str = "bearer"  # noqa: S105
    expires_in: int
    must_change_password: bool


class ChangePasswordRequest(_Body):
    current_password: str = Field(max_length=1000)
    new_password: NewPassword


class UserOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    email: str
    name: str
    role: Role
    is_active: bool
    must_change_password: bool
    created_at: datetime


class MeOut(UserOut):
    tenant_id: uuid.UUID
    tenant_name: str


class CreateUserRequest(_Body):
    email: Email
    name: Name
    role: Role


class UpdateUserRequest(_Body):
    name: Name | None = None
    role: Role | None = None
    is_active: bool | None = None


class UserWithPassword(BaseModel):
    """A temporary password, shown to the admin once and never stored in clear (F8)."""

    user: UserOut
    temporary_password: str
