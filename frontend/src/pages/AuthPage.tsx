import { useState, type FormEvent } from "react";
import { useNavigate } from "react-router-dom";
import { api, setSession } from "../api";

export function AuthPage({ mode }: { mode: "login" | "register" }) {
  const navigate = useNavigate();
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [displayName, setDisplayName] = useState("");
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(false);

  async function onSubmit(event: FormEvent) {
    event.preventDefault();
    setLoading(true);
    setError("");
    try {
      const path = mode === "login" ? "/api/auth/login" : "/api/auth/register";
      const body = mode === "login" ? { email, password } : { email, password, display_name: displayName };
      const result = await api<{ token: string; workspaceId: string }>(path, { method: "POST", body: JSON.stringify(body) });
      setSession(result.token, result.workspaceId);
      navigate("/");
    } catch (err) {
      setError(err instanceof Error ? err.message : "Authentication failed");
    } finally {
      setLoading(false);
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
        <h1>{mode === "login" ? "Sign in" : "Create account"}</h1>
        {mode === "register" && (
          <label className="field">
            Display name
            <input value={displayName} onChange={(e) => setDisplayName(e.target.value)} required />
          </label>
        )}
        <label className="field">
          Email
          <input type="email" value={email} onChange={(e) => setEmail(e.target.value)} required />
        </label>
        <label className="field">
          Password
          <input type="password" value={password} onChange={(e) => setPassword(e.target.value)} minLength={10} required />
        </label>
        {error && <p className="badge bad">{error}</p>}
        <button className="btn primary" disabled={loading} type="submit">
          {loading ? "Working…" : mode === "login" ? "Sign in" : "Create workspace"}
        </button>
        <p className="muted">
          {mode === "login" ? (
            <>
              Need an account? <a href="/register">Register</a>
            </>
          ) : (
            <>
              Already registered? <a href="/login">Sign in</a>
            </>
          )}
        </p>
      </form>
    </div>
  );
}
