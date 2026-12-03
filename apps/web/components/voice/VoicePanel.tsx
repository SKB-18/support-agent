"use client";
import { Hand, Mic, MicOff, PhoneOff, Send } from "lucide-react";
import { useEffect, useState } from "react";
import { clsj } from "@/lib/format";
import { useChat } from "@/lib/store";
import { useUi } from "@/lib/ui";
import { useVoice, type VoiceState } from "@/lib/voice";

const LABEL: Record<VoiceState, string> = {
  off: "Disconnected", connecting: "Connecting…", listening: "Listening", transcribing: "Transcribing…", thinking: "Thinking…", speaking: "Speaking — talk or tap to interrupt",
};

export function Waveform({ level, levels, active }: { level: number; levels: number[]; active: boolean }) {
  return (
    <div className="flex h-16 items-center justify-center gap-[3px]" role="img" aria-label={`Microphone level ${Math.round(level * 100)}%`} data-testid="waveform" data-active={active}>
      {levels.map((v, i) => (
        <span key={i} className={clsj("w-1 rounded-full transition-[height] duration-75", active ? "bg-accent" : "bg-line")} style={{ height: `${6 + v * 54}px` }} />
      ))}
    </div>
  );
}

export function Karaoke({ text, spoken }: { text: string; spoken: number }) {
  return (
    <p className="text-[15px] leading-relaxed" data-testid="karaoke">
      <span className="text-fg">{text.slice(0, spoken)}</span><span className="text-muted">{text.slice(spoken)}</span>
    </p>
  );
}

export function VoicePanel() {
  const v = useVoice();
  const connection = useChat((s) => s.connection);
  const setMode = useUi((s) => s.setMode);
  const [typed, setTyped] = useState("");
  useEffect(() => { if (connection === "ready") void useVoice.getState().start(); return () => useVoice.getState().stop(); }, [connection]);

  const end = () => { v.stop(); setMode("chat"); };
  const busy = v.state === "thinking" || v.state === "transcribing" || v.state === "speaking";
  return (
    <section aria-label="Voice mode" data-testid="voice-panel" data-state={v.state} className="shrink-0 border-t border-line bg-panel px-4 pb-4 pt-3">
      <div className="mx-auto max-w-3xl">
        <div className="flex items-center justify-between text-xs">
          <span className="inline-flex items-center gap-2 font-medium" role="status" data-testid="voice-status">
            <span className={clsj("h-2 w-2 rounded-full", v.state === "off" ? "bg-muted" : v.state === "listening" ? "bg-ok" : "bg-accent animate-pulse")} />{LABEL[v.state]}
          </span>
          <span className="text-muted">{v.muted ? "Mic muted" : "Mic live"}</span>
        </div>
        <Waveform level={v.level} levels={v.levels} active={!v.muted && v.state !== "off"} />
        {v.interim && <p className="mb-1 text-sm text-muted" data-testid="voice-transcript">You: “{v.interim}”</p>}
        {v.answer && <Karaoke text={v.answer} spoken={v.spoken} />}
        {v.error && <p role="alert" className="mt-2 text-xs text-bad" data-testid="voice-error">{v.error}</p>}
        <div className="mt-3 flex items-center gap-2">
          <button type="button" onClick={() => v.setMuted(!v.muted)} aria-pressed={v.muted} aria-label={v.muted ? "Unmute microphone" : "Mute microphone"}
            className="grid h-10 w-10 place-items-center rounded-full border border-line hover:bg-panel2">{v.muted ? <MicOff className="h-4 w-4" aria-hidden /> : <Mic className="h-4 w-4" aria-hidden />}</button>
          <button type="button" onClick={v.interrupt} disabled={!busy} aria-label="Interrupt" data-testid="voice-interrupt"
            className="inline-flex h-10 items-center gap-1.5 rounded-full border border-line px-3 text-xs font-medium hover:bg-panel2 disabled:opacity-40"><Hand className="h-4 w-4" aria-hidden />Interrupt</button>
          <form className="flex min-w-0 flex-1 items-center gap-2" onSubmit={(e) => { e.preventDefault(); v.sendText(typed); setTyped(""); }}>
            <input value={typed} onChange={(e) => setTyped(e.target.value)} aria-label="Type to the voice agent" placeholder="…or type here" maxLength={2000}
              className="h-10 min-w-0 flex-1 rounded-full border border-line bg-panel2 px-4 text-sm outline-none focus:border-accent" />
            <button type="submit" aria-label="Send typed message" disabled={!typed.trim() || v.state === "off"} className="grid h-10 w-10 place-items-center rounded-full bg-accent text-white disabled:opacity-40"><Send className="h-4 w-4" aria-hidden /></button>
          </form>
          <button type="button" onClick={end} aria-label="End voice" data-testid="voice-end" className="grid h-10 w-10 place-items-center rounded-full bg-bad text-white"><PhoneOff className="h-4 w-4" aria-hidden /></button>
        </div>
      </div>
    </section>
  );
}
