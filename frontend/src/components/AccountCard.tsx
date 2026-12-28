import { useState, type FormEvent } from "react";
import { api } from "../api";
import { useAuth } from "../auth/AuthProvider";
import { getSupabase } from "../lib/supabase";

export function AccountCard() {
  const auth = useAuth();
  const supabase = getSupabase();
  const [name, setName] = useState(auth.displayName);
  const [password, setPassword] = useState("");
  const [busy, setBusy] = useState(false);
  const [status, setStatus] = useState<{ ok: boolean; text: string } | null>(null);


  async function run(action: () => Promise<string>) {
    setBusy(true);
    setStatus(null);
    try {
      setStatus({ ok: true, text: await action() });
    } catch (error) {
      setStatus({ ok: false, text: error instanceof Error ? error.message : "Could not save changes" });
    } finally {
      setBusy(false);
    }
  }

  function saveProfile(event: FormEvent) {
    event.preventDefault();
    const displayName = name.trim();
    void run(async () => {
      if (!displayName) throw new Error("Display name is required");
      if (auth.backendReachable) {
        const saved = await api<{ user: { displayName: string } }>("/api/auth/profile", {
          method: "PATCH",
          body: JSON.stringify({ display_name: displayName }),
        });
        auth.updateDisplayName(saved.user.displayName);
        if (supabase) await supabase.auth.updateUser({ data: { display_name: saved.user.displayName } });
        return "Profile saved";
      }
      if (!supabase) throw new Error("The NEXUS API is not reachable.");
      const { error } = await supabase.auth.updateUser({ data: { display_name: displayName } });
      if (error) throw error;
      auth.updateDisplayName(displayName);
      return "Saved to your sign-in account. Save again after the backend is connected to update an existing NEXUS profile.";
    });
  }

  function changePassword(event: FormEvent) {
    event.preventDefault();
    void run(async () => {
      if (!supabase) throw new Error("Password changes require Supabase.");
      const { error } = await supabase.auth.updateUser({ password });
      if (error) throw error;
      setPassword("");
      return "Password updated";
    });
  }

  return (
    <div className="card">
      <h3>Account</h3>
      <p className="muted">{auth.email}{supabase && auth.emailVerified ? " · email verified" : ""}</p>
      <form onSubmit={saveProfile}>
        <label className="field">Display name<input value={name} onChange={(e) => setName(e.target.value)} maxLength={200} required /></label>
        <button className="btn" type="submit" disabled={busy}>Save profile</button>
      </form>
      {supabase && (
        <form onSubmit={changePassword} style={{ marginTop: 16 }}>
          <label className="field">New password<input type="password" value={password} onChange={(e) => setPassword(e.target.value)} minLength={10} autoComplete="new-password" required /></label>
          <button className="btn" type="submit" disabled={busy}>Change password</button>
        </form>
      )}
      {status && <p className={status.ok ? "badge ok" : "error"} role={status.ok ? "status" : "alert"}>{status.text}</p>}
    </div>
  );
}
