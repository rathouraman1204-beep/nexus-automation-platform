import { useEffect, useState } from "react";
import { api } from "../api";
import { useWorkspaceId } from "../auth/AuthProvider";
import { EmptyState, ErrorState, LoadingState, StatusBadge } from "../components/Status";

type Approval = { id: string; action: string; status: string; payload: unknown; createdAt: string };

export function ApprovalsPage() {
  const workspaceId = useWorkspaceId();
  const [items, setItems] = useState<Approval[] | null>(null);
  const [error, setError] = useState("");

  async function load() {
    if (!workspaceId) return;
    setItems(await api<Approval[]>(`/api/workspaces/${workspaceId}/approvals`));
  }

  useEffect(() => { load().catch((err: Error) => setError(err.message)); }, [workspaceId]);

  async function decide(id: string, decision: "approved" | "rejected") {
    if (!workspaceId) return;
    await api(`/api/workspaces/${workspaceId}/approvals/${id}/${decision}`, { method: "POST" });
    await load();
  }

  if (error) return <ErrorState message={error} />;
  if (!items) return <LoadingState label="Loading approvals" />;

  return (
    <div className="grid">
      <h1>Approvals</h1>
      {items.length === 0 ? <EmptyState title="No approval requests" body="Sensitive actions and approval nodes appear here." /> : items.map((item) => (
        <div className="card" key={item.id}>
          <div className="spread">
            <strong>{item.action}</strong>
            <StatusBadge status={item.status} />
          </div>
          <pre>{JSON.stringify(item.payload, null, 2)}</pre>
          {item.status === "pending" && (
            <div className="row">
              <button className="btn primary" onClick={() => void decide(item.id, "approved")}>Approve</button>
              <button className="btn danger" onClick={() => void decide(item.id, "rejected")}>Reject</button>
            </div>
          )}
        </div>
      ))}
    </div>
  );
}
