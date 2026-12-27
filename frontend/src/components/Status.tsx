import type { ReactNode } from "react";

export function statusClass(status: string) {
  if (["succeeded", "connected", "published", "active", "approved"].includes(status)) return "badge ok";
  if (["failed", "error", "cancelled", "rejected"].includes(status)) return "badge bad";
  return "badge warn";
}

export function StatusBadge({ status }: { status: string }) {
  return <span className={statusClass(status)}>{status}</span>;
}

export function EmptyState({ title, body, action }: { title: string; body: string; action?: ReactNode }) {
  return (
    <div className="empty">
      <h3>{title}</h3>
      <p>{body}</p>
      {action}
    </div>
  );
}

export function ErrorState({ message }: { message: string }) {
  return <div className="error">{message}</div>;
}

export function LoadingState({ label = "Loading" }: { label?: string }) {
  return <div className="loading">{label}…</div>;
}
