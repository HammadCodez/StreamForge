"""Repository rules that can be checked mechanically, so they do not depend on memory."""

import ast
import filecmp
from pathlib import Path
from typing import Any

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
COMPOSE = ROOT / "docker-compose.yml"


def compose_services() -> dict[str, dict[str, Any]]:
    """Services from docker-compose.yml, keyed by name."""
    data = yaml.safe_load(COMPOSE.read_text(encoding="utf-8"))
    services: dict[str, dict[str, Any]] = data["services"]
    return services


def is_one_shot(service: dict[str, Any]) -> bool:
    """Init containers run to completion; a healthcheck makes no sense for them."""
    return service.get("restart") == "no"


@pytest.mark.parametrize("name", sorted(compose_services()))
def test_image_tags_are_pinned(name: str) -> None:
    image = compose_services()[name].get("image")
    if image is None:
        return  # built locally; its Dockerfile base is checked below
    assert ":" in image, f"{name}: image '{image}' has no tag"
    assert not image.endswith(":latest"), f"{name}: 'latest' is not a pin"


def test_dockerfile_bases_are_pinned() -> None:
    for dockerfile in ROOT.glob("**/Dockerfile"):
        if ".venv" in dockerfile.parts:
            continue
        for line in dockerfile.read_text(encoding="utf-8").splitlines():
            if line.upper().startswith("FROM "):
                image = line.split()[1]
                assert ":" in image and not image.endswith(":latest"), f"{dockerfile}: {line}"


@pytest.mark.parametrize("name", sorted(compose_services()))
def test_long_running_services_have_healthchecks(name: str) -> None:
    service = compose_services()[name]
    if is_one_shot(service):
        return
    assert "healthcheck" in service, f"{name}: no healthcheck"


@pytest.mark.parametrize("name", sorted(compose_services()))
def test_long_running_services_restart_after_a_crash(name: str) -> None:
    # Without a policy Docker leaves a crashed container down: RabbitMQ was OOM-killed in a
    # load run on 2026-12-17 and the whole pipeline stopped until restarted by hand
    service = compose_services()[name]
    if is_one_shot(service):
        return
    assert service.get("restart") in ("unless-stopped", "always"), f"{name}: no restart policy"


@pytest.mark.parametrize("name", sorted(compose_services()))
def test_every_service_has_resource_limits(name: str) -> None:
    limits = compose_services()[name].get("deploy", {}).get("resources", {}).get("limits", {})
    assert "cpus" in limits and "memory" in limits, f"{name}: missing cpu/memory limits"


@pytest.mark.parametrize("name", sorted(compose_services()))
def test_only_the_gateway_is_published_beyond_localhost(name: str) -> None:
    for port in compose_services()[name].get("ports", []):
        if name == "gateway":
            continue
        assert str(port).startswith("127.0.0.1:"), f"{name}: port {port} exposed beyond localhost"


def test_no_print_in_service_code() -> None:
    offenders = []
    for py in [*ROOT.glob("services/**/*.py"), *ROOT.glob("shared/**/*.py")]:
        tree = ast.parse(py.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Name)
                and node.func.id == "print"
            ):
                offenders.append(f"{py.relative_to(ROOT)}:{node.lineno}")
    assert not offenders, f"use the logger, not print: {offenders}"


def test_instruction_files_are_identical() -> None:
    claude, agents = ROOT / "CLAUDE.md", ROOT / "agents.md"
    if not claude.exists() and not agents.exists():
        pytest.skip("private instruction files not present in this checkout")
    assert claude.exists() and agents.exists(), "one of CLAUDE.md / agents.md is missing"
    assert filecmp.cmp(claude, agents, shallow=False), "CLAUDE.md and agents.md differ"
