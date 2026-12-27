import { apiBaseUrl, supabase, supabaseConfigured } from "./lib/supabase";

const TOKEN_KEY = "nexus.token";
const WORKSPACE_KEY = "nexus.workspace";

export function getToken() {
  return localStorage.getItem(TOKEN_KEY);
}

export function setSession(token: string, workspaceId: string) {
  localStorage.setItem(TOKEN_KEY, token);
  if (workspaceId) localStorage.setItem(WORKSPACE_KEY, workspaceId);
}

export function clearSession() {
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

async function currentAccessToken() {
  if (supabaseConfigured && supabase) {
    const { data } = await supabase.auth.getSession();
    if (data.session?.access_token) return data.session.access_token;
  }
  return getToken();
}

export async function api<T>(path: string, options: RequestInit = {}): Promise<T> {
  const headers = new Headers(options.headers);
  if (!headers.has("Content-Type") && options.body) headers.set("Content-Type", "application/json");
  const token = await currentAccessToken();
  if (token) headers.set("Authorization", `Bearer ${token}`);
  const url = `${apiBaseUrl()}${path}`;
  let response: Response;
  try {
    response = await fetch(url, { ...options, headers });
  } catch {
    throw new ApiError(0, "The NEXUS API is not reachable from this preview. Authentication can succeed, but workflows, executions, and credentials need a deployed backend.");
  }
  const text = await response.text();
  let data: { detail?: unknown } | null = null;
  try {
    data = text ? JSON.parse(text) : null;
  } catch {
    throw new ApiError(response.status, "The NEXUS API returned a non-JSON response. The backend is not deployed at this origin.");
  }
  if (!response.ok) {
    const detail = data?.detail;
    throw new ApiError(response.status, typeof detail === "string" ? detail : "Request failed");
  }
  return data as T;
}
