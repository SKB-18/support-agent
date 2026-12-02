import { describe, expect, it, vi } from "vitest";
import { answer, apiError, fakeApi, gen, lastAssistant, makeStore, memStorage } from "./helpers";

const SESSION = JSON.stringify({ id: "s-old", token: "t-old" });

describe("boot", () => {
  it("healthy: loads meta, creates and stores a session, becomes ready", async () => {
    const { store, api, storage } = makeStore();
    await store.getState().boot();
    const s = store.getState();
    expect(s.connection).toBe("ready");
    expect(s.session).toEqual({ id: "s1", token: "tok1" });
    expect(JSON.parse(storage.data["sa.session.v1"])).toEqual({ id: "s1", token: "tok1" });
    expect(api.meta).toHaveBeenCalledOnce();
  });

  it("sleeping backend: goes 'warming', keeps polling, then becomes ready", async () => {
    let calls = 0;
    const { store } = makeStore(fakeApi({ health: vi.fn(async () => ++calls > 3) }));
    const seen = new Set<string>();
    store.subscribe((s) => seen.add(s.connection));
    await store.getState().boot();
    expect(seen.has("warming")).toBe(true);
    expect(store.getState().connection).toBe("ready");
  });

  it("never healthy: ends offline (does not spin forever)", async () => {
    const { store, api } = makeStore(fakeApi({ health: vi.fn(async () => false) }));
    await store.getState().boot();
    expect(store.getState().connection).toBe("offline");
    expect(api.health.mock.calls.length).toBeGreaterThan(1); // it polled, then gave up at the deadline
  });

  it("restores a saved session and rehydrates history + identity", async () => {
    const api = fakeApi({
      history: vi.fn(async () => ({
        messages: [{ id: 1, role: "user", content: "hi", modality: "chat", interrupted: false, turn_id: null, created_at: "" },
          { id: 2, role: "assistant", content: "hello", modality: "voice", interrupted: true, turn_id: "t", created_at: "" }],
        turns: [], summary: null, identity: { verified: true, user_id: "U2", tier: "pro" },
      })),
    });
    const { store } = makeStore(api, memStorage({ "sa.session.v1": SESSION }));
    await store.getState().boot();
    const s = store.getState();
    expect(api.createSession).not.toHaveBeenCalled();
    expect(s.session?.id).toBe("s-old");
    expect(s.identity).toEqual({ verified: true, user_id: "U2", tier: "pro" });
    expect(s.messages.map((m) => [m.role, m.content, m.modality, m.interrupted])).toEqual([["user", "hi", "chat", false], ["assistant", "hello", "voice", true]]);
  });

  it.each([401, 404])("a saved session answering %i is replaced by a fresh one", async (status) => {
    const api = fakeApi({ history: vi.fn(async () => { throw apiError(status); }) });
    const { store, storage } = makeStore(api, memStorage({ "sa.session.v1": SESSION }));
    await store.getState().boot();
    expect(api.createSession).toHaveBeenCalledOnce();
    expect(store.getState().connection).toBe("ready");
    expect(JSON.parse(storage.data["sa.session.v1"]).id).toBe("s1");
  });

  it("corrupted storage value is ignored", async () => {
    const { store, api } = makeStore(fakeApi(), memStorage({ "sa.session.v1": "{not json" }));
    await store.getState().boot();
    expect(api.createSession).toHaveBeenCalledOnce();
    expect(store.getState().connection).toBe("ready");
  });

  it("a server error while loading history -> offline (not a silent new session)", async () => {
    const api = fakeApi({ history: vi.fn(async () => { throw apiError(500); }) });
    const { store } = makeStore(api, memStorage({ "sa.session.v1": SESSION }));
    await store.getState().boot();
    expect(store.getState().connection).toBe("offline");
  });
});

describe("send", () => {
  async function ready(api = fakeApi()) {
    const m = makeStore(api);
    await m.store.getState().boot();
    return m;
  }

  it("streams an answer into the assistant message and refreshes identity", async () => {
    const { store, api } = await ready();
    await store.getState().send("  What is the refund policy?  ");
    const s = store.getState();
    expect(s.busy).toBe(false);
    expect(s.messages.map((m) => m.role)).toEqual(["user", "assistant"]);
    expect(s.messages[0].content).toBe("What is the refund policy?"); // trimmed
    const a = lastAssistant(store);
    expect(a.content).toBe("Hello there friend");
    expect(a.turn?.status).toBe("done");
    expect(api.history).toHaveBeenCalled(); // identity refreshed after the turn
  });

  it("ignores blank messages and sends while a turn is in flight", async () => {
    const { store, api } = await ready(fakeApi({ openChat: vi.fn(async () => ({ turnId: "t", events: gen(answer("slow answer"), { delayMs: 20 }) })) }));
    await store.getState().send("   ");
    expect(api.openChat).not.toHaveBeenCalled();
    const first = store.getState().send("one");
    await store.getState().send("two"); // busy: ignored
    await first;
    expect(api.openChat).toHaveBeenCalledOnce();
  });

  it("passes enabled chaos modes as a comma-separated header value", async () => {
    const { store, api } = await ready();
    store.getState().setChaos("tool_500", true);
    store.getState().setChaos("llm_429", true);
    store.getState().setChaos("tool_timeout", false);
    await store.getState().send("hi there friend");
    expect(api.openChat.mock.calls[0][2].chaos).toBe("tool_500,llm_429");
  });

  it("a request failure becomes a recoverable error on the assistant turn, then retry succeeds", async () => {
    const openChat = vi.fn()
      .mockRejectedValueOnce(apiError(500, "internal"))
      .mockResolvedValue({ turnId: "t1", events: gen(answer("Recovered fine")) });
    const { store } = await ready(fakeApi({ openChat }));
    await store.getState().send("hello world friend");
    let a = lastAssistant(store);
    expect(a.turn?.status).toBe("error");
    expect(a.turn?.error).toMatchObject({ code: "http_500", message: "internal", recoverable: true });
    await store.getState().retry(a.id);
    a = lastAssistant(store);
    expect(a.content).toBe("Recovered fine");
    expect(store.getState().messages.filter((m) => m.role === "user")).toHaveLength(1); // no duplicate user bubble
  });

  it("a network failure before any response is a recoverable 'network' error", async () => {
    const { store } = await ready(fakeApi({ openChat: vi.fn(async () => { throw new TypeError("Failed to fetch"); }) }));
    await store.getState().send("hello world friend");
    expect(lastAssistant(store).turn?.error).toMatchObject({ code: "network", recoverable: true });
    expect(store.getState().busy).toBe(false);
  });

  it("expired session (401) is replaced transparently and the message re-sent once", async () => {
    const openChat = vi.fn()
      .mockRejectedValueOnce(apiError(401, "invalid token"))
      .mockResolvedValue({ turnId: "t2", events: gen(answer("Works now")) });
    const createSession = vi.fn().mockResolvedValueOnce({ id: "s1", token: "a" }).mockResolvedValueOnce({ id: "s2", token: "b" });
    const { store } = await ready(fakeApi({ openChat, createSession }));
    await store.getState().send("hello world friend");
    const s = store.getState();
    expect(s.session?.id).toBe("s2");
    expect(s.notice).toMatch(/expired/i);
    expect(s.messages.map((m) => m.role)).toEqual(["user", "assistant"]);
    expect(lastAssistant(store).content).toBe("Works now");
  });

  it("does not loop forever when the fresh session is also rejected", async () => {
    const openChat = vi.fn(async () => { throw apiError(401, "nope"); });
    const { store } = await ready(fakeApi({ openChat }));
    await store.getState().send("hello world friend");
    expect(openChat).toHaveBeenCalledTimes(2); // original + one recovery attempt
    expect(lastAssistant(store).turn?.status).toBe("error");
    expect(store.getState().busy).toBe(false);
  });

  it("resumes after a mid-stream disconnect without duplicating text", async () => {
    const evs = answer("one two three four five");
    const openChat = vi.fn(async () => ({ turnId: "t1", events: gen(evs, { throwAfter: 5 }) }));
    const openEvents = vi.fn(async (_s, _t, after: number) => ({ turnId: "t1", events: gen(evs.slice(after)) }));
    const { store } = await ready(fakeApi({ openChat, openEvents }));
    await store.getState().send("hello world friend");
    expect(openEvents).toHaveBeenCalledOnce();
    expect(openEvents.mock.calls[0][2]).toBe(5); // continues right after the last applied seq
    expect(lastAssistant(store).content).toBe("one two three four five");
    expect(lastAssistant(store).turn?.status).toBe("done");
  });

  it("gives up cleanly when the turn can no longer be resumed", async () => {
    const evs = answer("one two three");
    const { store } = await ready(fakeApi({
      openChat: vi.fn(async () => ({ turnId: "t1", events: gen(evs, { throwAfter: 3 }) })),
      openEvents: vi.fn(async () => { throw apiError(404, "turn not found or expired"); }),
    }));
    await store.getState().send("hello world friend");
    expect(lastAssistant(store).turn?.status).toBe("error");
    expect(store.getState().busy).toBe(false);
  });

  it("retract replaces the visible draft with the regenerated answer", async () => {
    const evs = [
      { seq: 0, type: "token", data: { delta: "Refunds within 90 days" } },
      { seq: 1, type: "retract", data: { unsupported: ["90 days"], will_retry: true } },
      { seq: 2, type: "token", data: { delta: "Refunds within 30 days" } },
      { seq: 3, type: "done", data: { turn_id: "t1", status: "done", outcome: "answered" } },
    ];
    const { store } = await ready(fakeApi({ openChat: vi.fn(async () => ({ turnId: "t1", events: gen(evs) })) }));
    await store.getState().send("refund window please now");
    expect(lastAssistant(store).content).toBe("Refunds within 30 days");
    expect(lastAssistant(store).turn?.retractions).toHaveLength(1);
  });
});

describe("stop / newChat", () => {
  it("stop aborts, tells the server and marks the turn cancelled with the partial text kept", async () => {
    const evs = answer("this answer is long enough to be interrupted midway through");
    const openChat = vi.fn(async (_s, _m, o: { signal: AbortSignal }) => ({
      turnId: "t9",
      events: (async function* () {
        for (const e of evs) {
          if (o.signal.aborted) throw new DOMException("aborted", "AbortError");
          await new Promise((r) => setTimeout(r, 15));
          yield e;
        }
      })(),
    }));
    const { store, api } = makeStore(fakeApi({ openChat }));
    await store.getState().boot();
    const sending = store.getState().send("hello world friend");
    await vi.waitFor(() => expect(lastAssistant(store)?.content.length).toBeGreaterThan(3));
    await store.getState().stop();
    await sending;
    const a = lastAssistant(store);
    expect(api.cancel).toHaveBeenCalledWith({ id: "s1", token: "tok1" }, "t9");
    expect(a.turn?.status).toBe("cancelled");
    expect(a.interrupted).toBe(true);
    expect(a.content.length).toBeGreaterThan(3);
    expect(store.getState().busy).toBe(false);
  });

  it("newChat deletes the session, clears storage and starts empty", async () => {
    const api = fakeApi({ createSession: vi.fn().mockResolvedValueOnce({ id: "s1", token: "a" }).mockResolvedValueOnce({ id: "s2", token: "b" }) });
    const { store, storage } = makeStore(api);
    await store.getState().boot();
    await store.getState().send("hello world friend");
    await store.getState().newChat();
    const s = store.getState();
    expect(api.deleteSession).toHaveBeenCalledWith({ id: "s1", token: "a" });
    expect(s.session?.id).toBe("s2");
    expect(s.messages).toEqual([]);
    expect(JSON.parse(storage.data["sa.session.v1"]).id).toBe("s2");
  });
});
