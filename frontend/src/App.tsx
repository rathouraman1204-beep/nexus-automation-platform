import { useEffect, useState, type ReactNode } from "react";
import { Link, Navigate, Route, Routes, useLocation } from "react-router-dom";
import { Activity, Bot, Boxes, Cable, KeyRound, LayoutDashboard, Settings, ShieldCheck, Workflow } from "lucide-react";
import { api } from "./api";
import { isSignedIn, useAuth } from "./auth/AuthProvider";
import { AgentDetailPage } from "./pages/AgentDetailPage";
import { AgentsPage } from "./pages/AgentsPage";
import { ApprovalsPage } from "./pages/ApprovalsPage";
import { AuthPage } from "./pages/AuthPage";
import { CredentialsPage } from "./pages/CredentialsPage";
import { ExecutionDetailPage } from "./pages/ExecutionDetailPage";
import { ExecutionsPage } from "./pages/ExecutionsPage";
import { IntegrationsPage } from "./pages/IntegrationsPage";
import { OverviewPage } from "./pages/OverviewPage";
import { SettingsPage } from "./pages/SettingsPage";
import { StudioPage } from "./pages/StudioPage";
import { TeamsPage } from "./pages/TeamsPage";
import { WorkflowsPage } from "./pages/WorkflowsPage";
import { LoadingState } from "./components/Status";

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
  if (!auth.ready) return <LoadingState label="Restoring session" />;
  if (!isSignedIn(auth)) return <Navigate to="/login" replace />;
  if (!auth.emailVerified) return <Navigate to="/verify-email" replace />;
  if (!auth.workspaceSettled) return <LoadingState label="Loading workspace" />;
  return children;
}

export default function App() {
  const location = useLocation();
  const auth = useAuth();
  const [theme, setTheme] = useState(localStorage.getItem("nexus.theme") || "dark");
  const [user, setUser] = useState("");

  useEffect(() => {
    document.documentElement.dataset.theme = theme;
    localStorage.setItem("nexus.theme", theme);
  }, [theme]);

  useEffect(() => {
    if (!isSignedIn(auth) || !auth.emailVerified) return;
    api<{ user: { displayName: string } }>("/api/auth/me").then((data) => setUser(data.user.displayName)).catch(() => undefined);
  }, [location.pathname, auth.ready, auth.session, auth.localToken, auth.emailVerified]);

  return (
    <Routes>
      <Route path="/login" element={<AuthPage mode="login" />} />
      <Route path="/register" element={<AuthPage mode="register" />} />
      <Route path="/forgot-password" element={<AuthPage mode="forgot" />} />
      <Route path="/reset-password" element={<AuthPage mode="reset" />} />
      <Route path="/verify-email" element={<AuthPage mode="verify" />} />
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
                  <div className="muted">{user || auth.displayName || "Signed in"}</div>
                  <div className="row">
                    <button className="btn" onClick={() => setTheme(theme === "dark" ? "light" : "dark")}>{theme === "dark" ? "Light" : "Dark"}</button>
                    <button className="btn" onClick={() => { auth.signOut().then(() => { window.location.href = "/login"; }); }}>Sign out</button>
                  </div>
                </header>
                {auth.backendReachable === false && (
                  <div className="content">
                    <p className="badge warn">The NEXUS API is not reachable from this preview. Sign-in can still use Supabase, but workflows, executions, connectors, and credentials need a deployed backend.</p>
                  </div>
                )}
                <div className={location.pathname.startsWith("/workflows/") ? "" : "content"}>
                  <Routes>
                    <Route path="/" element={<OverviewPage />} />
                    <Route path="/workflows" element={<WorkflowsPage />} />
                    <Route path="/workflows/:workflowId" element={<StudioPage />} />
                    <Route path="/agents" element={<AgentsPage />} />
                    <Route path="/agents/:agentId" element={<AgentDetailPage />} />
                    <Route path="/teams" element={<TeamsPage />} />
                    <Route path="/integrations" element={<IntegrationsPage />} />
                    <Route path="/executions" element={<ExecutionsPage />} />
                    <Route path="/executions/:executionId" element={<ExecutionDetailPage />} />
                    <Route path="/approvals" element={<ApprovalsPage />} />
                    <Route path="/credentials" element={<CredentialsPage />} />
                    <Route path="/settings" element={<SettingsPage theme={theme} onTheme={setTheme} />} />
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
