"use client";
import { ArrowDown } from "lucide-react";
import { useCallback, useEffect, useRef, useState } from "react";
import { useChat } from "@/lib/store";
import { EmptyState } from "./EmptyState";
import { MessageView } from "./Message";

export function MessageList() {
  const messages = useChat((s) => s.messages);
  const retry = useChat((s) => s.retry);
  const ref = useRef<HTMLDivElement>(null);
  const [stuck, setStuck] = useState(true);

  const toBottom = useCallback((smooth = true) => {
    const el = ref.current;
    if (el) el.scrollTo({ top: el.scrollHeight, behavior: smooth ? "smooth" : "auto" });
  }, []);

  // follow the stream while the user is at the bottom; leave them alone once they scroll up
  useEffect(() => { if (stuck) toBottom(false); }, [messages, stuck, toBottom]);

  return (
    <div className="relative min-h-0 flex-1">
      <div
        ref={ref}
        onScroll={(e) => { const el = e.currentTarget; setStuck(el.scrollHeight - el.scrollTop - el.clientHeight < 80); }}
        className="h-full overflow-y-auto"
        role="log"
        aria-label="Conversation"
      >
        <div className="mx-auto w-full max-w-3xl space-y-5 px-4 py-6">
          {messages.length === 0 ? <EmptyState /> : messages.map((m) => <MessageView key={m.id} m={m} onRetry={retry} />)}
        </div>
      </div>
      {!stuck && messages.length > 0 && (
        <button type="button" onClick={() => { setStuck(true); toBottom(); }} aria-label="Jump to latest message"
          className="absolute bottom-3 left-1/2 inline-flex -translate-x-1/2 items-center gap-1.5 rounded-full border border-line bg-panel px-3 py-1.5 text-xs shadow-card transition hover:border-accent">
          <ArrowDown className="h-3.5 w-3.5" aria-hidden /> Jump to latest
        </button>
      )}
    </div>
  );
}
