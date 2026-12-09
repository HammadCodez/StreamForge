import Link from "next/link";

import { formatDate, formatDuration } from "@/lib/format";
import type { VideoSummary } from "@/lib/types";

import { Icon } from "./Icon";

/** C3: the whole card is the link. Thumbnail from the worker's output once COMPLETED. */
export function VideoCard({ video, href }: { video: VideoSummary; href: string }) {
  return (
    <Link className="video-card" href={href}>
      <div className="thumb">
        {video.thumbnail_url ? (
          // A signed gateway URL; next/image has no optimiser in a static export
          // eslint-disable-next-line @next/next/no-img-element
          <img src={video.thumbnail_url} alt="" loading="lazy" />
        ) : (
          <Icon name="film" size={32} />
        )}
        {video.duration_s ? <span className="thumb-duration">{formatDuration(video.duration_s)}</span> : null}
      </div>
      <span className="video-title">{video.title}</span>
      <span className="video-meta">
        {video.owner_name} · {formatDate(video.created_at)}
      </span>
    </Link>
  );
}

export function VideoCardSkeleton() {
  return (
    <div className="video-card" aria-hidden="true">
      <div className="thumb skeleton" />
      <span className="skeleton skeleton-line" />
      <span className="skeleton skeleton-line short" />
    </div>
  );
}
