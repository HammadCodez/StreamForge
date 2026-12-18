# Demo path in a real browser

Screenshots taken by `tests/integration/test_browser_demo.py`, which drives Google Chrome (Playwright, `browser` test service) against the running Compose stack. Nothing in them is staged: each one is taken when the test's check for that screen passes.

| File | Shows | Checked by the test |
| --- | --- | --- |
| `s21-upload-complete.png` | S21 after the presigned PUT returned 200 | upload went straight to storage through the gateway; the step's status refreshed past PENDING on its own |
| `s22-completed.png` | S22 after following the video live, without a reload | steps PENDING, UPLOADED, QUEUED, PROCESSING, COMPLETED with entry times; renditions 1080p, 720p, 480p, 360p |
| `s11-playing-auto.png` | S11 playing in Auto (ABR) | video time advancing; Stream panel shows the height playing and a "start" switch |
| `s11-pinned-360p.png` | S11 after choosing 360p in the Stream panel | the player switched to 360p and the switch is listed |
| `s10-viewer-library-375px.png` | S10 for a viewer of the same tenant at 375 px wide | thumbnail loaded through the signed edge-cache link |

The same run also checks that the viewer can play the video, gets "Page not found" for the studio, and that the creator's delete removes the video.

Clip: `samples/bbb-10s.mp4` (Big Buck Bunny, CC-BY, Blender Foundation). Accounts are temporary test accounts, deleted after the run. Timings on the S22 screenshot (queue wait, job time) are from that one run on the development laptop; they are not the measured scenario results.

Reproduce (stack up):

```bash
BROWSER_SCREENSHOTS="$PWD/docs/results/frontend-demo" .venv/Scripts/python -m pytest tests/integration/test_browser_demo.py
```
