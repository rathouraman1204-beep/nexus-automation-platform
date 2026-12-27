import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { api } from "../api";
import { useWorkspaceId } from "../auth/AuthProvider";
import { EmptyState, ErrorState, LoadingState, StatusBadge } from "../components/Status";

type Overview = {
  workflows: { id: string; name: string; status: string }[];
  agents: { id: string; name: string; status: string; model: string }[];
  executions: { id: string; status: string; triggerType: string; createdAt: string }[];
  stats: { workflowCount: number; agentCount: number; succeeded: number; failed: number; running: number };
  system: { api: string; redis: boolean; database: string };
};

export function OverviewPage() {
  const [data, setData] = useState<Overview | null>(null);
  const [error, setError] = useState("");
  const workspaceId = useWorkspaceId();

  useEffect(() => {
    if (!workspaceId) {
      setError("No workspace is loaded yet. If you just signed in, the API may be unavailable from this preview.");
      return;
    }
    setError("");
    api<Overview>(`/api/workspaces/${workspaceId}/overview`)
      .then(setData)
      .catch((err: Error) => setError(err.message));
  }, [workspaceId]);

  if (error) return <ErrorState message={error} />;
  if (!data) return <LoadingState label="Loading workspace" />;

  return (
    <div className="grid">
      <div className="spread">
        <div>
          <h1>Workspace</h1>
          <p className="muted">Live counts from this workspace. Nothing here is sample data.</p>
        </div>
        <div className="row">
          <Link className="btn primary" to="/workflows">New workflow</Link>
          <Link className="btn" to="/agents">Create agent</Link>
        </div>
      </div>
      <div className="grid stats">
        <div className="card"><div className="muted">Workflows</div><h2>{data.stats.workflowCount}</h2></div>
        <div className="card"><div className="muted">Agents</div><h2>{data.stats.agentCount}</h2></div>
        <div className="card"><div className="muted">Succeeded</div><h2>{data.stats.succeeded}</h2></div>
        <div className="card"><div className="muted">Failed / running</div><h2>{data.stats.failed} / {data.stats.running}</h2></div>
      </div>
      <div className="grid two">
        <div className="card">
          <h3>Recent workflows</h3>
          {data.workflows.length === 0 ? <EmptyState title="No workflows yet" body="Create a workflow to start automating." /> : (
            <table className="table">
              <tbody>
                {data.workflows.map((item) => (
                  <tr key={item.id}><td><Link to={`/workflows/${item.id}`}>{item.name}</Link></td><td><StatusBadge status={item.status} /></td></tr>
                ))}
              </tbody>
            </table>
          )}
        </div>
        <div className="card">
          <h3>System status</h3>
          <p>API: {data.system.api}</p>
          <p>Database: {data.system.database}</p>
          <p>Redis: {data.system.redis ? "reachable" : "unavailable, inline execution fallback"}</p>
          <h3>Active agents</h3>
          {data.agents.length === 0 ? <p className="muted">No active agents.</p> : data.agents.map((agent) => <p key={agent.id}><Link to={`/agents/${agent.id}`}>{agent.name}</Link> · {agent.model}</p>)}
        </div>
      </div>
      <div className="card">
        <h3>Recent executions</h3>
        {data.executions.length === 0 ? <EmptyState title="No executions" body="Run a workflow to populate execution history." /> : (
          <table className="table">
            <thead><tr><th>ID</th><th>Trigger</th><th>Status</th><th>Created</th></tr></thead>
            <tbody>
              {data.executions.map((item) => (
                <tr key={item.id}>
                  <td><Link to={`/executions/${item.id}`}>{item.id.slice(0, 8)}</Link></td>
                  <td>{item.triggerType}</td>
                  <td><StatusBadge status={item.status} /></td>
                  <td>{new Date(item.createdAt).toLocaleString()}</td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </div>
    </div>
  );
}
