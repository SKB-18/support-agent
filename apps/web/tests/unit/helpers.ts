import { vi } from "vitest";
import { ApiError, type Api, type History, type Session } from "@/lib/api";
import type { WireEvent } from "@/lib/events";
import { createChatStore, type Storage_ } from "@/lib/store";

export const EMPTY_HISTORY: History = { messages: [], turns: [], summary: null, identity: { verified: false, user_id: null, tier: null } };

export function memStorage(initial: Record<string, string> = {}): Storage_ & { data: Record<string, string> } {
  const data = { ...initial };
  return { data, get: (k) => data[k] ?? null, set: (k, v) => { data[k] = v; }, del: (k) => { delete data[k]; } };
}

export const answer = (text: string, extra: WireEvent[] = []): WireEvent[] => {
  const evs: [string, unknown][] = [
    ["step", { id: "retrieve", label: "Searching", status: "active" }], ["step", { id: "retrieve", label: "Searching", status: "done" }],
    ...text.split(" ").map((w, i, a) => ["token", { delta: w + (i < a.length - 1 ? " " : "") }] as [string, unknown]),
  ];
  const base = evs.map(([type, data], seq) => ({ seq, type, data }));
  const tail = [...extra, { seq: 0, type: "done", data: { turn_id: "t1", status: "done", outcome: "answered" } }]
    .map((e, i) => ({ ...e, seq: base.length + i }));
  return [...base, ...tail];
};

export async function* gen(events: WireEvent[], opts: { throwAfter?: number; delayMs?: number } = {}): AsyncGenerator<WireEvent> {
  for (let i = 0; i < events.length; i++) {
    if (opts.throwAfter !== undefined && i === opts.throwAfter) throw new TypeError("network error");
    if (opts.delayMs) await new Promise((r) => setTimeout(r, opts.delayMs));
    yield events[i];
  }
}

/** Fully controllable fake of the backend API. */
export function fakeApi(over: Partial<Record<keyof Api, unknown>> = {}) {
  const session: Session = { id: "s1", token: "tok1" };
  const api = {
    health: vi.fn(async () => true),
    meta: vi.fn(async () => ({ demo_accounts: [], models: [], chaos_enabled: true, max_message_chars: 2000, gate_tau: 0.58 })),
    createSession: vi.fn(async () => session),
    history: vi.fn(async () => EMPTY_HISTORY),
    deleteSession: vi.fn(async () => undefined),
    openChat: vi.fn(async () => ({ turnId: "t1", events: gen(answer("Hello there friend")) })),
    openEvents: vi.fn(async () => ({ turnId: "t1", events: gen([]) })),
    cancel: vi.fn(async () => undefined),
    getTurn: vi.fn(async () => ({ trace: null, status: "done" })),
    ...over,
  } as unknown as Api & { [K in keyof Api]: ReturnType<typeof vi.fn> };
  return api;
}

export const apiError = (status: number, message = "boom") => new ApiError(status, message);

export function makeStore(api = fakeApi(), storage = memStorage()) {
  const store = createChatStore({ api, storage, sleep: () => new Promise((r) => setTimeout(r, 1)), warmAfterMs: 0, bootMaxWaitMs: 60 });
  return { store, api, storage };
}

export const lastAssistant = (store: ReturnType<typeof makeStore>["store"]) =>
  [...store.getState().messages].reverse().find((m) => m.role === "assistant")!;
