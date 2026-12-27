import { useCallback, useEffect, useMemo, useState } from "react";
import { useNavigate, useParams } from "react-router-dom";
import {
  Background,
  Controls,
  MiniMap,
  ReactFlow,
  addEdge,
  useEdgesState,
  useNodesState,
  type Connection,
  type Edge,
  type Node,
} from "@xyflow/react";
import Editor from "@monaco-editor/react";
import { api } from "../api";
import { useWorkspaceId } from "../auth/AuthProvider";
import { ErrorState, LoadingState } from "../components/Status";
import { NexusNode } from "../studio/NexusNode";
import { useStudio } from "../studio/store";
import type { NodeCatalogItem, Workflow, WorkflowDefinition } from "../types";

const nodeTypes = { nexus: NexusNode };

function toFlow(definition: WorkflowDefinition, catalog: NodeCatalogItem[]): { nodes: Node[]; edges: Edge[] } {
  const byType = Object.fromEntries(catalog.map((item) => [item.type, item]));
  return {
    nodes: definition.nodes.map((node) => ({
      id: node.id,
      type: "nexus",
      position: node.position,
      data: {
        label: node.name,
        type: node.type,
        category: byType[node.type]?.category || "node",
        outputs: byType[node.type]?.outputs || ["main"],
      },
    })),
    edges: definition.connections.map((connection) => ({
      id: connection.id,
      source: connection.source,
      target: connection.target,
      sourceHandle: connection.sourceHandle || "main",
      targetHandle: connection.targetHandle || "main",
    })),
  };
}

export function StudioPage() {
  const { workflowId } = useParams();
  const workspaceId = useWorkspaceId();
  const navigate = useNavigate();
  const { definition, setDefinition, selectedIds, select, undo, redo, copy, paste } = useStudio();
  const [catalog, setCatalog] = useState<NodeCatalogItem[]>([]);
  const [workflow, setWorkflow] = useState<Workflow | null>(null);
  const [query, setQuery] = useState("");
  const [error, setError] = useState("");
  const [actionError, setActionError] = useState("");
  const [message, setMessage] = useState("");
  const [busy, setBusy] = useState(false);
  const [prompt, setPrompt] = useState("");
  const [nodes, setNodes, onNodesChange] = useNodesState<Node>([]);
  const [edges, setEdges, onEdgesChange] = useEdgesState<Edge>([]);

  const selected = definition?.nodes.find((node) => node.id === selectedIds[0]);
  const selectedSpec = catalog.find((item) => item.type === selected?.type);

  useEffect(() => {
    api<NodeCatalogItem[]>("/api/nodes").then(setCatalog).catch((err: Error) => setError(err.message));
  }, []);

  useEffect(() => {
    if (!workspaceId || !workflowId) return;
    api<Workflow>(`/api/workspaces/${workspaceId}/workflows/${workflowId}`)
      .then((item) => {
        setWorkflow(item);
        if (item.definition) setDefinition(item.definition, false);
      })
      .catch((err: Error) => setError(err.message));
  }, [workspaceId, workflowId, setDefinition]);

  useEffect(() => {
    if (!definition) return;
    const flow = toFlow(definition, catalog);
    setNodes(flow.nodes);
    setEdges(flow.edges);
  }, [definition, catalog, setNodes, setEdges]);

  useEffect(() => {
    function onKey(event: KeyboardEvent) {
      if ((event.metaKey || event.ctrlKey) && event.key === "z") { event.preventDefault(); undo(); }
      if ((event.metaKey || event.ctrlKey) && event.key === "y") { event.preventDefault(); redo(); }
      if ((event.metaKey || event.ctrlKey) && event.key === "c") copy();
      if ((event.metaKey || event.ctrlKey) && event.key === "v") paste();
    }
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [undo, redo, copy, paste]);

  const onConnect = useCallback((connection: Connection) => {
    if (!definition) return;
    setEdges((current) => addEdge(connection, current));
    setDefinition({
      ...definition,
      connections: [
        ...definition.connections,
        {
          id: crypto.randomUUID(),
          source: connection.source!,
          target: connection.target!,
          sourceHandle: connection.sourceHandle || "main",
          targetHandle: connection.targetHandle || "main",
        },
      ],
    });
  }, [definition, setDefinition, setEdges]);

  function persistPositions(nextNodes: Node[]) {
    if (!definition) return;
    setDefinition({
      ...definition,
      nodes: definition.nodes.map((node) => {
        const match = nextNodes.find((item) => item.id === node.id);
        return match ? { ...node, position: match.position } : node;
      }),
    }, false);
  }

  function addNode(spec: NodeCatalogItem) {
    if (!definition) return;
    const id = `${spec.type.split(".")[1]}-${Math.random().toString(36).slice(2, 6)}`;
    const column = definition.nodes.length;
    setDefinition({
      ...definition,
      nodes: [...definition.nodes, { id, type: spec.type, name: spec.name, position: { x: 80 + column * 240, y: 160 }, parameters: {} }],
    });
  }

  function updateSelected(patch: Partial<WorkflowDefinition["nodes"][number]>) {
    if (!definition || !selected) return;
    setDefinition({
      ...definition,
      nodes: definition.nodes.map((node) => (node.id === selected.id ? { ...node, ...patch } : node)),
    });
  }

  async function save() {
    if (!workspaceId || !workflowId || !definition) return;
    setBusy(true);
    setActionError("");
    try {
      const saved = await api<Workflow>(`/api/workspaces/${workspaceId}/workflows/${workflowId}`, {
        method: "PUT",
        body: JSON.stringify({ definition }),
      });
      setWorkflow(saved);
      setMessage("Draft saved");
      return true;
    } catch (err) {
      setActionError(err instanceof Error ? err.message : "Save failed");
      return false;
    } finally {
      setBusy(false);
    }
  }

  async function publish() {
    if (!workspaceId || !workflowId) return;
    if (!window.confirm("Publish this draft? Production webhooks and schedules will use the published version.")) return;
    const saved = await save();
    if (!saved) return;
    try {
      const published = await api<Workflow>(`/api/workspaces/${workspaceId}/workflows/${workflowId}/publish`, { method: "POST" });
      setWorkflow(published);
      setMessage("Published");
    } catch (err) {
      setActionError(err instanceof Error ? err.message : "Publish failed");
    }
  }

  async function run(test: boolean) {
    if (!workspaceId || !workflowId) return;
    const saved = await save();
    if (!saved) return;
    try {
      const result = await api<{ id: string; status: string }>(`/api/workspaces/${workspaceId}/workflows/${workflowId}/run`, {
        method: "POST",
        body: JSON.stringify({ test, input: { source: test ? "studio-test" : "studio-manual" } }),
      });
      navigate(`/executions/${result.id}`);
    } catch (err) {
      setActionError(err instanceof Error ? err.message : "Run failed");
    }
  }

  async function exportWorkflow() {
    if (!definition) return;
    const blob = new Blob([JSON.stringify(definition, null, 2)], { type: "application/json" });
    const url = URL.createObjectURL(blob);
    const link = document.createElement("a");
    link.href = url;
    link.download = `${definition.name || "workflow"}.json`;
    link.click();
    URL.revokeObjectURL(url);
  }

  async function generate() {
    if (!workspaceId || prompt.length < 8) return;
    const result = await api<{ workflow: Workflow }>(`/api/workspaces/${workspaceId}/workflows/generate`, {
      method: "POST",
      body: JSON.stringify({ prompt, provider: "local" }),
    });
    navigate(`/workflows/${result.workflow.id}`);
  }

  const filtered = useMemo(
    () => catalog.filter((item) => `${item.name} ${item.category} ${item.type}`.toLowerCase().includes(query.toLowerCase())),
    [catalog, query],
  );

  if (error) return <ErrorState message={error} />;
  if (!workflow || !definition) return <LoadingState label="Loading studio" />;

  return (
    <div>
      <div className="spread" style={{ padding: "12px 16px", borderBottom: "1px solid var(--line)" }}>
        <div>
          <strong>{definition.name}</strong>
          <div className="muted">{workflow.status} · schema v{definition.schemaVersion}</div>
        </div>
        <div className="row">
          <button className="btn" onClick={undo}>Undo</button>
          <button className="btn" onClick={redo}>Redo</button>
          <button className="btn" onClick={() => void save()} disabled={busy}>Save</button>
          <button className="btn" onClick={() => void run(true)}>Test</button>
          <button className="btn" onClick={() => void run(false)}>Run</button>
          <button className="btn primary" onClick={() => void publish()}>Publish</button>
          <button className="btn" onClick={() => void exportWorkflow()}>Export</button>
        </div>
      </div>
      {message && <div className="muted" style={{ padding: "8px 16px" }}>{message}</div>}
      {actionError && <div className="badge bad" style={{ margin: "8px 16px" }}>{actionError}</div>}
      <div className="studio" style={{ height: actionError || message ? "calc(100vh - 120px)" : undefined }}>
        <aside className="studio-pane">
          <input className="search" placeholder="Search nodes" value={query} onChange={(e) => setQuery(e.target.value)} />
          {["triggers", "applications", "ai", "transform", "logic", "http", "storage", "schedule", "code", "utilities"].map((category) => (
            <div key={category}>
              <h4>{category}</h4>
              {filtered.filter((item) => item.category === category).map((item) => (
                <button key={item.type} className="btn" style={{ width: "100%", marginBottom: 6, textAlign: "left" }} onClick={() => addNode(item)}>
                  {item.name}
                </button>
              ))}
            </div>
          ))}
          <h4>AI builder</h4>
          <textarea className="search" rows={4} value={prompt} onChange={(e) => setPrompt(e.target.value)} placeholder="Describe an automation" />
          <button className="btn" onClick={() => void generate()}>Generate draft</button>
        </aside>
        <div className="canvas">
          <ReactFlow
            nodes={nodes}
            edges={edges}
            onNodesChange={onNodesChange}
            onEdgesChange={onEdgesChange}
            onConnect={onConnect}
            onNodeDragStop={(_, __, dragged) => persistPositions(nodes.map((node) => dragged.find((item) => item.id === node.id) || node))}
            onSelectionChange={({ nodes: selectedNodes }) => {
              const ids = selectedNodes.map((node) => node.id);
              select(ids);
            }}
            nodeTypes={nodeTypes}
            fitView
            multiSelectionKeyCode="Shift"
            deleteKeyCode={["Backspace", "Delete"]}
            onNodesDelete={(deleted) => {
              const ids = new Set(deleted.map((node) => node.id));
              setDefinition({
                ...definition,
                nodes: definition.nodes.filter((node) => !ids.has(node.id)),
                connections: definition.connections.filter((connection) => !ids.has(connection.source) && !ids.has(connection.target)),
              });
            }}
          >
            <MiniMap />
            <Controls />
            <Background />
          </ReactFlow>
        </div>
        <aside className="studio-pane right">
          <h3>Inspector</h3>
          {!selected && <p className="muted">Select a node to edit its configuration.</p>}
          {selected && (
            <>
              <label className="field">Name<input value={selected.name} onChange={(e) => updateSelected({ name: e.target.value })} /></label>
              <label className="field">Type<input value={selected.type} readOnly /></label>
              <label className="field">Credential ID<input value={selected.credentialId || ""} onChange={(e) => updateSelected({ credentialId: e.target.value || null })} /></label>
              {selected.type === "code.python" ? (
                <Editor
                  height="240px"
                  theme="vs-dark"
                  defaultLanguage="python"
                  value={String(selected.parameters.code || "")}
                  onChange={(value) => updateSelected({ parameters: { ...selected.parameters, code: value || "" } })}
                />
              ) : (
                <label className="field">
                  Parameters JSON
                  <textarea
                    rows={12}
                    value={JSON.stringify(selected.parameters, null, 2)}
                    onChange={(e) => {
                      try {
                        updateSelected({ parameters: JSON.parse(e.target.value) });
                      } catch {
                        setMessage("Parameters must be valid JSON");
                      }
                    }}
                  />
                </label>
              )}
              {selectedSpec && <p className="muted">{selectedSpec.description}</p>}
            </>
          )}
          <h3>Workflow settings</h3>
          <label className="field">Name<input value={definition.name} onChange={(e) => setDefinition({ ...definition, name: e.target.value })} /></label>
          <label className="field">Timeout seconds<input type="number" value={definition.settings.timeoutSeconds || 300} onChange={(e) => setDefinition({ ...definition, settings: { ...definition.settings, timeoutSeconds: Number(e.target.value) } })} /></label>
        </aside>
      </div>
    </div>
  );
}
