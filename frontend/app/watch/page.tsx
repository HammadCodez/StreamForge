"use client";

// S11 Watch (FR-7, FR-4, A3 §3.1): the adaptive stream through the Nginx edge cache with a
// signed link from the API, and the Stream panel showing quality switches live.

import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { Suspense, useCallback, useEffect, useState } from "react";

import { Player } from "@/components/Player";
import { Page } from "@/components/Shell";
import { BackLink, ErrorBanner, NotFound, StatusChip } from "@/components/ui";
import { api, ApiError } from "@/lib/api";
import { formatDate, formatDuration } from "@/lib/format";
import type { Playback, VideoDetail } from "@/lib/types";

function Watch({ id }: { id: string }) {
  const [video, setVideo] = useState<VideoDetail | null>(null);
  const [playback, setPlayback] = useState<Playback | null>(null);
  const [notFound, setNotFound] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [attempt, setAttempt] = useState(0);

  useEffect(() => {
    let current = true;
    api<VideoDetail>(`/videos/${id}`)
      .then(async (detail) => {
        if (!current) return;
        setVideo(detail);
        if (detail.status !== "COMPLETED") return;
        const link = await api<Playback>(`/videos/${id}/playback`);
        if (current) setPlayback(link);
      })
      .catch((err: unknown) => {
        if (!current) return;
        if (err instanceof ApiError && err.status === 404) setNotFound(true);
        else setError(err instanceof ApiError ? err.message : "Could not load this video.");
      });
    return () => {
      current = false;
    };
  }, [id, attempt]);

  // A fresh signed link when the old one expires mid-watch
  const refreshSource = useCallback(async () => {
    try {
      const link = await api<Playback>(`/videos/${id}/playback`);
      return link.master_url;
    } catch {
      return null;
    }
  }, [id]);

  if (notFound) return <NotFound />;

  return (
    <main className="page">
      <BackLink href="/">Library</BackLink>
      {error ? <ErrorBanner message={error} onRetry={() => setAttempt((n) => n + 1)} /> : null}
      {!video && !error ? <div className="skeleton player-skeleton" aria-busy="true" /> : null}
      {video && video.status !== "COMPLETED" ? (
        <div className="stack">
          <h1>{video.title}</h1>
          <p className="row">
            This video is still being processed. <StatusChip status={video.status} />
          </p>
          {video.can_manage ? (
            <Link className="btn btn-secondary" href={`/studio/video?id=${video.id}`}>
              View status
            </Link>
          ) : null}
        </div>
      ) : null}
      {video && playback ? (
        <div className="stack">
          <Player src={playback.master_url} refreshSource={refreshSource} />
          <div>
            <h1>{video.title}</h1>
            <p className="muted">
              {video.owner_name} · Uploaded {formatDate(video.created_at)}
              {video.duration_s ? ` · ${formatDuration(video.duration_s)}` : ""}
            </p>
          </div>
        </div>
      ) : null}
    </main>
  );
}

function WatchFromQuery() {
  const id = useSearchParams().get("v");
  return id && /^[0-9a-f-]{36}$/.test(id) ? <Watch id={id} /> : <NotFound />;
}

export default function WatchPage() {
  return (
    <Page>
      <Suspense fallback={null}>
        <WatchFromQuery />
      </Suspense>
    </Page>
  );
}
