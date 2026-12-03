import type { WireEvent } from "./events";

/**
 * Incremental Server-Sent-Events parser. Feed it text chunks; it returns the complete events found so far.
 * Handles frames split across chunks, CRLF, multi-line data, comment/heartbeat lines and malformed JSON
 * (skipped, never thrown) so one bad frame can't kill a live stream.
 */
export class SseParser {
  private buf = "";

  push(chunk: string): WireEvent[] {
    this.buf += chunk;
    const out: WireEvent[] = [];
    // frames are separated by a blank line (\n\n or \r\n\r\n)
    for (;;) {
      const m = /\r?\n\r?\n/.exec(this.buf);
      if (!m) break;
      const frame = this.buf.slice(0, m.index);
      this.buf = this.buf.slice(m.index + m[0].length);
      const ev = parseFrame(frame);
      if (ev) out.push(ev);
    }
    return out;
  }
}

export function parseFrame(frame: string): WireEvent | null {
  let id = -1;
  let type = "message";
  const data: string[] = [];
  for (const raw of frame.split(/\r?\n/)) {
    if (!raw || raw.startsWith(":")) continue; // comment / heartbeat
    const i = raw.indexOf(":");
    const field = i === -1 ? raw : raw.slice(0, i);
    let value = i === -1 ? "" : raw.slice(i + 1);
    if (value.startsWith(" ")) value = value.slice(1);
    if (field === "id") id = Number.parseInt(value, 10);
    else if (field === "event") type = value;
    else if (field === "data") data.push(value);
  }
  if (!data.length) return null;
  try {
    return { seq: Number.isNaN(id) ? -1 : id, type, data: JSON.parse(data.join("\n")) };
  } catch {
    return null;
  }
}

/** Async-iterate the events of a fetch Response body. */
export async function* readSse(body: ReadableStream<Uint8Array>): AsyncGenerator<WireEvent> {
  const reader = body.getReader();
  const dec = new TextDecoder("utf-8"); // stream mode keeps multi-byte chars split across chunks intact
  const parser = new SseParser();
  try {
    for (;;) {
      const { value, done } = await reader.read();
      if (done) break;
      for (const ev of parser.push(dec.decode(value, { stream: true }))) yield ev;
    }
    const tail = dec.decode();
    if (tail) for (const ev of parser.push(tail)) yield ev;
  } finally {
    reader.releaseLock();
  }
}
