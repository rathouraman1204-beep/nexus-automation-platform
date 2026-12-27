import { useEffect, useState, type FormEvent } from "react";
import { Link } from "react-router-dom";
import { api } from "../api";
import { useWorkspaceId } from "../auth/AuthProvider";
import { EmptyState, ErrorState, LoadingState, StatusBadge } from "../components/Status";

type Agent = { id: string; name: string; status: string; model: string; provider: string; description: string };

export function AgentsPage() {
  const workspaceId = useWorkspaceId();
  const [items, setItems] = useState<Agent[] | null>(null);
  const [error, setError] = useState("");
  const [name, setName] = useState("Research assistant");
  const [instructions, setInstructions] = useState("Answer using the available tools. Ask for approval before sensitive actions.");

  async function load() {
    if (!workspaceId) return;
    setItems(await api<Agent[]>(`/api/workspaces/${workspaceId}/agents`));
  }

  useEffect(() => { load().catch((err: Error) => setError(err.message)); }, [workspaceId]);

  async function create(event: FormEvent) {
    event.preventDefault();
    if (!workspaceId) return;
    await api(`/api/workspaces/${workspaceId}/agents`, {
      method: "POST",
      body: JSON.stringify({ name, instructions, provider: "local", model: "local", tools: ["memory_read", "memory_write", "http_request"] }),
    });
    await load();
  }

  if (error) return <ErrorState message={error} />;
  if (!items) return <LoadingState label="Loading agents" />;

  return (
    <div className="grid">
      <h1>Agent Studio</h1>
      <form className="card" onSubmit={create}>
        <label className="field">Name<input value={name} onChange={(e) => setName(e.target.value)} /></label>
        <label className="field">Instructions<textarea rows={4} value={instructions} onChange={(e) => setInstructions(e.target.value)} /></label>
        <button className="btn primary">Create agent</button>
      </form>
      {items.length === 0 ? <EmptyState title="No agents" body="Create an agent to test the runtime." /> : (
        <div className="card">
          <table className="table">
            <thead><tr><th>Name</th><th>Provider</th><th>Status</th></tr></thead>
            <tbody>
              {items.map((item) => (
                <tr key={item.id}>
                  <td><Link to={`/agents/${item.id}`}>{item.name}</Link></td>
                  <td>{item.provider} / {item.model}</td>
                  <td><StatusBadge status={item.status} /></td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
}
