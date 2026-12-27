import { render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { AuthPage } from "./AuthPage";
import { ExecutionsPage } from "./ExecutionsPage";
import { IntegrationsPage } from "./IntegrationsPage";
import { OverviewPage } from "./OverviewPage";
import { WorkflowsPage } from "./WorkflowsPage";

function mockFetch(routes: Record<string, unknown>) {
  vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo) => {
    const url = String(input);
    const match = Object.entries(routes).find(([path]) => url.includes(path));
    if (!match) {
      return new Response(JSON.stringify({ detail: `unmocked ${url}` }), { status: 500 });
    }
    return new Response(JSON.stringify(match[1]), { status: 200, headers: { "Content-Type": "application/json" } });
  }));
}

beforeEach(() => {
  localStorage.setItem("nexus.workspace", "ws-1");
  localStorage.setItem("nexus.token", "token");
});

afterEach(() => {
  vi.unstubAllGlobals();
  localStorage.clear();
});

test("login page renders the sign-in form", () => {
  render(
    <MemoryRouter>
      <AuthPage mode="login" />
    </MemoryRouter>,
  );
  expect(screen.getByRole("heading", { name: "Sign in" })).toBeTruthy();
  expect(screen.getByLabelText("Email")).toBeTruthy();
  expect(screen.getByRole("button", { name: "Sign in" })).toBeTruthy();
});

test("workspace overview shows live counts from the API", async () => {
  mockFetch({
    "/overview": {
      workflows: [],
      agents: [],
      executions: [],
      stats: { workflowCount: 2, agentCount: 1, succeeded: 4, failed: 0, running: 0 },
      system: { api: "ok", redis: true, database: "ok" },
    },
  });
  render(
    <MemoryRouter>
      <OverviewPage />
    </MemoryRouter>,
  );
  await waitFor(() => expect(screen.getByText("2")).toBeTruthy());
  expect(screen.getByText("No workflows yet")).toBeTruthy();
});

test("workflows page shows an empty state when the workspace has none", async () => {
  mockFetch({ "/workflows": [] });
  render(
    <MemoryRouter>
      <WorkflowsPage />
    </MemoryRouter>,
  );
  await waitFor(() => expect(screen.getByText("No workflows")).toBeTruthy());
});

test("integrations page does not mark apps connected without a successful test", async () => {
  mockFetch({
    "/integrations": [
      {
        key: "gmail",
        name: "Gmail",
        description: "Read mail",
        documentation: "OAuth required",
        authTypes: ["oauth2"],
        connected: false,
        mockConnected: false,
        actions: [{ key: "list_messages", name: "List messages" }],
        triggers: [{ key: "new_message", name: "New message" }],
      },
    ],
  });
  render(<IntegrationsPage />);
  await waitFor(() => expect(screen.getByText("Gmail")).toBeTruthy());
  expect(screen.getByText("not connected")).toBeTruthy();
});

test("execution center shows created time in the mobile card layout", async () => {
  mockFetch({
    "/executions": [
      {
        id: "exec-1",
        workflowName: "Invoice flow",
        status: "succeeded",
        triggerType: "webhook",
        durationSeconds: 0.4,
        createdAt: "2026-12-27T12:00:00Z",
      },
    ],
  });
  render(
    <MemoryRouter>
      <ExecutionsPage />
    </MemoryRouter>,
  );
  await waitFor(() => expect(screen.getAllByText("Invoice flow").length).toBeGreaterThan(0));
  expect(screen.getAllByText(/Created/).length).toBeGreaterThan(0);
  expect(document.querySelector(".execution-cards")).toBeTruthy();
});
