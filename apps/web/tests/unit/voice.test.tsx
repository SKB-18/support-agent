import { act, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { Karaoke, VoicePanel } from "@/components/voice/VoicePanel";
import { useChat } from "@/lib/store";
import { useUi } from "@/lib/ui";
import { createVoiceStore, rms, speakable, Vad, wsUrl, type Tts } from "@/lib/voice";

describe("pure helpers", () => {
  it("wsUrl swaps scheme, encodes the token, adds chaos only when set", () => {
    expect(wsUrl("http://h:1", "a b")).toBe("ws://h:1/v1/voice?token=a%20b");
    expect(wsUrl("https://h", "t", "llm_429,tool_500")).toBe("wss://h/v1/voice?token=t&chaos=llm_429%2Ctool_500");
  });
  it("speakable strips citations and markdown but keeps words", () => {
    expect(speakable("**Refunds** are within `30` days [1][2].\n\n[Terms](https://x.y) apply.")).toBe("Refunds are within 30 days . Terms apply.");
  });
  it("rms: silence is 0, full-scale is 1", () => {
    expect(rms(new Float32Array(8))).toBe(0);
    expect(rms(new Uint8Array(8).fill(128), true)).toBe(0);
    expect(rms(new Float32Array(8).fill(1))).toBeCloseTo(1);
    expect(rms(new Float32Array(0))).toBe(0);
  });
});

describe("Vad", () => {
  it("detects start, ends after the hangover, and keeps speaking through short pauses", () => {
    const v = new Vad(0.05, 500, 200);
    expect(v.feed(0.01, 0)).toBeNull();
    expect(v.feed(0.2, 100)).toBe("start");
    expect(v.feed(0.2, 400)).toBeNull();
    expect(v.feed(0.0, 600)).toBeNull(); // short pause: still speaking
    expect(v.feed(0.2, 700)).toBeNull();
    expect(v.feed(0.0, 1100)).toBeNull();
    expect(v.feed(0.0, 1200)).toBe("end");
    expect(v.speaking).toBe(false);
  });
  it("drops clicks shorter than the minimum", () => {
    const v = new Vad(0.05, 300, 250);
    v.feed(0.3, 0);
    expect(v.feed(0, 400)).toBe("drop");
  });
});

class FakeWS {
  static last: FakeWS;
  readyState = 1; sent: string[] = [];
  onopen: (() => void) | null = null; onmessage: ((e: { data: string }) => void) | null = null; onclose: (() => void) | null = null; onerror: (() => void) | null = null;
  constructor(public url: string) { FakeWS.last = this; queueMicrotask(() => this.onopen?.()); }
  send(d: string) { this.sent.push(d); }
  close() { this.readyState = 3; this.onclose?.(); }
  push(o: object) { this.onmessage?.({ data: JSON.stringify(o) }); }
}
const tts = () => { const t = { speak: vi.fn(), cancel: vi.fn() } satisfies Tts; return t; };

async function started() {
  const t = tts();
  const store = createVoiceStore({ WS: FakeWS as unknown as typeof WebSocket, tts: t, base: "http://api" });
  await store.getState().start();
  return { store, t, ws: FakeWS.last };
}

beforeEach(() => {
  useChat.setState({ session: { id: "s", token: "tok" }, messages: [], chaos: { llm_429: true }, connection: "ready" });
  useUi.setState({ mode: "voice" });
});

describe("voice store", () => {
  it("connects with the session token and chaos, and tolerates a missing microphone", async () => {
    const { store, ws } = await started();
    expect(ws.url).toBe("ws://api/v1/voice?token=tok&chaos=llm_429");
    expect(store.getState().error).toMatch(/microphone unavailable/i); // jsdom has no getUserMedia: typing still works
    store.getState().sendText("  hi there  ");
    expect(JSON.parse(ws.sent[0])).toEqual({ type: "text", text: "hi there" });
    store.getState().sendText("   ");
    expect(ws.sent).toHaveLength(1);
  });

  it("routes transcript/events into the shared chat transcript as voice messages", async () => {
    const { ws } = await started();
    act(() => ws.push({ type: "transcript", role: "user", text: "refund please" }));
    act(() => ws.push({ type: "event", event: { seq: 0, type: "token", data: { delta: "Sure." } } }));
    const m = useChat.getState().messages;
    expect(m.map((x) => [x.role, x.modality])).toEqual([["user", "voice"], ["assistant", "voice"]]);
    expect(m[0].content).toBe("refund please");
    expect(m[1].content).toBe("Sure.");
  });

  it("speaks the final answer, highlights progress, and returns to listening when done", async () => {
    const { store, t, ws } = await started();
    act(() => ws.push({ type: "answer", text: "Refunds take **30** days [1]." }));
    expect(store.getState().state).toBe("speaking");
    expect(t.speak.mock.calls[0][0]).toBe("Refunds take 30 days .");
    const [, onBoundary, onEnd] = t.speak.mock.calls[0];
    act(() => onBoundary(7));
    expect(store.getState().spoken).toBe(7);
    act(() => ws.push({ type: "state", state: "listening" }));
    expect(store.getState().state).toBe("speaking"); // server idle state must not cut off playback
    act(() => onEnd());
    expect(store.getState().state).toBe("listening");
  });

  it("interrupt stops playback, tells the server, and listens", async () => {
    const { store, t, ws } = await started();
    act(() => ws.push({ type: "answer", text: "A long answer here" }));
    act(() => store.getState().interrupt());
    expect(t.cancel).toHaveBeenCalled();
    expect(JSON.parse(ws.sent.at(-1)!)).toEqual({ type: "interrupt" });
    expect(store.getState().state).toBe("listening");
  });

  it("surfaces STT errors, and stop() closes the socket and cancels speech", async () => {
    const { store, t, ws } = await started();
    act(() => ws.push({ type: "stt_error", message: "I didn't catch that", retryable: true }));
    expect(store.getState().error).toBe("I didn't catch that");
    store.getState().stop();
    expect(ws.readyState).toBe(3);
    expect(t.cancel).toHaveBeenCalled();
    expect(store.getState().state).toBe("off");
  });

  it("an unreachable voice service becomes an error, not a hang", async () => {
    class Dead extends FakeWS { constructor(u: string) { super(u); this.readyState = 0; } }
    vi.useFakeTimers();
    const store = createVoiceStore({ WS: Dead as unknown as typeof WebSocket, tts: tts(), base: "http://api" });
    const p = store.getState().start();
    await vi.advanceTimersByTimeAsync(8100);
    await p;
    vi.useRealTimers();
    expect(store.getState().error).toMatch(/couldn't reach/i);
    expect(store.getState().state).toBe("off");
  });
});

describe("components", () => {
  it("Karaoke dims the unspoken part", () => {
    render(<Karaoke text="hello world" spoken={5} />);
    expect(screen.getByTestId("karaoke").children[0]).toHaveTextContent("hello");
    expect(screen.getByTestId("karaoke").children[1]).toHaveTextContent("world");
  });

  it("VoicePanel shows status, lets you type, and End returns to chat", async () => {
    render(<VoicePanel />);
    expect(screen.getByTestId("voice-panel")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Interrupt" })).toBeDisabled();
    const u = userEvent.setup();
    await u.click(screen.getByRole("button", { name: /mute microphone/i }));
    expect(screen.getByText("Mic muted")).toBeInTheDocument();
    await u.click(screen.getByRole("button", { name: /end voice/i }));
    expect(useUi.getState().mode).toBe("chat");
  });
});
