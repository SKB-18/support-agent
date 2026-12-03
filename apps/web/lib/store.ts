import { create } from "zustand";
import { api as realApi, ApiError, type Api, type DemoAccount, type Meta, type Session } from "./api";
import type { ChatMessage, Identity, TurnView, WireEvent } from "./events";
import { applyEvent, newTurn } from "./reducer";

export type Connection = "booting" | "warming" | "ready" | "offline";
const KEY = "sa.session.v1";
const MAX_RESUMES = 3;

export interface Storage_ { get(k: string): string | null; set(k: string, v: string): void; del(k: string): void }
export const browserStorage: Storage_ = {
  get: (k) => { try { return window.localStorage.getItem(k); } catch { return null; } },
  set: (k, v) => { try { window.localStorage.setItem(k, v); } catch { /* private mode */ } },
  del: (k) => { try { window.localStorage.removeItem(k); } catch { /* private mode */ } },
};

const uid = () => (globalThis.crypto?.randomUUID?.() ?? `${Date.now()}-${Math.random().toString(16).slice(2)}`);
const ANON: Identity = { verified: false, user_id: null, tier: null };

export interface ChatState {
  connection: Connection;
  session: Session | null;
  messages: ChatMessage[];
  identity: Identity;
  meta: Meta | null;
  busy: boolean;
  chaos: Record<string, boolean>;
  notice: string | null;
  boot(): Promise<void>;
  send(text: string): Promise<void>;
  stop(): Promise<void>;
  retry(messageId: string): Promise<void>;
  voiceUser(text: string): void;
  voiceEvent(ev: WireEvent): void;
  newChat(): Promise<void>;
  setChaos(key: string, on: boolean): void;
  dismissNotice(): void;
}

export interface StoreDeps { api: Api; storage: Storage_; sleep: (ms: number) => Promise<void>; warmAfterMs: number; bootMaxWaitMs: number }

/** How long boot keeps polling a sleeping backend before declaring it offline (free-tier hosts can take ~1 min to wake). */
export const BOOT_MAX_WAIT_MS = Number(process.env.NEXT_PUBLIC_BOOT_MAX_WAIT_MS ?? 110_000);

export function createChatStore(deps: Partial<StoreDeps> = {}) {
  const d: StoreDeps = {
    api: deps.api ?? realApi,
    storage: deps.storage ?? browserStorage,
    sleep: deps.sleep ?? ((ms) => new Promise((r) => setTimeout(r, ms))),
    warmAfterMs: deps.warmAfterMs ?? 2500,
    bootMaxWaitMs: deps.bootMaxWaitMs ?? BOOT_MAX_WAIT_MS,
  };
  let abort: AbortController | null = null;

  return create<ChatState>((set, get) => {
    const patchAssistant = (id: string, fn: (t: TurnView) => TurnView) =>
      set((s) => ({
        messages: s.messages.map((m) => {
          if (m.id !== id || !m.turn) return m;
          const turn = fn(m.turn);
          return { ...m, turn, content: turn.text, interrupted: turn.status === "cancelled" };
        }),
      }));

    const newSession = async (): Promise<Session> => {
      const s = await d.api.createSession();
      d.storage.set(KEY, JSON.stringify(s));
      set({ session: s, messages: [], identity: ANON });
      return s;
    };

    const loadHistory = async (s: Session) => {
      const h = await d.api.history(s);
      set({
        identity: h.identity,
        messages: h.messages.map((m) => ({ id: `h${m.id}`, role: m.role, content: m.content, modality: m.modality, interrupted: m.interrupted })),
      });
    };

    const refreshIdentity = async () => {
      const s = get().session;
      if (!s) return;
      try {
        set({ identity: (await d.api.history(s)).identity });
      } catch { /* identity chip just keeps its previous value */ }
    };

    /** Drive one stream to completion, resuming (GET events?after=) if the connection drops mid-turn. */
    const consume = async (assistantId: string, first: () => Promise<{ turnId: string; events: AsyncGenerator<WireEvent> }>, sess: Session) => {
      let turnId = "";
      let open = first;
      let resumes = 0;
      for (;;) {
        try {
          const st = await open();
          turnId = st.turnId || turnId;
          patchAssistant(assistantId, (t) => ({ ...t, id: turnId || t.id }));
          for await (const ev of st.events) patchAssistant(assistantId, (t) => applyEvent(t, ev));
          return;
        } catch (e) {
          if (abort?.signal.aborted) return;
          const cur = get().messages.find((m) => m.id === assistantId)?.turn;
          const finished = cur && cur.status !== "streaming";
          if (finished) return;
          if (turnId && resumes < MAX_RESUMES && !(e instanceof ApiError && e.status !== 502)) {
            resumes += 1;
            await d.sleep(300 * resumes);
            const after = (cur?.lastSeq ?? -1) + 1;
            open = () => d.api.openEvents(sess, turnId, after, abort?.signal);
            continue;
          }
          throw e;
        }
      }
    };

    const run = async (text: string, assistantId: string, allowRecovery = true): Promise<void> => {
      const sess = get().session;
      if (!sess) return;
      abort = new AbortController();
      const chaos = Object.entries(get().chaos).filter(([, on]) => on).map(([k]) => k).join(",");
      try {
        await consume(assistantId, () => d.api.openChat(sess, text, { signal: abort!.signal, chaos: chaos || undefined }), sess);
      } catch (e) {
        if (e instanceof ApiError && (e.status === 401 || e.status === 404) && allowRecovery) {
          // session expired / wiped: start a fresh one transparently and re-send once
          await newSession();
          set({
            notice: "Your previous session expired, so I started a new one.",
            messages: [{ id: uid(), role: "user", content: text, modality: "chat" },
              { id: assistantId, role: "assistant", content: "", modality: "chat", turn: newTurn() }],
          });
          return run(text, assistantId, false);
        }
        const msg = e instanceof ApiError ? e.message : "I couldn't reach the server.";
        patchAssistant(assistantId, (t) => ({
          ...t, status: "error", error: { code: e instanceof ApiError ? `http_${e.status}` : "network", message: msg, recoverable: true },
        }));
      } finally {
        abort = null;
        set({ busy: false });
        void refreshIdentity();
      }
    };

    return {
      connection: "booting",
      session: null,
      messages: [],
      identity: ANON,
      meta: null,
      busy: false,
      chaos: {},
      notice: null,

      async boot() {
        set({ connection: "booting" });
        const warm = setTimeout(() => get().connection === "booting" && set({ connection: "warming" }), d.warmAfterMs);
        let up = false;
        const deadline = Date.now() + d.bootMaxWaitMs;
        for (let i = 0; !up; i++) {
          up = await d.api.health();
          if (up || Date.now() >= deadline) break;
          await d.sleep(Math.min(3000, 500 + i * 250));
        }
        clearTimeout(warm);
        if (!up) return set({ connection: "offline" });
        try {
          set({ meta: await d.api.meta() });
          const saved = d.storage.get(KEY);
          if (saved) {
            try {
              const s = JSON.parse(saved) as Session;
              set({ session: s });
              await loadHistory(s);
            } catch (e) {
              if (e instanceof ApiError && (e.status === 401 || e.status === 404)) await newSession();
              else if (e instanceof SyntaxError) await newSession();
              else throw e;
            }
          } else {
            await newSession();
          }
          set({ connection: "ready" });
        } catch {
          set({ connection: "offline" });
        }
      },

      // voice turns are rendered in the same transcript as chat, driven by the same event reducer
      voiceUser(text) {
        set((s) => ({ messages: [...s.messages,
          { id: uid(), role: "user", content: text, modality: "voice" },
          { id: uid(), role: "assistant", content: "", modality: "voice", turn: newTurn() }] }));
      },
      voiceEvent(ev) {
        const last = [...get().messages].reverse().find((m) => m.role === "assistant" && m.turn);
        if (last) patchAssistant(last.id, (t) => applyEvent(t, ev));
        if (ev.type === "done") void d.api.history(get().session!).then((h) => set({ identity: h.identity })).catch(() => undefined);
      },

      async send(text) {
        const t = text.trim();
        if (!t || get().busy || !get().session) return;
        const assistantId = uid();
        set((s) => ({
          busy: true, notice: null,
          messages: [...s.messages,
            { id: uid(), role: "user", content: t, modality: "chat" },
            { id: assistantId, role: "assistant", content: "", modality: "chat", turn: newTurn() }],
        }));
        await run(t, assistantId);
      },

      async stop() {
        const s = get();
        const last = [...s.messages].reverse().find((m) => m.role === "assistant" && m.turn?.status === "streaming");
        abort?.abort();
        if (s.session && last?.turn?.id) await d.api.cancel(s.session, last.turn.id);
        if (last) {
          patchAssistant(last.id, (t) =>
            t.status === "streaming" ? applyEvent(t, { seq: -1, type: "done", data: { turn_id: t.id, status: "cancelled", outcome: t.outcome ?? "answered" } }) : t);
        }
        set({ busy: false });
      },

      async retry(messageId) {
        const s = get();
        const idx = s.messages.findIndex((m) => m.id === messageId);
        const user = idx > 0 ? s.messages[idx - 1] : undefined;
        if (!user || user.role !== "user" || s.busy) return;
        const assistantId = uid();
        set({
          busy: true,
          messages: [...s.messages.slice(0, idx - 1),
            { ...user, id: uid() },
            { id: assistantId, role: "assistant", content: "", modality: "chat", turn: newTurn() }],
        });
        await run(user.content, assistantId);
      },

      async newChat() {
        const s = get().session;
        abort?.abort();
        if (s) await d.api.deleteSession(s).catch(() => undefined);
        d.storage.del(KEY);
        set({ busy: false, notice: null });
        try {
          await newSession();
        } catch {
          set({ connection: "offline" });
        }
      },

      setChaos: (key, on) => set((s) => ({ chaos: { ...s.chaos, [key]: on } })),
      dismissNotice: () => set({ notice: null }),
    };
  });
}

export const useChat = createChatStore();
export type { DemoAccount };
