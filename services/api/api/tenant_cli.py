"""Operator CLI for tenants (D1b): no screen exists for these one-off actions.

    docker compose exec api python -m api.tenant_cli create --name "NUST" \\
        --admin-email admin@nust.edu.pk --admin-name "Admin"
    docker compose exec api python -m api.tenant_cli delete --tenant-id <uuid>

`create` prints one JSON line with the tenant id and the first admin's temporary
password. That output is this tool's interface, shown once to the operator; it never
goes to the logs. `delete` removes the tenant's database rows (objects in storage are
removed by the video delete path, not here).
"""

import argparse
import asyncio
import json
import sys
import uuid

from sqlalchemy import delete, select

from api.db import engine, sessions
from api.models import AuditLog, Role, Tenant, UsageRecord, User, Video, VideoStatusEvent
from api.schemas import CreateUserRequest
from api.security import hash_password, temporary_password


async def create(name: str, email: str, admin_name: str) -> dict[str, str]:
    body = CreateUserRequest(email=email, name=admin_name, role=Role.ADMIN)  # same validation
    async with sessions()() as session:
        if await session.scalar(select(User.id).where(User.email == body.email)) is not None:
            raise SystemExit(f"email already in use: {body.email}")
        tenant = Tenant(name=name, plan="standard", quotas={})
        session.add(tenant)
        await session.flush()
        password = temporary_password()
        session.add(
            User(
                tenant_id=tenant.id,
                email=body.email,
                name=body.name,
                role=Role.ADMIN,
                password_hash=await hash_password(password),
                is_active=True,
                must_change_password=True,
            )
        )
        await session.commit()
    return {"tenant_id": str(tenant.id), "admin_email": body.email, "temporary_password": password}


async def remove(tenant_id: uuid.UUID) -> dict[str, str]:
    """Delete every row of one tenant, children first, in one transaction."""
    async with sessions()() as session, session.begin():
        if await session.get(Tenant, tenant_id) is None:
            raise SystemExit(f"no such tenant: {tenant_id}")
        await session.execute(
            delete(VideoStatusEvent).where(VideoStatusEvent.tenant_id == tenant_id)
        )
        # renditions and jobs go with their video (ON DELETE CASCADE)
        await session.execute(delete(Video).where(Video.tenant_id == tenant_id))
        await session.execute(delete(AuditLog).where(AuditLog.tenant_id == tenant_id))
        await session.execute(delete(UsageRecord).where(UsageRecord.tenant_id == tenant_id))
        await session.execute(delete(User).where(User.tenant_id == tenant_id))
        await session.execute(delete(Tenant).where(Tenant.id == tenant_id))
    return {"deleted_tenant_id": str(tenant_id)}


async def run(args: argparse.Namespace) -> dict[str, str]:
    try:
        if args.command == "create":
            return await create(args.name, args.admin_email, args.admin_name)
        return await remove(args.tenant_id)
    finally:
        await engine().dispose()


def main() -> None:
    parser = argparse.ArgumentParser(description="Create or delete a StreamForge tenant.")
    commands = parser.add_subparsers(dest="command", required=True)
    make = commands.add_parser("create")
    make.add_argument("--name", required=True)
    make.add_argument("--admin-email", required=True)
    make.add_argument("--admin-name", required=True)
    drop = commands.add_parser("delete")
    drop.add_argument("--tenant-id", required=True, type=uuid.UUID)
    result = asyncio.run(run(parser.parse_args()))
    sys.stdout.write(json.dumps(result) + "\n")


if __name__ == "__main__":
    main()
