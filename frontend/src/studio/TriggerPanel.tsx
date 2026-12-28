import { useState } from "react";
import type { WorkflowTriggers } from "../types";

function CopyButton({ value, label }: { value: string; label: string }) {
  const [state, setState] = useState("Copy");

  async function copy() {
    try {
      await navigator.clipboard.writeText(value);
      setState("Copied");
    } catch {
      setState("Select and copy");
    }
  }

  return <button type="button" className="btn" aria-label={label} onClick={() => void copy()}>{state}</button>;
}

export function WebhookSecretNotice({ secret, onDismiss }: { secret: string; onDismiss: () => void }) {
  return (
    <section className="card secret-notice" role="alert" aria-label="Webhook signing secret">
      <strong>Webhook signing secret (shown only once)</strong>
      <p className="muted">Copy it now. NEXUS cannot show it again. If you lose it, rotate the secret to get a new one.</p>
      <div className="row">
        <code className="copy-value">{secret}</code>
        <CopyButton value={secret} label="Copy webhook secret" />
        <button type="button" className="btn primary" onClick={onDismiss}>I stored it</button>
      </div>
      <p className="muted">
        Send <code>X-Nexus-Signature: sha256=&lt;hex&gt;</code> with each request, where the hex value is the HMAC-SHA256 of the raw request body using this secret.
      </p>
    </section>
  );
}

function TriggerUrl({ title, url, active }: { title: string; url: string; active: boolean }) {
  return (
    <>
      <div className="spread">
        <strong>{title}</strong>
        <span className={active ? "badge ok" : "badge warn"}>{active ? "active" : "inactive"}</span>
      </div>
      <div className="row trigger-url">
        <code className="copy-value">{url}</code>
        <CopyButton value={url} label={`Copy ${title.toLowerCase()}`} />
      </div>
    </>
  );
}

export function TriggerPanel({ triggers, busy, onRotate }: { triggers: WorkflowTriggers | null; busy: boolean; onRotate: () => void }) {
  if (!triggers) return null;
  const { webhook, event } = triggers;
  return (
    <section aria-label="Trigger URLs">
      <h3>Trigger URLs</h3>
      {!webhook && !event && <p className="muted">Publish a workflow with a webhook or event trigger to get its URL.</p>}
      {webhook && (
        <>
          <TriggerUrl title="Webhook URL" url={webhook.url} active={webhook.active} />
          {webhook.hasSecret
            ? <p className="muted">Requests must be signed. The current secret ends in <code>{webhook.secretHint}</code>.</p>
            : <p className="badge bad">This webhook has no signing secret and rejects every request. Rotate the secret to use it.</p>}
          {webhook.active && <button type="button" className="btn" disabled={busy} onClick={onRotate}>Rotate secret</button>}
        </>
      )}
      {event && (
        <>
          <TriggerUrl title="Event URL" url={event.url} active={event.active} />
          <p className="muted">Anyone with this URL can start the workflow, so keep it private.</p>
        </>
      )}
    </section>
  );
}
