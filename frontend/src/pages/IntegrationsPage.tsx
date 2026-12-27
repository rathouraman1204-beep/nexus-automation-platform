import { useEffect, useMemo, useState } from "react";
import { api } from "../api";
import { useWorkspaceId } from "../auth/AuthProvider";
import { EmptyState, ErrorState, LoadingState, StatusBadge } from "../components/Status";

type Integration = {
  key: string;
  name: string;
  description: string;
  documentation: string;
  authTypes: string[];
  connected: boolean;
  mockConnected?: boolean;
  actions: { key: string; name: string }[];
  triggers: { key: string; name: string }[];
  oauth?: { configured?: boolean };
};

export function IntegrationsPage() {
  const workspaceId = useWorkspaceId();
  const [items, setItems] = useState<Integration[] | null>(null);
  const [query, setQuery] = useState("");
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");

  useEffect(() => {
    if (!workspaceId) return;
    api<Integration[]>(`/api/workspaces/${workspaceId}/integrations`).then(setItems).catch((err: Error) => setError(err.message));
  }, [workspaceId]);

  const filtered = useMemo(() => (items || []).filter((item) => `${item.name} ${item.key}`.toLowerCase().includes(query.toLowerCase())), [items, query]);

  async function startOauth(key: string) {
    if (!workspaceId) return;
    try {
      const result = await api<{ authorizationUrl: string }>(`/api/workspaces/${workspaceId}/integrations/${key}/oauth/start`, { method: "POST" });
      window.location.href = result.authorizationUrl;
    } catch (err) {
      setNotice(err instanceof Error ? err.message : "OAuth is not configured");
    }
  }

  if (error) return <ErrorState message={error} />;
  if (!items) return <LoadingState label="Loading integrations" />;

  return (
    <div className="grid">
      <h1>Integration Hub</h1>
      <p className="muted">An integration is shown as connected only after a credential test succeeds.</p>
      <input className="search" placeholder="Search applications" value={query} onChange={(e) => setQuery(e.target.value)} />
      {notice && <p className="badge warn">{notice}</p>}
      {filtered.length === 0 ? <EmptyState title="No matches" body="Try a different search." /> : (
        <div className="grid two">
          {filtered.map((item) => (
            <div className="card" key={item.key}>
              <div className="spread">
                <h3>{item.name}</h3>
                <StatusBadge status={item.connected ? "connected" : item.mockConnected ? "mock connected" : "not connected"} />
              </div>
              <p>{item.description}</p>
              <p className="muted">{item.documentation}</p>
              <p>Auth: {item.authTypes.join(", ")}</p>
              <p>Actions: {item.actions.map((action) => action.name).join(", ") || "none"}</p>
              <p>Triggers: {item.triggers.map((trigger) => trigger.name).join(", ") || "none"}</p>
              {item.authTypes.includes("oauth2") && <button className="btn" onClick={() => void startOauth(item.key)}>Connect with OAuth</button>}
            </div>
          ))}
        </div>
      )}
    </div>
  );
}
