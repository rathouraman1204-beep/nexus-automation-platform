import { render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { AuthPage } from "./AuthPage";

test("login page offers password recovery", () => {
  render(
    <MemoryRouter>
      <AuthPage mode="login" />
    </MemoryRouter>,
  );
  expect(screen.getByRole("heading", { name: "Sign in" })).toBeTruthy();
  expect(screen.getByText("Forgot password")).toBeTruthy();
});

test("register page keeps the existing NEXUS account form", () => {
  render(
    <MemoryRouter>
      <AuthPage mode="register" />
    </MemoryRouter>,
  );
  expect(screen.getByRole("heading", { name: "Create account" })).toBeTruthy();
  expect(screen.getByLabelText("Display name")).toBeTruthy();
});

test("verification page explains that workspace access waits for email confirmation", () => {
  render(
    <MemoryRouter>
      <AuthPage mode="verify" />
    </MemoryRouter>,
  );
  expect(screen.getByRole("heading", { name: "Verify your email" })).toBeTruthy();
  expect(screen.getByText(/cannot open workspace data/i)).toBeTruthy();
});

test("forgot password page uses the NEXUS auth card", () => {
  render(
    <MemoryRouter>
      <AuthPage mode="forgot" />
    </MemoryRouter>,
  );
  expect(screen.getByRole("heading", { name: "Reset password" })).toBeTruthy();
  expect(screen.getByRole("button", { name: "Send reset email" })).toBeTruthy();
});
