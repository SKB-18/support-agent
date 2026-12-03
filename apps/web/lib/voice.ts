import { create } from "zustand";
import { API_URL } from "./api";
import type { WireEvent } from "./events";
import { useChat } from "./store";

export type VoiceState = "off" | "connecting" | "listening" | "transcribing" | "thinking" | "speaking";

export const wsUrl = (base: string, token: string, chaos = "") =>
  `${base.replace(/^http/, "ws")}/v1/voice?token=${encodeURIComponent(token)}${chaos ? `&chaos=${encodeURIComponent(chaos)}` : ""}`;

/** What we read aloud: no citation markers or markdown punctuation. Karaoke highlights this same string. */
export const speakable = (md: string) =>
  md.replace(/\[\d+\]/g, "").replace(/[*_`#>]+/g, "").replace(/\[([^\]]+)\]\([^)]+\)/g, "$1").replace(/\s+/g, " ").trim();

export const rms = (buf: Float32Array | Uint8Array, byteMode = false) => {
  let sum = 0;
  for (let i = 0; i < buf.length; i++) { const v = byteMode ? (buf[i] - 128) / 128 : buf[i]; sum += v * v; }
  return Math.sqrt(sum / Math.max(buf.length, 1));
};

/** Energy VAD with hangover. feed() returns "start" / "end" transitions; speech shorter than minMs is dropped as a click/cough. */
export class Vad {
  speaking = false;
  private since = 0;
  private lastLoud = 0;
  constructor(private threshold = 0.04, private hangoverMs = 800, private minMs = 250) {}
  feed(level: number, now: number): "start" | "end" | "drop" | null {
    if (level >= this.threshold) {
      this.lastLoud = now;
      if (!this.speaking) { this.speaking = true; this.since = now; return "start"; }
    } else if (this.speaking && now - this.lastLoud >= this.hangoverMs) {
      this.speaking = false;
      return this.lastLoud - this.since >= this.minMs ? "end" : "drop";
    }
    return null;
  }
}

export interface Tts { speak(text: string, onBoundary: (end: number) => void, onEnd: () => void): void; cancel(): void }
export const browserTts: Tts = {
  speak(text, onBoundary, onEnd) {
    if (typeof speechSynthesis === "undefined") return onEnd(); // no TTS in this browser: the text is still on screen
    const u = new SpeechSynthesisUtterance(text);
    u.onboundary = (e) => onBoundary(e.charIndex + (e.charLength || 1));
    u.onend = u.onerror = () => onEnd();
    speechSynthesis.cancel();
    speechSynthesis.speak(u);
  },
  cancel: () => { if (typeof speechSynthesis !== "undefined") speechSynthesis.cancel(); },
};

interface VoiceStore {
  state: VoiceState; level: number; levels: number[]; error: string | null;
  interim: string; answer: string; spoken: number; muted: boolean;
  start(): Promise<void>; stop(): void; interrupt(): void; sendText(t: string): void; setMuted(m: boolean): void;
}

export interface VoiceDeps { WS: typeof WebSocket; tts: Tts; base: string }

export function createVoiceStore(deps: Partial<VoiceDeps> = {}) {
  const d: VoiceDeps = { WS: deps.WS ?? (typeof WebSocket !== "undefined" ? WebSocket : (undefined as never)), tts: deps.tts ?? browserTts, base: deps.base ?? API_URL };
  let ws: WebSocket | null = null;
  let mic: { stop(): void } | null = null;

  return create<VoiceStore>((set, get) => {
    const chat = () => useChat.getState();
    const say = (o: object) => { if (ws?.readyState === 1) ws.send(JSON.stringify(o)); };

    function onMessage(raw: string) {
      const m = JSON.parse(raw);
      switch (m.type) {
        case "state":
          if (get().state !== "speaking" || m.state === "thinking") set({ state: m.state });
          break;
        case "transcript": chat().voiceUser(m.text); set({ interim: m.text, answer: "", spoken: 0 }); break;
        case "event": chat().voiceEvent(m.event as WireEvent); break;
        case "answer": {
          const text = speakable(m.text);
          set({ state: "speaking", answer: text, spoken: 0 });
          d.tts.speak(text, (spoken) => set({ spoken }), () => { if (get().state === "speaking") set({ state: "listening", spoken: get().answer.length }); });
          break;
        }
        case "stt_error": set({ error: m.message }); break;
        case "error": set({ error: m.message }); break;
      }
    }

    return {
      state: "off", level: 0, levels: Array(36).fill(0), error: null, interim: "", answer: "", spoken: 0, muted: false,
      async start() {
        const s = chat().session;
        if (!s || get().state !== "off") return;
        set({ state: "connecting", error: null });
        const chaos = Object.entries(chat().chaos).filter(([, on]) => on).map(([k]) => k).join(",");
        ws = new d.WS(wsUrl(d.base, s.token, chaos));
        ws.onmessage = (e) => onMessage(String(e.data));
        ws.onclose = () => { mic?.stop(); mic = null; d.tts.cancel(); set({ state: "off", level: 0 }); };
        ws.onerror = () => set({ error: "Voice connection failed" });
        await new Promise<void>((res) => { ws!.onopen = () => res(); setTimeout(res, 8000); });
        if (ws.readyState !== 1) { get().stop(); set({ error: "Couldn't reach the voice service" }); return; }
        try {
          mic = await openMic((l) => set((st) => ({ level: l, levels: [...st.levels.slice(1), l] })), () => get().muted, {
            onSpeechStart: () => { if (get().state === "speaking") get().interrupt(); },
            onUtterance: (b64, mime) => say({ type: "utterance", mime, data: b64 }),
          });
        } catch {
          set({ error: "Microphone unavailable — you can still type to the agent below." });
        }
      },
      stop() { mic?.stop(); mic = null; d.tts.cancel(); ws?.close(); ws = null; set({ state: "off", level: 0 }); },
      interrupt() { d.tts.cancel(); say({ type: "interrupt" }); set({ state: "listening" }); },
      sendText(t) { if (t.trim()) say({ type: "text", text: t.trim() }); },
      setMuted: (muted) => set({ muted }),
    };
  });
}

/** Browser-only: mic -> level meter + energy VAD -> one MediaRecorder blob per utterance.
 *  ponytail: recorder starts at speech onset so the first ~100ms can clip; add a ring-buffer pre-roll if STT misses first words. */
async function openMic(onLevel: (l: number) => void, muted: () => boolean, cb: { onSpeechStart(): void; onUtterance(b64: string, mime: string): void }) {
  const stream = await navigator.mediaDevices.getUserMedia({ audio: { echoCancellation: true, noiseSuppression: true } });
  const ctx = new AudioContext();
  const an = ctx.createAnalyser();
  an.fftSize = 1024;
  ctx.createMediaStreamSource(stream).connect(an);
  const buf = new Uint8Array(an.fftSize);
  const vad = new Vad();
  let rec: MediaRecorder | null = null;
  let chunks: Blob[] = [];
  let raf = 0;
  let live = true;
  const tick = () => {
    if (!live) return;
    an.getByteTimeDomainData(buf);
    const level = muted() ? 0 : rms(buf, true);
    onLevel(Math.min(level * 6, 1));
    const ev = muted() ? null : vad.feed(level, performance.now());
    if (ev === "start") {
      cb.onSpeechStart();
      chunks = [];
      rec = new MediaRecorder(stream);
      rec.ondataavailable = (e) => chunks.push(e.data);
      rec.start();
    } else if ((ev === "end" || ev === "drop") && rec) {
      const r = rec; rec = null;
      r.onstop = async () => {
        if (ev !== "end") return;
        const blob = new Blob(chunks, { type: r.mimeType });
        const bytes = new Uint8Array(await blob.arrayBuffer());
        let bin = ""; for (const b of bytes) bin += String.fromCharCode(b);
        cb.onUtterance(btoa(bin), r.mimeType || "audio/webm");
      };
      r.stop();
    }
    raf = requestAnimationFrame(tick);
  };
  raf = requestAnimationFrame(tick);
  return { stop() { live = false; cancelAnimationFrame(raf); if (rec?.state === "recording") rec.stop(); stream.getTracks().forEach((t) => t.stop()); void ctx.close(); } };
}

export const useVoice = createVoiceStore();
