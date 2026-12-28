import { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import type { AuthChangeEvent, Session, User } from "@supabase/supabase-js";
import {
  ApiError,
  api,
  clearSession,
  getToken,
  getWorkspaceId,
  isBackendUnavailable,
  setSession,
  setSupabaseAccessToken,
  setUnauthorizedHandler,
  setWorkspaceId,
} from "../api";
import { getSupabase, getSupabaseConfig } from "../lib/supabase";

export type WorkspaceSummary = { id: string; name: string; role: string };
type Me = { user: { displayName: string; email: string }; workspaces: WorkspaceSummary[] };
export type AuthMode = "checking" | "supabase" | "local" | "unconfigured";

type AuthState = {
  mode: AuthMode;
  configError: string;
  ready: boolean;
  session: Session | null;
  localToken: string | null;
  emailVerified: boolean;
  recovering: boolean;
  displayName: string;
  email: string;
  workspaceId: string | null;
  workspaces: WorkspaceSummary[];
  workspaceSettled: boolean;
  backendReachable: boolean | null;
  accountError: string;
  refreshBackend: () => Promise<void>;
  completeLocalLogin: (token: string, workspaceId: string) => void;
  selectWorkspace: (id: string) => void;
  updateDisplayName: (name: string) => void;
  finishRecovery: () => void;
  signOut: () => Promise<void>;
};

const AuthContext = createContext<AuthState | null>(null);

export function isEmailVerified(user: User | null | undefined) {
  return Boolean(user?.email_confirmed_at);
}

function sessionDisplayName(session: Session | null) {
  const supplied = session?.user.user_metadata?.display_name;
  if (typeof supplied === "string" && supplied.trim()) return supplied.trim();
  return session?.user.email?.split("@")[0] || "";
}

function initialMode(): AuthMode {
  const config = getSupabaseConfig();
  if (config.mode === "supabase") return "supabase";
  if (config.mode === "invalid") return "unconfigured";
  return "checking";
}

export function AuthProvider({ children }: { children: ReactNode }) {
  const config = getSupabaseConfig();
  const [mode, setMode] = useState<AuthMode>(initialMode);
  const [configError, setConfigError] = useState(config.mode === "invalid" ? config.reason : "");
  const [ready, setReady] = useState(config.mode === "invalid");
  const [session, setAuthSession] = useState<Session | null>(null);
  const [localToken, setLocalToken] = useState<string | null>(config.mode === "unset" ? getToken() : null);
  const [recovering, setRecovering] = useState(false);
  const [displayName, setDisplayName] = useState("");
  const [email, setEmail] = useState("");
  const [workspaces, setWorkspaces] = useState<WorkspaceSummary[]>([]);
  const [workspaceId, setWorkspace] = useState<string | null>(null);
  const [workspaceSettled, setWorkspaceSettled] = useState(false);
  const [backendReachable, setBackendReachable] = useState<boolean | null>(null);
  const [accountError, setAccountError] = useState("");

  const generation = useRef(0);
  const activeUser = useRef<string | null>(null);
  const hydratedUser = useRef<string | null>(null);

  const resetAccount = useCallback(() => {
    generation.current += 1;
    activeUser.current = null;
    hydratedUser.current = null;
    clearSession();
    setAuthSession(null);
    setLocalToken(null);
    setRecovering(false);
    setDisplayName("");
    setEmail("");
    setWorkspaces([]);
    setWorkspace(null);
    setAccountError("");
    setWorkspaceSettled(true);
  }, []);

  const hydrate = useCallback(async () => {
    const current = ++generation.current;
    setWorkspaceSettled(false);
    setAccountError("");
    try {
      const me = await api<Me>("/api/auth/me");
      if (current !== generation.current) return;
      const stored = getWorkspaceId();
      const next = me.workspaces.find((item) => item.id === stored)?.id || me.workspaces[0]?.id || null;
      if (next) setWorkspaceId(next);
      setWorkspaces(me.workspaces);
      setWorkspace(next);
      setDisplayName(me.user.displayName);
      setEmail(me.user.email);
      setBackendReachable(true);
      if (!next) setAccountError("This account has no workspace.");
    } catch (error) {
      if (current !== generation.current) return;
      setWorkspace(null);
      setWorkspaces([]);
      if (isBackendUnavailable(error)) {
        setBackendReachable(false);
      } else {
        setBackendReachable(true);
        setAccountError(error instanceof ApiError ? error.message : "Could not load the account.");
      }
    } finally {
      if (current === generation.current) setWorkspaceSettled(true);
    }
  }, []);

  const refreshBackend = useCallback(async () => {
    await hydrate();
  }, [hydrate]);

  useEffect(() => {
    const supabase = getSupabase();
    if (!supabase) return;
    let active = true;
    const timers = new Set<ReturnType<typeof setTimeout>>();
    localStorage.removeItem("nexus.token");

    const apply = (event: AuthChangeEvent, next: Session | null) => {
      if (!active) return;
      setReady(true);
      if (!next || event === "SIGNED_OUT") {
        resetAccount();
        return;
      }
      setSupabaseAccessToken(next.access_token);
      setAuthSession(next);
      setEmail(next.user.email || "");
      if (event === "PASSWORD_RECOVERY") setRecovering(true);

      const userId = next.user.id;
      const changedUser = activeUser.current !== userId;
      if (changedUser) {
        if (activeUser.current !== null) localStorage.removeItem("nexus.workspace");
        activeUser.current = userId;
        setDisplayName(sessionDisplayName(next));
        setWorkspace(null);
        setWorkspaces([]);
      }
      if (!isEmailVerified(next.user)) {
        generation.current += 1;
        setWorkspaceSettled(true);
        return;
      }
      if (changedUser || (event === "USER_UPDATED" && !getWorkspaceId()) || (event === "SIGNED_IN" && !hydratedUser.current)) {
        hydratedUser.current = userId;
        setWorkspaceSettled(false);
        // Supabase holds its auth lock during this callback, so hydration runs afterwards.
        const timer = setTimeout(() => {
          timers.delete(timer);
          if (active && activeUser.current === userId) void hydrate();
        }, 0);
        timers.add(timer);
      }
    };

    const { data } = supabase.auth.onAuthStateChange((event, next) => apply(event, next));

    return () => {
      active = false;
      generation.current += 1;
      activeUser.current = null;
      timers.forEach(clearTimeout);
      data.subscription.unsubscribe();
    };
  }, [hydrate, resetAccount]);

  useEffect(() => {
    if (getSupabaseConfig().mode !== "unset") return;
    let active = true;
    api<{ auth?: { local?: boolean } }>("/api/health")
      .then((health) => {
        if (!active) return;
        setBackendReachable(true);
        if (health.auth?.local) {
          setMode("local");
          if (getToken()) void hydrate();
          else setWorkspaceSettled(true);
        } else {
          resetAccount();
          setMode("unconfigured");
          setConfigError("Supabase authentication is not configured for this build.");
        }
      })
      .catch(() => {
        if (!active) return;
        setBackendReachable(false);
        setMode("unconfigured");
        setConfigError("Supabase authentication is not configured for this build, and the NEXUS API is not reachable.");
      })
      .finally(() => {
        if (active) setReady(true);
      });
    return () => {
      active = false;
      generation.current += 1;
    };
  }, [hydrate, resetAccount]);

  const signOut = useCallback(async () => {
    const supabase = getSupabase();
    try {
      if (supabase) await supabase.auth.signOut({ scope: "local" });
    } finally {
      resetAccount();
    }
  }, [resetAccount]);

  useEffect(() => {
    setUnauthorizedHandler(() => {
      if (!getSupabase()) resetAccount();
    });
    return () => setUnauthorizedHandler(null);
  }, [resetAccount]);

  const completeLocalLogin = useCallback(
    (token: string, nextWorkspace: string) => {
      setSession(token, nextWorkspace);
      setLocalToken(token);
      void hydrate();
    },
    [hydrate],
  );

  const selectWorkspace = useCallback(
    (id: string) => {
      if (!workspaces.some((item) => item.id === id)) return;
      setWorkspaceId(id);
      setWorkspace(id);
    },
    [workspaces],
  );

  const finishRecovery = useCallback(() => setRecovering(false), []);

  const emailVerified = mode === "supabase" ? isEmailVerified(session?.user) : Boolean(localToken);

  const value = useMemo<AuthState>(
    () => ({
      mode,
      configError,
      ready,
      session,
      localToken,
      emailVerified,
      recovering,
      displayName,
      email,
      workspaceId,
      workspaces,
      workspaceSettled,
      backendReachable,
      accountError,
      refreshBackend,
      completeLocalLogin,
      selectWorkspace,
      updateDisplayName: setDisplayName,
      finishRecovery,
      signOut,
    }),
    [mode, configError, ready, session, localToken, emailVerified, recovering, displayName, email, workspaceId, workspaces, workspaceSettled, backendReachable, accountError, refreshBackend, completeLocalLogin, selectWorkspace, finishRecovery, signOut],
  );

  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}

export function useAuth() {
  const value = useContext(AuthContext);
  if (!value) throw new Error("AuthProvider is required");
  return value;
}

export function useOptionalAuth() {
  return useContext(AuthContext);
}

export function useWorkspaceId() {
  const auth = useOptionalAuth();
  return auth ? auth.workspaceId : getWorkspaceId();
}

export function isSignedIn(state: AuthState) {
  if (state.mode === "supabase") return Boolean(state.session);
  if (state.mode === "local") return Boolean(state.localToken);
  return false;
}
