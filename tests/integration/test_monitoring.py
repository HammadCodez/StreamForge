"""Monitoring wiring: Prometheus scrapes every service, cAdvisor sees this stack's
containers by Compose service, and every Grafana panel's query is valid PromQL that the
running Prometheus accepts. The numbers in the A3 evidence are read from here.

Needs a settled stack: right after a service restarts, its target is briefly down and
cAdvisor takes a housekeeping cycle to see the new container."""

from __future__ import annotations

import json
import os
import re
import time
import uuid
from typing import TypedDict

import requests

from tests.integration.conftest import HTTP_TIMEOUT_S, ROOT, Account, api_container, call

PROMETHEUS = os.environ.get("PROMETHEUS_URL", "http://127.0.0.1:9090").rstrip("/")
DASHBOARD_UID = "streamforge-pipeline"
# Jobs with a fixed address; the worker job is DNS-discovered and empty while idle
STATIC_JOBS = {"prometheus", "api", "event-bridge", "autoscaler", "rabbitmq", "cadvisor"}
# Two scrapes at 10 s, plus slack for a busy laptop
SCRAPE_WAIT_S = 45
# Grafana's range variable, replaced so panel queries can be run as plain PromQL
GRAFANA_VARS = {"$__range": "1h", "$__rate_interval": "1m", "$__interval": "10s"}


class Sample(TypedDict):
    """One series of an instant query: its labels and [timestamp, value]."""

    metric: dict[str, str]
    value: list[float | str]


def promql(query: str) -> list[Sample]:
    r = requests.get(f"{PROMETHEUS}/api/v1/query", params={"query": query}, timeout=HTTP_TIMEOUT_S)
    assert r.status_code == 200, f"{query}: {r.status_code} {r.text[:300]}"
    body = r.json()
    assert body["status"] == "success", body
    result: list[Sample] = body["data"]["result"]
    return result


def wait_for(query: str) -> list[Sample]:
    deadline = time.monotonic() + SCRAPE_WAIT_S
    while True:
        result = promql(query)
        if result or time.monotonic() > deadline:
            return result
        time.sleep(2)


def test_every_static_target_is_scraped() -> None:
    r = requests.get(f"{PROMETHEUS}/api/v1/targets", timeout=HTTP_TIMEOUT_S)
    targets = r.json()["data"]["activeTargets"]
    health = {t["labels"]["job"]: t["health"] for t in targets}
    assert STATIC_JOBS <= health.keys(), f"missing jobs: {STATIC_JOBS - health.keys()}"
    down = {job: health[job] for job in STATIC_JOBS if health[job] != "up"}
    assert not down, f"targets not up: {down}"


def test_cadvisor_reports_this_stack_by_service() -> None:
    series = promql('container_memory_working_set_bytes{service!=""}')
    services = {s["metric"]["service"] for s in series}
    assert {"api", "rabbitmq", "postgres", "gateway"} <= services, services
    # Containers of other Compose projects on the same Docker host are dropped
    names = {s["metric"].get("name", "") for s in series}
    foreign = {n for n in names if not n.startswith("streamforge-")}
    assert not foreign, f"containers from another project: {foreign}"


def test_api_latency_is_labelled_by_route_template(viewer_a: Account) -> None:
    # A route with a path parameter must be recorded by its template, not per id and not
    # as "unmatched" (the label every routed request carried before this was fixed)
    missing = call("GET", f"/videos/{uuid.uuid4()}", token=viewer_a.token)
    assert missing.status_code == 404
    result = wait_for(
        'streamforge_api_request_seconds_count{route="/api/v1/videos/{video_id}",status="4xx"}'
    )
    assert result, "video detail request not recorded under its route template"


DASHBOARD_FILE = ROOT / "infra" / "grafana" / "dashboards" / "streamforge.json"


def panel_queries(model: dict[str, object]) -> dict[str, list[str]]:
    """Panel title -> its PromQL queries (row headers have none)."""
    panels: list[dict[str, object]] = model["panels"]  # type: ignore[assignment]
    return {
        str(p["title"]): [str(t["expr"]) for t in p["targets"]]  # type: ignore[attr-defined]
        for p in panels
        if p.get("type") != "row"
    }


def served_dashboard() -> dict[str, object]:
    # Asked from inside the Grafana container, so the admin password stays in its env
    out = api_container(
        "sh",
        "-c",
        'curl -fsS -u "$GF_SECURITY_ADMIN_USER:$GF_SECURITY_ADMIN_PASSWORD" '
        f"http://127.0.0.1:3000/api/dashboards/uid/{DASHBOARD_UID}",
        service="grafana",
    )
    model: dict[str, object] = json.loads(out)["dashboard"]
    return model


def test_every_dashboard_query_runs() -> None:
    queries = panel_queries(json.loads(DASHBOARD_FILE.read_text(encoding="utf-8")))
    assert "Queue depth vs worker count" in queries, queries.keys()
    for title, exprs in queries.items():
        assert exprs, f"panel without a query: {title}"
        for expr in exprs:
            for var, value in GRAFANA_VARS.items():
                expr = expr.replace(var, value)
            assert not re.search(r"\$\w+", expr), f"unhandled Grafana variable in {expr}"
            promql(expr)  # asserts Prometheus parsed and ran it


def test_grafana_serves_the_committed_dashboard() -> None:
    # Provisioning is read at start: a stale or rejected file shows up as a mismatch
    committed = panel_queries(json.loads(DASHBOARD_FILE.read_text(encoding="utf-8")))
    assert panel_queries(served_dashboard()) == committed


def test_queue_vs_workers_panel_has_data() -> None:
    # The elasticity panel's inputs exist even when idle: queue depth 0, workers 0
    assert promql('rabbitmq_queue_messages_ready{queue="video_transcode_queue"}')
    assert promql("streamforge_autoscaler_workers_running")
