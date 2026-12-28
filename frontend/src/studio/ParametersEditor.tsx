import { useState } from "react";

type Parameters = Record<string, unknown>;

function parse(text: string): Parameters | null {
  try {
    const value: unknown = JSON.parse(text);
    return value !== null && typeof value === "object" && !Array.isArray(value) ? value as Parameters : null;
  } catch {
    return null;
  }
}

/** Keeps the typed text while it is incomplete JSON and saves it once it is a valid object. */
export function ParametersEditor({ value, onChange }: { value: Parameters; onChange: (value: Parameters) => void }) {
  const saved = JSON.stringify(value);
  const [draft, setDraft] = useState({ text: JSON.stringify(value, null, 2), saved });
  if (draft.saved !== saved) setDraft({ text: JSON.stringify(value, null, 2), saved });
  const invalid = parse(draft.text) === null;

  return (
    <label className="field">
      Parameters JSON
      <textarea
        rows={12}
        value={draft.text}
        aria-invalid={invalid}
        onChange={(e) => {
          const text = e.target.value;
          const parsed = parse(text);
          setDraft({ text, saved: parsed ? JSON.stringify(parsed) : saved });
          if (parsed) onChange(parsed);
        }}
      />
      {invalid && <span className="badge bad">Not a valid JSON object yet. The last valid parameters are kept.</span>}
    </label>
  );
}
