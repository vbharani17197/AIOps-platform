/** Typed API client with JWT auth. Token persists in memory (module scope). */
const BASE = "/api/v1";

let authToken: string | null = null;
let currentUser: { username: string; role: Role } | null = null;
const listeners = new Set<() => void>();

export type Role = "VIEWER" | "OPERATOR" | "ADMIN";
export type Severity = "LOW" | "MEDIUM" | "HIGH" | "CRITICAL";

export function onAuthChange(fn: () => void) {
  listeners.add(fn);
  return () => { listeners.delete(fn); };
}
function notify() { listeners.forEach((fn) => fn()); }

export function getUser() { return currentUser; }
export function isAuthed() { return authToken !== null; }
export function roleAtLeast(min: Role): boolean {
  const rank: Record<Role, number> = { VIEWER: 0, OPERATOR: 1, ADMIN: 2 };
  return currentUser ? rank[currentUser.role] >= rank[min] : false;
}

export async function login(username: string, password: string) {
  const body = new URLSearchParams({ username, password });
  const resp = await fetch(`${BASE}/auth/login`, {
    method: "POST",
    headers: { "Content-Type": "application/x-www-form-urlencoded" },
    body,
  });
  if (!resp.ok) throw new Error("Invalid credentials");
  const data = await resp.json();
  authToken = data.access_token;
  currentUser = { username: data.username, role: data.role };
  notify();
}

export function logout() { authToken = null; currentUser = null; notify(); }

async function req<T>(method: string, path: string, body?: unknown): Promise<T> {
  const headers: Record<string, string> = {};
  if (authToken) headers["Authorization"] = `Bearer ${authToken}`;
  if (body !== undefined) headers["Content-Type"] = "application/json";
  const resp = await fetch(`${BASE}${path}`, {
    method,
    headers,
    body: body !== undefined ? JSON.stringify(body) : undefined,
  });
  if (resp.status === 401) { logout(); throw new Error("Session expired"); }
  if (!resp.ok) {
    let detail: unknown;
    try { detail = (await resp.json()).detail; } catch { detail = resp.statusText; }
    throw new ApiError(resp.status, typeof detail === "string" ? detail : JSON.stringify(detail));
  }
  if (resp.status === 204) return undefined as T;
  return resp.json();
}

export class ApiError extends Error {
  constructor(public status: number, message: string) { super(message); }
}

export const api = {
  get: <T>(p: string) => req<T>("GET", p),
  post: <T>(p: string, body?: unknown) => req<T>("POST", p, body ?? {}),
};

// ---- Domain types ----
export interface Health { status: string; environment: string; components: Record<string, { status: string; detail: string }>; }
export interface Incident {
  id: string; title: string; description: string; severity: Severity; status: string;
  environment: string; started_at: string; detected_at: string; affected_services: string[];
  suspected_origin: string | null; correlation_reasons: string[];
}
export interface Alert {
  id: string; title: string; description: string; service: string; severity: Severity;
  status: string; first_seen: string; last_seen: string; count: number; source: string;
  trace_ids: string[]; incident_id: string | null;
}
export interface Anomaly {
  id: string; timestamp: string; service: string; metric_name: string; observed_value: number;
  expected_upper: number; expected_lower?: number; baseline_value?: number;
  severity: Severity; detector: string; explanation: string; score?: number;
}
export interface Paged<T> { total: number; items: T[]; }
