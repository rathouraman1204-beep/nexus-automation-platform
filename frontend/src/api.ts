import { apiBaseUrl, getSupabase } from "./lib/supabase";

const TOKEN_KEY = "nexus.token";
const WORKSPACE_KEY = "nexus.workspace";

let supabaseAccessToken: string | null = null;
let onUnauthorized: (() => void) | null = null;

/** Kept in memory by AuthProvider so API calls never re-enter the Supabase auth lock. */
export function setSupabaseAccessToken(token: string | null) {
  supabaseAccessToken = token;
}

export function setUnauthorizedHandler(handler: (() => void) | null) {
  onUnauthorized = handler;
}

export function getToken() {
  return localStorage.getItem(TOKEN_KEY);
}

export function setSession(token: string, workspaceId: string) {
  localStorage.setItem(TOKEN_KEY, token);
  if (workspaceId) localStorage.setItem(WORKSPACE_KEY, workspaceId);
}

export function clearSession() {
  supabaseAccessToken = null;
  localStorage.removeItem(TOKEN_KEY);
  localStorage.removeItem(WORKSPACE_KEY);
}

export function getWorkspaceId() {
  return localStorage.getItem(WORKSPACE_KEY);
}

export function setWorkspaceId(id: string) {
  localStorage.setItem(WORKSPACE_KEY, id);
}

export class ApiError extends Error {
  status: number;
  constructor(status: number, message: string) {
    super(message);
    this.status = status;
  }
}

export const BACKEND_UNAVAILABLE = "The NEXUS API is not reachable from this preview. Workflows, executions, and credentials need a deployed backend.";

export function isBackendUnavailable(error: unknown) {
  return !(error instanceof ApiError) || error.status === 0 || error.status === 502 || error.status === 504;
}

export async function api<T>(path: string, options: RequestInit = {}): Promise<T> {
  const headers = new Headers(options.headers);
  if (!headers.has("Content-Type") && options.body) headers.set("Content-Type", "application/json");
  const token = getSupabase() ? supabaseAccessToken : getToken();
  if (token) headers.set("Authorization", `Bearer ${token}`);
  let response: Response;
  try {
    response = await fetch(`${apiBaseUrl()}${path}`, { ...options, headers });
  } catch {
    throw new ApiError(0, BACKEND_UNAVAILABLE);
  }
  const text = await response.text();
  let data: { detail?: unknown } | null = null;
  try {
    data = text ? JSON.parse(text) : null;
  } catch {
    throw new ApiError(0, BACKEND_UNAVAILABLE);
  }
  if (!response.ok) {
    if (response.status === 401 && token) onUnauthorized?.();
    const detail = data?.detail;
    throw new ApiError(response.status, typeof detail === "string" ? detail : "Request failed");
  }
  return data as T;
}
