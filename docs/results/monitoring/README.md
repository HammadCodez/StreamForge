# Monitoring dashboard

The Grafana dashboard "StreamForge pipeline" (`infra/grafana/dashboards/streamforge.json`), captured from the running Compose stack on 2026-12-16. The screenshot shows that the panels work. It is not a scenario result: the Low, Normal and Peak runs come later and have their own folders.

## `dashboard-test-clips-scale-out-in.png`

The last 75 minutes, from about 08:28 to 09:43 UTC. In that window the integration suite ran several times, uploading short test clips (`samples/bbb-10s.mp4`, Big Buck Bunny, CC-BY, Blender Foundation).

What it shows:

- **Queue depth vs worker count.** Each burst of jobs is followed by workers scaling out (the autoscaler's desired and running counts, and the workers Prometheus discovered), then back to 0 once the queue drains.
- **Job outcomes, and upload events and scale actions.** Completed jobs line up with the event-bridge publishing an upload event and the autoscaler's scale-out and scale-in actions.
- **API latency by route.** Requests are labelled by route template, for example `/api/v1/videos/{video_id}`, so one series covers all ids.
- **CPU, memory and containers per service** (cAdvisor), and the queues.

How to read some of it:

- **The first cycle (about 08:35 to 08:42) is not representative.** It is two jobs left in the queue from an earlier, overloaded run, draining when the stack started. Their job times and the long queue wait in that cycle come from that run.
- **The "Dead-lettered jobs" stat shows 3.** Those were three messages from the same earlier run, dead-lettered after 4 deliveries. They were checked and purged after the screenshot was taken.
- **No data from about 09:01 to 09:12 UTC.** In those 11 minutes Prometheus recorded nothing, not even its own self-scrape, although its process kept running. The Docker VM logged no out-of-memory kill and no hung task. The host (8 GB of RAM, shared with the editor and a browser) was low on memory at the time, so the likely cause is the host stalling the VM, but this is not proven. The gap is a missing measurement, not a period of zero activity.
- **"Jobs completed (range)" is approximate.** It sums `increase()` over the range, and workers are short-lived, so it can be off by a job either way.

## Reproduce

With the stack up and some jobs in the time range:

```bash
docker compose --profile test run --rm -e GRAFANA_ADMIN_USER -e GRAFANA_ADMIN_PASSWORD \
    -e FROM=now-75m -e NAME=dashboard-test-clips-scale-out-in \
    -v "$PWD/docs/results/monitoring:/out" browser python e2e/browser/grafana_dashboard.py
```

The script logs in with the admin credentials from `.env`, opens the dashboard in kiosk mode, waits for the first panel and a few seconds for the rest to draw, and saves a full-page screenshot. The credentials are never printed.
