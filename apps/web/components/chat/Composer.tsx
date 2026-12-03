"use client";
import { ArrowUp, Square } from "lucide-react";
import { useEffect, useRef } from "react";
import { clsj } from "@/lib/format";
import { useChat } from "@/lib/store";
import { useUi } from "@/lib/ui";

const MAX = 2000;

export function Composer() {
  const { busy, connection, send, stop, meta } = useChat();
  const { draft, setDraft, focusTick } = useUi();
  const ref = useRef<HTMLTextAreaElement>(null);
  const max = meta?.max_message_chars ?? MAX;
  const disabled = connection !== "ready";
  const trimmed = draft.trim();
  const canSend = !disabled && !busy && trimmed.length > 0 && draft.length <= max;

  useEffect(() => { if (focusTick) ref.current?.focus(); }, [focusTick]);
  useEffect(() => { // auto-grow up to ~6 lines
    const el = ref.current;
    if (!el) return;
    el.style.height = "auto";
    el.style.height = `${Math.min(el.scrollHeight, 160)}px`;
  }, [draft]);
  useEffect(() => { // "/" focuses the composer from anywhere; Esc stops a running answer
    const onKey = (e: KeyboardEvent) => {
      const tag = (e.target as HTMLElement)?.tagName;
      if (e.key === "/" && tag !== "TEXTAREA" && tag !== "INPUT") { e.preventDefault(); ref.current?.focus(); }
      if (e.key === "Escape" && useChat.getState().busy) void stop();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [stop]);

  const submit = () => {
    if (!canSend) return;
    const text = draft;
    setDraft("");
    void send(text);
  };

  return (
    <form onSubmit={(e) => { e.preventDefault(); submit(); }} className="mx-auto w-full max-w-3xl px-4 pb-4" aria-label="Message composer">
      <div className="flex items-end gap-2 rounded-2xl border border-line bg-panel p-2 shadow-card transition focus-within:border-accent/60">
        <label htmlFor="composer" className="sr-only">Message</label>
        <textarea
          id="composer"
          ref={ref}
          rows={1}
          value={draft}
          disabled={disabled}
          placeholder={disabled ? "Connecting…" : "Ask about refunds, plans, billing… (Enter to send, Shift+Enter for a new line)"}
          onChange={(e) => setDraft(e.target.value)}
          onKeyDown={(e) => { if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing) { e.preventDefault(); submit(); } }}
          className="max-h-40 min-h-[40px] flex-1 resize-none bg-transparent px-2 py-2 text-[15px] leading-relaxed outline-none placeholder:text-muted/70 disabled:opacity-60"
        />
        {draft.length > max * 0.8 && (
          <span className={clsj("self-center pr-1 text-xs tabular-nums", draft.length > max ? "text-bad" : "text-muted")} aria-live="polite">{draft.length}/{max}</span>
        )}
        {busy ? (
          <button type="button" onClick={() => void stop()} aria-label="Stop generating" data-testid="stop"
            className="grid h-10 w-10 shrink-0 place-items-center rounded-xl bg-fg text-bg transition hover:opacity-85">
            <Square className="h-4 w-4 fill-current" aria-hidden />
          </button>
        ) : (
          <button type="submit" disabled={!canSend} aria-label="Send message" data-testid="send"
            className="grid h-10 w-10 shrink-0 place-items-center rounded-xl bg-gradient-to-br from-accent to-accent2 text-white transition enabled:hover:brightness-110 disabled:opacity-40">
            <ArrowUp className="h-5 w-5" aria-hidden />
          </button>
        )}
      </div>
      <p className="mt-1.5 px-2 text-center text-[11px] text-muted">Demo with mock customers. Answers are checked against the policy library; low-confidence questions go to a human.</p>
    </form>
  );
}
