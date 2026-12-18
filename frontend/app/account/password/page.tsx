"use client";

// S03 Change password. Also the forced change after signing in with a temporary password
// (D1); the API refuses every other route until it is done.

import { useRouter, useSearchParams } from "next/navigation";
import { Suspense, useState, type FormEvent } from "react";

import { Page } from "@/components/Shell";
import { Button, ErrorBanner, InfoBanner } from "@/components/ui";
import { api, ApiError } from "@/lib/api";
import { useAuth } from "@/lib/auth";

// Same rule as the API (MIN_PASSWORD_CHARS); the API checks it again
const MIN_PASSWORD_CHARS = 10;

function ChangePassword() {
  const { me, refresh } = useAuth();
  const router = useRouter();
  const forced = useSearchParams().get("first") !== null || Boolean(me?.must_change_password);
  const [current, setCurrent] = useState("");
  const [next, setNext] = useState("");
  const [confirm, setConfirm] = useState("");
  const [pending, setPending] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [done, setDone] = useState(false);

  const tooShort = next.length > 0 && next.length < MIN_PASSWORD_CHARS;
  const mismatch = confirm.length > 0 && confirm !== next;
  const canSubmit = current.length > 0 && next.length >= MIN_PASSWORD_CHARS && confirm === next;

  async function submit(event: FormEvent) {
    event.preventDefault();
    if (!canSubmit) return;
    setPending(true);
    setError(null);
    try {
      await api("/me/password", {
        method: "POST",
        body: { current_password: current, new_password: next },
      });
      await refresh();
      setDone(true);
      router.replace(forced ? "/" : "/account");
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Could not change the password. Try again.");
    } finally {
      setPending(false);
    }
  }

  return (
    <main className="page narrow">
      <h1>Change password</h1>
      <form className="stack" onSubmit={submit}>
        {forced ? (
          <InfoBanner>Choose a new password to replace the temporary one from your administrator.</InfoBanner>
        ) : null}
        {done ? <InfoBanner>Password changed.</InfoBanner> : null}
        {error ? <ErrorBanner message={error} /> : null}
        <div className="field">
          <label htmlFor="current">{forced ? "Temporary password" : "Current password"}</label>
          <input
            id="current"
            className="input"
            type="password"
            autoComplete="current-password"
            value={current}
            onChange={(e) => setCurrent(e.target.value)}
            required
          />
        </div>
        <div className="field">
          <label htmlFor="new">New password</label>
          <input
            id="new"
            className="input"
            type="password"
            autoComplete="new-password"
            value={next}
            onChange={(e) => setNext(e.target.value)}
            aria-describedby="new-hint"
            required
          />
          <span id="new-hint" className={tooShort ? "field-error" : "field-hint"}>
            At least {MIN_PASSWORD_CHARS} characters
          </span>
        </div>
        <div className="field">
          <label htmlFor="confirm">Confirm new password</label>
          <input
            id="confirm"
            className="input"
            type="password"
            autoComplete="new-password"
            value={confirm}
            onChange={(e) => setConfirm(e.target.value)}
            aria-invalid={mismatch || undefined}
            required
          />
          {mismatch ? <span className="field-error">The passwords do not match.</span> : null}
        </div>
        <div className="row">
          <Button type="submit" pending={pending} disabled={!canSubmit}>
            Save password
          </Button>
          {forced ? null : (
            <Button type="button" variant="secondary" onClick={() => router.push("/account")}>
              Cancel
            </Button>
          )}
        </div>
      </form>
    </main>
  );
}

export default function PasswordPage() {
  return (
    <Page>
      <Suspense fallback={null}>
        <ChangePassword />
      </Suspense>
    </Page>
  );
}
