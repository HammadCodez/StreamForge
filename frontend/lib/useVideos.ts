"use client";

// Paged video list for S10 and S20, with optional polling while anything is in progress (D3).

import { useEffect, useState } from "react";

import { api, ApiError } from "./api";
import { TERMINAL, type VideoPage } from "./types";

export type VideoQuery = {
  status?: string;
  q?: string;
  owner?: string;
  sort: "newest" | "oldest" | "title";
  page: number;
  pageSize: number;
};

export function videosPath(query: VideoQuery): string {
  const params = new URLSearchParams({
    sort: query.sort,
    page: String(query.page),
    page_size: String(query.pageSize),
  });
  if (query.status) params.set("status", query.status);
  if (query.q) params.set("q", query.q);
  if (query.owner) params.set("owner", query.owner);
  return `/videos?${params.toString()}`;
}

// The answer for one query; `path` says which, so an answer to an old query is never shown
// as the current one
type Result = { path: string; page: VideoPage | null; error: string | null };

export function useVideos(query: VideoQuery, pollMs?: number) {
  const path = videosPath(query);
  const [result, setResult] = useState<Result | null>(null);
  const [attempt, setAttempt] = useState(0);

  useEffect(() => {
    // Cleared when the query changes, so a slow answer to an old query is dropped
    let current = true;
    api<VideoPage>(path)
      .then((page) => {
        if (current) setResult({ path, page, error: null });
      })
      .catch((err: unknown) => {
        if (!current) return;
        const error = err instanceof ApiError ? err.message : "Could not load videos.";
        setResult((prev) => ({ path, page: prev?.path === path ? prev.page : null, error }));
      });
    return () => {
      current = false;
    };
  }, [path, attempt]);

  // D3: refresh while any row is still in progress; paused while the tab is hidden. A
  // failed refresh keeps the last list on screen.
  const page = result?.page ?? null;
  const busy = page?.items.some((v) => !TERMINAL.has(v.status)) ?? false;
  useEffect(() => {
    if (!pollMs || !busy) return;
    const timer = window.setInterval(() => {
      if (document.visibilityState !== "visible") return;
      api<VideoPage>(path)
        .then((fresh) => setResult((prev) => (prev?.path === path ? { path, page: fresh, error: null } : prev)))
        .catch(() => {});
    }, pollMs);
    return () => window.clearInterval(timer);
  }, [pollMs, busy, path]);

  return {
    // The previous query's list stays visible while the next one loads
    data: page,
    error: result?.path === path ? result.error : null,
    loading: result?.path !== path,
    reload: () => setAttempt((n) => n + 1),
  };
}

/** A value that settles `ms` after the last change (search boxes, 300 ms per S10). */
export function useDebounced<T>(value: T, ms: number): T {
  const [settled, setSettled] = useState(value);
  useEffect(() => {
    const timer = window.setTimeout(() => setSettled(value), ms);
    return () => window.clearTimeout(timer);
  }, [value, ms]);
  return settled;
}
