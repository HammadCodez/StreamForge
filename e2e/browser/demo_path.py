"""The A3 demo path in a real browser (Google Chrome through Playwright).

A creator signs in, uploads a clip through S21, watches S22 follow it to COMPLETED, plays
it on S11 and pins a rendition from the Stream panel; a viewer of the same tenant finds it
in the library and plays it but cannot open the studio; the creator deletes it.

Run inside the `browser` service (Compose network). Env: CREATOR_EMAIL, VIEWER_EMAIL,
PASSWORD (accounts seeded by tests/integration/test_browser_demo.py), CLIP, OUT (optional
screenshot directory). Prints one JSON line with what was observed; exits non-zero on
the first failed expectation.
"""

from __future__ import annotations

import json
import os
import re
import sys

from playwright.sync_api import Page, expect, sync_playwright

# The browser uses the gateway under the origin the presigned URLs are signed for
BASE = "http://localhost:8080"
RESOLVE = "--host-resolver-rules=MAP localhost:8080 gateway:8080"
CLIP = os.environ.get("CLIP", "/samples/bbb-10s.mp4")
OUT = os.environ.get("OUT")
# Autoscaler poll (10 s) + worker start + a 10 s 1080p ladder on a busy laptop
PIPELINE_TIMEOUT_MS = 420_000
PLAY_TIMEOUT_MS = 60_000
STEP_TIMEOUT_MS = 30_000
TITLE = "Browser demo path (Big Buck Bunny)"
LADDER = ["1080p", "720p", "480p", "360p"]
# The video element is advancing: frames are really being decoded
PLAYING_JS = (
    "() => { const v = document.querySelector('video'); "
    "return v && v.currentTime > 2 && !v.paused; }"
)
COMPLETED_JS = (
    "() => document.querySelector('.page-head .chip')?.textContent?.includes('COMPLETED')"
)


def check(condition: bool, message: str) -> None:
    if not condition:
        raise AssertionError(message)


def shot(page: Page, name: str) -> None:
    if OUT:
        page.screenshot(path=f"{OUT}/{name}.png", full_page=True)


def sign_in(page: Page, email: str, password: str) -> None:
    page.goto(f"{BASE}/login")
    page.fill("#email", email)
    page.fill("#password", password)
    page.click("button[type=submit]")
    expect(page.get_by_role("heading", name="Library")).to_be_visible()


def wait_playing(page: Page) -> None:
    """The video element is advancing: frames are really being decoded."""
    page.wait_for_function(
        PLAYING_JS,
        timeout=PLAY_TIMEOUT_MS,
    )


def main() -> dict[str, object]:
    seen: dict[str, object] = {}
    with sync_playwright() as p:
        browser = p.chromium.launch(
            channel="chrome", args=[RESOLVE, "--autoplay-policy=no-user-gesture-required"]
        )
        creator = browser.new_context(viewport={"width": 1280, "height": 900})
        creator.set_default_timeout(STEP_TIMEOUT_MS)
        page = creator.new_page()
        errors: list[str] = []
        page.on("pageerror", lambda e: errors.append(str(e)))

        # S01 -> S10
        sign_in(page, os.environ["CREATOR_EMAIL"], os.environ["PASSWORD"])

        # S21: choose the file, title from its name (edited), upload with progress
        page.goto(f"{BASE}/studio/upload")
        page.set_input_files("input[type=file]", CLIP)
        expect(page.locator("#title")).to_have_value(re.compile(r"\S"))
        page.fill("#title", TITLE)
        page.get_by_role("button", name="Start upload").click()
        expect(page.get_by_role("heading", name="Upload complete")).to_be_visible(
            timeout=PLAY_TIMEOUT_MS
        )
        # Step 3 refreshes its status: the webhook moves the video past PENDING (FR-3)
        chip = page.locator("main .chip")
        expect(chip).not_to_have_text("PENDING", timeout=STEP_TIMEOUT_MS)
        seen["s21_status_after_upload"] = chip.inner_text()
        shot(page, "s21-upload-complete")

        # S22: live status reaches COMPLETED without a reload
        page.get_by_role("link", name="View status").click()
        expect(page.get_by_role("heading", name=TITLE)).to_be_visible()
        statuses: list[str] = []
        chip = page.locator(".page-head .chip")
        deadline_hit = False
        try:
            page.wait_for_function(
                COMPLETED_JS,
                timeout=PIPELINE_TIMEOUT_MS,
                polling=1000,
            )
        except Exception:
            deadline_hit = True
        statuses.append(chip.inner_text())
        if deadline_hit:
            shot(page, "s22-timeout")
            raise AssertionError(f"S22 did not reach COMPLETED; last status {statuses[-1]}")
        steps = page.locator(".stepper .step-name").all_inner_texts()
        seen["s22_steps"] = steps
        rows = (
            page.locator("table.table").first.locator("tbody tr td:first-child").all_inner_texts()
        )
        check(rows == LADDER, f"renditions {rows}")
        seen["s22_renditions"] = rows
        shot(page, "s22-completed")

        # S11: plays through the edge cache; the Stream panel shows the rendition playing
        page.get_by_role("link", name="Watch").click()
        expect(page.locator("video")).to_be_visible()
        page.locator("video").evaluate("v => { v.muted = true; return v.play(); }")
        wait_playing(page)
        playing = page.get_by_test_id("playing-height")
        expect(playing).to_have_text(re.compile(r"^\d+p$"), timeout=PLAY_TIMEOUT_MS)
        seen["s11_first_height"] = playing.inner_text()
        expect(page.locator(".switches li").first).to_contain_text("start")
        shot(page, "s11-playing-auto")

        # Pin 360p from the panel: the player switches and the switch is listed
        page.get_by_label("360p").check()
        expect(playing).to_have_text("360p", timeout=PLAY_TIMEOUT_MS)
        seen["s11_pinned_height"] = playing.inner_text()
        seen["s11_switches"] = page.locator(".switches li").all_inner_texts()
        shot(page, "s11-pinned-360p")
        page.get_by_label("Auto").check()

        # A viewer of the same tenant: in the library with a thumbnail, plays, no studio
        viewer = browser.new_context(viewport={"width": 375, "height": 800})
        viewer.set_default_timeout(STEP_TIMEOUT_MS)
        vpage = viewer.new_page()
        sign_in(vpage, os.environ["VIEWER_EMAIL"], os.environ["PASSWORD"])
        card = vpage.get_by_role("link", name=re.compile(re.escape(TITLE)))
        expect(card).to_be_visible()
        thumb_ok = card.locator("img").evaluate("img => img.complete && img.naturalWidth > 0")
        check(bool(thumb_ok), "library thumbnail did not load")
        seen["s10_thumbnail"] = True
        shot(vpage, "s10-viewer-library-375px")
        card.click()
        vpage.locator("video").evaluate("v => { v.muted = true; return v.play(); }")
        wait_playing(vpage)
        seen["viewer_played"] = True
        vpage.goto(f"{BASE}/studio")
        expect(vpage.get_by_role("heading", name="Page not found")).to_be_visible()
        seen["viewer_studio"] = "not found"
        viewer.close()

        # S22 delete (C6 confirm) -> S20 with the notice
        page.goto(page.url.replace("/watch?v=", "/studio/video?id="))
        page.get_by_role("button", name="Delete video").click()
        page.get_by_role("dialog").get_by_role("button", name="Delete video").click()
        expect(page.get_by_text("Video deleted.")).to_be_visible()
        expect(page.get_by_role("link", name=TITLE)).to_have_count(0)
        seen["deleted"] = True

        seen["page_errors"] = errors
        browser.close()
    return seen


if __name__ == "__main__":
    try:
        result = main()
    except Exception as exc:  # report what failed as the last line, then fail
        sys.stdout.write(
            json.dumps({"ok": False, "error": f"{type(exc).__name__}: {exc}"[:2000]}) + "\n"
        )
        sys.exit(1)
    sys.stdout.write(json.dumps({"ok": True, **result}) + "\n")
