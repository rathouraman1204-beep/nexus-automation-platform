import { useEffect, useState } from "react";
import { useParams } from "react-router-dom";
import { api } from "../api";
import { useWorkspaceId } from "../auth/AuthProvider";
import { ErrorState, LoadingState, StatusBadge } from "../components/Status";

type Detail = {
  id: string;
  status: string;
  error?: string;
  input: unknown;
  output: unknown;
  nodes: { id: string; nodeKey: string; nodeType: string; status: string; input: unknown; output: unknown; error?: string }[];
  logs: { id: string; level: string; message: string; nodeKey?: string }[];
};

export function ExecutionDetailPage() {
  const { executionId } = useParams();
  const workspaceId = useWorkspaceId();
  const [data, setData] = useState<Detail | null>(null);
  const [error, setError] = useState("");
  const [selected, setSelected] = useState<string | null>(null);

  async function load() {
    if (!workspaceId || !executionId) return;
    setData(await api<Detail>(`/api/workspaces/${workspaceId}/executions/${executionId}`));
  }

  useEffect(() => { load().catch((err: Error) => setError(err.message)); }, [workspaceId, executionId]);

  useEffect(() => {
    if (!workspaceId || !executionId || !data || !["queued", "running"].includes(data.status)) return;
    let active = true;
    const timer = setTimeout(() => {
      api<Detail>(`/api/workspaces/${workspaceId}/executions/${executionId}`)
        .then((next) => { if (active) setData(next); })
        .catch((err: Error) => { if (active) setError(err.message); });
    }, 1500);
    return () => {
      active = false;
      clearTimeout(timer);
    };
  }, [data, workspaceId, executionId]);

  async function retry() {
    if (!workspaceId || !executionId) return;
    const next = await api<{ id: string }>(`/api/workspaces/${workspaceId}/executions/${executionId}/retry`, { method: "POST" });
    window.location.href = `/executions/${next.id}`;
  }

  async function cancel() {
    if (!workspaceId || !executionId) return;
    await api(`/api/workspaces/${workspaceId}/executions/${executionId}/cancel`, { method: "POST" });
    await load();
  }

  if (error) return <ErrorState message={error} />;
  if (!data) return <LoadingState label="Loading execution" />;
  const node = data.nodes.find((item) => item.id === selected) || data.nodes[0];

  return (
    <div className="grid">
      <div className="spread">
        <div>
          <h1>Execution {data.id.slice(0, 8)}</h1>
          <StatusBadge status={data.status} />
        </div>
        <div className="row">
          <button className="btn" onClick={() => void retry()}>Retry</button>
          <button className="btn danger" onClick={() => void cancel()}>Cancel</button>
        </div>
      </div>
      {data.error && <p className="badge bad">{data.error}</p>}
      <div className="grid two">
        <div className="card">
          <h3>Nodes</h3>
          {data.nodes.map((item) => (
            <button key={item.id} className="btn" style={{ width: "100%", marginBottom: 6, textAlign: "left" }} onClick={() => setSelected(item.id)}>
              {item.nodeKey} · {item.nodeType} · {item.status}
            </button>
          ))}
        </div>
        <div className="card">
          <h3>Input / output</h3>
          {node ? (
            <>
              <p>{node.nodeKey} {node.error}</p>
              <pre>{JSON.stringify({ input: node.input, output: node.output }, null, 2)}</pre>
            </>
          ) : <p className="muted">No node runs yet.</p>}
        </div>
      </div>
      <div className="card">
        <h3>Logs</h3>
        {data.logs.map((log) => <p key={log.id}><span className="muted">{log.level}</span> {log.nodeKey} {log.message}</p>)}
      </div>
    </div>
  );
}
