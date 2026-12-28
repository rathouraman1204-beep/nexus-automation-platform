import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { NodeChangeset } from "@xyflow/react";
import { useEffect } from "react";
import { MemoryRouter, Route, Routes, useNavigate } from "react-router-dom";
import { ParametersEditor } from "../studio/ParametersEditor";
import { useStudio } from "../studio/store";
import { StudioPage } from "./StudioPage";

// Only the canvas and code editor are replaced, because jsdom has no layout engine.
let flow: Record<string, (value: never) => void> = {};
vi.mock("@xyflow/react", async (original) => ({
  ...(await original<typeof import("@xyflow/react")>()),
  ReactFlow: (props: Record<string, never>) => { flow = props; return null; },
}));
vi.mock("@monaco-editor/react", () => ({ default: () => <div data-testid="code-editor" /> }));

const SECRET = "one-time-secret-value";
const ROTATED = "rotated-secret-value";

function definition(name: string) {
  return {
    schema: "nexus.workflow" as const,
    schemaVersion: 1 as const,
    name,
    nodes: [
      { id: "t", type: "trigger.webhook", name: "Webhook", position: { x: 0, y: 0 }, parameters: {} },
      { id: "o", type: "util.output", name: "Result", position: { x: 200, y: 0 }, parameters: {} },
    ],
    connections: [{ id: "c1", source: "t", target: "o" }],
    settings: {},
  };
}

function mockApi({ hasSecret = true } = {}) {
  let published = !hasSecret;
  const webhook = () => ({ url: "https://api.example/hooks/token-1", active: true, hasSecret, secretHint: "alue" });
  const calls = vi.fn(async (input: RequestInfo, init?: RequestInit) => {
    const url = String(input);
    const method = init?.method || "GET";
    const id = url.includes("wf-2") ? "wf-2" : "wf-1";
    const workflow = { id, name: id, description: "", status: "draft", definition: definition(id), updatedAt: "2026-12-28T00:00:00Z" };
    let body: unknown = workflow;
    if (url.endsWith("/api/nodes")) body = [];
    else if (url.endsWith("/publish")) { published = true; body = { ...workflow, status: "published", webhookSecret: SECRET }; }
    else if (url.endsWith("/rotate-secret")) { hasSecret = true; body = { webhookSecret: ROTATED }; }
    else if (url.endsWith("/triggers")) body = { webhook: published ? webhook() : null, event: published ? { url: "https://api.example/events/token-2", active: true } : null };
    else if (method === "PUT") body = { ...workflow, definition: JSON.parse(String(init?.body)).definition };
    return new Response(JSON.stringify(body), { status: 200 });
  });
  vi.stubGlobal("fetch", calls);
  return calls;
}

let go: (path: string) => void = () => undefined;
function Navigator() {
  const navigate = useNavigate();
  useEffect(() => { go = (path) => void navigate(path); }, [navigate]);
  return null;
}

function open() {
  return render(
    <MemoryRouter initialEntries={["/workflows/wf-1"]}>
      <Navigator />
      <Routes><Route path="/workflows/:workflowId" element={<StudioPage />} /></Routes>
    </MemoryRouter>,
  );
}

beforeEach(() => {
  localStorage.setItem("nexus.workspace", "ws-1");
  vi.stubGlobal("confirm", vi.fn(() => true));
});

afterEach(() => {
  vi.unstubAllGlobals();
  localStorage.clear();
});

test("publishing shows the trigger URLs and the webhook secret once", async () => {
  mockApi();
  const writeText = vi.fn(async () => undefined);
  vi.stubGlobal("navigator", Object.assign(Object.create(navigator), { clipboard: { writeText } }));
  const log = vi.spyOn(console, "log");
  open();
  expect(await screen.findByText(/Publish a workflow with a webhook/)).toBeTruthy();
  fireEvent.click(screen.getByRole("button", { name: "Publish" }));

  expect(await screen.findByText(SECRET)).toBeTruthy();
  expect(screen.getByText(/shown only once/)).toBeTruthy();
  expect(await screen.findByText("https://api.example/hooks/token-1")).toBeTruthy();
  expect(screen.getByText("https://api.example/events/token-2")).toBeTruthy();
  fireEvent.click(screen.getByRole("button", { name: "Copy webhook secret" }));
  await waitFor(() => expect(writeText).toHaveBeenCalledWith(SECRET));

  expect(JSON.stringify({ ...localStorage, ...sessionStorage })).not.toContain(SECRET);
  expect(JSON.stringify(useStudio.getState())).not.toContain(SECRET);
  expect(JSON.stringify(log.mock.calls)).not.toContain(SECRET);
  fireEvent.click(screen.getByRole("button", { name: "I stored it" }));
  expect(screen.queryByText(SECRET)).toBeNull();
});

test("the secret disappears when another workflow opens", async () => {
  mockApi();
  open();
  fireEvent.click(await screen.findByRole("button", { name: "Publish" }));
  expect(await screen.findByText(SECRET)).toBeTruthy();
  act(() => go("/workflows/wf-2"));
  await waitFor(() => expect(screen.getAllByText("wf-2").length).toBeGreaterThan(0));
  expect(screen.queryByText(SECRET)).toBeNull();
});

test("a webhook without a secret can be repaired by rotating it", async () => {
  const calls = mockApi({ hasSecret: false });
  open();
  expect(await screen.findByText(/has no signing secret and rejects every request/)).toBeTruthy();

  vi.mocked(window.confirm).mockReturnValueOnce(false);
  fireEvent.click(screen.getByRole("button", { name: "Rotate secret" }));
  expect(calls.mock.calls.some(([url]) => String(url).endsWith("/rotate-secret"))).toBe(false);

  fireEvent.click(screen.getByRole("button", { name: "Rotate secret" }));
  expect(await screen.findByText(ROTATED)).toBeTruthy();
  await waitFor(() => expect(screen.queryByText(/has no signing secret/)).toBeNull());
});

test("deleting only a connection removes it from the saved definition", async () => {
  mockApi();
  open();
  await screen.findByRole("button", { name: "Publish" });
  act(() => flow.onDelete({ nodes: [], edges: [{ id: "c1" }] } as never));
  expect(useStudio.getState().definition?.connections).toEqual([]);
  expect(useStudio.getState().definition?.nodes).toHaveLength(2);
});

test("editing a node keeps it selected", async () => {
  mockApi();
  open();
  await screen.findByRole("button", { name: "Publish" });
  act(() => flow.onNodesChange(new NodeChangeset([{ id: "o", type: "select", selected: true }]) as never));
  act(() => useStudio.getState().select(["o"]));
  fireEvent.change(screen.getByDisplayValue("Result"), { target: { value: "Renamed" } });
  const nodes = flow.nodes as unknown as { id: string; selected?: boolean; data: { label: string } }[];
  expect(nodes.find((node) => node.id === "o")).toMatchObject({ selected: true, data: { label: "Renamed" } });
});

test("the canvas ignores keys typed in the code editor", async () => {
  mockApi();
  open();
  await screen.findByRole("button", { name: "Publish" });
  const code = { id: "p", type: "code.python", name: "Code", position: { x: 0, y: 0 }, parameters: {} };
  act(() => useStudio.getState().setDefinition({ ...definition("wf-1"), nodes: [code] }));
  act(() => useStudio.getState().select(["p"]));
  expect(screen.getByTestId("code-editor").closest(".nokey")).toBeTruthy();
});

test("undo never restores another workflow", async () => {
  mockApi();
  open();
  await screen.findByRole("button", { name: "Publish" });
  act(() => useStudio.getState().setDefinition(definition("edited")));
  act(() => go("/workflows/wf-2"));
  await waitFor(() => expect(useStudio.getState().definition?.name).toBe("wf-2"));
  fireEvent.click(await screen.findByRole("button", { name: "Undo" }));
  expect(useStudio.getState().definition?.name).toBe("wf-2");
});

test("canvas shortcuts ignore typing in text fields", async () => {
  mockApi();
  open();
  const search = await screen.findByPlaceholderText("Search nodes");
  act(() => useStudio.setState({ selectedIds: ["o"] }));
  act(() => useStudio.getState().copy());
  fireEvent.keyDown(search, { key: "v", ctrlKey: true });
  expect(useStudio.getState().definition?.nodes).toHaveLength(2);
  fireEvent.keyDown(window, { key: "v", ctrlKey: true });
  expect(useStudio.getState().definition?.nodes).toHaveLength(3);
});

test("parameters can be typed one character at a time", () => {
  const onChange = vi.fn();
  render(<ParametersEditor value={{}} onChange={onChange} />);
  const box = screen.getByLabelText(/Parameters JSON/) as HTMLTextAreaElement;
  fireEvent.change(box, { target: { value: '{"cron": "0 9' } });
  expect(box.value).toBe('{"cron": "0 9');
  expect(screen.getByText(/Not a valid JSON object yet/)).toBeTruthy();
  expect(onChange).not.toHaveBeenCalled();
  fireEvent.change(box, { target: { value: '{"cron": "0 9 * * *"}' } });
  expect(onChange).toHaveBeenCalledWith({ cron: "0 9 * * *" });
});
