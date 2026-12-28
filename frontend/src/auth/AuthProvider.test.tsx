import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import type { SupabaseClient } from "@supabase/supabase-js";
import App from "../App";
import { api } from "../api";
import { configureSupabaseForTests, createSupabaseClient, readSupabaseConfig } from "../lib/supabase";
import { AuthProvider } from "./AuthProvider";

const URL_BASE = "https://project.supabase.co";
const KEY = "sb_publishable_test";
const STORAGE_KEY = "sb-project-auth-token";

type Account = { id: string; email: string; password: string; confirmed: boolean; metadata: Record<string, unknown> };

function jwt(subject: string, version: number) {
  const encode = (value: unknown) => btoa(JSON.stringify(value)).replace(/=+$/, "");
  return `${encode({ alg: "ES256" })}.${encode({ sub: subject, v: version, exp: Math.floor(Date.now() / 1000) + 3600 })}.sig`;
}

function json(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
}

function createBackend() {
  const accounts = new Map<string, Account>();
  const profiles = new Map<string, string>();
  const calls: { url: string; method: string; body: Record<string, unknown>; auth: string | null }[] = [];
  let version = 0;
  const state = { apiUp: true };

  const user = (account: Account) => ({
    id: account.id,
    aud: "authenticated",
    role: "authenticated",
    email: account.email,
    email_confirmed_at: account.confirmed ? "2026-12-27T00:00:00Z" : null,
    app_metadata: {},
    user_metadata: account.metadata,
    identities: [{ id: account.id }],
    created_at: "2026-12-27T00:00:00Z",
  });
  const session = (account: Account) => {
    version += 1;
    return {
      access_token: jwt(account.id, version),
      refresh_token: `refresh-${account.id}-${version}`,
      token_type: "bearer",
      expires_in: 3600,
      expires_at: Math.floor(Date.now() / 1000) + 3600,
      user: user(account),
    };
  };
  const byToken = (auth: string | null) => {
    if (!auth) return undefined;
    const payload = JSON.parse(atob(auth.split(" ")[1].split(".")[1]));
    return [...accounts.values()].find((item) => item.id === payload.sub);
  };

  const fetchImpl = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input);
    const method = init?.method || "GET";
    const body = init?.body ? JSON.parse(String(init.body)) : {};
    const auth = new Headers(init?.headers).get("Authorization");
    calls.push({ url, method, body, auth });

    if (url.startsWith(URL_BASE)) {
      const path = new URL(url).pathname.replace("/auth/v1", "");
      const grant = new URL(url).searchParams.get("grant_type");
      if (path === "/signup") {
        const account = { id: `user-${accounts.size + 1}`, email: body.email, password: body.password, confirmed: false, metadata: body.data || {} };
        accounts.set(account.email, account);
        return json(user(account));
      }
      if (path === "/token" && grant === "password") {
        const account = accounts.get(body.email);
        if (!account || account.password !== body.password) return json({ code: "invalid_credentials", msg: "Invalid login credentials" }, 400);
        if (!account.confirmed) return json({ code: "email_not_confirmed", error_code: "email_not_confirmed", msg: "Email not confirmed" }, 400);
        return json(session(account));
      }
      if (path === "/token" && grant === "refresh_token") {
        const id = String(body.refresh_token).split("-").slice(1, 3).join("-");
        const account = [...accounts.values()].find((item) => item.id === id);
        return account ? json(session(account)) : json({ msg: "bad refresh" }, 400);
      }
      if (path === "/token" && grant === "pkce") {
        const account = [...accounts.values()][0];
        account.confirmed = true;
        return json(session(account));
      }
      if (path === "/user") {
        const account = byToken(auth)!;
        if (method === "PUT") {
          if (body.password) account.password = body.password;
          if (body.data) account.metadata = { ...account.metadata, ...body.data };
        }
        return json(user(account));
      }
      if (path === "/logout") return new Response(null, { status: 204 });
      if (path === "/recover" || path === "/resend") return json({});
      return json({ msg: `unmocked ${path}` }, 500);
    }

    if (!state.apiUp) return new Response("Not found", { status: 404 });
    const account = byToken(auth);
    if (url === "/api/health") return json({ status: "ok", auth: { local: false, supabase: true } });
    if (!account) return json({ detail: "Authentication required" }, 401);
    if (!profiles.has(account.id)) profiles.set(account.id, String(account.metadata.display_name || account.email.split("@")[0]));
    const me = () => ({ user: { displayName: profiles.get(account.id), email: account.email }, workspaces: [{ id: `ws-${account.id}`, name: "Home", role: "owner" }] });
    if (url === "/api/auth/me") return json(me());
    if (url === "/api/auth/profile") {
      profiles.set(account.id, body.display_name);
      return json({ user: me().user });
    }
    const ws = `/api/workspaces/ws-${account.id}`;
    if (url === `${ws}/overview`) {
      return json({ workflows: [], agents: [], executions: [], stats: { workflowCount: 7, agentCount: 0, succeeded: 0, failed: 0, running: 0 }, system: { api: "ok", redis: true, database: "ok" } });
    }
    if (url === ws) return json({ name: "Home", settings: {} });
    if (url === `${ws}/members`) return json([]);
    return json({ detail: "Workspace not found" }, 404);
  });

  return {
    accounts,
    profiles,
    calls,
    state,
    fetchImpl,
    add(email: string, confirmed = true, name = "Ada") {
      const account = { id: `user-${accounts.size + 1}`, email, password: "correct-horse", confirmed, metadata: { display_name: name } };
      accounts.set(email, account);
      return account;
    },
    session,
  };
}

let backend: ReturnType<typeof createBackend>;
let client: SupabaseClient | null = null;

function connect() {
  client = createSupabaseClient(URL_BASE, KEY, backend.fetchImpl as unknown as typeof fetch);
  configureSupabaseForTests({ mode: "supabase", url: URL_BASE, key: KEY }, client);
  return client;
}

function mount(path = "/") {
  return render(
    <MemoryRouter initialEntries={[path]}>
      <AuthProvider>
        <App />
      </AuthProvider>
    </MemoryRouter>,
  );
}

function fill(label: string, value: string) {
  fireEvent.change(screen.getByLabelText(label), { target: { value } });
}

async function signIn(email: string, password = "correct-horse") {
  await screen.findByRole("heading", { name: "Sign in" });
  fill("Email", email);
  fill("Password", password);
  fireEvent.click(screen.getByRole("button", { name: "Sign in" }));
}

beforeEach(() => {
  localStorage.clear();
  window.history.replaceState({}, "", "/");
  backend = createBackend();
  vi.stubGlobal("fetch", backend.fetchImpl);
});

afterEach(async () => {
  cleanup();
  if (client) {
    await client.auth.stopAutoRefresh();
    client = null;
  }
  configureSupabaseForTests({ mode: "unset" }, null);
  vi.unstubAllGlobals();
  localStorage.clear();
});

test("protected routes redirect to sign in when there is no session", async () => {
  connect();
  mount("/settings");
  expect(await screen.findByRole("heading", { name: "Sign in" })).toBeTruthy();
});

test("sign in hydrates the workspace once and keeps the token out of nexus.token", async () => {
  backend.add("ada@example.com");
  const supabase = connect();
  const getSession = vi.spyOn(supabase.auth, "getSession");
  mount();
  await signIn("ada@example.com");
  expect(await screen.findByText("7")).toBeTruthy();
  expect(screen.getByText("Ada")).toBeTruthy();
  expect(backend.calls.filter((call) => call.url === "/api/auth/me")).toHaveLength(1);
  expect(getSession).not.toHaveBeenCalled();
  expect(localStorage.getItem("nexus.token")).toBeNull();
});

test("a stored session is restored after reload", async () => {
  const account = backend.add("ada@example.com");
  localStorage.setItem(STORAGE_KEY, JSON.stringify(backend.session(account)));
  connect();
  mount();
  expect(await screen.findByText("7")).toBeTruthy();
});

test("token refresh replaces the API token without reloading the workspace", async () => {
  const account = backend.add("ada@example.com");
  const initial = backend.session(account);
  localStorage.setItem(STORAGE_KEY, JSON.stringify(initial));
  const supabase = connect();
  mount();
  await screen.findByText("7");
  let refreshed = "";
  await act(async () => {
    const { data } = await supabase.auth.refreshSession();
    refreshed = data.session!.access_token;
  });
  expect(refreshed).not.toBe(initial.access_token);
  expect(screen.getByText("7")).toBeTruthy();
  expect(backend.calls.filter((call) => call.url === "/api/auth/me")).toHaveLength(1);
  await api("/api/auth/me");
  expect(backend.calls.at(-1)?.auth).toBe(`Bearer ${refreshed}`);
});

test("an expired stored session is refreshed during restoration", async () => {
  const account = backend.add("ada@example.com");
  localStorage.setItem(STORAGE_KEY, JSON.stringify({ ...backend.session(account), expires_at: Math.floor(Date.now() / 1000) - 60 }));
  connect();
  mount();
  expect(await screen.findByText("7")).toBeTruthy();
  expect(backend.calls.some((call) => call.url.includes("grant_type=refresh_token"))).toBe(true);
});

test("sign out clears the session and protects routes again", async () => {
  const account = backend.add("ada@example.com");
  localStorage.setItem(STORAGE_KEY, JSON.stringify(backend.session(account)));
  connect();
  mount();
  await screen.findByText("7");
  fireEvent.click(screen.getByRole("button", { name: "Sign out" }));
  expect(await screen.findByRole("heading", { name: "Sign in" })).toBeTruthy();
  expect(localStorage.getItem(STORAGE_KEY)).toBeNull();
  expect(localStorage.getItem("nexus.workspace")).toBeNull();
  expect(backend.calls.some((call) => call.url.includes("/logout"))).toBe(true);
});

test("sign up sends the display name and waits for email confirmation", async () => {
  connect();
  mount("/register");
  await screen.findByRole("heading", { name: "Create account" });
  fill("Display name", "Grace Hopper");
  fill("Email", "grace@example.com");
  fill("Password", "correct-horse");
  fireEvent.click(screen.getByRole("button", { name: "Create workspace" }));
  expect(await screen.findByRole("heading", { name: "Verify your email" })).toBeTruthy();
  const signup = backend.calls.find((call) => call.url.includes("/signup"))!;
  expect(signup.body.data).toEqual({ display_name: "Grace Hopper" });
  expect(new URL(signup.url).searchParams.get("redirect_to")).toContain("/auth/callback");
  expect((screen.getByLabelText("Email") as HTMLInputElement).value).toBe("grace@example.com");
  fireEvent.click(screen.getByRole("button", { name: "Resend verification" }));
  expect(await screen.findByText(/Verification email sent/)).toBeTruthy();
  expect(backend.calls.some((call) => call.url === "/api/auth/me")).toBe(false);
});

test("signing in before confirmation shows the verification page", async () => {
  backend.add("new@example.com", false);
  connect();
  mount();
  await signIn("new@example.com");
  expect(await screen.findByRole("heading", { name: "Verify your email" })).toBeTruthy();
});

test("an unconfirmed stored session cannot open the workspace", async () => {
  const account = backend.add("new@example.com", false);
  localStorage.setItem(STORAGE_KEY, JSON.stringify(backend.session(account)));
  connect();
  mount();
  expect(await screen.findByRole("heading", { name: "Verify your email" })).toBeTruthy();
  expect(backend.calls.some((call) => call.url === "/api/auth/me")).toBe(false);
});

test("the email confirmation callback signs the user in", async () => {
  backend.add("new@example.com", false, "Grace");
  localStorage.setItem(`${STORAGE_KEY}-code-verifier`, JSON.stringify("verifier"));
  window.history.replaceState({}, "", "/auth/callback?code=abc");
  connect();
  mount("/auth/callback?code=abc");
  expect(await screen.findByText("7")).toBeTruthy();
  expect(screen.getByText("Grace")).toBeTruthy();
});

test("forgot password and reset password flows", async () => {
  const account = backend.add("ada@example.com");
  connect();
  const view = mount("/forgot-password");
  await screen.findByRole("heading", { name: "Reset password" });
  fill("Email", "ada@example.com");
  fireEvent.click(screen.getByRole("button", { name: "Send reset email" }));
  expect(await screen.findByText(/reset email is on the way/)).toBeTruthy();
  const recover = backend.calls.find((call) => call.url.includes("/recover"))!;
  expect(new URL(recover.url).searchParams.get("redirect_to")).toContain("/reset-password");
  view.unmount();
  await client!.auth.stopAutoRefresh();

  window.history.replaceState({}, "", "/reset-password?code=xyz");
  connect();
  mount("/reset-password?code=xyz");
  await screen.findByRole("heading", { name: "Choose a new password" });
  fill("Password", "another-horse");
  fireEvent.click(screen.getByRole("button", { name: "Update password" }));
  expect(await screen.findByText("7")).toBeTruthy();
  expect(account.password).toBe("another-horse");
});

test("profile changes persist across a reload", async () => {
  const account = backend.add("ada@example.com");
  localStorage.setItem(STORAGE_KEY, JSON.stringify(backend.session(account)));
  connect();
  const view = mount("/settings");
  await screen.findByRole("button", { name: "Save profile" });
  fill("Display name", "Countess Ada");
  fireEvent.click(screen.getByRole("button", { name: "Save profile" }));
  expect(await screen.findByText("Profile saved")).toBeTruthy();
  expect(backend.profiles.get(account.id)).toBe("Countess Ada");
  view.unmount();
  await client!.auth.stopAutoRefresh();
  connect();
  mount("/settings");
  await waitFor(() => expect((screen.getByLabelText("Display name") as HTMLInputElement).value).toBe("Countess Ada"));
});

test("an unreachable backend is reported honestly and can be retried", async () => {
  const account = backend.add("ada@example.com");
  localStorage.setItem(STORAGE_KEY, JSON.stringify(backend.session(account)));
  backend.state.apiUp = false;
  connect();
  mount();
  expect(await screen.findByText("NEXUS backend is not connected")).toBeTruthy();
  backend.state.apiUp = true;
  fireEvent.click(screen.getByRole("button", { name: "Retry connection" }));
  expect(await screen.findByText("7")).toBeTruthy();
});

test("missing or invalid auth configuration fails closed", async () => {
  expect(readSupabaseConfig(URL_BASE, "").mode).toBe("invalid");
  expect(readSupabaseConfig(URL_BASE, "sb_secret_abc").mode).toBe("invalid");
  expect(readSupabaseConfig("http://project.supabase.co", KEY).mode).toBe("invalid");
  expect(readSupabaseConfig(URL_BASE, KEY).mode).toBe("supabase");
  configureSupabaseForTests({ mode: "unset" }, null);
  mount();
  expect(await screen.findByRole("heading", { name: "Sign-in unavailable" })).toBeTruthy();
});

test("local auth works when the backend explicitly enables it", async () => {
  configureSupabaseForTests({ mode: "unset" }, null);
  vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
    const url = String(input);
    if (url === "/api/health") return json({ auth: { local: true, supabase: false } });
    if (url === "/api/auth/login") return json({ token: "local-token", workspaceId: "ws-local" });
    if (url === "/api/auth/me") return json({ user: { displayName: "Local", email: "l@example.com" }, workspaces: [{ id: "ws-local", name: "L", role: "owner" }] });
    return json({ workflows: [], agents: [], executions: [], stats: { workflowCount: 3, agentCount: 0, succeeded: 0, failed: 0, running: 0 }, system: { api: "ok", redis: true, database: "ok" } });
  }));
  mount();
  await signIn("l@example.com");
  expect(await screen.findByText("3")).toBeTruthy();
  fireEvent.click(screen.getByRole("button", { name: "Sign out" }));
  expect(await screen.findByRole("heading", { name: "Sign in" })).toBeTruthy();
  expect(localStorage.getItem("nexus.token")).toBeNull();
});
