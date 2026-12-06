const API_BASE = "/api/v1";

let accessToken: string | null =
  typeof localStorage !== "undefined" ? localStorage.getItem("cf_access_token") : null;

export function setAccessToken(token: string | null) {
  accessToken = token;
  if (typeof localStorage !== "undefined") {
    if (token) {
      localStorage.setItem("cf_access_token", token);
    } else {
      localStorage.removeItem("cf_access_token");
    }
  }
}

export function getAccessToken(): string | null {
  return accessToken;
}

export class ApiError extends Error {
  code: string;
  status: number;
  requestId?: string;

  constructor(message: string, code: string, status: number, requestId?: string) {
    super(message);
    this.code = code;
    this.status = status;
    this.requestId = requestId;
  }
}

export async function apiFetch<T>(path: string, init: RequestInit = {}): Promise<T> {
  const headers = new Headers(init.headers || {});
  if (!(init.body instanceof ArrayBuffer) && !(init.body instanceof Uint8Array) && !headers.has("Content-Type")) {
    headers.set("Content-Type", "application/json");
  }
  if (accessToken) {
    headers.set("Authorization", `Bearer ${accessToken}`);
  }
  const res = await fetch(`${API_BASE}${path}`, {
    ...init,
    headers,
    credentials: "include",
  });
  if (res.status === 204) {
    return undefined as T;
  }
  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    const err = data?.error;
    throw new ApiError(
      err?.message || `Request failed (${res.status})`,
      err?.code || "http_error",
      res.status,
      err?.request_id
    );
  }
  return data as T;
}
