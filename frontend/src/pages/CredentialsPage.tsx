import { useEffect, useState, type FormEvent } from "react";
import { api } from "../api";
import { useWorkspaceId } from "../auth/AuthProvider";
import { EmptyState, ErrorState, LoadingState, StatusBadge } from "../components/Status";

type Credential = { id: string; name: string; integrationKey: string; authType: string; status: string; metadata: Record<string, unknown> };

export function CredentialsPage() {
  const workspaceId = useWorkspaceId();
  const [items, setItems] = useState<Credential[] | null>(null);
  const [error, setError] = useState("");
  const [name, setName] = useState("Telegram bot");
  const [integration, setIntegration] = useState("telegram");
  const [secret, setSecret] = useState("");
  const [notice, setNotice] = useState("");
  const [mockAvailable, setMockAvailable] = useState(false);
  const [useMock, setUseMock] = useState(false);

  async function load() {
    if (!workspaceId) return;
    setItems(await api<Credential[]>(`/api/workspaces/${workspaceId}/credentials`));
  }

  useEffect(() => { load().catch((err: Error) => setError(err.message)); }, [workspaceId]);
  useEffect(() => {
    api<{ mockIntegrations: boolean }>("/api/health").then((health) => {
      setMockAvailable(Boolean(health.mockIntegrations));
      setUseMock(Boolean(health.mockIntegrations));
    }).catch(() => undefined);
  }, []);

  async function create(event: FormEvent) {
    event.preventDefault();
    if (!workspaceId) return;
    const payload: Record<string, unknown> = integration === "telegram" ? { bot_token: secret } : integration === "rest" ? { base_url: secret, test_url: secret } : { token: secret, api_key: secret, access_token: secret };
    if (useMock) {
      payload.mock = true;
      payload.mock_provider = integration;
      if (integration === "google_sheets") payload.spreadsheet_id = "sheet-1";
      if (integration === "rest") {
        payload.base_url = "http://127.0.0.1:8099/generic";
        payload.test_url = "http://127.0.0.1:8099/generic/health";
      }
    }
    await api(`/api/workspaces/${workspaceId}/credentials`, {
      method: "POST",
      body: JSON.stringify({ name, integration_key: integration, auth_type: "api_key", payload }),
    });
    setSecret("");
    await load();
  }

  async function test(id: string) {
    if (!workspaceId) return;
    const result = await api<{ ok: boolean; status: string; error?: string }>(`/api/workspaces/${workspaceId}/credentials/${id}/test`, { method: "POST" });
    setNotice(result.ok ? "Connection test succeeded" : result.error || "Connection test failed");
    await load();
  }

  async function remove(id: string) {
    if (!workspaceId) return;
    await api(`/api/workspaces/${workspaceId}/credentials/${id}`, { method: "DELETE" });
    await load();
  }

  if (error) return <ErrorState message={error} />;
  if (!items) return <LoadingState label="Loading credentials" />;

  return (
    <div className="grid">
      <h1>Credential Manager</h1>
      <p className="muted">Secrets are encrypted at rest and never shown again after save.</p>
      <form className="card" onSubmit={create}>
        <label className="field">Name<input value={name} onChange={(e) => setName(e.target.value)} /></label>
        <label className="field">Integration
          <select value={integration} onChange={(e) => setIntegration(e.target.value)}>
            {["telegram", "github", "slack", "discord", "notion", "rest", "gmail", "google_drive", "google_sheets"].map((key) => <option key={key}>{key}</option>)}
          </select>
        </label>
        <label className="field">Token or base URL<input type="password" value={secret} onChange={(e) => setSecret(e.target.value)} required /></label>
        {mockAvailable && (
          <label className="row" style={{ marginBottom: 12 }}>
            <input type="checkbox" checked={useMock} onChange={(e) => setUseMock(e.target.checked)} />
            Use the local mock integration server. A successful mock test is not a live vendor connection.
          </label>
        )}
        <button className="btn primary">Store encrypted credential</button>
      </form>
      {notice && <p className="badge">{notice}</p>}
      {items.length === 0 ? <EmptyState title="No credentials" body="Add a token, then run a connection test." /> : (
        <div className="card table-wrap">
          <table className="table">
            <thead><tr><th>Name</th><th>Integration</th><th>Status</th><th></th></tr></thead>
            <tbody>
              {items.map((item) => (
                <tr key={item.id}>
                  <td>{item.name}</td>
                  <td>{item.integrationKey}</td>
                  <td><StatusBadge status={item.status} />{item.metadata?.mock ? <span className="badge warn"> mock</span> : null}</td>
                  <td className="row">
                    <button className="btn" onClick={() => void test(item.id)}>Test</button>
                    <button className="btn danger" onClick={() => void remove(item.id)}>Delete</button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
}
