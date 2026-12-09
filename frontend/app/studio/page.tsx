"use client";

// S20 My videos (Studio): every state, including PENDING and FAILED (FR-5, FR-8). A
// creator sees their own videos; an admin sees the whole tenant's (D4 visibility).

import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { Suspense, useState } from "react";

import { Icon } from "@/components/Icon";
import { Page } from "@/components/Shell";
import { Button, EmptyState, ErrorBanner, InfoBanner, StatusChip } from "@/components/ui";
import { hasRole, useAuth } from "@/lib/auth";
import { formatDuration, formatRelative } from "@/lib/format";
import { useDebounced, useVideos } from "@/lib/useVideos";

const PAGE_SIZE = 20;
// D3: list refresh while any row is in progress
const POLL_MS = 5000;
const SEARCH_DEBOUNCE_MS = 300;
const SKELETON_ROWS = 5;

const STATUS_FILTERS: { value: string; label: string; statuses?: string }[] = [
  { value: "all", label: "All" },
  { value: "progress", label: "In progress", statuses: "PENDING,UPLOADED,QUEUED,PROCESSING" },
  { value: "completed", label: "Completed", statuses: "COMPLETED" },
  { value: "failed", label: "Failed", statuses: "FAILED" },
];

function Studio() {
  const { me } = useAuth();
  const router = useRouter();
  const deleted = useSearchParams().get("deleted") !== null;
  const isAdmin = hasRole(me, "admin");
  const [search, setSearch] = useState("");
  const [filter, setFilter] = useState("all");
  const [mineOnly, setMineOnly] = useState(!isAdmin);
  const [page, setPage] = useState(1);
  const q = useDebounced(search.trim(), SEARCH_DEBOUNCE_MS);
  const statuses = STATUS_FILTERS.find((f) => f.value === filter)?.statuses;
  const { data, error, loading, reload } = useVideos(
    {
      status: statuses,
      q: q || undefined,
      // A creator only manages their own videos; admins choose
      owner: !isAdmin || mineOnly ? "me" : undefined,
      sort: "newest",
      page,
      pageSize: PAGE_SIZE,
    },
    POLL_MS,
  );
  const pages = data ? Math.max(1, Math.ceil(data.total / data.page_size)) : 1;
  const open = (id: string) => router.push(`/studio/video?id=${id}`);

  return (
    <main className="page">
      <div className="page-head">
        <h1>Studio</h1>
        <Link className="btn btn-primary" href="/studio/upload">
          <Icon name="upload" size={18} /> Upload video
        </Link>
      </div>
      {deleted ? <InfoBanner>Video deleted.</InfoBanner> : null}
      <div className="toolbar">
        <input
          className="input search-input"
          type="search"
          placeholder="Search titles"
          aria-label="Search titles"
          value={search}
          onChange={(e) => {
            setSearch(e.target.value);
            setPage(1);
          }}
        />
        <label className="row">
          <span className="muted">Status</span>
          <select
            className="select"
            value={filter}
            onChange={(e) => {
              setFilter(e.target.value);
              setPage(1);
            }}
          >
            {STATUS_FILTERS.map((f) => (
              <option key={f.value} value={f.value}>
                {f.label}
              </option>
            ))}
          </select>
        </label>
        {isAdmin ? (
          <label className="row">
            <span className="muted">Owner</span>
            <select
              className="select"
              value={mineOnly ? "me" : "everyone"}
              onChange={(e) => {
                setMineOnly(e.target.value === "me");
                setPage(1);
              }}
            >
              <option value="everyone">Everyone</option>
              <option value="me">Me</option>
            </select>
          </label>
        ) : null}
      </div>

      {error ? <ErrorBanner message="Could not load videos." onRetry={reload} /> : null}

      {loading && !data ? (
        <div className="stack" aria-busy="true">
          {Array.from({ length: SKELETON_ROWS }, (_, i) => (
            <div key={i} className="skeleton row-skeleton" />
          ))}
        </div>
      ) : data && data.items.length === 0 ? (
        filter !== "all" || q ? (
          <EmptyState
            message="No videos with this status."
            action={
              <Button
                variant="secondary"
                onClick={() => {
                  setFilter("all");
                  setSearch("");
                }}
              >
                Show all
              </Button>
            }
          />
        ) : (
          <EmptyState
            message="You have not uploaded any videos yet."
            action={
              <Link className="btn btn-primary" href="/studio/upload">
                Upload your first video
              </Link>
            }
          />
        )
      ) : data ? (
        <>
          <table className="table">
            <thead>
              <tr>
                <th>Title</th>
                <th>Status</th>
                {isAdmin && !mineOnly ? <th>Owner</th> : null}
                <th>Duration</th>
                <th>Uploaded</th>
              </tr>
            </thead>
            <tbody>
              {data.items.map((v) => (
                <tr
                  key={v.id}
                  className="link-row"
                  onClick={() => open(v.id)}
                >
                  <td data-label="Title">
                    {/* The link keeps the row reachable by keyboard and screen reader */}
                    <Link href={`/studio/video?id=${v.id}`} onClick={(e) => e.stopPropagation()}>
                      {v.title}
                    </Link>
                  </td>
                  <td data-label="Status">
                    <StatusChip status={v.status} />
                  </td>
                  {isAdmin && !mineOnly ? <td data-label="Owner">{v.owner_name}</td> : null}
                  <td data-label="Duration" className="tabular">
                    {formatDuration(v.duration_s)}
                  </td>
                  <td data-label="Uploaded">{formatRelative(v.created_at)}</td>
                </tr>
              ))}
            </tbody>
          </table>
          {pages > 1 ? (
            <nav className="pager" aria-label="Pages">
              <Button variant="secondary" disabled={page <= 1} onClick={() => setPage(page - 1)}>
                Prev
              </Button>
              <span className="tabular">
                Page {page} of {pages}
              </span>
              <Button variant="secondary" disabled={page >= pages} onClick={() => setPage(page + 1)}>
                Next
              </Button>
            </nav>
          ) : null}
        </>
      ) : null}
    </main>
  );
}

export default function StudioPage() {
  return (
    <Page role="creator">
      <Suspense fallback={null}>
        <Studio />
      </Suspense>
    </Page>
  );
}
