"use client";

// S21 Upload (FR-2, FR-3, A3 demo path). The file goes straight to storage with the
// presigned PUT; it never passes through the API.

import Link from "next/link";
import { useEffect, useRef, useState, type DragEvent } from "react";

import { Icon } from "@/components/Icon";
import { Page } from "@/components/Shell";
import { BackLink, Button, ErrorBanner, Spinner, StatusChip } from "@/components/ui";
import { api, ApiError } from "@/lib/api";
import { formatBytes, formatSeconds } from "@/lib/format";
import { TERMINAL, type UploadInitResponse, type VideoStatusOut } from "@/lib/types";

// FR-2: the API and the signed Content-Length enforce the same limit; this is a courtesy
const MAX_UPLOAD_BYTES = 5 * 1000 ** 3;
// Same as the API's title limit
const MAX_TITLE_CHARS = 300;
// Convenience check only; ffprobe in the worker is the real check (CLAUDE §7.3)
const ACCEPTED_EXTENSIONS = [".mp4", ".mov", ".mkv"];
const ACCEPT_ATTR = "video/mp4,video/quicktime,video/x-matroska,.mp4,.mov,.mkv";
// D3: status poll interval on the "Upload complete" step
const STATUS_POLL_MS = 3000;
// Speed is averaged over this window so the estimate does not jump around
const SPEED_WINDOW_MS = 3000;

type Progress = { sent: number; total: number; bytesPerSecond: number };
type Stage =
  | { kind: "choose" }
  | { kind: "uploading"; progress: Progress }
  | { kind: "failed"; message: string; percent: number | null }
  | { kind: "done"; videoId: string };

function titleFromFile(name: string): string {
  return name.replace(/\.[^.]+$/, "").slice(0, MAX_TITLE_CHARS);
}

function checkFile(file: File): string | null {
  const lower = file.name.toLowerCase();
  if (!ACCEPTED_EXTENSIONS.some((ext) => lower.endsWith(ext))) return "Choose an MP4, MOV or MKV video.";
  if (file.size > MAX_UPLOAD_BYTES) return `This file is ${formatBytes(file.size)}. The limit is 5 GB.`;
  if (file.size === 0) return "This file is empty.";
  return null;
}

/** PUT the file with progress events. XHR, because fetch has no upload progress. */
function putFile(url: string, file: File, onProgress: (p: Progress) => void, xhrRef: { current: XMLHttpRequest | null }) {
  return new Promise<void>((resolve, reject) => {
    const xhr = new XMLHttpRequest();
    xhrRef.current = xhr;
    const samples: { t: number; sent: number }[] = [];
    xhr.upload.onprogress = (e) => {
      const now = performance.now();
      samples.push({ t: now, sent: e.loaded });
      while (samples.length > 2 && now - (samples[0]?.t ?? now) > SPEED_WINDOW_MS) samples.shift();
      const first = samples[0];
      const seconds = first ? (now - first.t) / 1000 : 0;
      const bytesPerSecond = first && seconds > 0 ? (e.loaded - first.sent) / seconds : 0;
      onProgress({ sent: e.loaded, total: e.total || file.size, bytesPerSecond });
    };
    xhr.onload = () => (xhr.status >= 200 && xhr.status < 300 ? resolve() : reject(new Error(`status ${xhr.status}`)));
    xhr.onerror = () => reject(new Error("network"));
    xhr.onabort = () => reject(new DOMException("aborted", "AbortError"));
    xhr.open("PUT", url);
    xhr.send(file);
  });
}

function Upload() {
  const [file, setFile] = useState<File | null>(null);
  const [title, setTitle] = useState("");
  const [fileError, setFileError] = useState<string | null>(null);
  const [stage, setStage] = useState<Stage>({ kind: "choose" });
  const [starting, setStarting] = useState(false);
  const [dragging, setDragging] = useState(false);
  const [doneStatus, setDoneStatus] = useState<VideoStatusOut | null>(null);
  const xhrRef = useRef<XMLHttpRequest | null>(null);
  const inputRef = useRef<HTMLInputElement>(null);
  const lastPercent = useRef<number | null>(null);

  // Leaving mid-upload: the browser asks first
  const uploading = stage.kind === "uploading";
  useEffect(() => {
    if (!uploading) return;
    const warn = (e: BeforeUnloadEvent) => e.preventDefault();
    window.addEventListener("beforeunload", warn);
    return () => window.removeEventListener("beforeunload", warn);
  }, [uploading]);

  // Step 3 follows the status the pipeline reaches (UPLOADED, QUEUED, ...): the webhook
  // usually lands a moment after the upload, so it is polled (D3) until terminal
  const doneId = stage.kind === "done" ? stage.videoId : null;
  useEffect(() => {
    if (!doneId) return;
    let current = true;
    let timer: number | undefined;
    const poll = () => {
      void api<VideoStatusOut>(`/videos/${doneId}/status`)
        .then((s) => {
          if (!current) return;
          setDoneStatus(s);
          if (!TERMINAL.has(s.status)) timer = window.setTimeout(poll, STATUS_POLL_MS);
        })
        .catch(() => {
          if (current) timer = window.setTimeout(poll, STATUS_POLL_MS);
        });
    };
    poll();
    return () => {
      current = false;
      window.clearTimeout(timer);
    };
  }, [doneId]);

  function choose(chosen: File | undefined) {
    if (!chosen) return;
    const problem = checkFile(chosen);
    setFileError(problem);
    setFile(problem ? null : chosen);
    if (!problem && !title) setTitle(titleFromFile(chosen.name));
  }

  function onDrop(e: DragEvent) {
    e.preventDefault();
    setDragging(false);
    choose(e.dataTransfer.files[0]);
  }

  async function start() {
    if (!file || !title.trim()) return;
    setStarting(true);
    let init: UploadInitResponse;
    try {
      init = await api<UploadInitResponse>("/videos/upload-init", {
        method: "POST",
        body: {
          title: title.trim(),
          filename: file.name,
          size_bytes: file.size,
          content_type: file.type || "application/octet-stream",
        },
      });
    } catch (err) {
      setStage({
        kind: "failed",
        message: err instanceof ApiError && err.status < 500 ? err.message : "Could not start the upload.",
        percent: null,
      });
      setStarting(false);
      return;
    }
    setStarting(false);
    setStage({ kind: "uploading", progress: { sent: 0, total: file.size, bytesPerSecond: 0 } });
    try {
      await putFile(
        init.upload_url,
        file,
        (progress) => {
          lastPercent.current = Math.floor((progress.sent / progress.total) * 100);
          setStage({ kind: "uploading", progress });
        },
        xhrRef,
      );
      setStage({ kind: "done", videoId: init.video_id });
    } catch (err) {
      if (err instanceof DOMException && err.name === "AbortError") {
        // Cancelled: the video stays PENDING and is cleaned up after 24 h (D8)
        setStage({ kind: "choose" });
      } else {
        setStage({ kind: "failed", message: `Upload interrupted at ${lastPercent.current ?? 0}%.`, percent: lastPercent.current });
      }
    } finally {
      xhrRef.current = null;
    }
  }

  function reset() {
    setFile(null);
    setTitle("");
    setFileError(null);
    setDoneStatus(null);
    lastPercent.current = null;
    setStage({ kind: "choose" });
  }

  if (stage.kind === "done") {
    return (
      <main className="page narrow">
        <div className="stack">
          <h1 className="row">
            <Icon name="completed" size={28} /> Upload complete
          </h1>
          <p>
            <strong>{title}</strong> is now being processed. This usually takes a few minutes. You can leave this
            page.
          </p>
          <p className="row">
            Status: {doneStatus ? <StatusChip status={doneStatus.status} /> : <Spinner label="Checking status" />}
          </p>
          <div className="row">
            <Link className="btn btn-primary" href={`/studio/video?id=${stage.videoId}`}>
              View status
            </Link>
            <Button variant="secondary" onClick={reset}>
              Upload another
            </Button>
          </div>
        </div>
      </main>
    );
  }

  if (stage.kind === "uploading") {
    const { sent, total, bytesPerSecond } = stage.progress;
    const percent = Math.floor((sent / total) * 100);
    const left = bytesPerSecond > 0 ? (total - sent) / bytesPerSecond : null;
    return (
      <main className="page narrow">
        <div className="stack">
          <h1>{title}</h1>
          <p className="muted">
            {file?.name} · {formatBytes(total)}
          </p>
          <div className="row">
            <progress className="progress" max={total} value={sent} aria-label="Upload progress" />
            <span className="tabular">{percent}%</span>
          </div>
          <p className="muted tabular" aria-live="polite">
            {formatBytes(sent)} of {formatBytes(total)}
            {bytesPerSecond > 0 ? ` · ${formatBytes(bytesPerSecond)}/s` : ""}
            {left !== null ? ` · about ${formatSeconds(left)} left` : ""}
          </p>
          <p>Keep this tab open until the upload finishes.</p>
          <div>
            <Button variant="secondary" onClick={() => xhrRef.current?.abort()}>
              Cancel upload
            </Button>
          </div>
        </div>
      </main>
    );
  }

  return (
    <main className="page narrow">
      <BackLink href="/studio">Studio</BackLink>
      <h1>Upload a video</h1>
      <div className="stack">
        {stage.kind === "failed" ? (
          <ErrorBanner
            message={stage.message}
            retryLabel={stage.percent === null ? "Try again" : "Retry upload"}
            onRetry={() => void start()}
          />
        ) : null}
        <div
          className={`dropzone${dragging ? " dragging" : ""}`}
          onDragOver={(e) => {
            e.preventDefault();
            setDragging(true);
          }}
          onDragLeave={() => setDragging(false)}
          onDrop={onDrop}
        >
          <Icon name="upload" size={32} />
          <p>{file ? `${file.name} · ${formatBytes(file.size)}` : "Drag a video here"}</p>
          <Button type="button" variant="secondary" onClick={() => inputRef.current?.click()}>
            {file ? "Choose another file" : "Choose file"}
          </Button>
          <input
            ref={inputRef}
            type="file"
            accept={ACCEPT_ATTR}
            hidden
            onChange={(e) => choose(e.target.files?.[0])}
            aria-label="Video file"
          />
          <span className="field-hint">MP4, MOV or MKV · up to 5 GB</span>
        </div>
        {fileError ? <span className="field-error">{fileError}</span> : null}
        <div className="field">
          <label htmlFor="title">Title</label>
          <input
            id="title"
            className="input"
            maxLength={MAX_TITLE_CHARS}
            value={title}
            onChange={(e) => setTitle(e.target.value)}
            required
          />
        </div>
        <div>
          <Button onClick={() => void start()} pending={starting} disabled={!file || !title.trim()}>
            Start upload
          </Button>
        </div>
      </div>
    </main>
  );
}

export default function UploadPage() {
  return (
    <Page role="creator">
      <Upload />
    </Page>
  );
}
