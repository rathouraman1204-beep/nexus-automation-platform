import { useState, type FormEvent, type ReactNode } from "react";
import { Link, Navigate, useLocation, useNavigate } from "react-router-dom";
import { api, setSession } from "../api";
import { isEmailVerified, isSignedIn, useOptionalAuth } from "../auth/AuthProvider";
import { LoadingState } from "../components/Status";
import { getSupabase } from "../lib/supabase";

type Mode = "login" | "register" | "forgot" | "reset" | "verify";

const titles: Record<Mode, string> = {
  login: "Sign in",
  register: "Create account",
  forgot: "Reset password",
  reset: "Choose a new password",
  verify: "Verify your email",
};

const actions: Record<Mode, string> = {
  login: "Sign in",
  register: "Create workspace",
  forgot: "Send reset email",
  reset: "Update password",
  verify: "Resend verification",
};

function errorCode(error: unknown) {
  return (error as { code?: string } | null)?.code || "";
}

function message(error: unknown) {
  if (errorCode(error) === "over_email_send_rate_limit") return "Too many emails were sent. Wait a while and try again.";
  return error instanceof Error ? error.message : "Authentication failed";
}

export function AuthCard({ children, onSubmit }: { children: ReactNode; onSubmit?: (event: FormEvent) => void }) {
  return (
    <div className="auth-wrap">
      <form className="card auth-card" onSubmit={onSubmit ?? ((event) => event.preventDefault())}>
        <div className="brand-row" style={{ marginBottom: 16 }}>
          <div className="brand-mark">N</div>
          <div>
            <div className="brand">NEXUS</div>
            <div className="muted">Automation and agent orchestration</div>
          </div>
        </div>
        {children}
      </form>
    </div>
  );
}

export function AuthCallbackPage() {
  const auth = useOptionalAuth();
  const location = useLocation();
  const failure = new URLSearchParams(location.search).get("error_description") || new URLSearchParams(location.hash.replace(/^#/, "")).get("error_description");
  if (failure) {
    return (
      <AuthCard>
        <h1>Link could not be used</h1>
        <p className="error" role="alert">{failure}</p>
        <Link to="/login">Back to sign in</Link>
      </AuthCard>
    );
  }
  if (auth && !auth.ready) return <LoadingState label="Confirming your email" />;
  if (auth && isSignedIn(auth)) return <Navigate to={auth.recovering ? "/reset-password" : "/"} replace />;
  return <Navigate to="/login" replace state={{ notice: "If you opened the confirmation link, your email is confirmed. Sign in to continue." }} />;
}

export function AuthPage({ mode }: { mode: Mode }) {
  const navigate = useNavigate();
  const location = useLocation();
  const auth = useOptionalAuth();
  const routeState = (location.state || {}) as { email?: string; notice?: string; from?: string };
  const [email, setEmail] = useState(routeState.email || auth?.email || "");
  const [password, setPassword] = useState("");
  const [displayName, setDisplayName] = useState("");
  const [error, setError] = useState("");
  const [notice, setNotice] = useState(routeState.notice || "");
  const [loading, setLoading] = useState(false);

  if (auth && !auth.ready) return <LoadingState label="Restoring session" />;
  if (auth?.mode === "unconfigured") {
    return (
      <AuthCard>
        <h1>Sign-in unavailable</h1>
        <p className="error" role="alert">{auth.configError}</p>
      </AuthCard>
    );
  }
  if (auth && (mode === "login" || mode === "register") && isSignedIn(auth) && auth.emailVerified) {
    return <Navigate to={auth.recovering ? "/reset-password" : routeState.from || "/"} replace />;
  }
  if (auth && mode === "verify" && isSignedIn(auth) && auth.emailVerified) return <Navigate to="/" replace />;

  async function onSubmit(event: FormEvent) {
    event.preventDefault();
    setLoading(true);
    setError("");
    setNotice("");
    try {
      if (getSupabase()) await submitSupabase();
      else await submitLocal();
    } catch (err) {
      setError(message(err));
    } finally {
      setLoading(false);
    }
  }

  async function submitLocal() {
    if (mode !== "login" && mode !== "register") {
      throw new Error("Password recovery requires Supabase to be configured.");
    }
    const path = mode === "login" ? "/api/auth/login" : "/api/auth/register";
    const body = mode === "login" ? { email, password } : { email, password, display_name: displayName };
    const result = await api<{ token: string; workspaceId: string }>(path, { method: "POST", body: JSON.stringify(body) });
    if (auth) auth.completeLocalLogin(result.token, result.workspaceId);
    else setSession(result.token, result.workspaceId);
    navigate(routeState.from || "/", { replace: true });
  }

  function toVerify() {
    navigate("/verify-email", { state: { email, notice: `We sent a confirmation link to ${email}.` } });
  }

  async function submitSupabase() {
    const supabase = getSupabase();
    if (!supabase) throw new Error("Supabase is not configured");
    const origin = window.location.origin;
    if (mode === "register") {
      const name = displayName.trim();
      if (!name) throw new Error("Display name is required");
      const { data, error: signUpError } = await supabase.auth.signUp({
        email,
        password,
        options: { data: { display_name: name }, emailRedirectTo: `${origin}/auth/callback` },
      });
      if (signUpError) throw signUpError;
      if (!data.session || !isEmailVerified(data.session.user)) return toVerify();
      navigate("/", { replace: true });
      return;
    }
    if (mode === "login") {
      const { data, error: signInError } = await supabase.auth.signInWithPassword({ email, password });
      if (signInError) {
        if (errorCode(signInError) === "email_not_confirmed") {
          navigate("/verify-email", { state: { email, notice: "Your email address is not verified yet." } });
          return;
        }
        throw signInError;
      }
      if (!isEmailVerified(data.session?.user)) return toVerify();
      navigate(routeState.from || "/", { replace: true });
      return;
    }
    if (mode === "forgot") {
      const { error: resetError } = await supabase.auth.resetPasswordForEmail(email, { redirectTo: `${origin}/reset-password` });
      if (resetError) throw resetError;
      setNotice("If that account exists, a reset email is on the way.");
      return;
    }
    if (mode === "reset") {
      if (auth && !auth.session) throw new Error("This reset link is invalid or expired. Request a new one.");
      const { error: updateError } = await supabase.auth.updateUser({ password });
      if (updateError) throw updateError;
      auth?.finishRecovery();
      navigate("/", { replace: true });
      return;
    }
    const { error: resendError } = await supabase.auth.resend({ type: "signup", email, options: { emailRedirectTo: `${origin}/auth/callback` } });
    if (resendError) throw resendError;
    setNotice("Verification email sent. Open the link, then sign in.");
  }

  return (
    <AuthCard onSubmit={onSubmit}>
      <h1>{titles[mode]}</h1>
      {mode === "verify" && (
        <p className="muted">This account cannot open workspace data until the email address is verified.</p>
      )}
      {mode === "register" && (
        <label className="field">
          Display name
          <input value={displayName} onChange={(e) => setDisplayName(e.target.value)} maxLength={200} autoComplete="name" required />
        </label>
      )}
      {mode !== "reset" && (
        <label className="field">
          Email
          <input type="email" value={email} onChange={(e) => setEmail(e.target.value)} autoComplete="email" required />
        </label>
      )}
      {(mode === "login" || mode === "register" || mode === "reset") && (
        <label className="field">
          Password
          <input
            type="password"
            value={password}
            onChange={(e) => setPassword(e.target.value)}
            minLength={10}
            autoComplete={mode === "login" ? "current-password" : "new-password"}
            required
          />
        </label>
      )}
      {error && <p className="error" role="alert">{error}</p>}
      {notice && <p className="badge ok" role="status">{notice}</p>}
      <button className="btn primary" disabled={loading} type="submit">{loading ? "Working…" : actions[mode]}</button>
      <p className="muted">
        {mode === "login" ? (
          <>
            Need an account? <Link to="/register">Register</Link>
            {" · "}
            <Link to="/forgot-password">Forgot password</Link>
          </>
        ) : (
          <>
            Already registered? <Link to="/login">Sign in</Link>
          </>
        )}
      </p>
      {mode === "verify" && auth?.session && (
        <button className="btn" type="button" onClick={() => void auth.signOut().then(() => navigate("/login"))}>Sign out</button>
      )}
    </AuthCard>
  );
}
