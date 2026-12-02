import { describe, expect, it } from "vitest";
import { parseFrame, readSse, SseParser } from "@/lib/sse";

const frame = (seq: number, type: string, data: unknown) => `id: ${seq}\nevent: ${type}\ndata: ${JSON.stringify(data)}\n\n`;

describe("SseParser", () => {
  it("parses one frame", () => {
    const evs = new SseParser().push(frame(3, "token", { delta: "hi" }));
    expect(evs).toEqual([{ seq: 3, type: "token", data: { delta: "hi" } }]);
  });

  it("parses several frames in one chunk, in order", () => {
    const evs = new SseParser().push(frame(0, "step", { id: "a" }) + frame(1, "token", { delta: "x" }));
    expect(evs.map((e) => [e.seq, e.type])).toEqual([[0, "step"], [1, "token"]]);
  });

  it("buffers a frame that is split across chunks", () => {
    const p = new SseParser();
    const f = frame(7, "token", { delta: "hello" });
    expect(p.push(f.slice(0, 15))).toEqual([]);
    expect(p.push(f.slice(15, 30))).toEqual([]);
    expect(p.push(f.slice(30))).toHaveLength(1);
  });

  it("property: any chunking of a stream yields the same events", () => {
    const stream = [frame(0, "step", { id: "x", label: "Searching" }), frame(1, "token", { delta: "héllo 🚀\nworld" }), ": keep-alive\n\n",
      frame(2, "done", { status: "done" })].join("");
    const whole = new SseParser().push(stream);
    expect(whole).toHaveLength(3);
    for (let size = 1; size <= 23; size++) {
      const p = new SseParser();
      const got = [];
      for (let i = 0; i < stream.length; i += size) got.push(...p.push(stream.slice(i, i + size)));
      expect(got).toEqual(whole);
    }
  });

  it("handles CRLF line endings", () => {
    const evs = new SseParser().push('id: 1\r\nevent: token\r\ndata: {"delta":"a"}\r\n\r\n');
    expect(evs).toEqual([{ seq: 1, type: "token", data: { delta: "a" } }]);
  });

  it("ignores heartbeat comments", () => {
    expect(new SseParser().push(": keep-alive\n\n")).toEqual([]);
    expect(new SseParser().push(`: keep-alive\n\n${frame(1, "token", { delta: "a" })}`)).toHaveLength(1);
  });

  it("joins multi-line data fields", () => {
    const ev = parseFrame('event: x\ndata: {"a":\ndata: 1}');
    expect(ev?.data).toEqual({ a: 1 });
  });

  it("skips malformed JSON but keeps the stream alive", () => {
    const evs = new SseParser().push(`event: token\ndata: {not json\n\n${frame(2, "token", { delta: "ok" })}`);
    expect(evs).toHaveLength(1);
    expect(evs[0].data.delta).toBe("ok");
  });

  it("defaults: missing id -> -1, missing event -> 'message', no data -> dropped", () => {
    expect(parseFrame('data: {"a":1}')).toEqual({ seq: -1, type: "message", data: { a: 1 } });
    expect(parseFrame("event: token")).toBeNull();
  });

  it("does not emit a trailing frame until its blank-line terminator arrives", () => {
    const p = new SseParser();
    expect(p.push('id: 1\nevent: token\ndata: {"delta":"a"}\n')).toEqual([]);
    expect(p.push("\n")).toHaveLength(1);
  });

  it("ignores unknown fields and strips a single leading space only", () => {
    const ev = parseFrame('retry: 100\nfoo: bar\nevent:  spaced\ndata: {"a":" x"}');
    expect(ev?.type).toBe(" spaced");
    expect(ev?.data.a).toBe(" x");
  });
});

describe("readSse", () => {
  const enc = new TextEncoder();
  const streamOf = (chunks: Uint8Array[]) =>
    new ReadableStream<Uint8Array>({ start(c) { chunks.forEach((x) => c.enqueue(x)); c.close(); } });

  it("reassembles multi-byte characters split across byte chunks", async () => {
    const bytes = enc.encode(frame(0, "token", { delta: "naïve 日本語 🚀" }));
    const cut = bytes.indexOf(0xf0) + 2; // split inside the 4-byte emoji
    const out = [];
    for await (const ev of readSse(streamOf([bytes.slice(0, cut), bytes.slice(cut)]))) out.push(ev);
    expect(out[0].data.delta).toBe("naïve 日本語 🚀");
  });

  it("yields events as they arrive and finishes when the stream closes", async () => {
    const out = [];
    for await (const ev of readSse(streamOf([enc.encode(frame(0, "step", {})), enc.encode(frame(1, "done", {}))]))) out.push(ev.type);
    expect(out).toEqual(["step", "done"]);
  });

  it("propagates a mid-stream network error to the consumer", async () => {
    const body = new ReadableStream<Uint8Array>({
      start(c) { c.enqueue(enc.encode(frame(0, "token", { delta: "a" }))); },
      pull(c) { c.error(new TypeError("network error")); },
    });
    const seen: string[] = [];
    await expect((async () => { for await (const ev of readSse(body)) seen.push(ev.type); })()).rejects.toThrow("network error");
    expect(seen).toEqual(["token"]);
  });
});
