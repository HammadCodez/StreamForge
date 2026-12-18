// One way to call the API: same origin through the gateway, bearer token, one error shape
// ({"detail": {"code", "message"}}), and a 401 anywhere ends the session (S90).

const API_BASE = "/api/v1";
const TOKEN_KEY = "streamforge.token";
// Every request has a timeout (CLAUDE §6.6)
const REQUEST_TIMEOUT_MS = 15_000;

export class ApiError extends Error {
  constructor(
    readonly status: number,
    readonly code: string,
    message: string,
  ) {
    super(message);
  }
}

// localStorage so a copied watch link opens signed-in in a new tab (S22 share link)
export function getToken(): string | null {
  return typeof window === "undefined" ? null : window.localStorage.getItem(TOKEN_KEY);
}

export function setToken(token: string): void {
  window.localStorage.setItem(TOKEN_KEY, token);
}

export function clearToken(): void {
  window.localStorage.removeItem(TOKEN_KEY);
}

type SessionEndedListener = () => void;
let onSessionEnded: SessionEndedListener = () => {};

/** The auth provider registers how to react to a 401 (sign out, go to /login?next=). */
export function setSessionEndedListener(listener: SessionEndedListener): void {
  onSessionEnded = listener;
}

function describe(status: number): string {
  if (status === 429) return "Too many attempts. Wait a minute and try again.";
  if (status >= 500) return "Something went wrong on our side. Try again in a moment.";
  return "The request could not be completed.";
}

export async function api<T>(
  path: string,
  init: { method?: string; body?: unknown; signal?: AbortSignal; auth?: boolean } = {},
): Promise<T> {
  const headers: Record<string, string> = { Accept: "application/json" };
  const token = getToken();
  if (token && init.auth !== false) headers.Authorization = `Bearer ${token}`;
  if (init.body !== undefined) headers["Content-Type"] = "application/json";

  const timeout = AbortSignal.timeout(REQUEST_TIMEOUT_MS);
  const signal = init.signal ? AbortSignal.any([init.signal, timeout]) : timeout;
  let response: Response;
  try {
    response = await fetch(API_BASE + path, {
      method: init.method ?? "GET",
      headers,
      body: init.body === undefined ? undefined : JSON.stringify(init.body),
      signal,
    });
  } catch (err) {
    if (init.signal?.aborted) throw err;
    throw new ApiError(0, "network", "Could not reach StreamForge. Check your connection.");
  }

  if (response.status === 401 && init.auth !== false) {
    onSessionEnded();
    throw new ApiError(401, "unauthenticated", "Your session has ended. Sign in again.");
  }
  if (!response.ok) {
    let code = "error";
    let message = describe(response.status);
    try {
      const body = (await response.json()) as { detail?: { code?: string; message?: string } };
      if (body.detail && typeof body.detail === "object") {
        code = body.detail.code ?? code;
        if (body.detail.message && response.status < 500) message = body.detail.message;
      }
    } catch {
      // Not JSON (e.g. the gateway's own 429 page): keep the generic message
    }
    throw new ApiError(response.status, code, message);
  }
  if (response.status === 204) return undefined as T;
  return (await response.json()) as T;
}
