import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { api } from "../api";
import { useWorkspaceId } from "../auth/AuthProvider";
import { EmptyState, ErrorState, LoadingState, StatusBadge } from "../components/Status";

type Execution = { id: string; workflowName: string; status: string; triggerType: string; durationSeconds: number | null; createdAt: string };

function formatCreated(value: string) {
  return new Date(value).toLocaleString();
}

export function ExecutionsPage() {
  const workspaceId = useWorkspaceId();
  const [items, setItems] = useState<Execution[] | null>(null);
  const [status, setStatus] = useState("");
  const [q, setQ] = useState("");
  const [error, setError] = useState("");

  async function load() {
    if (!workspaceId) return;
    const params = new URLSearchParams();
    if (status) params.set("status", status);
    if (q) params.set("q", q);
    setItems(await api<Execution[]>(`/api/workspaces/${workspaceId}/executions?${params}`));
  }

  useEffect(() => { load().catch((err: Error) => setError(err.message)); }, [workspaceId, status]);

  if (error) return <ErrorState message={error} />;
  if (!items) return <LoadingState label="Loading executions" />;

  return (
    <div className="grid">
      <h1>Execution Center</h1>
      <div className="row">
        <input className="search" placeholder="Search" value={q} onChange={(e) => setQ(e.target.value)} />
        <select value={status} onChange={(e) => setStatus(e.target.value)}>
          <option value="">All statuses</option>
          {["queued", "running", "waiting", "succeeded", "failed", "cancelled"].map((item) => <option key={item}>{item}</option>)}
        </select>
        <button className="btn" onClick={() => void load()}>Filter</button>
      </div>
      {items.length === 0 ? <EmptyState title="No executions" body="Run a workflow to see history here." /> : (
        <>
          <div className="execution-cards">
            {items.map((item) => (
              <Link className="card execution-card" key={item.id} to={`/executions/${item.id}`}>
                <div className="spread">
                  <strong>{item.workflowName || item.id.slice(0, 8)}</strong>
                  <StatusBadge status={item.status} />
                </div>
                <p className="muted">{item.triggerType} · {item.durationSeconds == null ? "—" : `${item.durationSeconds.toFixed(2)}s`}</p>
                <p>Created {formatCreated(item.createdAt)}</p>
              </Link>
            ))}
          </div>
          <div className="card table-wrap execution-table">
            <table className="table">
              <thead><tr><th>Workflow</th><th>Trigger</th><th>Status</th><th>Duration</th><th>Created</th></tr></thead>
              <tbody>
                {items.map((item) => (
                  <tr key={item.id}>
                    <td><Link to={`/executions/${item.id}`}>{item.workflowName || item.id.slice(0, 8)}</Link></td>
                    <td>{item.triggerType}</td>
                    <td><StatusBadge status={item.status} /></td>
                    <td>{item.durationSeconds == null ? "—" : `${item.durationSeconds.toFixed(2)}s`}</td>
                    <td>{formatCreated(item.createdAt)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </>
      )}
    </div>
  );
}
