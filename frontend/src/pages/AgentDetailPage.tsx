import { useEffect, useState, type FormEvent } from "react";
import { useParams } from "react-router-dom";
import { api } from "../api";
import { useWorkspaceId } from "../auth/AuthProvider";
import { ErrorState, LoadingState, StatusBadge } from "../components/Status";

type AgentDetail = {
  id: string;
  name: string;
  description: string;
  instructions: string;
  provider: string;
  model: string;
  status: string;
  maxIterations: number;
  tools: string[];
  conversations: { id: string; title: string }[];
  executions: { id: string; status: string; error?: string; tokenUsage: Record<string, number> }[];
};

export function AgentDetailPage() {
  const { agentId } = useParams();
  const workspaceId = useWorkspaceId();
  const [agent, setAgent] = useState<AgentDetail | null>(null);
  const [error, setError] = useState("");
  const [message, setMessage] = useState("");
  const [reply, setReply] = useState("");
  const [chatError, setChatError] = useState("");
  const [conversationId, setConversationId] = useState<string | null>(null);
  const [history, setHistory] = useState<{ role: string; content: string }[]>([]);

  async function load() {
    if (!workspaceId || !agentId) return;
    setAgent(await api<AgentDetail>(`/api/workspaces/${workspaceId}/agents/${agentId}`));
  }

  useEffect(() => { load().catch((err: Error) => setError(err.message)); }, [workspaceId, agentId]);

  async function save() {
    if (!workspaceId || !agent) return;
    await api(`/api/workspaces/${workspaceId}/agents/${agent.id}`, {
      method: "PATCH",
      body: JSON.stringify({
        name: agent.name,
        instructions: agent.instructions,
        provider: agent.provider,
        model: agent.model,
        max_iterations: agent.maxIterations,
        tools: agent.tools,
      }),
    });
    await load();
  }

  async function setStatus(status: string) {
    if (!workspaceId || !agent) return;
    await api(`/api/workspaces/${workspaceId}/agents/${agent.id}`, { method: "PATCH", body: JSON.stringify({ status }) });
    await load();
  }

  async function chat(event: FormEvent) {
    event.preventDefault();
    if (!workspaceId || !agent) return;
    setChatError("");
    try {
      await send(workspaceId, agent.id);
    } catch (err) {
      setChatError(err instanceof Error ? err.message : "Message failed");
    }
  }

  async function send(workspaceId: string, agentId: string) {
    const result = await api<{ conversationId: string; status: string; output?: { text: string }; error?: string }>(
      `/api/workspaces/${workspaceId}/agents/${agentId}/chat`,
      { method: "POST", body: JSON.stringify({ message, conversation_id: conversationId }) },
    );
    setConversationId(result.conversationId);
    setReply(result.output?.text || result.error || result.status);
    const rows = await api<{ role: string; content: string }[]>(`/api/workspaces/${workspaceId}/agents/${agentId}/conversations/${result.conversationId}`);
    setHistory(rows);
    setMessage("");
    await load();
  }

  if (error) return <ErrorState message={error} />;
  if (!agent) return <LoadingState label="Loading agent" />;

  return (
    <div className="grid two">
      <div className="card">
        <div className="spread">
          <h1>{agent.name}</h1>
          <StatusBadge status={agent.status} />
        </div>
        <label className="field">Name<input value={agent.name} onChange={(e) => setAgent({ ...agent, name: e.target.value })} /></label>
        <label className="field">Instructions<textarea rows={6} value={agent.instructions} onChange={(e) => setAgent({ ...agent, instructions: e.target.value })} /></label>
        <label className="field">Provider
          <select value={agent.provider} onChange={(e) => setAgent({ ...agent, provider: e.target.value })}>
            <option value="local">local (tests / no key)</option>
            <option value="grok">Grok</option>
            <option value="openai">OpenAI-compatible</option>
          </select>
        </label>
        <label className="field">Model<input value={agent.model} onChange={(e) => setAgent({ ...agent, model: e.target.value })} /></label>
        <label className="field">Max iterations<input type="number" value={agent.maxIterations} onChange={(e) => setAgent({ ...agent, maxIterations: Number(e.target.value) })} /></label>
        <p className="muted">Tools: {agent.tools.join(", ") || "none"}</p>
        <div className="row">
          <button className="btn primary" onClick={() => void save()}>Save</button>
          <button className="btn" onClick={() => void setStatus(agent.status === "paused" ? "active" : "paused")}>{agent.status === "paused" ? "Resume" : "Pause"}</button>
          <button className="btn danger" onClick={() => void setStatus("disabled")}>Deactivate</button>
        </div>
      </div>
      <div className="card">
        <h3>Test conversation</h3>
        <div style={{ minHeight: 180 }}>
          {history.map((item, index) => <p key={index}><strong>{item.role}:</strong> {item.content}</p>)}
          {reply && history.length === 0 && <p>{reply}</p>}
        </div>
        <form onSubmit={chat}>
          <label className="field">Message<textarea rows={3} value={message} onChange={(e) => setMessage(e.target.value)} /></label>
          {chatError && <p className="badge bad" role="alert">{chatError}</p>}
          <button className="btn primary">Send</button>
        </form>
        <h3>Recent activity</h3>
        {agent.executions.map((item) => <p key={item.id}><StatusBadge status={item.status} /> {item.error || JSON.stringify(item.tokenUsage)}</p>)}
      </div>
    </div>
  );
}
