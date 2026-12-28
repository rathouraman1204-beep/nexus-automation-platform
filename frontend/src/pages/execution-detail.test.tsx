import { render, screen } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { ExecutionDetailPage } from "./ExecutionDetailPage";

afterEach(() => {
  vi.unstubAllGlobals();
  localStorage.clear();
});

test("execution detail refreshes while a worker processes a queued execution", async () => {
  localStorage.setItem("nexus.workspace", "ws-1");
  const statuses = ["queued", "succeeded"];
  vi.stubGlobal("fetch", vi.fn(async () => {
    const status = statuses.length > 1 ? statuses.shift() : statuses[0];
    const logs = status === "succeeded" ? [{ id: "l1", level: "info", message: "Execution succeeded" }] : [];
    return new Response(JSON.stringify({ id: "exec-12345678", status, input: {}, output: {}, nodes: [], logs }), { status: 200 });
  }));
  render(
    <MemoryRouter initialEntries={["/executions/exec-12345678"]}>
      <Routes><Route path="/executions/:executionId" element={<ExecutionDetailPage />} /></Routes>
    </MemoryRouter>,
  );
  expect(await screen.findByText("queued")).toBeTruthy();
  expect(await screen.findByText("succeeded", {}, { timeout: 4000 })).toBeTruthy();
  expect(screen.getByText(/Execution succeeded/)).toBeTruthy();
});
