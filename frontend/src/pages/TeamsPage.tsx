import { useEffect, useState, type FormEvent } from "react";
import { api } from "../api";
import { useWorkspaceId } from "../auth/AuthProvider";
import { EmptyState, ErrorState, LoadingState, StatusBadge } from "../components/Status";

const ROLES = ["supervisor", "research", "analysis", "execution", "verification"];

export function TeamsPage() {
  const workspaceId = useWorkspaceId();
  const [agents, setAgents] = useState<{ id: string; name: string }[]>([]);
  const [teams, setTeams] = useState<{ id: string; name: string; members: Record<string, string>; status: string }[] | null>(null);
  const [members, setMembers] = useState<Record<string, string>>({});
  const [name, setName] = useState("Operations team");
  const [task, setTask] = useState("Prepare a short operations brief");
  const [result, setResult] = useState("");
  const [error, setError] = useState("");
  const [actionError, setActionError] = useState("");

  async function load() {
    if (!workspaceId) return;
    setAgents(await api(`/api/workspaces/${workspaceId}/agents`));
    setTeams(await api(`/api/workspaces/${workspaceId}/teams`));
  }

  useEffect(() => { load().catch((err: Error) => setError(err.message)); }, [workspaceId]);

  async function createDefaults() {
    if (!workspaceId) return;
    const next: Record<string, string> = {};
    for (const role of ROLES) {
      const created = await api<{ id: string }>(`/api/workspaces/${workspaceId}/agents`, {
        method: "POST",
        body: JSON.stringify({ name: `${role} agent`, instructions: `You are the ${role} agent.`, provider: "local", model: "local" }),
      });
      next[role] = created.id;
    }
    setMembers(next);
    await load();
  }

  async function createTeam(event: FormEvent) {
    event.preventDefault();
    if (!workspaceId) return;
    setActionError("");
    try {
      const assigned = Object.fromEntries(Object.entries(members).filter(([, id]) => id));
      await api(`/api/workspaces/${workspaceId}/teams`, { method: "POST", body: JSON.stringify({ name, members: assigned }) });
      await load();
    } catch (err) {
      setActionError(err instanceof Error ? err.message : "Team could not be created");
    }
  }

  async function run(teamId: string) {
    if (!workspaceId) return;
    setActionError("");
    try {
      const execution = await api<{ status: string; output: unknown; error?: string }>(`/api/workspaces/${workspaceId}/teams/${teamId}/run`, {
        method: "POST",
        body: JSON.stringify({ message: task }),
      });
      setResult(JSON.stringify(execution, null, 2));
    } catch (err) {
      setActionError(err instanceof Error ? err.message : "Team run failed");
    }
  }

  if (error) return <ErrorState message={error} />;
  if (!teams) return <LoadingState label="Loading teams" />;

  return (
    <div className="grid">
      <h1>Multi-agent teams</h1>
      <p className="muted">Teams use supervisor, research, analysis, execution, and verification roles with hop limits.</p>
      <div className="card">
        <button className="btn" onClick={() => void createDefaults()}>Create default role agents</button>
        <form onSubmit={createTeam}>
          <label className="field">Team name<input value={name} onChange={(e) => setName(e.target.value)} /></label>
          {ROLES.map((role) => (
            <label className="field" key={role}>{role}
              <select value={members[role] || ""} onChange={(e) => setMembers({ ...members, [role]: e.target.value })}>
                <option value="">Select agent</option>
                {agents.map((agent) => <option key={agent.id} value={agent.id}>{agent.name}</option>)}
              </select>
            </label>
          ))}
          {actionError && <p className="badge bad" role="alert">{actionError}</p>}
          <button className="btn primary">Create team</button>
        </form>
      </div>
      <label className="field">Task<input value={task} onChange={(e) => setTask(e.target.value)} /></label>
      {teams.length === 0 ? <EmptyState title="No teams" body="Create the five role agents, then assemble a team." /> : teams.map((team) => (
        <div className="card spread" key={team.id}>
          <div><strong>{team.name}</strong> <StatusBadge status={team.status} /></div>
          <button className="btn" onClick={() => void run(team.id)}>Run team</button>
        </div>
      ))}
      {result && <pre className="card">{result}</pre>}
    </div>
  );
}
