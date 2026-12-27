const TOKEN_KEY = "nexus.token";
const WORKSPACE_KEY = "nexus.workspace";

export function getToken() {
  return localStorage.getItem(TOKEN_KEY);
}

export function setSession(token: string, workspaceId: string) {
  localStorage.setItem(TOKEN_KEY, token);
  localStorage.setItem(WORKSPACE_KEY, workspaceId);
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

export async function api<T>(path: string, options: RequestInit = {}): Promise<T> {
  const headers = new Headers(options.headers);
  if (!headers.has("Content-Type") && options.body) headers.set("Content-Type", "application/json");
  const token = getToken();
  if (token) headers.set("Authorization", `Bearer ${token}`);
  const response = await fetch(path, { ...options, headers });
  const text = await response.text();
  const data = text ? JSON.parse(text) : null;
  if (!response.ok) {
    const detail = data?.detail;
    throw new ApiError(response.status, typeof detail === "string" ? detail : "Request failed");
  }
  return data as T;
}
