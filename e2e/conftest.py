"""Precondition for the worker e2e tests: the API is stopped.

These tests drive the worker alone: the harness publishes jobs (standing in for the
event-bridge) and reads status events from its own tap (standing in for the API). Their
jobs have no video row, so a running API treats each COMPLETED as a video deleted during
encoding and removes its HLS output (D6), which these tests then look for.
"""

from __future__ import annotations

import os
import urllib.error
import urllib.request

import pytest

API_HEALTH_URL = os.environ.get("API_HEALTH_URL", "http://api:8000/health")
PROBE_TIMEOUT_S = 2


@pytest.fixture(scope="session", autouse=True)
def api_is_stopped() -> None:
    try:
        urllib.request.urlopen(API_HEALTH_URL, timeout=PROBE_TIMEOUT_S).close()  # noqa: S310  # fixed internal URL
    except (urllib.error.URLError, OSError):
        return
    pytest.exit("The API is running: stop it first (docker compose stop api). See README.", 2)
