import { useEffect, useState, type FormEvent } from "react";
import { api } from "../api";
import { useOptionalAuth, useWorkspaceId } from "../auth/AuthProvider";
import { AccountCard } from "../components/AccountCard";
import { EmptyState, ErrorState, LoadingState } from "../components/Status";

export function SettingsPage({ theme, onTheme }: { theme: string; onTheme: (theme: string) => void }) {
  const auth = useOptionalAuth();
  const workspaceId = useWorkspaceId();
  const [workspace, setWorkspace] = useState<{ name: string; settings: Record<string, unknown> } | null>(null);
  const [members, setMembers] = useState<{ email: string; role: string; displayName: string }[]>([]);
  const [email, setEmail] = useState("");
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [actionError, setActionError] = useState("");
  const [health, setHealth] = useState<Record<string, unknown> | null>(null);

  useEffect(() => {
    if (!workspaceId) return;
    Promise.all([
      api<{ name: string; settings: Record<string, unknown> }>(`/api/workspaces/${workspaceId}`),
      api<{ email: string; role: string; displayName: string }[]>(`/api/workspaces/${workspaceId}/members`),
      api<Record<string, unknown>>("/api/health"),
    ]).then(([ws, mem, sys]) => {
      setWorkspace(ws);
      setMembers(mem);
      setHealth(sys);
    }).catch((err: Error) => setError(err.message));
  }, [workspaceId]);

  async function attempt(action: () => Promise<void>, done: string) {
    setNotice("");
    setActionError("");
    try {
      await action();
      setNotice(done);
    } catch (err) {
      setActionError(err instanceof Error ? err.message : "Request failed");
    }
  }

  function save(event: FormEvent) {
    event.preventDefault();
    if (!workspaceId || !workspace) return;
    void attempt(async () => {
      await api(`/api/workspaces/${workspaceId}`, { method: "PATCH", body: JSON.stringify({ name: workspace.name, settings: workspace.settings }) });
    }, "Workspace saved");
  }

  function addMember(event: FormEvent) {
    event.preventDefault();
    if (!workspaceId) return;
    void attempt(async () => {
      await api(`/api/workspaces/${workspaceId}/members`, { method: "POST", body: JSON.stringify({ email, role: "editor" }) });
      setMembers(await api(`/api/workspaces/${workspaceId}/members`));
      setEmail("");
    }, "Member added");
  }

  const account = auth ? <AccountCard /> : null;
  const feedback = (
    <>
      {notice && <p className="badge ok" role="status">{notice}</p>}
      {actionError && <p className="error" role="alert">{actionError}</p>}
    </>
  );

  if (!workspaceId) {
    return (
      <div className="grid">
        <h1>Settings</h1>
        {account}
        <EmptyState
          title="Workspace settings unavailable"
          body={auth?.accountError || "Workspace and team settings need the NEXUS API."}
          action={auth ? <button className="btn" onClick={() => void auth.refreshBackend()}>Retry connection</button> : undefined}
        />
      </div>
    );
  }
  if (error) return <div className="grid">{account}<ErrorState message={error} /></div>;
  if (!workspace) return <LoadingState label="Loading settings" />;

  return (
    <div className="grid two">
      <div className="grid">
        {account}
        <form className="card" onSubmit={save}>
          <h1>Settings</h1>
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
          {feedback}
          <h3>Model providers</h3>
          <p className="muted">Grok and OpenAI-compatible keys are configured on the server or as encrypted credentials. The UI never displays stored secrets.</p>
          <h3>Security</h3>
          <p className="muted">Sessions use signed tokens. Credential tests must succeed before an integration is marked connected.</p>
          <h3>System</h3>
          <pre style={{ whiteSpace: "pre-wrap", overflowWrap: "anywhere" }}>{JSON.stringify(health, null, 2)}</pre>
        </form>
      </div>
      <div className="card">
        <h3>Team</h3>
        {members.map((member) => <p key={member.email}>{member.displayName} · {member.email} · {member.role}</p>)}
        <form onSubmit={addMember}>
          <label className="field">Add registered user by email<input type="email" value={email} onChange={(e) => setEmail(e.target.value)} required /></label>
          <button className="btn">Add member</button>
        </form>
        <h3>Notifications</h3>
        <p className="muted">Approval and failure notices are listed in Execution Center and Approvals. Email delivery is not configured in this foundation.</p>
      </div>
    </div>
  );
}
