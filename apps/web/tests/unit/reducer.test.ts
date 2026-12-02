import { describe, expect, it } from "vitest";
import type { WireEvent } from "@/lib/events";
import { applyEvent, citationNumbers, newTurn } from "@/lib/reducer";

let seq = 0;
const ev = (type: string, data: unknown = {}, s = seq++): WireEvent => ({ seq: s, type, data });
const run = (events: WireEvent[]) => events.reduce((t, e) => applyEvent(t, e, 1000), newTurn());

describe("applyEvent", () => {
  it("step: upserts by id so active -> done updates in place", () => {
    const t = run([ev("step", { id: "retrieve", label: "Searching", status: "active" }), ev("step", { id: "retrieve", label: "Searching", status: "done" }),
      ev("step", { id: "llm0", label: "Thinking", status: "active" })]);
    expect(t.steps).toEqual([{ id: "retrieve", label: "Searching", status: "done" }, { id: "llm0", label: "Thinking", status: "active" }]);
  });

  it("token: appends deltas in order", () => {
    expect(run([ev("token", { delta: "Hel" }), ev("token", { delta: "lo" })]).text).toBe("Hello");
  });

  it("sources + grounding + escalation + trace are stored", () => {
    const t = run([ev("sources", { sources: [{ n: 1, title: "Refunds" }] }), ev("grounding", { status: "grounded", score: 0.9 }),
      ev("escalated", { ticket_id: "TCK-1", reason: "out_of_scope", summary: "s" }), ev("trace", { total_ms: 12 })]);
    expect(t.sources).toHaveLength(1);
    expect(t.grounding?.status).toBe("grounded");
    expect(t.escalation).toEqual({ ticket_id: "TCK-1", reason: "out_of_scope", summary: "s" });
    expect(t.trace?.total_ms).toBe(12);
  });

  it("retract: moves the draft into retractions and clears the visible text", () => {
    const t = run([ev("token", { delta: "Refunds within 90 days" }), ev("retract", { unsupported: ["90 days"], will_retry: true }),
      ev("token", { delta: "Refunds within 30 days" })]);
    expect(t.retractions).toEqual([{ draft: "Refunds within 90 days", unsupported: ["90 days"], willRetry: true }]);
    expect(t.text).toBe("Refunds within 30 days");
  });

  it("tools: start -> result", () => {
    const t = run([ev("tool_start", { id: "c1", name: "get_subscription", label: "Checking", args: {} }),
      ev("tool_result", { id: "c1", name: "get_subscription", result: { tier: "pro" }, latency_ms: 42 })]);
    expect(t.tools).toHaveLength(1);
    expect(t.tools[0]).toMatchObject({ id: "c1", status: "success", result: { tier: "pro" }, latencyMs: 42, label: "Checking" });
  });

  it("tools: start -> error carries retryable", () => {
    const t = run([ev("tool_start", { id: "c1", name: "x", label: "X", args: {} }),
      ev("tool_error", { id: "c1", name: "x", error: "upstream_500", retryable: true, latency_ms: 5 })]);
    expect(t.tools[0]).toMatchObject({ status: "error", error: "upstream_500", retryable: true });
  });

  it("tools: a result without a prior start (resume mid-turn) still creates the card", () => {
    const t = run([ev("tool_result", { id: "c9", name: "verify_identity", result: { verified: true }, latency_ms: 1 })]);
    expect(t.tools[0]).toMatchObject({ id: "c9", name: "verify_identity", status: "success" });
  });

  it("fallback + error events", () => {
    const t = run([ev("fallback", { from: "a", to: "b", reason: "a: rate_limit" }), ev("error", { code: "llm_unavailable", message: "m", recoverable: true })]);
    expect(t.fallbacks).toEqual([{ from: "a", to: "b", reason: "a: rate_limit" }]);
    expect(t.error).toMatchObject({ code: "llm_unavailable", recoverable: true });
  });

  it("done: sets id/outcome/status and finishes steps", () => {
    const t = run([ev("step", { id: "x", label: "X", status: "active" }), ev("done", { turn_id: "t1", status: "done", outcome: "answered" })]);
    expect(t).toMatchObject({ id: "t1", status: "done", outcome: "answered" });
    expect(t.steps[0].status).toBe("done");
  });

  it("done(cancelled) and done(outcome=error) map to statuses; running tools are marked interrupted", () => {
    const base = [ev("tool_start", { id: "c", name: "n", label: "N", args: {} })];
    const cancelled = run([...base, ev("done", { status: "cancelled", outcome: "answered" })]);
    expect(cancelled.status).toBe("cancelled");
    expect(cancelled.tools[0]).toMatchObject({ status: "error", error: "interrupted" });
    expect(run([ev("done", { status: "done", outcome: "error" })]).status).toBe("error");
  });

  it("ignores duplicate / replayed seqs (resume safety)", () => {
    seq = 0;
    const a = ev("token", { delta: "A" });
    const t = [a, ev("token", { delta: "B" }), a, ev("token", { delta: "B" }, 1)].reduce((x, e) => applyEvent(x, e), newTurn());
    expect(t.text).toBe("AB");
    expect(t.lastSeq).toBe(1);
  });

  it("ignores unknown event types without crashing or changing state", () => {
    const before = run([ev("token", { delta: "x" })]);
    expect(applyEvent(before, ev("brand_new_future_event", { a: 1 }))).toBe(before);
  });

  it("is pure: never mutates the previous turn", () => {
    const t0 = newTurn();
    const frozen = JSON.stringify(t0);
    applyEvent(t0, ev("token", { delta: "x" }));
    applyEvent(t0, ev("step", { id: "a", label: "A", status: "active" }));
    expect(JSON.stringify(t0)).toBe(frozen);
  });

  it("events without seq (-1) are always applied and don't move lastSeq", () => {
    const t = [applyEvent(newTurn(), ev("token", { delta: "a" }, 5)), applyEvent(newTurn(), ev("token", { delta: "a" }, -1))];
    expect(t[0].lastSeq).toBe(5);
    expect(t[1].lastSeq).toBe(-1);
  });
});

describe("citationNumbers", () => {
  it("finds unique sorted markers", () => {
    expect(citationNumbers("See [2] and [1], again [2].")).toEqual([1, 2]);
    expect(citationNumbers("no markers, array[abc] or [123]")).toEqual([]);
  });
});
