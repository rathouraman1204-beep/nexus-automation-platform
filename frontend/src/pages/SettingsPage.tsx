import { useEffect, useState, type FormEvent } from "react";
import { api } from "../api";
import { useWorkspaceId } from "../auth/AuthProvider";
import { ErrorState, LoadingState } from "../components/Status";

export function SettingsPage({ theme, onTheme }: { theme: string; onTheme: (theme: string) => void }) {
  const workspaceId = useWorkspaceId();
  const [workspace, setWorkspace] = useState<{ name: string; settings: Record<string, unknown> } | null>(null);
  const [members, setMembers] = useState<{ email: string; role: string; displayName: string }[]>([]);
  const [email, setEmail] = useState("");
  const [error, setError] = useState("");
  const [health, setHealth] = useState<Record<string, unknown> | null>(null);
  const [profileName, setProfileName] = useState("");
  const [profileNotice, setProfileNotice] = useState("");

  useEffect(() => {
    if (!workspaceId) {
      setError("No workspace is loaded yet. If you just signed in, the API may be unavailable from this preview.");
      return;
    }
    Promise.all([
      api<{ name: string; settings: Record<string, unknown> }>(`/api/workspaces/${workspaceId}`),
      api<{ email: string; role: string; displayName: string }[]>(`/api/workspaces/${workspaceId}/members`),
      api<Record<string, unknown>>("/api/health"),
      api<{ user: { displayName: string } }>("/api/auth/me"),
    ]).then(([ws, mem, sys, me]) => {
      setWorkspace(ws);
      setMembers(mem);
      setHealth(sys);
      setProfileName(me.user.displayName);
    }).catch((err: Error) => setError(err.message));
  }, [workspaceId]);

  async function save(event: FormEvent) {
    event.preventDefault();
    if (!workspaceId || !workspace) return;
    await api(`/api/workspaces/${workspaceId}`, { method: "PATCH", body: JSON.stringify({ name: workspace.name, settings: workspace.settings }) });
  }

  async function addMember(event: FormEvent) {
    event.preventDefault();
    if (!workspaceId) return;
    await api(`/api/workspaces/${workspaceId}/members`, { method: "POST", body: JSON.stringify({ email, role: "editor" }) });
    setMembers(await api(`/api/workspaces/${workspaceId}/members`));
  }

  async function saveProfile() {
    await api("/api/auth/profile", { method: "PATCH", body: JSON.stringify({ display_name: profileName }) });
    setProfileNotice("Profile saved");
  }

  if (error) return <ErrorState message={error} />;
  if (!workspace) return <LoadingState label="Loading settings" />;

  return (
    <div className="grid two">
      <form className="card" onSubmit={save}>
        <h1>Settings</h1>
        <label className="field">Display name<input value={profileName} onChange={(e) => setProfileName(e.target.value)} /></label>
        <button className="btn" type="button" onClick={() => saveProfile()}>Save profile</button>
        {profileNotice && <p className="badge ok">{profileNotice}</p>}
        <label className="field">Workspace name<input value={workspace.name} onChange={(e) => setWorkspace({ ...workspace, name: e.target.value })} /></label>
        <label className="field">Appearance
          <select value={theme} onChange={(e) => onTheme(e.target.value)}>
            <option value="dark">Dark</option>
            <option value="light">Light</option>
          </select>
        </label>
        <label className="field">Default timeout
          <input
            type="number"
            value={Number(workspace.settings.timeoutSeconds || 300)}
            onChange={(e) => setWorkspace({ ...workspace, settings: { ...workspace.settings, timeoutSeconds: Number(e.target.value) } })}
          />
        </label>
        <button className="btn primary">Save workspace</button>
        <h3>Model providers</h3>
        <p className="muted">Grok and OpenAI-compatible keys are configured on the server or as encrypted credentials. The UI never displays stored secrets.</p>
        <h3>Security</h3>
        <p className="muted">Sessions use signed tokens. Credential tests must succeed before an integration is marked connected.</p>
        <h3>System</h3>
        <pre>{JSON.stringify(health, null, 2)}</pre>
      </form>
      <div className="card">
        <h3>Team</h3>
        {members.map((member) => <p key={member.email}>{member.displayName} · {member.email} · {member.role}</p>)}
        <form onSubmit={addMember}>
          <label className="field">Add registered user by email<input value={email} onChange={(e) => setEmail(e.target.value)} /></label>
          <button className="btn">Add member</button>
        </form>
        <h3>Notifications</h3>
        <p className="muted">Approval and failure notices are listed in Execution Center and Approvals. Email delivery is not configured in this foundation.</p>
      </div>
    </div>
  );
}
