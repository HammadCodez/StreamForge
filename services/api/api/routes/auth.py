"""Sign in, account and password change (S01, S02, S03; FR-1)."""

import logging

from fastapi import APIRouter, status
from sqlalchemy import select

from api import audit
from api.deps import AnyUser, Session
from api.errors import api_error
from api.models import Tenant, User
from api.schemas import ChangePasswordRequest, LoginRequest, MeOut, TokenResponse, UserOut
from api.security import hash_password, issue_token, verify_password
from api.settings import get_settings

log = logging.getLogger("api.auth")
router = APIRouter()

# S01: one message for wrong email, wrong password and deactivated account, so the
# response never tells an attacker which emails have accounts
INVALID_CREDENTIALS = "Email or password is incorrect."


@router.post("/auth/login", response_model=TokenResponse)
async def login(body: LoginRequest, session: Session) -> TokenResponse:
    user = await session.scalar(select(User).where(User.email == body.email))
    usable = user if user is not None and user.is_active else None
    # Always one bcrypt check, even for an unknown or inactive account (equal timing)
    ok = await verify_password(body.password, usable.password_hash if usable else None)
    if not ok or usable is None:
        raise api_error(status.HTTP_401_UNAUTHORIZED, "invalid_credentials", INVALID_CREDENTIALS)
    audit.record(session, usable.tenant_id, usable.id, "login")
    await session.commit()
    log.info("login", extra={"user_id": str(usable.id), "tenant_id": str(usable.tenant_id)})
    return TokenResponse(
        access_token=issue_token(usable.id, usable.tenant_id, usable.role),
        expires_in=get_settings().jwt_ttl_s,
        must_change_password=usable.must_change_password,
    )


@router.get("/me", response_model=MeOut)
async def me(principal: AnyUser, session: Session) -> MeOut:
    tenant = await session.get(Tenant, principal.tenant_id)
    if tenant is None:  # cannot happen: users.tenant_id is a foreign key
        raise RuntimeError(f"user {principal.user_id} has no tenant")
    return MeOut(
        **UserOut.model_validate(principal.user).model_dump(),
        tenant_id=tenant.id,
        tenant_name=tenant.name,
    )


@router.post("/me/password", status_code=status.HTTP_204_NO_CONTENT)
async def change_password(
    body: ChangePasswordRequest, principal: AnyUser, session: Session
) -> None:
    user = principal.user
    if not await verify_password(body.current_password, user.password_hash):
        raise api_error(
            status.HTTP_400_BAD_REQUEST, "wrong_password", "Current password is incorrect."
        )
    user.password_hash = await hash_password(body.new_password)
    # Ends the forced change of a temporary password (F1, D1)
    user.must_change_password = False
    audit.record(session, user.tenant_id, user.id, "password_changed")
    await session.commit()
