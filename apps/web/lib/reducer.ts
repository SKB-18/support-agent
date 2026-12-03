import type { ToolCall, TurnView, WireEvent } from "./events";

export function newTurn(): TurnView {
  return {
    id: null, status: "streaming", lastSeq: -1, steps: [], tools: [], sources: [], text: "", retractions: [],
    grounding: null, escalation: null, fallbacks: [], error: null, trace: null, outcome: null,
  };
}

/** Pure reducer: wire event -> next TurnView. Duplicate/replayed seqs are ignored (resume safety). */
export function applyEvent(t: TurnView, ev: WireEvent, now: number = Date.now()): TurnView {
  if (ev.seq >= 0 && ev.seq <= t.lastSeq) return t; // already applied
  const next: TurnView = { ...t, lastSeq: ev.seq >= 0 ? ev.seq : t.lastSeq };
  const d = ev.data ?? {};
  switch (ev.type) {
    case "step": {
      const i = t.steps.findIndex((s) => s.id === d.id);
      const step = { id: d.id, label: d.label, status: d.status };
      next.steps = i === -1 ? [...t.steps, step] : t.steps.map((s, k) => (k === i ? step : s));
      return next;
    }
    case "sources":
      next.sources = d.sources ?? [];
      return next;
    case "token":
      next.text = t.text + (d.delta ?? "");
      return next;
    case "retract":
      next.retractions = [...t.retractions, { draft: t.text, unsupported: d.unsupported ?? [], willRetry: !!d.will_retry }];
      next.text = "";
      return next;
    case "grounding":
      next.grounding = d;
      return next;
    case "tool_start": {
      const tool: ToolCall = { id: d.id, name: d.name, label: d.label ?? d.name, args: d.args ?? {}, status: "running", startedAt: now };
      next.tools = [...t.tools.filter((x) => x.id !== d.id), tool];
      return next;
    }
    case "tool_result":
    case "tool_error": {
      const ok = ev.type === "tool_result";
      const patch: Partial<ToolCall> = ok
        ? { status: "success", result: d.result, latencyMs: d.latency_ms }
        : { status: "error", error: d.error, retryable: d.retryable, latencyMs: d.latency_ms };
      const exists = t.tools.some((x) => x.id === d.id);
      next.tools = exists
        ? t.tools.map((x) => (x.id === d.id ? { ...x, ...patch } : x))
        : [...t.tools, { id: d.id, name: d.name, label: d.name, args: {}, startedAt: now, ...patch } as ToolCall];
      return next;
    }
    case "escalated":
      next.escalation = { ticket_id: d.ticket_id, reason: d.reason, summary: d.summary };
      return next;
    case "fallback":
      next.fallbacks = [...t.fallbacks, { from: d.from, to: d.to, reason: d.reason }];
      return next;
    case "error":
      next.error = { code: d.code, message: d.message, recoverable: !!d.recoverable, detail: d.detail };
      return next;
    case "trace":
      next.trace = d;
      return next;
    case "done":
      next.id = d.turn_id ?? t.id;
      next.outcome = d.outcome ?? null;
      next.status = d.status === "cancelled" ? "cancelled" : d.outcome === "error" ? "error" : "done";
      // any step still active at the end is finished (e.g. a cancelled turn)
      next.steps = t.steps.map((s) => ({ ...s, status: "done" as const }));
      next.tools = t.tools.map((x) => (x.status === "running" ? { ...x, status: "error" as const, error: "interrupted" } : x));
      return next;
    default:
      return t; // unknown future event types are ignored, never a crash
  }
}

/** Replace [n] markers with a stable token the renderer can turn into a citation chip. */
export function citationNumbers(text: string): number[] {
  return [...new Set([...text.matchAll(/\[(\d{1,2})\]/g)].map((m) => Number(m[1])))].sort((a, b) => a - b);
}
