"use client";

// S31 Users (FR-1, D1, D2): an admin adds users with a temporary password shown once,
// changes roles, resets passwords and deactivates. The API refuses an admin demoting or
// deactivating themselves, so a tenant always keeps an admin.

import { useEffect, useMemo, useState, type FormEvent } from "react";

import { Page } from "@/components/Shell";
import { Button, ConfirmDialog, EmptyState, ErrorBanner, InfoBanner } from "@/components/ui";
import { api, ApiError } from "@/lib/api";
import { useAuth } from "@/lib/auth";
import { ROLE_LABEL, type Role, type User, type UserWithPassword } from "@/lib/types";

const ROLES: Role[] = ["viewer", "creator", "admin"];
const SKELETON_ROWS = 4;

type Pending =
  | { kind: "role"; user: User; role: Role }
  | { kind: "reset"; user: User }
  | { kind: "deactivate"; user: User }
  | { kind: "activate"; user: User };

function describe(p: Pending): { title: string; body: string; confirm: string } {
  switch (p.kind) {
    case "role":
      return {
        title: `Change ${p.user.name}'s role to ${ROLE_LABEL[p.role]}?`,
        body: "It takes effect on their next request.",
        confirm: "Change role",
      };
    case "reset":
      return {
        title: `Reset ${p.user.name}'s password?`,
        body: "A new temporary password is shown once. They must change it when they next sign in.",
        confirm: "Reset password",
      };
    case "deactivate":
      return {
        title: `Deactivate ${p.user.name}?`,
        body: "They can no longer sign in. Their videos stay.",
        confirm: "Deactivate",
      };
    case "activate":
      return { title: `Reactivate ${p.user.name}?`, body: "They can sign in again.", confirm: "Reactivate" };
  }
}

function Users() {
  const { me } = useAuth();
  const [users, setUsers] = useState<User[] | null>(null);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [attempt, setAttempt] = useState(0);
  const [search, setSearch] = useState("");
  const [showInactive, setShowInactive] = useState(false);
  const [adding, setAdding] = useState(false);
  const [form, setForm] = useState({ name: "", email: "", role: "creator" as Role });
  const [formError, setFormError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const [secret, setSecret] = useState<{ email: string; password: string } | null>(null);
  const [pending, setPending] = useState<Pending | null>(null);
  const [acting, setActing] = useState(false);
  const [actionError, setActionError] = useState<string | null>(null);

  useEffect(() => {
    let current = true;
    api<User[]>("/admin/users")
      .then((list) => {
        if (!current) return;
        setUsers(list);
        setLoadError(null);
      })
      .catch((err: unknown) => current && setLoadError(err instanceof ApiError ? err.message : "Could not load users."));
    return () => {
      current = false;
    };
  }, [attempt]);

  const shown = useMemo(() => {
    const needle = search.trim().toLowerCase();
    return (users ?? []).filter(
      (u) =>
        (showInactive || u.is_active) &&
        (!needle || u.name.toLowerCase().includes(needle) || u.email.toLowerCase().includes(needle)),
    );
  }, [users, search, showInactive]);

  async function add(event: FormEvent) {
    event.preventDefault();
    setSaving(true);
    setFormError(null);
    try {
      const created = await api<UserWithPassword>("/admin/users", {
        method: "POST",
        body: { name: form.name.trim(), email: form.email.trim().toLowerCase(), role: form.role },
      });
      setSecret({ email: created.user.email, password: created.temporary_password });
      setAdding(false);
      setForm({ name: "", email: "", role: "creator" });
      setAttempt((n) => n + 1);
    } catch (err) {
      setFormError(err instanceof ApiError ? err.message : "Could not add the user.");
    } finally {
      setSaving(false);
    }
  }

  async function runPending() {
    if (!pending) return;
    setActing(true);
    setActionError(null);
    try {
      if (pending.kind === "reset") {
        const reset = await api<UserWithPassword>(`/admin/users/${pending.user.id}/reset-password`, { method: "POST" });
        setSecret({ email: reset.user.email, password: reset.temporary_password });
      } else {
        const body =
          pending.kind === "role" ? { role: pending.role } : { is_active: pending.kind === "activate" };
        await api(`/admin/users/${pending.user.id}`, { method: "PATCH", body });
      }
      setAttempt((n) => n + 1);
    } catch (err) {
      setActionError(err instanceof ApiError ? err.message : "That did not work. Try again.");
    } finally {
      setActing(false);
      setPending(null);
    }
  }

  const confirmText = pending ? describe(pending) : null;

  return (
    <main className="page">
      <div className="page-head">
        <h1>Users</h1>
        <Button onClick={() => setAdding((v) => !v)} aria-expanded={adding}>
          Add user
        </Button>
      </div>

      {secret ? (
        <div className="banner banner-info" role="status">
          <span className="banner-text">
            Temporary password for {secret.email}: <code className="secret">{secret.password}</code>. Copy it now; it
            will not be shown again. They must change it when they first sign in.
          </span>
          <Button variant="secondary" onClick={() => void navigator.clipboard.writeText(secret.password)}>
            Copy
          </Button>
          <Button variant="ghost" onClick={() => setSecret(null)}>
            Done
          </Button>
        </div>
      ) : null}

      {adding ? (
        <form className="card stack add-user" onSubmit={add}>
          <h2>Add user</h2>
          {formError ? <ErrorBanner message={formError} /> : null}
          <div className="field">
            <label htmlFor="new-name">Name</label>
            <input id="new-name" className="input" required value={form.name} onChange={(e) => setForm({ ...form, name: e.target.value })} />
          </div>
          <div className="field">
            <label htmlFor="new-email">Email</label>
            <input
              id="new-email"
              className="input"
              type="email"
              required
              value={form.email}
              onChange={(e) => setForm({ ...form, email: e.target.value })}
            />
          </div>
          <fieldset className="quality">
            <legend>Role</legend>
            {ROLES.map((r) => (
              <label key={r}>
                <input type="radio" name="new-role" checked={form.role === r} onChange={() => setForm({ ...form, role: r })} />{" "}
                {ROLE_LABEL[r]}
              </label>
            ))}
          </fieldset>
          <p className="field-hint">A temporary password will be shown once after you save.</p>
          <div className="row">
            <Button type="submit" pending={saving}>
              Add user
            </Button>
            <Button type="button" variant="secondary" onClick={() => setAdding(false)} disabled={saving}>
              Cancel
            </Button>
          </div>
        </form>
      ) : null}

      <div className="toolbar">
        <input
          className="input search-input"
          type="search"
          placeholder="Search name or email"
          aria-label="Search name or email"
          value={search}
          onChange={(e) => setSearch(e.target.value)}
        />
        <label className="row">
          <input type="checkbox" checked={showInactive} onChange={(e) => setShowInactive(e.target.checked)} />
          Show deactivated
        </label>
      </div>

      {loadError ? <ErrorBanner message={loadError} onRetry={() => setAttempt((n) => n + 1)} /> : null}
      {actionError ? <ErrorBanner message={actionError} /> : null}

      {!users && !loadError ? (
        <div className="stack" aria-busy="true">
          {Array.from({ length: SKELETON_ROWS }, (_, i) => (
            <div key={i} className="skeleton row-skeleton" />
          ))}
        </div>
      ) : users && shown.length === 0 ? (
        <EmptyState icon="user" message={search ? "No users match this search." : "No users yet."} />
      ) : users ? (
        <table className="table">
          <thead>
            <tr>
              <th>Name</th>
              <th>Email</th>
              <th>Role</th>
              <th>Status</th>
              <th>Actions</th>
            </tr>
          </thead>
          <tbody>
            {shown.map((u) => {
              const self = u.id === me?.id;
              return (
                <tr key={u.id}>
                  <td data-label="Name">
                    {u.name}
                    {self ? <span className="muted"> (you)</span> : null}
                  </td>
                  <td data-label="Email">{u.email}</td>
                  <td data-label="Role">
                    <select
                      className="select"
                      aria-label={`Role for ${u.name}`}
                      value={u.role}
                      disabled={self || !u.is_active}
                      onChange={(e) => setPending({ kind: "role", user: u, role: e.target.value as Role })}
                    >
                      {ROLES.map((r) => (
                        <option key={r} value={r}>
                          {ROLE_LABEL[r]}
                        </option>
                      ))}
                    </select>
                  </td>
                  <td data-label="Status">
                    {u.is_active ? (u.must_change_password ? "Active (temporary password)" : "Active") : "Deactivated"}
                  </td>
                  <td data-label="Actions">
                    <div className="row">
                      {u.is_active ? (
                        <Button variant="secondary" onClick={() => setPending({ kind: "reset", user: u })}>
                          Reset password
                        </Button>
                      ) : null}
                      {self ? null : u.is_active ? (
                        <Button variant="ghost" onClick={() => setPending({ kind: "deactivate", user: u })}>
                          Deactivate
                        </Button>
                      ) : (
                        <Button variant="ghost" onClick={() => setPending({ kind: "activate", user: u })}>
                          Reactivate
                        </Button>
                      )}
                    </div>
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      ) : null}

      {!users ? null : <InfoBanner>Every change here is recorded in the audit log.</InfoBanner>}

      <ConfirmDialog
        open={pending !== null}
        title={confirmText?.title ?? ""}
        body={confirmText?.body ?? ""}
        confirmLabel={confirmText?.confirm ?? ""}
        pending={acting}
        onConfirm={() => void runPending()}
        onCancel={() => setPending(null)}
      />
    </main>
  );
}

export default function UsersPage() {
  return (
    <Page role="admin">
      <Users />
    </Page>
  );
}
