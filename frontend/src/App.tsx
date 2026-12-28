import { Fragment, useEffect, useState, type ReactNode } from "react";
import { Link, Navigate, Route, Routes, useLocation } from "react-router-dom";
import { Activity, Bot, Boxes, Cable, KeyRound, LayoutDashboard, Settings, ShieldCheck, Workflow } from "lucide-react";
import { isSignedIn, useAuth } from "./auth/AuthProvider";
import { AgentDetailPage } from "./pages/AgentDetailPage";
import { AgentsPage } from "./pages/AgentsPage";
import { ApprovalsPage } from "./pages/ApprovalsPage";
import { AuthCallbackPage, AuthPage } from "./pages/AuthPage";
import { CredentialsPage } from "./pages/CredentialsPage";
import { ExecutionDetailPage } from "./pages/ExecutionDetailPage";
import { ExecutionsPage } from "./pages/ExecutionsPage";
import { IntegrationsPage } from "./pages/IntegrationsPage";
import { OverviewPage } from "./pages/OverviewPage";
import { SettingsPage } from "./pages/SettingsPage";
import { StudioPage } from "./pages/StudioPage";
import { TeamsPage } from "./pages/TeamsPage";
import { WorkflowsPage } from "./pages/WorkflowsPage";
import { EmptyState, LoadingState } from "./components/Status";

const links = [
  ["/", "Workspace", LayoutDashboard],
  ["/workflows", "Workflows", Workflow],
  ["/agents", "Agents", Bot],
  ["/teams", "Teams", Boxes],
  ["/integrations", "Integrations", Cable],
  ["/executions", "Executions", Activity],
  ["/approvals", "Approvals", ShieldCheck],
  ["/credentials", "Credentials", KeyRound],
  ["/settings", "Settings", Settings],
] as const;

function Guard({ children }: { children: ReactNode }) {
  const auth = useAuth();
  const location = useLocation();
  if (!auth.ready) return <LoadingState label="Restoring session" />;
  if (!isSignedIn(auth)) return <Navigate to="/login" replace state={{ from: location.pathname }} />;
  if (!auth.emailVerified) return <Navigate to="/verify-email" replace />;
  if (auth.recovering) return <Navigate to="/reset-password" replace />;
  if (!auth.workspaceSettled) return <LoadingState label="Loading workspace" />;
  return children;
}

function WorkspaceGate({ children }: { children: ReactNode }) {
  const auth = useAuth();
  if (auth.workspaceId) return <Fragment key={auth.workspaceId}>{children}</Fragment>;
  return (
    <EmptyState
      title={auth.backendReachable === false ? "NEXUS backend is not connected" : "Workspace unavailable"}
      body={auth.accountError || "This section needs the NEXUS API. The frontend is running, but no backend is reachable from this deployment."}
      action={<button className="btn" onClick={() => void auth.refreshBackend()}>Retry connection</button>}
    />
  );
}

export default function App() {
  const location = useLocation();
  const auth = useAuth();
  const [theme, setTheme] = useState(localStorage.getItem("nexus.theme") || "dark");

  useEffect(() => {
    document.documentElement.dataset.theme = theme;
    localStorage.setItem("nexus.theme", theme);
  }, [theme]);

  const gated = (page: ReactNode) => <WorkspaceGate>{page}</WorkspaceGate>;

  return (
    <Routes>
      <Route path="/login" element={<AuthPage key="login" mode="login" />} />
      <Route path="/register" element={<AuthPage key="register" mode="register" />} />
      <Route path="/forgot-password" element={<AuthPage key="forgot" mode="forgot" />} />
      <Route path="/reset-password" element={<AuthPage key="reset" mode="reset" />} />
      <Route path="/verify-email" element={<AuthPage key="verify" mode="verify" />} />
      <Route path="/auth/callback" element={<AuthCallbackPage />} />
      <Route
        path="/*"
        element={
          <Guard>
            <div className="app-shell">
              <aside className="sidebar">
                <div className="brand-row">
                  <div className="brand-mark">N</div>
                  <div>
                    <div className="brand">NEXUS</div>
                    <div className="muted">Control plane</div>
                  </div>
                </div>
                <nav className="nav">
                  {links.map(([href, label, Icon]) => (
                    <Link key={href} to={href} className={location.pathname === href || (href !== "/" && location.pathname.startsWith(href)) ? "active" : ""}>
                      <Icon size={16} /> {label}
                    </Link>
                  ))}
                </nav>
              </aside>
              <div className="main">
                <div className="mobile-nav">
                  {links.map(([href, label]) => <Link key={href} className="btn" to={href}>{label}</Link>)}
                </div>
                <header className="topbar">
                  <div className="row">
                    <Link className="muted" to="/settings">{auth.displayName || "Signed in"}</Link>
                    {auth.workspaces.length > 1 && (
                      <select aria-label="Workspace" className="btn" value={auth.workspaceId || ""} onChange={(event) => auth.selectWorkspace(event.target.value)}>
                        {auth.workspaces.map((item) => <option key={item.id} value={item.id}>{item.name}</option>)}
                      </select>
                    )}
                  </div>
                  <div className="row">
                    <button className="btn" onClick={() => setTheme(theme === "dark" ? "light" : "dark")}>{theme === "dark" ? "Light" : "Dark"}</button>
                    <button className="btn" onClick={() => void auth.signOut().catch(() => undefined)}>Sign out</button>
                  </div>
                </header>
                <div className={location.pathname.startsWith("/workflows/") && auth.workspaceId ? "" : "content"}>
                  <Routes>
                    <Route path="/" element={gated(<OverviewPage />)} />
                    <Route path="/workflows" element={gated(<WorkflowsPage />)} />
                    <Route path="/workflows/:workflowId" element={gated(<StudioPage />)} />
                    <Route path="/agents" element={gated(<AgentsPage />)} />
                    <Route path="/agents/:agentId" element={gated(<AgentDetailPage />)} />
                    <Route path="/teams" element={gated(<TeamsPage />)} />
                    <Route path="/integrations" element={gated(<IntegrationsPage />)} />
                    <Route path="/executions" element={gated(<ExecutionsPage />)} />
                    <Route path="/executions/:executionId" element={gated(<ExecutionDetailPage />)} />
                    <Route path="/approvals" element={gated(<ApprovalsPage />)} />
                    <Route path="/credentials" element={gated(<CredentialsPage />)} />
                    <Route path="/settings" element={<SettingsPage key={auth.workspaceId || "none"} theme={theme} onTheme={setTheme} />} />
                    <Route path="*" element={<Navigate to="/" replace />} />
                  </Routes>
                </div>
              </div>
            </div>
          </Guard>
        }
      />
    </Routes>
  );
}
