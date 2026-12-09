"use client";

// Who is signed in. The token proves identity to the API; the role and tenant shown here
// are for presentation only. Every permission is enforced by the API (CLAUDE §7.2).

import { usePathname, useRouter } from "next/navigation";
import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useState,
  type ReactNode,
} from "react";

import { api, clearToken, getToken, setSessionEndedListener, setToken } from "./api";
import type { Me, Role, TokenResponse } from "./types";

type AuthState = {
  me: Me | null;
  /** True until the stored token has been checked against /me. */
  loading: boolean;
  signIn: (email: string, password: string) => Promise<Me>;
  signOut: () => void;
  refresh: () => Promise<void>;
};

const AuthContext = createContext<AuthState | null>(null);

const RANK: Record<Role, number> = { viewer: 0, creator: 1, admin: 2 };

/** Roles are cumulative: an admin can do what a creator can, a creator what a viewer can. */
export function hasRole(me: Me | null, role: Role): boolean {
  return me !== null && RANK[me.role] >= RANK[role];
}

/** `next` is followed only when it is a path on this site (no open redirect). */
export function safeNext(next: string | null): string {
  return next && next.startsWith("/") && !next.startsWith("//") ? next : "/";
}

export function AuthProvider({ children }: { children: ReactNode }) {
  const [me, setMe] = useState<Me | null>(null);
  const [loading, setLoading] = useState(true);
  const router = useRouter();
  const pathname = usePathname();

  const refresh = useCallback(async () => {
    if (!getToken()) {
      setMe(null);
      return;
    }
    setMe(await api<Me>("/me"));
  }, []);

  // Check a stored token once, on load; an invalid one counts as signed out
  useEffect(() => {
    let current = true;
    const check: Promise<Me | null> = getToken() ? api<Me>("/me").catch(() => null) : Promise.resolve(null);
    void check.then((who) => {
      if (!current) return;
      setMe(who);
      setLoading(false);
    });
    return () => {
      current = false;
    };
  }, []);

  // S90: any 401 clears the session and returns here after sign-in
  useEffect(() => {
    setSessionEndedListener(() => {
      clearToken();
      setMe(null);
      const here = window.location.pathname + window.location.search;
      if (!window.location.pathname.startsWith("/login")) {
        router.replace(`/login?expired=1&next=${encodeURIComponent(here)}`);
      }
    });
  }, [router, pathname]);

  const signIn = useCallback(async (email: string, password: string) => {
    const token = await api<TokenResponse>("/auth/login", {
      method: "POST",
      body: { email, password },
      auth: false,
    });
    setToken(token.access_token);
    const who = await api<Me>("/me");
    setMe(who);
    return who;
  }, []);

  const signOut = useCallback(() => {
    clearToken();
    setMe(null);
    router.replace("/login");
  }, [router]);

  const value = useMemo(
    () => ({ me, loading, signIn, signOut, refresh }),
    [me, loading, signIn, signOut, refresh],
  );
  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}

export function useAuth(): AuthState {
  const ctx = useContext(AuthContext);
  if (!ctx) throw new Error("useAuth outside AuthProvider");
  return ctx;
}
