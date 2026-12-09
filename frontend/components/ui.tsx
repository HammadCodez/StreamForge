"use client";

// Shared components C1 to C6 (wireframes §3): built once, used everywhere.

import Link from "next/link";
import { useEffect, useRef, type ButtonHTMLAttributes, type ReactNode } from "react";

import type { VideoStatus } from "@/lib/types";

import { Icon, type IconName } from "./Icon";

export function Spinner({ label }: { label?: string }) {
  return <span className="spinner" role={label ? "status" : undefined} aria-label={label} />;
}

type ButtonProps = ButtonHTMLAttributes<HTMLButtonElement> & {
  variant?: "primary" | "secondary" | "danger" | "ghost";
  pending?: boolean;
  icon?: IconName;
};

/** C2: a pending button keeps its label and width, shows a spinner and is disabled. */
export function Button({
  variant = "primary",
  pending = false,
  icon,
  children,
  disabled,
  className,
  ...rest
}: ButtonProps) {
  return (
    <button
      {...rest}
      className={`btn btn-${variant}${className ? ` ${className}` : ""}`}
      disabled={disabled || pending}
      aria-busy={pending || undefined}
    >
      {pending ? <Spinner /> : icon ? <Icon name={icon} size={18} /> : null}
      <span>{children}</span>
    </button>
  );
}

const STATUS_META: Record<VideoStatus, { icon: IconName; role: string; hint: string }> = {
  PENDING: { icon: "pending", role: "neutral", hint: "Upload link issued, file not yet received" },
  UPLOADED: { icon: "uploaded", role: "info", hint: "File received, waiting to be queued" },
  QUEUED: { icon: "queued", role: "info", hint: "Waiting for a free worker" },
  PROCESSING: { icon: "processing", role: "active", hint: "A worker is transcoding" },
  COMPLETED: { icon: "completed", role: "success", hint: "Ready to watch" },
  FAILED: { icon: "failed", role: "danger", hint: "Could not be processed. Reason on the detail page" },
};

/** C1: text label always present; colour is never the only signal. */
export function StatusChip({ status }: { status: VideoStatus }) {
  const meta = STATUS_META[status];
  return (
    <span className={`chip chip-${meta.role}`} title={meta.hint}>
      <Icon name={meta.icon} size={14} />
      {status}
    </span>
  );
}

/** C5: plain sentence, what to do next, a retry where retrying makes sense. */
export function ErrorBanner({
  message,
  onRetry,
  retryLabel = "Try again",
}: {
  message: string;
  onRetry?: () => void;
  retryLabel?: string;
}) {
  return (
    <div className="banner banner-error" role="alert">
      <Icon name="failed" />
      <span className="banner-text">{message}</span>
      {onRetry ? (
        <Button variant="secondary" onClick={onRetry}>
          {retryLabel}
        </Button>
      ) : null}
    </div>
  );
}

export function InfoBanner({ children }: { children: ReactNode }) {
  return (
    <div className="banner banner-info" role="status">
      <Icon name="info" />
      <span className="banner-text">{children}</span>
    </div>
  );
}

/** C4: why it is empty, and one action if the user can take one. */
export function EmptyState({
  icon = "film",
  message,
  action,
}: {
  icon?: IconName;
  message: string;
  action?: ReactNode;
}) {
  return (
    <div className="empty">
      <Icon name={icon} size={40} />
      <p>{message}</p>
      {action}
    </div>
  );
}

/** C6: names the object, the confirm button repeats the verb, Esc cancels, focus kept inside. */
export function ConfirmDialog({
  open,
  title,
  body,
  confirmLabel,
  pending,
  onConfirm,
  onCancel,
}: {
  open: boolean;
  title: string;
  body: ReactNode;
  confirmLabel: string;
  pending?: boolean;
  onConfirm: () => void;
  onCancel: () => void;
}) {
  const ref = useRef<HTMLDialogElement>(null);
  useEffect(() => {
    const dialog = ref.current;
    if (!dialog) return;
    if (open && !dialog.open) dialog.showModal();
    if (!open && dialog.open) dialog.close();
  }, [open]);
  return (
    <dialog
      ref={ref}
      className="dialog"
      onCancel={(e) => {
        e.preventDefault();
        if (!pending) onCancel();
      }}
      aria-labelledby="confirm-title"
    >
      <h2 id="confirm-title">{title}</h2>
      <div className="dialog-body">{body}</div>
      <div className="dialog-actions">
        <Button variant="secondary" onClick={onCancel} disabled={pending}>
          Cancel
        </Button>
        <Button variant="danger" onClick={onConfirm} pending={pending}>
          {confirmLabel}
        </Button>
      </div>
    </dialog>
  );
}

/** S91: also used for other tenants' records, so their existence never leaks. */
export function NotFound() {
  return (
    <main className="page narrow">
      <h1>Page not found</h1>
      <p className="muted">This page does not exist, or you do not have access to it.</p>
      <Link className="btn btn-primary" href="/">
        Go to library
      </Link>
    </main>
  );
}

export function BackLink({ href, children }: { href: string; children: ReactNode }) {
  return (
    <Link className="back-link" href={href}>
      <Icon name="back" size={18} />
      {children}
    </Link>
  );
}
