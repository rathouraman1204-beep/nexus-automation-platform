import { useEffect, useState, type FormEvent } from "react";
import { Link, useNavigate } from "react-router-dom";
import { api } from "../api";
import { useWorkspaceId } from "../auth/AuthProvider";
import { EmptyState, ErrorState, LoadingState, StatusBadge } from "../components/Status";
import type { Workflow } from "../types";

export function WorkflowsPage() {
  const workspaceId = useWorkspaceId();
  const navigate = useNavigate();
  const [items, setItems] = useState<Workflow[] | null>(null);
  const [error, setError] = useState("");
  const [name, setName] = useState("Untitled workflow");
  const [prompt, setPrompt] = useState("");
  const [busy, setBusy] = useState(false);

  async function load() {
    if (!workspaceId) return;
    try {
      setItems(await api<Workflow[]>(`/api/workspaces/${workspaceId}/workflows`));
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load workflows");
    }
  }

  useEffect(() => { void load(); }, [workspaceId]);

  async function create(event: FormEvent) {
    event.preventDefault();
    if (!workspaceId) return;
    setBusy(true);
    try {
      const created = await api<Workflow>(`/api/workspaces/${workspaceId}/workflows`, { method: "POST", body: JSON.stringify({ name }) });
      navigate(`/workflows/${created.id}`);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Create failed");
    } finally {
      setBusy(false);
    }
  }

  async function generate() {
    if (!workspaceId || prompt.trim().length < 8) return;
    setBusy(true);
    try {
      const result = await api<{ workflow: Workflow }>(`/api/workspaces/${workspaceId}/workflows/generate`, {
        method: "POST",
        body: JSON.stringify({ prompt, provider: "local" }),
      });
      navigate(`/workflows/${result.workflow.id}`);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Generation failed");
    } finally {
      setBusy(false);
    }
  }

  async function importFile(file: File) {
    if (!workspaceId) return;
    try {
      const definition = JSON.parse(await file.text());
      const imported = await api<Workflow>(`/api/workspaces/${workspaceId}/workflows/import`, {
        method: "POST",
        body: JSON.stringify({ definition }),
      });
      navigate(`/workflows/${imported.id}`);
    } catch (err) {
      setError(err instanceof SyntaxError ? "This file is not valid JSON" : err instanceof Error ? err.message : "Import failed");
    }
  }

  if (error) return <ErrorState message={error} />;
  if (!items) return <LoadingState label="Loading workflows" />;

  return (
    <div className="grid">
      <div className="spread">
        <div>
          <h1>Workflows</h1>
          <p className="muted">Drafts stay unpublished until you explicitly publish them.</p>
        </div>
        <label className="btn">
          Import JSON
          <input type="file" accept="application/json" hidden onChange={(e) => e.target.files?.[0] && void importFile(e.target.files[0])} />
        </label>
      </div>
      <form className="card row" onSubmit={create}>
        <input className="search" value={name} onChange={(e) => setName(e.target.value)} />
        <button className="btn primary" disabled={busy}>Create</button>
      </form>
      <div className="card">
        <h3>Generate from language</h3>
        <p className="muted">Generated workflows are saved as drafts and are never activated automatically.</p>
        <textarea className="search" rows={3} value={prompt} onChange={(e) => setPrompt(e.target.value)} placeholder="Whenever I receive an invoice in Gmail, extract the vendor..." />
        <button className="btn" disabled={busy} onClick={() => void generate()}>Generate draft</button>
      </div>
      {items.length === 0 ? <EmptyState title="No workflows" body="Create a blank workflow or generate a draft from a description." /> : (
        <div className="card">
          <table className="table">
            <thead><tr><th>Name</th><th>Status</th><th>Updated</th></tr></thead>
            <tbody>
              {items.map((item) => (
                <tr key={item.id}>
                  <td><Link to={`/workflows/${item.id}`}>{item.name}</Link></td>
                  <td><StatusBadge status={item.status} /></td>
                  <td>{new Date(item.updatedAt).toLocaleString()}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
}
