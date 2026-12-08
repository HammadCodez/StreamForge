"""Tenant admin manages users (S31, F8; D1, D2). Every query is filtered by the admin's tenant."""

import uuid

from fastapi import APIRouter, status
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from api import audit
from api.deps import Admin, Session
from api.errors import api_error, not_found
from api.models import Role, User
from api.schemas import CreateUserRequest, UpdateUserRequest, UserOut, UserWithPassword
from api.security import hash_password, temporary_password

router = APIRouter(prefix="/admin/users")


def email_taken() -> Exception:
    return api_error(status.HTTP_409_CONFLICT, "email_taken", "That email is already in use.")


async def tenant_user(session: Session, admin: Admin, user_id: uuid.UUID) -> User:
    """The user if it is in the admin's tenant. Another tenant's user is a 404, not a 403."""
    user = await session.get(User, user_id)
    if user is None or user.tenant_id != admin.tenant_id:
        raise not_found("User not found.")
    return user


@router.get("", response_model=list[UserOut])
async def list_users(admin: Admin, session: Session) -> list[User]:
    rows = await session.scalars(
        select(User).where(User.tenant_id == admin.tenant_id).order_by(User.created_at)
    )
    return list(rows)


@router.post("", response_model=UserWithPassword, status_code=status.HTTP_201_CREATED)
async def create_user(body: CreateUserRequest, admin: Admin, session: Session) -> UserWithPassword:
    if await session.scalar(select(User.id).where(User.email == body.email)) is not None:
        raise email_taken()
    password = temporary_password()
    user = User(
        tenant_id=admin.tenant_id,  # from the admin's own row, never the request (§7.2)
        email=body.email,
        name=body.name,
        role=body.role,
        password_hash=await hash_password(password),
        is_active=True,
        must_change_password=True,
    )
    session.add(user)
    try:
        await session.flush()
    except IntegrityError:
        # Two admins adding the same email at once: the unique index decides
        await session.rollback()
        raise email_taken() from None
    audit.record(session, admin.tenant_id, admin.user_id, "user_created", str(user.id))
    await session.commit()
    await session.refresh(user)
    return UserWithPassword(user=UserOut.model_validate(user), temporary_password=password)


@router.patch("/{user_id}", response_model=UserOut)
async def update_user(
    user_id: uuid.UUID, body: UpdateUserRequest, admin: Admin, session: Session
) -> User:
    user = await tenant_user(session, admin, user_id)
    # An admin cannot lock themselves out (and possibly the tenant's last admin with them)
    if user.id == admin.user_id and (
        (body.role is not None and body.role != Role.ADMIN) or body.is_active is False
    ):
        raise api_error(
            status.HTTP_409_CONFLICT,
            "cannot_change_self",
            "You cannot demote or deactivate yourself.",
        )
    for field, value in body.model_dump(exclude_unset=True).items():
        if value is not None:
            setattr(user, field, value)
    audit.record(session, admin.tenant_id, admin.user_id, "user_updated", str(user.id))
    await session.commit()
    await session.refresh(user)
    return user


@router.post("/{user_id}/reset-password", response_model=UserWithPassword)
async def reset_password(user_id: uuid.UUID, admin: Admin, session: Session) -> UserWithPassword:
    user = await tenant_user(session, admin, user_id)
    password = temporary_password()
    user.password_hash = await hash_password(password)
    user.must_change_password = True
    audit.record(session, admin.tenant_id, admin.user_id, "password_reset", str(user.id))
    await session.commit()
    await session.refresh(user)
    return UserWithPassword(user=UserOut.model_validate(user), temporary_password=password)
