import { act, render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { Drawer } from "@/components/drawer/Drawer";
import type { ChatMessage, Trace } from "@/lib/events";
import { newTurn } from "@/lib/reducer";
import { useChat } from "@/lib/store";
import { useUi } from "@/lib/ui";

const trace: Trace = {
  spans: [
    { name: "retrieve", parent: null, start_ms: 0, duration_ms: 40, status: "ok", attrs: {} },
    { name: "llm_call[0]", parent: null, start_ms: 40, duration_ms: 300, status: "ok", attrs: { prompt: [{ role: "user", content: "hello PROMPTTEXT" }] } },
    { name: "tool[get_subscription]", parent: "llm_call[0]", start_ms: 340, duration_ms: 60, status: "error", error: "boom 500", attrs: {} },
  ],
  total_ms: 400, ttft_ms: 120, tokens_in: 321, tokens_out: 45, est_cost_usd: 0.0012, provider: "groq", model: "llama-x",
  degraded: false, fallbacks: [], outcome: "answered",
  sources: [{ n: 1, id: 7, title: "Refund Policy", section: "Window", score: 0.81, tiers: ["pro"] }],
  guardrails: { top_score: 0.81, tau: 0.58, gate_passed: true, escalation: null,
    grounding: { status: "grounded", score: 0.9, support_ratio: 1, attempts: 1, unsupported: [], claims: [{ text: "30 day window", supported: true }, { text: "free shipping", supported: false }] } },
};
const msg = (id: string, t: Trace | null): ChatMessage => ({ id, role: "assistant", content: "x", modality: "chat", turn: { ...newTurn(), status: "done", trace: t } });

beforeEach(() => { useChat.setState({ messages: [] }); useUi.setState({ drawerOpen: true, inspected: null }); });

describe("Drawer", () => {
  it("renders nothing when closed", () => {
    useUi.setState({ drawerOpen: false });
    render(<Drawer />);
    expect(screen.queryByTestId("drawer")).toBeNull();
  });

  it("shows an empty state before any trace exists", () => {
    render(<Drawer />);
    expect(screen.getByTestId("drawer-empty")).toHaveTextContent(/send a message/i);
  });

  it("walks through all five tabs for the latest trace", async () => {
    useChat.setState({ messages: [msg("a", null), msg("b", trace)] });
    const u = userEvent.setup();
    render(<Drawer />);
    expect(screen.getAllByTestId("span-row")).toHaveLength(3);
    expect(screen.getByText("boom 500")).toBeInTheDocument();
    await u.click(screen.getByRole("tab", { name: /prompts/i }));
    await u.click(screen.getByText(/llm_call\[0\]/));
    expect(screen.getByText(/PROMPTTEXT/)).toBeInTheDocument();
    await u.click(screen.getByRole("tab", { name: /retrieval/i }));
    expect(within(screen.getByTestId("retrieval-row")).getByText("Refund Policy", { exact: false })).toBeInTheDocument();
    await u.click(screen.getByRole("tab", { name: /metrics/i }));
    expect(screen.getByTestId("metrics")).toHaveTextContent("321");
    expect(screen.getByTestId("metrics")).toHaveTextContent("llama-x");
    await u.click(screen.getByRole("tab", { name: /guardrails/i }));
    expect(screen.getAllByTestId("claim")).toHaveLength(2);
    expect(screen.getByTestId("guardrails")).toHaveTextContent(/passed/);
  });

  it("inspect(id) selects that message's trace and opens the drawer", async () => {
    useUi.setState({ drawerOpen: false });
    const other = { ...trace, tokens_in: 999 };
    useChat.setState({ messages: [msg("a", other), msg("b", trace)] });
    render(<Drawer />);
    act(() => useUi.getState().inspect("a"));
    await userEvent.setup().click(await screen.findByRole("tab", { name: /metrics/i }));
    expect(screen.getByTestId("metrics")).toHaveTextContent("999");
  });

  it("tabs degrade gracefully when the turn made no model call / retrieval", async () => {
    useChat.setState({ messages: [msg("a", { ...trace, spans: [], sources: [] })] });
    const u = userEvent.setup();
    render(<Drawer />);
    await u.click(screen.getByRole("tab", { name: /prompts/i }));
    expect(screen.getByTestId("drawer-empty")).toHaveTextContent(/no model calls/i);
    await u.click(screen.getByRole("tab", { name: /retrieval/i }));
    expect(screen.getByTestId("drawer-empty")).toHaveTextContent(/no documents/i);
  });

  it("close button closes it", async () => {
    render(<Drawer />);
    await userEvent.setup().click(screen.getByRole("button", { name: /close observability/i }));
    expect(useUi.getState().drawerOpen).toBe(false);
  });
});

describe("System tab", () => {
  const stats = { uptime_s: 125, turns: 7, by_status: { done: 7 }, by_outcome: { answered: 5, escalated: 2 }, fallback_turns: 1, degraded_turns: 0,
    latency_ms: { p50: 900, p95: 2500 }, ttft_ms: { p50: 300, p95: 800 }, tokens_in: 1000, tokens_out: 200, est_cost_usd: 0.0021, daily_budget: { used: 30, total: 100 } };

  it("shows service health even before any trace exists", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => new Response(JSON.stringify(stats), { status: 200 })));
    render(<Drawer />);
    await userEvent.setup().click(screen.getByRole("tab", { name: /system/i }));
    const sys = await screen.findByTestId("system");
    expect(sys).toHaveTextContent("7");
    expect(sys).toHaveTextContent("30 / 100 turns");
    expect(sys).toHaveTextContent("escalated 2");
    vi.unstubAllGlobals();
  });

  it("degrades to a friendly message when the stats endpoint fails", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => new Response("no", { status: 500 })));
    render(<Drawer />);
    await userEvent.setup().click(screen.getByRole("tab", { name: /system/i }));
    expect(await screen.findByText(/unavailable/i)).toBeInTheDocument();
    vi.unstubAllGlobals();
  });
});
