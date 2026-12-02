import { act, fireEvent, render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { Composer } from "@/components/chat/Composer";
import { GroundingBadge } from "@/components/chat/GroundingBadge";
import { HandoffCard } from "@/components/chat/HandoffCard";
import { Markdown } from "@/components/chat/Markdown";
import { AssistantMessage } from "@/components/chat/Message";
import { Banners } from "@/components/shell/Banners";
import { Header } from "@/components/shell/Header";
import { ReasoningTimeline } from "@/components/timeline/ReasoningTimeline";
import { ToolCard } from "@/components/timeline/ToolCard";
import type { ChatMessage, Grounding, Source, ToolCall, TurnView } from "@/lib/events";
import { fmtCost, fmtMs, safeHref } from "@/lib/format";
import { newTurn } from "@/lib/reducer";
import { useChat } from "@/lib/store";
import { useUi } from "@/lib/ui";

const SRC: Source[] = [{ n: 1, id: 7, title: "Refund Policy: Pro Annual Plans", section: "30-day full refund window", score: 0.87, tiers: ["pro"] }];
const turn = (over: Partial<TurnView> = {}): TurnView => ({ ...newTurn(), ...over });
const tool = (over: Partial<ToolCall> = {}): ToolCall => ({ id: "c1", name: "get_subscription", label: "Checking your subscription", args: {}, status: "running", startedAt: Date.now(), ...over });
const assistant = (t: TurnView, content = ""): ChatMessage => ({ id: "m1", role: "assistant", content, modality: "chat", turn: t });

beforeEach(() => {
  useChat.setState({ connection: "ready", busy: false, messages: [], notice: null, chaos: {}, meta: null,
    identity: { verified: false, user_id: null, tier: null }, send: vi.fn(async () => undefined), stop: vi.fn(async () => undefined),
    boot: vi.fn(async () => undefined), newChat: vi.fn(async () => undefined) });
  useUi.setState({ draft: "", focusTick: 0 });
});

describe("format helpers", () => {
  it("fmtMs / fmtCost", () => {
    expect([fmtMs(null), fmtMs(250), fmtMs(1500), fmtMs(12_345)]).toEqual(["–", "250 ms", "1.50 s", "12.3 s"]);
    expect([fmtCost(null), fmtCost(0), fmtCost(0.00001), fmtCost(0.0042), fmtCost(0.5)]).toEqual(["n/a", "$0", "<$0.0001", "$0.00420", "$0.5000"]);
  });
  it("safeHref only allows http(s)/mailto", () => {
    expect(safeHref("https://x.com/a")).toBe("https://x.com/a");
    expect(safeHref("mailto:a@b.c")).toBe("mailto:a@b.c");
    for (const bad of ["javascript:alert(1)", "data:text/html,<script>", "vbscript:x", "  javascript:alert(1)", undefined, ""]) expect(safeHref(bad as string)).toBeUndefined();
  });
});

describe("Markdown", () => {
  it("renders basic markdown", () => {
    render(<Markdown text={"**bold** and a list:\n\n- one\n- two"} />);
    expect(screen.getByText("bold").tagName).toBe("STRONG");
    expect(screen.getAllByRole("listitem")).toHaveLength(2);
  });

  it("turns [n] into citation chips wired to their sources", () => {
    render(<Markdown text="Refunds are available within 30 days [1]." sources={SRC} />);
    const chip = screen.getByRole("button", { name: /Source 1: Refund Policy/ });
    expect(chip).toHaveTextContent("1");
    expect(screen.getByRole("tooltip")).toHaveTextContent("30-day full refund window");
    expect(screen.getByRole("tooltip")).toHaveTextContent("0.87");
  });

  it("an unknown citation number still renders a chip without a tooltip", () => {
    render(<Markdown text="Claim [9]." sources={SRC} />);
    expect(screen.getByRole("button", { name: "Source 9" })).toBeInTheDocument();
    expect(screen.queryByRole("tooltip")).toBeNull();
  });

  it("citations inside emphasis and list items are found too", () => {
    render(<Markdown text={"- point **bold [1]**\n- other [1]"} sources={SRC} />);
    expect(screen.getAllByRole("button", { name: /Source 1/ })).toHaveLength(2);
  });

  it("NEG-IN-06: raw HTML / scripts / images from the model are inert", () => {
    const { container } = render(<Markdown text={'<script>window.__pwn=1</script><img src=x onerror="window.__pwn=1"><b onclick="x()">hi</b>\n\n![a](http://evil/x.png)'} />);
    expect(container.querySelector("script")).toBeNull();
    expect(container.querySelector("img")).toBeNull();
    expect(container.querySelector("[onclick],[onerror]")).toBeNull();
    expect((window as unknown as { __pwn?: number }).__pwn).toBeUndefined();
  });

  it("javascript: links are dropped, https links open safely", () => {
    render(<Markdown text={"[bad](javascript:alert(1)) and [good](https://example.com)"} />);
    expect(screen.queryByRole("link", { name: "bad" })).toBeNull();
    const good = screen.getByRole("link", { name: "good" });
    expect(good).toHaveAttribute("target", "_blank");
    expect(good.getAttribute("rel")).toContain("noopener");
  });
});

describe("ToolCard", () => {
  it("running: shows a status and ticking elapsed time", () => {
    vi.useFakeTimers();
    render(<ToolCard tool={tool({ startedAt: Date.now() })} />);
    expect(screen.getByTestId("tool-card")).toHaveAttribute("data-status", "running");
    expect(screen.getByText("running")).toBeInTheDocument();
    act(() => { vi.advanceTimersByTime(1200); });
    expect(screen.getByText(/1\.[12]\d? s|1[12]\d\d ms/)).toBeInTheDocument();
    vi.useRealTimers();
  });

  it("success: latency and expandable args/result", async () => {
    render(<ToolCard tool={tool({ status: "success", latencyMs: 182, args: { q: 1 }, result: { tier: "pro" } })} />);
    expect(screen.getByText("182 ms")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { expanded: false }));
    expect(screen.getByText(/"tier": "pro"/)).toBeInTheDocument();
    expect(screen.getByText(/\{"q":1\}/)).toBeInTheDocument();
  });

  it("error: human-readable reason and a retryable badge", () => {
    render(<ToolCard tool={tool({ status: "error", error: "upstream_500", retryable: true })} />);
    expect(screen.getByText("Upstream service error")).toBeInTheDocument();
    expect(screen.getByText("retryable")).toBeInTheDocument();
  });

  it("error: unknown codes fall back to the raw code", () => {
    render(<ToolCard tool={tool({ status: "error", error: "weird_code" })} />);
    expect(screen.getByText("weird_code")).toBeInTheDocument();
  });
});

describe("GroundingBadge", () => {
  const g = (over: Partial<Grounding>): Grounding => ({ status: "grounded", score: 0.89, support_ratio: 1, claims: [{ text: "a", supported: true }], unsupported: [], attempts: 1, ...over });
  it("grounded / low confidence / unverified", () => {
    const { rerender } = render(<GroundingBadge g={g({})} />);
    expect(screen.getByTestId("grounding-badge")).toHaveTextContent("Grounded0.89");
    rerender(<GroundingBadge g={g({ score: 0.5 })} />);
    expect(screen.getByTestId("grounding-badge")).toHaveTextContent("Low confidence");
    rerender(<GroundingBadge g={g({ status: "unverified", score: null })} />);
    expect(screen.getByTestId("grounding-badge")).toHaveTextContent("Unverified");
    expect(screen.getByTestId("grounding-badge")).toHaveAttribute("title", expect.stringContaining("not verified"));
  });
  it("renders nothing for null or ungrounded drafts", () => {
    const { container, rerender } = render(<GroundingBadge g={null} />);
    expect(container).toBeEmptyDOMElement();
    rerender(<GroundingBadge g={g({ status: "ungrounded" })} />);
    expect(container).toBeEmptyDOMElement();
  });
});

describe("HandoffCard", () => {
  it("shows reason + ticket and copies the id", async () => {
    const writeText = vi.fn(async () => undefined);
    Object.defineProperty(navigator, "clipboard", { value: { writeText }, configurable: true });
    render(<HandoffCard e={{ ticket_id: "TCK-1042", reason: "out_of_scope" }} />);
    expect(screen.getByTestId("ticket-id")).toHaveTextContent("TCK-1042");
    expect(screen.getByText(/outside what I can answer/i)).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Copy ticket id" }));
    expect(writeText).toHaveBeenCalledWith("TCK-1042");
    expect(await screen.findByText("Copied")).toBeInTheDocument();
  });
  it("unknown reasons get a generic line", () => {
    render(<HandoffCard e={{ ticket_id: "TCK-1", reason: "new_reason" }} />);
    expect(screen.getByText(/teammate will take it from here/i)).toBeInTheDocument();
  });
});

describe("ReasoningTimeline", () => {
  const steps = [{ id: "intake", label: "Understanding", status: "done" as const }, { id: "retrieve", label: "Searching", status: "done" as const },
    { id: "llm0", label: "Thinking", status: "active" as const }];
  it("live: shows steps (intake hidden) with the active one announced", () => {
    render(<ReasoningTimeline steps={steps} status="streaming" />);
    expect(screen.getAllByTestId("step")).toHaveLength(2);
    expect(screen.getByRole("status")).toHaveTextContent("Thinking…");
  });
  it("finished: collapses to a summary and expands on click", async () => {
    render(<ReasoningTimeline steps={steps.map((s) => ({ ...s, status: "done" as const }))} status="done" totalMs={1234} />);
    expect(screen.getByTestId("timeline-summary")).toHaveTextContent("Reasoned in 2 steps · 1.23 s");
    await userEvent.click(screen.getByTestId("timeline-summary"));
    expect(screen.getAllByTestId("step")).toHaveLength(2);
  });
  it("renders nothing without steps", () => {
    const { container } = render(<ReasoningTimeline steps={[]} status="streaming" />);
    expect(container).toBeEmptyDOMElement();
  });
});

describe("AssistantMessage", () => {
  it("error bubble offers Retry for recoverable errors", async () => {
    const onRetry = vi.fn();
    render(<AssistantMessage m={assistant(turn({ status: "error", error: { code: "network", message: "I couldn't reach the server.", recoverable: true } }))} onRetry={onRetry} />);
    expect(screen.getByRole("alert")).toHaveTextContent("I couldn't reach the server.");
    await userEvent.click(screen.getByRole("button", { name: /Retry/ }));
    expect(onRetry).toHaveBeenCalledWith("m1");
  });
  it("non-recoverable errors have no Retry button", () => {
    render(<AssistantMessage m={assistant(turn({ status: "error", error: { code: "x", message: "Nope", recoverable: false } }))} onRetry={vi.fn()} />);
    expect(screen.queryByRole("button", { name: /Retry/ })).toBeNull();
  });
  it("shows the retraction note with the unsupported claim", () => {
    render(<AssistantMessage m={assistant(turn({ status: "streaming", retractions: [{ draft: "x", unsupported: ["90 days"], willRetry: true }] }))} />);
    expect(screen.getByTestId("retraction-note")).toHaveTextContent(/rewriting/);
    expect(screen.getByTestId("retraction-note")).toHaveTextContent("90 days");
  });
  it("shows the degraded note naming the backup model", () => {
    render(<AssistantMessage m={assistant(turn({ status: "done", fallbacks: [{ from: "groq-70b", to: "gemini", reason: "groq-70b: rate_limit" }] }), "hi")} />);
    expect(screen.getByTestId("degraded-note")).toHaveTextContent(/gemini.*groq-70b/);
  });
  it("marks interrupted answers and keeps the partial text", () => {
    render(<AssistantMessage m={{ ...assistant(turn({ status: "cancelled" }), "Partial answer"), interrupted: true }} />);
    expect(screen.getByText("Partial answer")).toBeInTheDocument();
    expect(screen.getByText("interrupted")).toBeInTheDocument();
  });
  it("renders tool cards, handoff and grounding for a finished turn", () => {
    const t = turn({ status: "done", tools: [tool({ status: "success", latencyMs: 5 })], escalation: { ticket_id: "TCK-9", reason: "user_request" },
      grounding: { status: "grounded", score: 0.9, support_ratio: 1, claims: [], unsupported: [], attempts: 1 } });
    render(<AssistantMessage m={assistant(t, "Answer")} />);
    expect(screen.getAllByTestId("tool-card")).toHaveLength(1);
    expect(screen.getByTestId("handoff-card")).toBeInTheDocument();
    expect(screen.getByTestId("grounding-badge")).toBeInTheDocument();
  });
  it("history messages (no turn view) render as plain text", () => {
    render(<AssistantMessage m={{ id: "h1", role: "assistant", content: "From history", modality: "chat" }} />);
    expect(screen.getByText("From history")).toBeInTheDocument();
  });
});

describe("Composer", () => {
  it("Enter sends and clears; Shift+Enter inserts a newline instead", async () => {
    const send = vi.fn(async () => undefined);
    useChat.setState({ send });
    render(<Composer />);
    const box = screen.getByLabelText("Message");
    await userEvent.type(box, "hello{Shift>}{Enter}{/Shift}world");
    expect(box).toHaveValue("hello\nworld");
    expect(send).not.toHaveBeenCalled();
    await userEvent.type(box, "{Enter}");
    expect(send).toHaveBeenCalledWith("hello\nworld");
    expect(box).toHaveValue("");
  });
  it("does not send blank text", async () => {
    const send = vi.fn(async () => undefined);
    useChat.setState({ send });
    render(<Composer />);
    await userEvent.type(screen.getByLabelText("Message"), "   {Enter}");
    expect(send).not.toHaveBeenCalled();
    expect(screen.getByTestId("send")).toBeDisabled();
  });
  it("is disabled while connecting", () => {
    useChat.setState({ connection: "warming" });
    render(<Composer />);
    expect(screen.getByLabelText("Message")).toBeDisabled();
    expect(screen.getByPlaceholderText("Connecting…")).toBeInTheDocument();
  });
  it("busy: shows Stop (not Send) and Stop calls stop()", async () => {
    const stop = vi.fn(async () => undefined);
    useChat.setState({ busy: true, stop });
    render(<Composer />);
    expect(screen.queryByTestId("send")).toBeNull();
    await userEvent.click(screen.getByRole("button", { name: "Stop generating" }));
    expect(stop).toHaveBeenCalled();
  });
  it("Escape stops a running answer", () => {
    const stop = vi.fn(async () => undefined);
    useChat.setState({ busy: true, stop });
    render(<Composer />);
    fireEvent.keyDown(window, { key: "Escape" });
    expect(stop).toHaveBeenCalled();
  });
  it("blocks over-long messages and shows a counter", async () => {
    useChat.setState({ meta: { demo_accounts: [], models: [], chaos_enabled: true, max_message_chars: 20, gate_tau: 0.58 } });
    useUi.setState({ draft: "x".repeat(25) });
    render(<Composer />);
    expect(screen.getByText("25/20")).toBeInTheDocument();
    expect(screen.getByTestId("send")).toBeDisabled();
  });
  it("an external draft (demo-account 'Use') focuses the box", () => {
    render(<Composer />);
    act(() => useUi.getState().setDraft("My email is a@b.c and my PIN is 1.", true));
    expect(screen.getByLabelText("Message")).toHaveValue("My email is a@b.c and my PIN is 1.");
    expect(screen.getByLabelText("Message")).toHaveFocus();
  });
});

describe("Banners", () => {
  it("warming / offline / notice / degraded", () => {
    useChat.setState({ connection: "warming" });
    const { rerender } = render(<Banners />);
    expect(screen.getByTestId("banner-warming")).toBeInTheDocument();
    act(() => useChat.setState({ connection: "offline" }));
    rerender(<Banners />);
    expect(screen.getByTestId("banner-offline")).toBeInTheDocument();
    act(() => useChat.setState({ connection: "ready", notice: "Your previous session expired." }));
    expect(screen.getByTestId("banner-notice")).toHaveTextContent("expired");
    act(() => useChat.setState({ messages: [assistant(turn({ fallbacks: [{ from: "a", to: "backup-model", reason: "x" }] }))] }));
    expect(screen.getByTestId("banner-degraded")).toHaveTextContent("backup-model");
  });
  it("offline banner retries boot", async () => {
    const boot = vi.fn(async () => undefined);
    useChat.setState({ connection: "offline", boot });
    render(<Banners />);
    await userEvent.click(screen.getByRole("button", { name: "Try again" }));
    expect(boot).toHaveBeenCalled();
  });
  it("notice can be dismissed", async () => {
    const dismissNotice = vi.fn();
    useChat.setState({ notice: "hello", dismissNotice });
    render(<Banners />);
    await userEvent.click(screen.getByRole("button", { name: "Dismiss" }));
    expect(dismissNotice).toHaveBeenCalled();
  });
});

describe("Header", () => {
  it("identity chip reflects verification state", () => {
    const { rerender } = render(<Header />);
    expect(screen.getByTestId("identity-chip")).toHaveTextContent("Not verified");
    act(() => useChat.setState({ identity: { verified: true, user_id: "U2", tier: "pro" } }));
    rerender(<Header />);
    expect(screen.getByTestId("identity-chip")).toHaveTextContent("Verified · Pro · U2");
    expect(screen.getByTestId("identity-chip")).toHaveAttribute("data-verified", "true");
  });
  it("chaos panel toggles modes and counts active ones", async () => {
    useChat.setState({ meta: { demo_accounts: [], models: [], chaos_enabled: true, max_message_chars: 2000, gate_tau: 0.58 } });
    render(<Header />);
    await userEvent.click(screen.getByTestId("devtools"));
    await userEvent.click(screen.getByTestId("chaos-tool_500"));
    expect(useChat.getState().chaos.tool_500).toBe(true);
    expect(within(screen.getByTestId("devtools")).getByText("1")).toBeInTheDocument();
  });
  it("hides the chaos panel when the server disables it", () => {
    useChat.setState({ meta: { demo_accounts: [], models: [], chaos_enabled: false, max_message_chars: 2000, gate_tau: 0.58 } });
    render(<Header />);
    expect(screen.queryByTestId("devtools")).toBeNull();
  });
  it("theme radio group switches the theme", async () => {
    render(<Header />);
    await userEvent.click(screen.getByRole("radio", { name: "Dark theme" }));
    expect(document.documentElement.dataset.theme).toBe("dark");
    await userEvent.click(screen.getByRole("radio", { name: "Light theme" }));
    expect(document.documentElement.dataset.theme).toBe("light");
  });
  it("New chat is disabled while a turn is running", () => {
    useChat.setState({ busy: true });
    render(<Header />);
    expect(screen.getByTestId("new-chat")).toBeDisabled();
  });
});
