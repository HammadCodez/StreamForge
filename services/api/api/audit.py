"""Audit trail (A2 §2.3 audit_log). Added to the caller's transaction, so the action and
its record commit together or not at all."""

import uuid

from sqlalchemy.ext.asyncio import AsyncSession

from api.models import AuditLog


def record(
    session: AsyncSession,
    tenant_id: uuid.UUID,
    actor: uuid.UUID | None,
    action: str,
    target: str | None = None,
) -> None:
    session.add(AuditLog(tenant_id=tenant_id, actor=actor, action=action, target=target))
