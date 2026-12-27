import { useMemo, useState, type FormEvent } from "react";
import { Link, useNavigate } from "react-router-dom";
import { api, setSession } from "../api";
import { supabase, supabaseConfigured } from "../lib/supabase";

type Mode = "login" | "register" | "forgot" | "reset" | "verify";

export function AuthPage({ mode }: { mode: Mode }) {
  const navigate = useNavigate();
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [displayName, setDisplayName] = useState("");
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [loading, setLoading] = useState(false);

  const title = useMemo(() => {
    if (mode === "register") return "Create account";
    if (mode === "forgot") return "Reset password";
    if (mode === "reset") return "Choose a new password";
    if (mode === "verify") return "Verify your email";
    return "Sign in";
  }, [mode]);

  async function onSubmit(event: FormEvent) {
    event.preventDefault();
    setLoading(true);
    setError("");
    setNotice("");
    try {
      if (supabaseConfigured && supabase) {
        await submitSupabase();
      } else {
        await submitLocal();
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : "Authentication failed");
    } finally {
      setLoading(false);
    }
  }

  async function submitLocal() {
    if (mode !== "login" && mode !== "register") {
      throw new Error("Password recovery requires Supabase to be configured for this preview.");
    }
    const path = mode === "login" ? "/api/auth/login" : "/api/auth/register";
    const body = mode === "login" ? { email, password } : { email, password, display_name: displayName };
    const result = await api<{ token: string; workspaceId: string }>(path, { method: "POST", body: JSON.stringify(body) });
    setSession(result.token, result.workspaceId);
    navigate("/");
  }

  async function submitSupabase() {
    if (!supabase) throw new Error("Supabase is not configured");
    const redirectTo = `${window.location.origin}/reset-password`;
    if (mode === "register") {
      const { data, error: signUpError } = await supabase.auth.signUp({
        email,
        password,
        options: { data: { display_name: displayName }, emailRedirectTo: `${window.location.origin}/login` },
      });
      if (signUpError) throw signUpError;
      if (!data.session) {
        setNotice("Account created. Check your email to verify the address before signing in.");
        navigate("/verify-email", { state: { email } });
        return;
      }
      if (!data.session.user.email_confirmed_at) {
        navigate("/verify-email", { state: { email } });
        return;
      }
      navigate("/");
      return;
    }
    if (mode === "login") {
      const { data, error: signInError } = await supabase.auth.signInWithPassword({ email, password });
      if (signInError) throw signInError;
      if (!data.session?.user.email_confirmed_at && !data.user?.email_confirmed_at) {
        navigate("/verify-email", { state: { email } });
        return;
      }
      navigate("/");
      return;
    }
    if (mode === "forgot") {
      const { error: resetError } = await supabase.auth.resetPasswordForEmail(email, { redirectTo });
      if (resetError) throw resetError;
      setNotice("If that account exists, a reset email is on the way.");
      return;
    }
    if (mode === "reset") {
      const { error: updateError } = await supabase.auth.updateUser({ password });
      if (updateError) throw updateError;
      setNotice("Password updated. You can continue to the workspace.");
      navigate("/");
      return;
    }
    if (mode === "verify") {
      const { error: resendError } = await supabase.auth.resend({ type: "signup", email });
      if (resendError) throw resendError;
      setNotice("Verification email sent. Open the link, then sign in.");
    }
  }

  return (
    <div className="auth-wrap">
      <form className="card auth-card" onSubmit={onSubmit}>
        <div className="brand-row" style={{ marginBottom: 16 }}>
          <div className="brand-mark">N</div>
          <div>
            <div className="brand">NEXUS</div>
            <div className="muted">Automation and agent orchestration</div>
          </div>
        </div>
        <h1>{title}</h1>
        {mode === "verify" && (
          <p className="muted">This account cannot open workspace data until the email address is verified.</p>
        )}
        {mode === "register" && (
          <label className="field">
            Display name
            <input value={displayName} onChange={(e) => setDisplayName(e.target.value)} required />
          </label>
        )}
        {mode !== "reset" && (
          <label className="field">
            Email
            <input type="email" value={email} onChange={(e) => setEmail(e.target.value)} required />
          </label>
        )}
        {(mode === "login" || mode === "register" || mode === "reset") && (
          <label className="field">
            Password
            <input type="password" value={password} onChange={(e) => setPassword(e.target.value)} minLength={10} required />
          </label>
        )}
        {error && <p className="error">{error}</p>}
        {notice && <p className="badge ok">{notice}</p>}
        <button className="btn primary" disabled={loading} type="submit">
          {loading ? "Working…" : mode === "login" ? "Sign in" : mode === "register" ? "Create workspace" : mode === "forgot" ? "Send reset email" : mode === "reset" ? "Update password" : "Resend verification"}
        </button>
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
      </form>
    </div>
  );
}
