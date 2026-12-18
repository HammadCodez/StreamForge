"""Screenshot of the Grafana "StreamForge pipeline" dashboard, for docs/results.

Runs in the `browser` test service (inside the Compose network, so Grafana is reached as
grafana:3000). The admin credentials come from the environment and are never printed:

    docker compose --profile test run --rm -e GRAFANA_ADMIN_USER -e GRAFANA_ADMIN_PASSWORD \
        -e FROM=now-30m -e NAME=monitoring-dashboard -v "$PWD/docs/results/monitoring:/out" \
        browser python e2e/browser/grafana_dashboard.py
"""

import json
import os
import sys
from pathlib import Path

from playwright.sync_api import sync_playwright

GRAFANA = os.environ.get("GRAFANA_URL", "http://grafana:3000")
DASHBOARD = "/d/streamforge-pipeline"
OUT = Path(os.environ.get("OUT", "/out"))
NAME = os.environ.get("NAME", "monitoring-dashboard")
# Grafana time range: relative ("now-30m") or epoch milliseconds
FROM = os.environ.get("FROM", "now-30m")
TO = os.environ.get("TO", "now")
# Tall enough that every row renders (Grafana loads panels lazily as they scroll in)
VIEWPORT = {"width": 1600, "height": 2400}
LOAD_TIMEOUT_MS = 60_000
# Panels query once loaded; this lets the last ones draw before the picture is taken
SETTLE_MS = 8_000
FIRST_PANEL = "Queue depth vs worker count"


def main() -> None:
    with sync_playwright() as p:
        browser = p.chromium.launch(channel="chrome")
        page = browser.new_page(viewport=VIEWPORT)
        page.goto(f"{GRAFANA}/login", timeout=LOAD_TIMEOUT_MS)
        page.fill("input[name='user']", os.environ["GRAFANA_ADMIN_USER"])
        page.fill("input[name='password']", os.environ["GRAFANA_ADMIN_PASSWORD"])
        page.click("button[type='submit']")
        page.wait_for_url(lambda url: "/login" not in url, timeout=LOAD_TIMEOUT_MS)
        page.goto(
            f"{GRAFANA}{DASHBOARD}?orgId=1&from={FROM}&to={TO}&kiosk&refresh=",
            timeout=LOAD_TIMEOUT_MS,
        )
        # Grafana holds a live connection open, so "network idle" never comes: wait for
        # the first panel instead, then give the rest time to query and draw
        page.get_by_text(FIRST_PANEL).first.wait_for(timeout=LOAD_TIMEOUT_MS)
        page.wait_for_timeout(SETTLE_MS)
        OUT.mkdir(parents=True, exist_ok=True)
        path = OUT / f"{NAME}.png"
        page.screenshot(path=str(path), full_page=True)
        browser.close()
    sys.stdout.write(json.dumps({"ok": True, "file": path.name}) + "\n")


if __name__ == "__main__":
    main()
