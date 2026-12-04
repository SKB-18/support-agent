import type { Identity, WireEvent } from "./events";
import { readSse } from "./sse";

export const API_URL = (process.env.NEXT_PUBLIC_API_URL ?? "http://localhost:8787").replace(/\/$/, "");

export class ApiError extends Error {
  constructor(public status: number, message: string) {
    super(message);
    this.name = "ApiError";
  }
}

export interface DemoAccount { email: string; pin: string; tier: string; status: string; note: string }
export interface Meta { demo_accounts: DemoAccount[]; models: string[]; chaos_enabled: boolean; max_message_chars: number; gate_tau: number }
export interface Session { id: string; token: string }
export interface HistoryMessage { id: number; role: "user" | "assistant"; content: string; modality: "chat" | "voice"; interrupted: boolean; turn_id: string | null; created_at: string }
export interface History { messages: HistoryMessage[]; turns: { id: string; status: string; outcome: string }[]; summary: string | null; identity: Identity }
export interface ChatStream { turnId: string; events: AsyncGenerator<WireEvent> }

export interface Api {
  health(signal?: AbortSignal): Promise<boolean>;
  meta(): Promise<Meta>;
  createSession(): Promise<Session>;
  history(s: Session): Promise<History>;
  deleteSession(s: Session): Promise<void>;
  openChat(s: Session, message: string, o?: { signal?: AbortSignal; chaos?: string }): Promise<ChatStream>;
  openEvents(s: Session, turnId: string, after: number, signal?: AbortSignal): Promise<ChatStream>;
  cancel(s: Session, turnId: string): Promise<void>;
  getTurn(s: Session, turnId: string): Promise<{ trace: unknown; status: string }>;
}

async function fail(res: Response): Promise<never> {
  let msg = res.statusText || `HTTP ${res.status}`;
  try {
    const j = await res.json();
    msg = j?.error?.message ?? j?.detail ?? msg;
  } catch { /* non-JSON error body */ }
  throw new ApiError(res.status, msg);
}

export function createApi(base: string = API_URL, f: typeof fetch = (...a) => fetch(...a)): Api {
  const auth = (s: Session) => ({ Authorization: `Bearer ${s.token}` });
  const json = async <T,>(res: Response): Promise<T> => (res.ok ? ((await res.json()) as T) : fail(res));
  const stream = (res: Response): ChatStream => {
    if (!res.body) throw new ApiError(502, "empty response body");
    return { turnId: res.headers.get("x-turn-id") ?? "", events: readSse(res.body) };
  };
  return {
    async health(signal) {
      try {
        return (await f(`${base}/healthz`, { signal })).ok;
      } catch {
        return false;
      }
    },
    meta: async () => json(await f(`${base}/v1/meta`)),
    async createSession() {
      const j = await json<{ session_id: string; token: string }>(await f(`${base}/v1/sessions`, { method: "POST" }));
      return { id: j.session_id, token: j.token };
    },
    history: async (s) => json(await f(`${base}/v1/sessions/${s.id}/messages`, { headers: auth(s) })),
    async deleteSession(s) {
      const res = await f(`${base}/v1/sessions/${s.id}`, { method: "DELETE", headers: auth(s) });
      if (!res.ok && res.status !== 404) await fail(res);
    },
    async openChat(s, message, o = {}) {
      const headers: Record<string, string> = { ...auth(s), "Content-Type": "application/json" };
      if (o.chaos) headers["X-Chaos"] = o.chaos;
      const res = await f(`${base}/v1/chat/stream`, { method: "POST", headers, body: JSON.stringify({ session_id: s.id, message }), signal: o.signal });
      return res.ok ? stream(res) : fail(res);
    },
    async openEvents(s, turnId, after, signal) {
      const res = await f(`${base}/v1/turns/${turnId}/events?after=${after}`, { headers: auth(s), signal });
      return res.ok ? stream(res) : fail(res);
    },
    async cancel(s, turnId) {
      await f(`${base}/v1/turns/${turnId}/cancel`, { method: "POST", headers: auth(s) }).catch(() => undefined);
    },
    getTurn: async (s, turnId) => json(await f(`${base}/v1/turns/${turnId}`, { headers: auth(s) })),
  };
}

export const api = createApi();

export interface Stats {
  uptime_s: number; turns: number; by_status: Record<string, number>; by_outcome: Record<string, number>;
  fallback_turns: number; degraded_turns: number; latency_ms: { p50: number | null; p95: number | null };
  ttft_ms: { p50: number | null; p95: number | null }; tokens_in: number; tokens_out: number; est_cost_usd: number;
  daily_budget: { used: number; total: number };
}
export async function fetchStats(base: string = API_URL, f: typeof fetch = (...a) => fetch(...a)): Promise<Stats> {
  const res = await f(`${base}/v1/stats`);
  if (!res.ok) throw new ApiError(res.status, res.statusText);
  return (await res.json()) as Stats;
}
