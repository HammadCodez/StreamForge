"use client";

// S22 Video detail and status (FR-5, FR-6, FR-8). During the demo this screen proves the
// services are talking to each other: it follows the video through the pipeline live.

import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { Suspense, useCallback, useEffect, useState } from "react";

import { Icon } from "@/components/Icon";
import { Page } from "@/components/Shell";
import { BackLink, Button, ConfirmDialog, ErrorBanner, InfoBanner, NotFound, Spinner, StatusChip } from "@/components/ui";
import { api, ApiError } from "@/lib/api";
import { formatBytes, formatDuration, formatSeconds, formatTime } from "@/lib/format";
import { STATUS_ORDER, TERMINAL, type StatusStep, type VideoDetail, type VideoStatus, type VideoStatusOut } from "@/lib/types";

// D3: status poll interval while the video is not terminal
const POLL_MS = 3000;
// FR-6: 3 retries means up to 4 deliveries; shown as "attempt n of 3" per the wireframe
const MAX_ATTEMPTS = 3;
// A2 §3.3: the reconciler republishes a video stuck in UPLOADED for this long
const STUCK_UPLOADED_S = 10 * 60;
const MAX_TITLE_CHARS = 300;

const STEPS: VideoStatus[] = STATUS_ORDER.filter((s) => s !== "FAILED");

function secondsBetween(a: string, b: string): number {
  return (new Date(b).getTime() - new Date(a).getTime()) / 1000;
}

/** Pipeline stepper: the time each state was entered and the gap from the previous one (G1). */
function Stepper({ status, timeline }: { status: VideoStatus; timeline: StatusStep[] }) {
  const entered = new Map(timeline.map((s) => [s.status, s.at]));
  const failed = status === "FAILED";
  const reached = failed ? timeline.length : STEPS.indexOf(status) + 1;
  const steps: VideoStatus[] = failed ? [...STEPS.filter((s) => entered.has(s)), "FAILED"] : STEPS;
  // Gap from the previous state entered, per step
  const times = steps.map((step) => entered.get(step));
  const gaps = times.map((at, i) => {
    const before = times.slice(0, i).filter(Boolean).at(-1);
    return at && before ? secondsBetween(before, at) : null;
  });
  return (
    <ol className="stepper">
      {steps.map((step, i) => {
        const at = times[i];
        const gap = gaps[i] ?? null;
        const state = i < reached - 1 || (TERMINAL.has(status) && i === reached - 1) ? "done" : i === reached - 1 ? "current" : "todo";
        return (
          <li key={step} className={`step step-${state}${step === "FAILED" ? " step-failed" : ""}`} aria-current={state === "current" ? "step" : undefined}>
            <span className="step-dot" aria-hidden="true" />
            <span className="step-name">{step}</span>
            <span className="step-time tabular">{at ? formatTime(at) : ""}</span>
            <span className="step-gap tabular muted">{gap !== null ? `+${formatSeconds(gap)}` : ""}</span>
          </li>
        );
      })}
    </ol>
  );
}

function Detail({ id }: { id: string }) {
  const router = useRouter();
  const [video, setVideo] = useState<VideoDetail | null>(null);
  const [notFound, setNotFound] = useState(false);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [pollPaused, setPollPaused] = useState(false);
  const [now, setNow] = useState(() => Date.now());
  const [attemptLoad, setAttemptLoad] = useState(0);
  const [editing, setEditing] = useState(false);
  const [draftTitle, setDraftTitle] = useState("");
  const [saving, setSaving] = useState(false);
  const [confirm, setConfirm] = useState<"delete" | "retry" | null>(null);
  const [acting, setActing] = useState(false);
  const [actionError, setActionError] = useState<string | null>(null);

  const applyDetail = useCallback((detail: VideoDetail) => {
    setVideo(detail);
    setLoadError(null);
  }, []);

  useEffect(() => {
    let current = true;
    api<VideoDetail>(`/videos/${id}`)
      .then((detail) => current && applyDetail(detail))
      .catch((err: unknown) => {
        if (!current) return;
        if (err instanceof ApiError && err.status === 404) setNotFound(true);
        else setLoadError(err instanceof ApiError ? err.message : "Could not load this video.");
      });
    return () => {
      current = false;
    };
  }, [id, attemptLoad, applyDetail]);

  // D3: poll the small status body every 3 s until terminal; paused while the tab is
  // hidden. On a change, the full detail is fetched again (renditions, attempts).
  const status = video?.status;
  const live = status !== undefined && !TERMINAL.has(status);
  useEffect(() => {
    if (!live) return;
    const timer = window.setInterval(() => {
      setNow(Date.now());
      if (document.visibilityState !== "visible") return;
      api<VideoStatusOut>(`/videos/${id}/status`)
        .then(async (s) => {
          setPollPaused(false);
          if (s.status !== status || s.timeline.length !== video?.timeline.length) {
            applyDetail(await api<VideoDetail>(`/videos/${id}`));
          }
        })
        // Keep the last known state on screen; say updates are paused
        .catch(() => setPollPaused(true));
    }, POLL_MS);
    return () => window.clearInterval(timer);
  }, [live, id, status, video?.timeline.length, applyDetail]);

  if (notFound) return <NotFound />;
  if (loadError && !video) {
    return (
      <main className="page">
        <ErrorBanner message={loadError} onRetry={() => setAttemptLoad((n) => n + 1)} />
      </main>
    );
  }
  if (!video) {
    return (
      <main className="page" aria-busy="true">
        <div className="skeleton skeleton-line" />
        <div className="skeleton stepper-skeleton" />
      </main>
    );
  }
  // S22 is for the owner and admins; anyone else gets the same 404 as a missing video
  if (!video.can_manage) return <NotFound />;

  const latest = video.attempts.at(-1);
  const enteredUploaded = video.timeline.find((s) => s.status === "UPLOADED")?.at;
  const stuck = video.status === "UPLOADED" && enteredUploaded && (now - new Date(enteredUploaded).getTime()) / 1000 > STUCK_UPLOADED_S;
  const speed = latest?.job_s && video.duration_s ? video.duration_s / latest.job_s : null;

  async function saveTitle() {
    setSaving(true);
    setActionError(null);
    try {
      await api(`/videos/${id}`, { method: "PATCH", body: { title: draftTitle.trim() } });
      applyDetail(await api<VideoDetail>(`/videos/${id}`));
      setEditing(false);
    } catch (err) {
      setActionError(err instanceof ApiError ? err.message : "Could not save the title.");
    } finally {
      setSaving(false);
    }
  }

  async function runConfirmed() {
    setActing(true);
    setActionError(null);
    try {
      if (confirm === "delete") {
        await api(`/videos/${id}`, { method: "DELETE" });
        router.push("/studio?deleted=1");
        return;
      }
      await api(`/videos/${id}/retry`, { method: "POST" });
      applyDetail(await api<VideoDetail>(`/videos/${id}`));
      setConfirm(null);
    } catch (err) {
      setActionError(err instanceof ApiError ? err.message : "That did not work. Try again.");
      setConfirm(null);
    } finally {
      setActing(false);
    }
  }

  return (
    <main className="page">
      <BackLink href="/studio">Studio</BackLink>
      <div className="stack">
        <div className="page-head">
          {editing ? (
            <div className="row grow">
              <input
                className="input title-input"
                aria-label="Title"
                maxLength={MAX_TITLE_CHARS}
                value={draftTitle}
                onChange={(e) => setDraftTitle(e.target.value)}
              />
              <Button onClick={() => void saveTitle()} pending={saving} disabled={!draftTitle.trim()}>
                Save
              </Button>
              <Button variant="secondary" onClick={() => setEditing(false)} disabled={saving}>
                Cancel
              </Button>
            </div>
          ) : (
            <h1>{video.title}</h1>
          )}
          <StatusChip status={video.status} />
        </div>
        <p className="muted">
          {video.original_filename} · {formatBytes(video.size_bytes)}
          {video.duration_s ? ` · ${formatDuration(video.duration_s)}` : ""} · uploaded by {video.owner_name}
        </p>

        {pollPaused ? <p className="field-hint">Status updates paused. Retrying.</p> : null}
        {stuck ? <InfoBanner>Taking longer than usual. It will be retried automatically.</InfoBanner> : null}
        {actionError ? <ErrorBanner message={actionError} /> : null}

        {video.status === "FAILED" && video.failure_reason ? (
          <div className="banner banner-error" role="alert">
            <Icon name="failed" />
            <span className="banner-text">
              <strong>This file could not be processed.</strong> {video.failure_reason}
            </span>
          </div>
        ) : null}

        <section className="card" aria-labelledby="pipeline">
          <h2 id="pipeline">Pipeline</h2>
          <Stepper status={video.status} timeline={video.timeline} />
          <p className="row muted tabular">
            {latest?.queue_wait_s !== undefined && latest?.queue_wait_s !== null ? <span>Queue wait {formatSeconds(latest.queue_wait_s)}</span> : null}
            {latest && !TERMINAL.has(video.status) ? (
              <span>
                Attempt {Math.min(latest.attempt, MAX_ATTEMPTS)} of {MAX_ATTEMPTS}
              </span>
            ) : null}
            {video.status === "PROCESSING" && latest?.started_at ? (
              <span>Running for {formatSeconds((now - new Date(latest.started_at).getTime()) / 1000)}</span>
            ) : null}
            {/* job_s covers download, encode and upload, so it is labelled as the whole job */}
            {video.status === "COMPLETED" && latest?.job_s ? <span>Job time {formatSeconds(latest.job_s)}</span> : null}
            {speed ? <span>Speed {speed.toFixed(1)}x realtime (whole job)</span> : null}
            {live ? <Spinner label="Updating" /> : null}
          </p>
        </section>

        {video.status === "COMPLETED" ? (
          <div className="row">
            {video.thumbnail_url ? (
              // eslint-disable-next-line @next/next/no-img-element
              <img className="detail-thumb" src={video.thumbnail_url} alt="" />
            ) : null}
            <Link className="btn btn-primary" href={`/watch?v=${video.id}`}>
              <Icon name="play" size={18} /> Watch
            </Link>
          </div>
        ) : null}

        <section aria-labelledby="renditions">
          <h2 id="renditions">Renditions</h2>
          {video.renditions.length === 0 ? (
            <p className="card muted">Available when processing finishes.</p>
          ) : (
            <table className="table">
              <thead>
                <tr>
                  <th>Quality</th>
                  <th>Bitrate</th>
                  <th>Playlist</th>
                </tr>
              </thead>
              <tbody>
                {video.renditions.map((r, i) => (
                  <tr key={r.height}>
                    <td data-label="Quality">{r.height}p</td>
                    <td data-label="Bitrate">{r.bitrate_kbps} kbps</td>
                    <td data-label="Playlist">
                      <code>v{i}/index.m3u8</code>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </section>

        {video.attempts.length > 0 ? (
          <section aria-labelledby="attempts">
            <h2 id="attempts">Attempts</h2>
            <table className="table">
              <thead>
                <tr>
                  <th>#</th>
                  <th>Started</th>
                  <th>Ended</th>
                  <th>Result</th>
                </tr>
              </thead>
              <tbody>
                {video.attempts.map((a) => (
                  <tr key={a.attempt}>
                    <td data-label="Attempt">{a.attempt}</td>
                    <td data-label="Started">{a.started_at ? formatTime(a.started_at) : "-"}</td>
                    <td data-label="Ended">{a.finished_at ? formatTime(a.finished_at) : "-"}</td>
                    <td data-label="Result">{a.failed ? "Failed" : a.finished_at ? "Completed" : "Running"}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </section>
        ) : null}

        <div className="row spread">
          <div className="row">
            {!editing ? (
              <Button
                variant="secondary"
                onClick={() => {
                  setDraftTitle(video.title);
                  setEditing(true);
                }}
              >
                Edit title
              </Button>
            ) : null}
            {video.retryable ? (
              <Button variant="secondary" onClick={() => setConfirm("retry")}>
                Retry processing
              </Button>
            ) : null}
          </div>
          <Button variant="danger" onClick={() => setConfirm("delete")}>
            Delete video
          </Button>
        </div>
      </div>

      <ConfirmDialog
        open={confirm !== null}
        title={confirm === "delete" ? `Delete "${video.title}"?` : `Retry "${video.title}"?`}
        body={
          confirm === "delete"
            ? "The original file and all renditions are removed. This cannot be undone."
            : "The video is queued again and processed from the start."
        }
        confirmLabel={confirm === "delete" ? "Delete video" : "Retry processing"}
        pending={acting}
        onConfirm={() => void runConfirmed()}
        onCancel={() => setConfirm(null)}
      />
    </main>
  );
}

function DetailFromQuery() {
  const id = useSearchParams().get("id");
  // Ids are UUIDs; anything else cannot exist
  return id && /^[0-9a-f-]{36}$/.test(id) ? <Detail id={id} /> : <NotFound />;
}

export default function VideoDetailPage() {
  return (
    <Page role="creator">
      <Suspense fallback={null}>
        <DetailFromQuery />
      </Suspense>
    </Page>
  );
}
