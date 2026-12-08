"""Live-stack fixtures: the Compose stack must be up (`docker compose up -d`).

Run from the host: tenants are seeded with the API's own operator CLI through
`docker compose exec`, and every tenant created here is deleted at the end.
Login is rate limited at the gateway (10/min, burst 10); this suite makes 8 logins,
so wait a minute between back-to-back runs.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import uuid
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

import pytest
import requests

ROOT = Path(__file__).resolve().parents[2]
API = os.environ.get("STREAMFORGE_URL", "http://localhost:8080").rstrip("/") + "/api/v1"
# Every HTTP call has a timeout (CLAUDE §6.6); bcrypt makes login ~0.3 s
HTTP_TIMEOUT_S = 15
CLI_TIMEOUT_S = 60
# Throwaway password for test accounts that are deleted after the run
NEW_PASSWORD = "integration-pass-123"  # noqa: S105


def unique_email(label: str) -> str:
    return f"{label}-{uuid.uuid4().hex[:8]}@example.test"


def tenant_cli(*args: str) -> dict[str, str]:
    docker = shutil.which("docker")
    assert docker, "docker CLI not found"
    out = subprocess.run(  # noqa: S603  # fixed argv, no shell
        [docker, "compose", "exec", "-T", "api", "python", "-m", "api.tenant_cli", *args],
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=CLI_TIMEOUT_S,
        check=True,
    )
    result: dict[str, str] = json.loads(out.stdout)
    return result


def call(
    method: str, path: str, token: str | None = None, json: dict[str, object] | None = None
) -> requests.Response:
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    return requests.request(method, API + path, headers=headers, json=json, timeout=HTTP_TIMEOUT_S)


def login(email: str, password: str) -> requests.Response:
    return call("POST", "/auth/login", json={"email": email, "password": password})


@dataclass(frozen=True)
class Account:
    email: str
    password: str
    token: str
    user_id: str
    tenant_id: str


@pytest.fixture(scope="session")
def tenants() -> Iterator[list[str]]:
    """Ids of tenants created during the run; all deleted afterwards."""
    created: list[str] = []
    yield created
    for tenant_id in created:
        tenant_cli("delete", "--tenant-id", tenant_id)


def make_admin(tenants: list[str], name: str) -> Account:
    """A fresh tenant whose admin has signed in and replaced the temporary password."""
    seeded = tenant_cli(
        "create", "--name", name, "--admin-email", unique_email("admin"), "--admin-name", name
    )
    tenants.append(seeded["tenant_id"])
    resp = login(seeded["admin_email"], seeded["temporary_password"])
    assert resp.status_code == 200, resp.text
    token = resp.json()["access_token"]
    changed = call(
        "POST",
        "/me/password",
        token,
        json={"current_password": seeded["temporary_password"], "new_password": NEW_PASSWORD},
    )
    assert changed.status_code == 204, changed.text
    me = call("GET", "/me", token).json()
    return Account(seeded["admin_email"], NEW_PASSWORD, token, me["id"], seeded["tenant_id"])


@pytest.fixture(scope="session")
def admin_a(tenants: list[str]) -> Account:
    return make_admin(tenants, "Integration Tenant A")


@pytest.fixture(scope="session")
def admin_b(tenants: list[str]) -> Account:
    return make_admin(tenants, "Integration Tenant B")


def add_user(admin: Account, role: str) -> tuple[str, str, str]:
    """(user id, email, temporary password) of a new user in the admin's tenant."""
    email = unique_email(role)
    resp = call(
        "POST", "/admin/users", admin.token, json={"email": email, "name": role, "role": role}
    )
    assert resp.status_code == 201, resp.text
    body = resp.json()
    return body["user"]["id"], email, body["temporary_password"]
