import { createContext, useContext, useEffect, useMemo, useState, type ReactNode } from "react";
import type { Session } from "@supabase/supabase-js";
import { api, clearSession, getToken, getWorkspaceId, setSession } from "../api";
import { supabase, supabaseConfigured } from "../lib/supabase";

type AuthState = {
  ready: boolean;
  session: Session | null;
  localToken: string | null;
  emailVerified: boolean;
  displayName: string;
  workspaceId: string | null;
  workspaceSettled: boolean;
  backendReachable: boolean | null;
  refreshBackend: () => Promise<void>;
  signOut: () => Promise<void>;
};

const AuthContext = createContext<AuthState | null>(null);

export function AuthProvider({ children }: { children: ReactNode }) {
  const [ready, setReady] = useState(!supabaseConfigured);
  const [session, setAuthSession] = useState<Session | null>(null);
  const [localToken, setLocalToken] = useState<string | null>(getToken());
  const [displayName, setDisplayName] = useState("");
  const [workspaceId, setWorkspace] = useState<string | null>(getWorkspaceId());
  const [workspaceSettled, setWorkspaceSettled] = useState(!supabaseConfigured);
  const [backendReachable, setBackendReachable] = useState<boolean | null>(null);

  async function hydrateWorkspace(accessToken: string) {
    setWorkspaceSettled(false);
    setSession(accessToken, getWorkspaceId() || "");
    try {
      const me = await api<{ user: { displayName: string }; workspaces: { id: string }[] }>("/api/auth/me");
      setDisplayName(me.user.displayName);
      const nextWorkspace = me.workspaces[0]?.id || "";
      if (nextWorkspace) {
        setSession(accessToken, nextWorkspace);
        setWorkspace(nextWorkspace);
      }
      setBackendReachable(true);
    } catch {
      setBackendReachable(false);
    } finally {
      setWorkspaceSettled(true);
    }
  }

  async function refreshBackend() {
    try {
      await api("/api/health");
      setBackendReachable(true);
    } catch {
      setBackendReachable(false);
    }
  }

  useEffect(() => {
    refreshBackend().catch(() => setBackendReachable(false));
  }, []);

  useEffect(() => {
    if (!supabase) {
      setReady(true);
      setWorkspaceSettled(true);
      return;
    }
    let active = true;
    supabase.auth.getSession().then(({ data }) => {
      if (!active) return;
      setAuthSession(data.session);
      if (data.session?.access_token) {
        hydrateWorkspace(data.session.access_token).finally(() => active && setReady(true));
      } else {
        setReady(true);
        setWorkspaceSettled(true);
      }
    });
    const { data } = supabase.auth.onAuthStateChange((_event, next) => {
      setAuthSession(next);
      if (next?.access_token) {
        hydrateWorkspace(next.access_token).catch(() => undefined);
      } else if (!getToken()) {
        clearSession();
        setDisplayName("");
        setWorkspace(null);
        setWorkspaceSettled(true);
      }
    });
    return () => {
      active = false;
      data.subscription.unsubscribe();
    };
  }, []);

  const emailVerified = Boolean(
    session?.user.email_confirmed_at || session?.user.confirmed_at || (!supabaseConfigured && localToken),
  );

  const value = useMemo<AuthState>(
    () => ({
      ready,
      session,
      localToken,
      emailVerified,
      displayName,
      workspaceId,
      workspaceSettled,
      backendReachable,
      refreshBackend,
      signOut: async () => {
        if (supabase) await supabase.auth.signOut();
        clearSession();
        setLocalToken(null);
        setAuthSession(null);
        setDisplayName("");
        setWorkspace(null);
      },
    }),
    [ready, session, localToken, emailVerified, displayName, workspaceId, workspaceSettled, backendReachable],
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
  return auth?.workspaceId || getWorkspaceId();
}

export function isSignedIn(state: AuthState) {
  if (supabaseConfigured) return Boolean(state.session);
  return Boolean(state.localToken || getToken());
}
