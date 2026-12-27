import { render, screen } from "@testing-library/react";
import { EmptyState, StatusBadge } from "./Status";

test("status badge renders the execution state", () => {
  render(<StatusBadge status="succeeded" />);
  expect(screen.getByText("succeeded")).toBeTruthy();
});

test("empty state explains the missing data", () => {
  render(<EmptyState title="No workflows" body="Create a workflow to start automating." />);
  expect(screen.getByText("No workflows")).toBeTruthy();
  expect(screen.getByText("Create a workflow to start automating.")).toBeTruthy();
});
