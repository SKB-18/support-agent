/** Wire contract with the backend (mirror of apps/api/app/events.py). */
export type EventType =
  | "step" | "sources" | "token" | "grounding" | "retract" | "tool_start" | "tool_result" | "tool_error"
  | "trace" | "escalated" | "fallback" | "error" | "done";

export interface WireEvent {
  seq: number;
  type: EventType | string; // unknown future types are tolerated and ignored
  // eslint-disable-next-line @typescript-eslint/no-explicit-any
  data: any;
}

export interface Step { id: string; label: string; status: "active" | "done" }
export interface Source { n: number; id: number; title: string; section: string; score: number; tiers: string[] }
export interface ToolCall {
  id: string; name: string; label: string; args: Record<string, unknown>;
  status: "running" | "success" | "error";
  result?: Record<string, unknown>; error?: string; retryable?: boolean; latencyMs?: number; startedAt: number;
}
export interface Claim { text: string; supported: boolean; source?: string | null }
export interface Grounding {
  status: "grounded" | "ungrounded" | "unverified"; score: number | null; support_ratio: number | null;
  claims: Claim[]; unsupported: string[]; attempts: number; error?: string | null;
}
export interface Escalation { ticket_id: string; reason: string; summary?: string }
export interface Retraction { draft: string; unsupported: string[]; willRetry: boolean }
export interface Fallback { from: string; to: string; reason: string }
export interface TurnError { code: string; message: string; recoverable: boolean; detail?: string }
export interface Span { name: string; parent: string | null; start_ms: number; duration_ms: number; status: string; error?: string | null; attrs: Record<string, unknown> }
export interface Trace {
  spans: Span[]; total_ms: number; ttft_ms: number | null; tokens_in: number; tokens_out: number;
  est_cost_usd: number | null; cost_note?: string; provider: string | null; model: string | null;
  degraded: boolean; fallbacks: Fallback[]; outcome: string; sources: Source[];
  guardrails: { top_score: number | null; tau: number; gate_passed: boolean | null; escalation: Escalation | null; grounding: Grounding | null };
}

export type TurnStatus = "streaming" | "done" | "cancelled" | "error";

export interface TurnView {
  id: string | null;
  status: TurnStatus;
  lastSeq: number;
  steps: Step[];
  tools: ToolCall[];
  sources: Source[];
  text: string;
  retractions: Retraction[];
  grounding: Grounding | null;
  escalation: Escalation | null;
  fallbacks: Fallback[];
  error: TurnError | null;
  trace: Trace | null;
  outcome: string | null;
}

export interface ChatMessage {
  id: string;
  role: "user" | "assistant";
  content: string;
  modality: "chat" | "voice";
  interrupted?: boolean;
  turn?: TurnView; // live/finished view of the turn (absent for rehydrated history)
}

export interface Identity { verified: boolean; user_id: string | null; tier: string | null }
