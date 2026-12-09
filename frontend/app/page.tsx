"use client";

// S10 Library: COMPLETED videos of the user's tenant (D4), searchable and sortable (FR-8).

import Link from "next/link";
import { useState } from "react";

import { Page } from "@/components/Shell";
import { Button, EmptyState, ErrorBanner } from "@/components/ui";
import { VideoCard, VideoCardSkeleton } from "@/components/VideoCard";
import { hasRole, useAuth } from "@/lib/auth";
import { useDebounced, useVideos, type VideoQuery } from "@/lib/useVideos";

const PAGE_SIZE = 20;
const SEARCH_DEBOUNCE_MS = 300;
const SKELETON_CARDS = 8;

function Library() {
  const { me } = useAuth();
  const [search, setSearch] = useState("");
  const [sort, setSort] = useState<VideoQuery["sort"]>("newest");
  const [page, setPage] = useState(1);
  const q = useDebounced(search.trim(), SEARCH_DEBOUNCE_MS);
  // A new search or sort starts again from page 1
  const changeSearch = (value: string) => {
    setSearch(value);
    setPage(1);
  };
  const changeSort = (value: VideoQuery["sort"]) => {
    setSort(value);
    setPage(1);
  };
  const { data, error, loading, reload } = useVideos({
    status: "COMPLETED",
    q: q || undefined,
    sort,
    page,
    pageSize: PAGE_SIZE,
  });
  const pages = data ? Math.max(1, Math.ceil(data.total / data.page_size)) : 1;

  return (
    <main className="page">
      <div className="page-head">
        <h1>Library</h1>
        <input
          className="input search-input"
          type="search"
          placeholder="Search videos"
          aria-label="Search videos"
          value={search}
          onChange={(e) => changeSearch(e.target.value)}
        />
      </div>
      <div className="toolbar">
        <label className="row">
          <span className="muted">Sort</span>
          <select className="select" value={sort} onChange={(e) => changeSort(e.target.value as VideoQuery["sort"])}>
            <option value="newest">Newest</option>
            <option value="oldest">Oldest</option>
            <option value="title">Title A to Z</option>
          </select>
        </label>
      </div>

      {error ? <ErrorBanner message="Could not load videos." onRetry={() => void reload()} /> : null}

      {loading && !data ? (
        <div className="grid" aria-busy="true">
          {Array.from({ length: SKELETON_CARDS }, (_, i) => (
            <VideoCardSkeleton key={i} />
          ))}
        </div>
      ) : data && data.items.length === 0 ? (
        q ? (
          <EmptyState
            icon="search"
            message={`No videos match "${q}".`}
            action={
              <Button variant="secondary" onClick={() => changeSearch("")}>
                Clear search
              </Button>
            }
          />
        ) : (
          <EmptyState
            message="No videos have been published yet."
            action={
              hasRole(me, "creator") ? (
                <Link className="btn btn-primary" href="/studio/upload">
                  Upload a video
                </Link>
              ) : undefined
            }
          />
        )
      ) : data ? (
        <>
          <div className="grid">
            {data.items.map((v) => (
              <VideoCard key={v.id} video={v} href={`/watch?v=${v.id}`} />
            ))}
          </div>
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

export default function LibraryPage() {
  return (
    <Page>
      <Library />
    </Page>
  );
}
