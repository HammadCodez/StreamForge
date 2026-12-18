"""Live-stack fixtures: the Compose stack must be up (`docker compose up -d`).

Run from the host: tenants are seeded with the API's own operator CLI through
`docker compose exec`, and every tenant created here is deleted at the end.
Login is rate limited at the gateway (10/min, burst 10). That limit is a product
setting, so the test client waits for the limiter on a 429 instead of it being raised.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import time
import uuid
from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from pathlib import Path

import pytest
import requests

ROOT = Path(__file__).resolve().parents[2]
API = os.environ.get("STREAMFORGE_URL", "http://localhost:8080").rstrip("/") + "/api/v1"
# Every HTTP call has a timeout (CLAUDE §6.6); bcrypt makes login ~0.3 s
HTTP_TIMEOUT_S = 15
CLI_TIMEOUT_S = 60
# `compose up --wait` waits for a health verdict, which for the event-bridge can take
# start_period 15 s + 3 retries x (10 s interval + 5 s timeout) = 60 s on its own; on a
# loaded laptop the 60 s CLI timeout failed a cleanup (2026-12-17). Three windows' worth.
WAIT_TIMEOUT_S = 180
# One login token per 6 s at 10/min; a 429 waits this long and tries again
RATE_LIMIT_WAIT_S = 6.5
RATE_LIMIT_RETRIES = 12
# Throwaway password for test accounts that are deleted after the run
NEW_PASSWORD = "integration-pass-123"  # noqa: S105


def unique_email(label: str) -> str:
    return f"{label}-{uuid.uuid4().hex[:8]}@example.test"


def api_container(*argv: str, stdin: str | None = None, service: str = "api") -> str:
    """Run a command in a stack container (default: api, which holds the storage
    credentials); returns stdout."""
    docker = shutil.which("docker")
    assert docker, "docker CLI not found"
    out = subprocess.run(  # noqa: S603  # fixed argv, no shell
        [docker, "compose", "exec", "-T", service, *argv],
        cwd=ROOT,
        capture_output=True,
        text=True,
        input=stdin,
        timeout=CLI_TIMEOUT_S,
        check=True,
    )
    return out.stdout


def stack(*args: str) -> None:
    """docker compose <args> for the stack (stop/start a service in a test)."""
    docker = shutil.which("docker")
    assert docker, "docker CLI not found"
    timeout = WAIT_TIMEOUT_S if "--wait" in args else CLI_TIMEOUT_S
    subprocess.run(  # noqa: S603  # fixed argv, no shell
        [docker, "compose", *args], cwd=ROOT, capture_output=True, timeout=timeout, check=True
    )


def tenant_cli(*args: str) -> dict[str, str]:
    result: dict[str, str] = json.loads(api_container("python", "-m", "api.tenant_cli", *args))
    return result


# Checks one raw-uploads key with the API's own internal S3 client
_RAW_EXISTS = (
    "import sys; from api.storage import internal; from shared.contracts.names import RAW_BUCKET\n"
    "try:\n    internal().head_object(Bucket=RAW_BUCKET, Key=sys.argv[1]); print('yes')\n"
    "except Exception:\n    print('no')"
)


def raw_object_exists(key: str) -> bool:
    return api_container("python", "-c", _RAW_EXISTS, key).strip() == "yes"


IN_API = Path(__file__).with_name("in_api.py").read_text(encoding="utf-8")


def in_api(*args: str) -> str:
    """Run tests/integration/in_api.py inside the api container (see its docstring)."""
    return api_container("python", "-", *args, stdin=IN_API)


IN_BRIDGE = Path(__file__).with_name("in_bridge.py").read_text(encoding="utf-8")


def post_webhook(auth: str, body: str) -> tuple[int, str]:
    """POST a webhook to the bridge from inside its container. auth: token|none|wrong."""
    out = api_container("python", "-", "post", auth, body, stdin=IN_BRIDGE, service="event-bridge")
    code, _, text = out.partition(" ")
    return int(code), text


def call(
    method: str, path: str, token: str | None = None, json: Mapping[str, object] | None = None
) -> requests.Response:
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    return requests.request(method, API + path, headers=headers, json=json, timeout=HTTP_TIMEOUT_S)


def login(email: str, password: str) -> requests.Response:
    for _ in range(RATE_LIMIT_RETRIES):
        resp = call("POST", "/auth/login", json={"email": email, "password": password})
        if resp.status_code != 429:
            return resp
        time.sleep(RATE_LIMIT_WAIT_S)
    return resp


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


def activated(admin: Account, role: str) -> Account:
    """A user of the admin's tenant who has replaced the temporary password."""
    user_id, email, temp = add_user(admin, role)
    token = login(email, temp).json()["access_token"]
    changed = call(
        "POST", "/me/password", token, json={"current_password": temp, "new_password": NEW_PASSWORD}
    )
    assert changed.status_code == 204, changed.text
    return Account(email, NEW_PASSWORD, token, user_id, admin.tenant_id)


@pytest.fixture(scope="session")
def creator_a(admin_a: Account) -> Account:
    return activated(admin_a, "creator")


@pytest.fixture(scope="session")
def viewer_a(admin_a: Account) -> Account:
    return activated(admin_a, "viewer")


def add_user(admin: Account, role: str) -> tuple[str, str, str]:
    """(user id, email, temporary password) of a new user in the admin's tenant."""
    email = unique_email(role)
    resp = call(
        "POST", "/admin/users", admin.token, json={"email": email, "name": role, "role": role}
    )
    assert resp.status_code == 201, resp.text
    body = resp.json()
    return body["user"]["id"], email, body["temporary_password"]
