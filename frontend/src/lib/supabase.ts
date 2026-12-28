import { createClient, type Session, type SupabaseClient } from "@supabase/supabase-js";

export type SupabaseConfig =
  | { mode: "supabase"; url: string; key: string }
  | { mode: "unset" }
  | { mode: "invalid"; reason: string };

function isPublishableKey(key: string) {
  if (key.startsWith("sb_publishable_")) return key.length > "sb_publishable_".length;
  const parts = key.split(".");
  if (parts.length !== 3) return false;
  try {
    const payload = JSON.parse(atob(parts[1].replace(/-/g, "+").replace(/_/g, "/")));
    return payload?.role === "anon";
  } catch {
    return false;
  }
}

export function readSupabaseConfig(rawUrl?: string, rawKey?: string): SupabaseConfig {
  const url = rawUrl?.trim().replace(/\/+$/, "") || "";
  const key = rawKey?.trim() || "";
  if (!url && !key) return { mode: "unset" };
  if (!url || !key) return { mode: "invalid", reason: "Both VITE_SUPABASE_URL and VITE_SUPABASE_PUBLISHABLE_KEY are required." };
  let parsed: URL;
  try {
    parsed = new URL(url);
  } catch {
    return { mode: "invalid", reason: "VITE_SUPABASE_URL is not a valid URL." };
  }
  const loopback = parsed.hostname === "localhost" || parsed.hostname === "127.0.0.1";
  if (parsed.protocol !== "https:" && !(loopback && parsed.protocol === "http:")) {
    return { mode: "invalid", reason: "VITE_SUPABASE_URL must use https." };
  }
  if (!isPublishableKey(key)) return { mode: "invalid", reason: "VITE_SUPABASE_PUBLISHABLE_KEY must be a publishable key." };
  return { mode: "supabase", url, key };
}

export function createSupabaseClient(url: string, key: string, fetchImpl?: typeof fetch): SupabaseClient {
  return createClient(url, key, {
    auth: {
      persistSession: true,
      autoRefreshToken: true,
      detectSessionInUrl: true,
      flowType: "pkce",
    },
    ...(fetchImpl ? { global: { fetch: fetchImpl } } : {}),
  });
}

let config = readSupabaseConfig(import.meta.env.VITE_SUPABASE_URL, import.meta.env.VITE_SUPABASE_PUBLISHABLE_KEY);
let client: SupabaseClient | null = config.mode === "supabase" ? createSupabaseClient(config.url, config.key) : null;

export function getSupabase() {
  return client;
}

export function getSupabaseConfig() {
  return config;
}

export function configureSupabaseForTests(next: SupabaseConfig, nextClient: SupabaseClient | null) {
  config = next;
  client = nextClient;
}

export function apiBaseUrl() {
  return (import.meta.env.VITE_API_BASE_URL || "").replace(/\/$/, "");
}

export type { Session };
