"""Request dependencies: who is calling, and may they do this (CLAUDE §7.2)."""

import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Annotated

from fastapi import Depends, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.ext.asyncio import AsyncSession

from api.db import get_session
from api.errors import FORBIDDEN, UNAUTHENTICATED, api_error
from api.models import Role, User
from api.security import decode_token

Session = Annotated[AsyncSession, Depends(get_session)]

_bearer = HTTPBearer(auto_error=False)

# Roles are cumulative (wireframes §1): admin ⊃ creator ⊃ viewer
ROLE_RANK = {Role.VIEWER: 0, Role.CREATOR: 1, Role.ADMIN: 2}


@dataclass(frozen=True)
class Principal:
    """The signed-in user. tenant_id comes from the server's own user row, never the request."""

    user: User

    @property
    def user_id(self) -> uuid.UUID:
        return self.user.id

    @property
    def tenant_id(self) -> uuid.UUID:
        return self.user.tenant_id

    @property
    def role(self) -> Role:
        return self.user.role

    def at_least(self, role: Role) -> bool:
        return ROLE_RANK[self.role] >= ROLE_RANK[role]


def _unauthenticated() -> Exception:
    return api_error(status.HTTP_401_UNAUTHORIZED, UNAUTHENTICATED, "Your session has ended.")


async def _signed_in(
    session: Session,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)],
) -> Principal:
    if credentials is None:
        raise _unauthenticated()
    claims = decode_token(credentials.credentials)
    if claims is None:
        raise _unauthenticated()
    # D2: re-read the user on every request, so deactivation and role changes apply at
    # once instead of when the 8 h token expires. The role used is the row's, not the token's.
    user = await session.get(User, claims.user_id)
    if user is None or not user.is_active or user.tenant_id != claims.tenant_id:
        raise _unauthenticated()
    return Principal(user)


async def signed_in_any(principal: Annotated[Principal, Depends(_signed_in)]) -> Principal:
    """Signed in, even if a password change is still required (only /me routes use this)."""
    return principal


async def signed_in(principal: Annotated[Principal, Depends(_signed_in)]) -> Principal:
    """Signed in with a password of their own. A temporary password only opens /me (F1)."""
    if principal.user.must_change_password:
        raise api_error(
            status.HTTP_403_FORBIDDEN,
            "password_change_required",
            "Choose a new password to continue.",
        )
    return principal


def require_role(role: Role) -> Callable[[Principal], Awaitable[Principal]]:
    """Dependency factory: the caller's role must be at least `role` (server-side, §7.2)."""

    async def check(principal: Annotated[Principal, Depends(signed_in)]) -> Principal:
        if not principal.at_least(role):
            raise api_error(status.HTTP_403_FORBIDDEN, FORBIDDEN, "You do not have access to this.")
        return principal

    return check


CurrentUser = Annotated[Principal, Depends(signed_in)]
AnyUser = Annotated[Principal, Depends(signed_in_any)]
Admin = Annotated[Principal, Depends(require_role(Role.ADMIN))]
Creator = Annotated[Principal, Depends(require_role(Role.CREATOR))]
