"""The web app's API types are generated from frontend/lib/openapi.json (CLAUDE §6.2: one
shape, not two copies). This fails when the API's schema changes and the file was not
regenerated, before the frontend silently reads a field that no longer exists.

Regenerate (stack up):
    docker compose exec -T api python -c "import json; from api.main import app; \\
        print(json.dumps(app.openapi(), indent=2, sort_keys=True))" > frontend/lib/openapi.json
"""

from __future__ import annotations

import json

import pytest

from tests.integration.conftest import ROOT, api_container

pytestmark = pytest.mark.integration

DUMP = (
    "import json; from api.main import app; "
    "print(json.dumps(app.openapi(), indent=2, sort_keys=True))"
)
COMMITTED = ROOT / "frontend" / "lib" / "openapi.json"


def test_frontend_schema_matches_the_running_api() -> None:
    live = json.loads(api_container("python", "-c", DUMP))
    committed = json.loads(COMMITTED.read_text(encoding="utf-8"))
    assert committed == live, "frontend/lib/openapi.json is stale: regenerate it (see this file)"
