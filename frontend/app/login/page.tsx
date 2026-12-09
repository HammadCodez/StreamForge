"use client";

// S01 Sign in (FR-1, D1). One message for wrong email, wrong password and deactivated
// accounts, so accounts cannot be enumerated.

import { useRouter, useSearchParams } from "next/navigation";
import { Suspense, useEffect, useState, type FormEvent } from "react";

import { Button, ErrorBanner, InfoBanner, Spinner } from "@/components/ui";
import { ApiError } from "@/lib/api";
import { safeNext, useAuth } from "@/lib/auth";

function SignIn() {
  const { me, loading, signIn } = useAuth();
  const router = useRouter();
  const params = useSearchParams();
  const next = safeNext(params.get("next"));
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [showPassword, setShowPassword] = useState(false);
  const [pending, setPending] = useState(false);
  const [error, setError] = useState<string | null>(null);

  // Already signed in: nothing to do here
  useEffect(() => {
    if (!loading && me) router.replace(me.must_change_password ? "/account/password?first=1" : next);
  }, [loading, me, next, router]);

  async function submit(event: FormEvent) {
    event.preventDefault();
    setPending(true);
    setError(null);
    try {
      const who = await signIn(email.trim().toLowerCase(), password);
      router.replace(who.must_change_password ? "/account/password?first=1" : next);
    } catch (err) {
      if (err instanceof ApiError && err.status === 401) {
        setError("Email or password is incorrect.");
      } else if (err instanceof ApiError && err.status === 429) {
        setError("Too many attempts. Wait a minute and try again.");
      } else {
        setError(err instanceof ApiError ? err.message : "Could not sign in. Try again.");
      }
    } finally {
      setPending(false);
    }
  }

  return (
    <main className="auth-wrap">
      <div className="card auth-card">
        <span className="brand">StreamForge</span>
        <p className="tagline muted">Adaptive video for your university</p>
        <form className="stack" onSubmit={submit} noValidate={false}>
          {params.get("expired") && !error ? (
            <InfoBanner>Your session has ended. Sign in again.</InfoBanner>
          ) : null}
          {error ? <ErrorBanner message={error} /> : null}
          <div className="field">
            <label htmlFor="email">Email</label>
            <input
              id="email"
              className="input"
              type="email"
              autoComplete="username"
              required
              value={email}
              onChange={(e) => setEmail(e.target.value)}
              placeholder="name@university.edu.pk"
            />
          </div>
          <div className="field">
            <label htmlFor="password">Password</label>
            <div className="input-with-action">
              <input
                id="password"
                className="input"
                type={showPassword ? "text" : "password"}
                autoComplete="current-password"
                required
                value={password}
                onChange={(e) => setPassword(e.target.value)}
              />
              <Button
                type="button"
                variant="secondary"
                onClick={() => setShowPassword((v) => !v)}
                aria-pressed={showPassword}
              >
                {showPassword ? "Hide" : "Show"}
              </Button>
            </div>
          </div>
          <Button type="submit" className="full" pending={pending}>
            Sign in
          </Button>
          <p className="muted field-hint">Accounts are created by your university administrator.</p>
        </form>
      </div>
    </main>
  );
}

export default function LoginPage() {
  return (
    <Suspense
      fallback={
        <div className="page-loading">
          <Spinner label="Loading" />
        </div>
      }
    >
      <SignIn />
    </Suspense>
  );
}
