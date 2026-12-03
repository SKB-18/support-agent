"use client";
import { motion } from "framer-motion";
import { AlertTriangle, Check, Copy, Mic, RefreshCw, Scissors, Sparkles, TriangleAlert } from "lucide-react";
import { useState } from "react";
import type { ChatMessage } from "@/lib/events";
import { useUi } from "@/lib/ui";
import { clsj, fmtMs } from "@/lib/format";
import { ReasoningTimeline } from "../timeline/ReasoningTimeline";
import { ToolCard } from "../timeline/ToolCard";
import { GroundingBadge } from "./GroundingBadge";
import { HandoffCard } from "./HandoffCard";
import { Markdown } from "./Markdown";

function UserBubble({ m }: { m: ChatMessage }) {
  return (
    <motion.div initial={{ opacity: 0, y: 8 }} animate={{ opacity: 1, y: 0 }} className="flex justify-end" data-testid="msg-user">
      <div className="max-w-[85%] whitespace-pre-wrap break-words rounded-2xl rounded-br-md bg-gradient-to-br from-accent to-accent2 px-4 py-2.5 text-[15px] leading-relaxed text-white shadow-card">
        {m.modality === "voice" && <Mic className="mr-1.5 inline h-3.5 w-3.5 -translate-y-px opacity-80" aria-label="voice message" />}
        {m.content}
      </div>
    </motion.div>
  );
}

export function AssistantMessage({ m, onRetry }: { m: ChatMessage; onRetry?: (id: string) => void }) {
  const [copied, setCopied] = useState(false);
  const t = m.turn;
  const streaming = t?.status === "streaming";
  const hasText = m.content.trim().length > 0;
  const copy = async () => {
    try { await navigator.clipboard.writeText(m.content); setCopied(true); setTimeout(() => setCopied(false), 1500); } catch { /* ignore */ }
  };

  return (
    <motion.div initial={{ opacity: 0, y: 8 }} animate={{ opacity: 1, y: 0 }} className="flex gap-3" data-testid="msg-assistant" data-status={t?.status ?? "history"}>
      <span className="mt-0.5 grid h-8 w-8 shrink-0 place-items-center rounded-xl bg-gradient-to-br from-accent to-accent2 text-white shadow-card"><Sparkles className="h-4 w-4" aria-hidden /></span>
      <div className="min-w-0 flex-1 space-y-2.5">
        {t && <ReasoningTimeline steps={t.steps} status={t.status} totalMs={t.trace?.total_ms} />}

        {t && t.tools.length > 0 && (
          <div className="grid gap-2">{t.tools.map((tool) => <ToolCard key={tool.id} tool={tool} />)}</div>
        )}

        {t && t.fallbacks.length > 0 && (
          <p data-testid="degraded-note" className="flex items-center gap-1.5 text-xs text-warn">
            <AlertTriangle className="h-3.5 w-3.5" aria-hidden /> Answered by a backup model ({t.fallbacks[t.fallbacks.length - 1].to}) after {t.fallbacks[0].from} was unavailable.
          </p>
        )}

        {t && t.retractions.length > 0 && (
          <div data-testid="retraction-note" className="flex items-start gap-2 rounded-xl border border-warn/30 bg-warnsoft px-3 py-2 text-xs text-warn">
            <Scissors className="mt-0.5 h-3.5 w-3.5 shrink-0" aria-hidden />
            <span>
              {t.retractions.length === 1 && streaming ? "A draft contained a claim I couldn't verify, so I discarded it and I'm rewriting." : "A draft contained a claim I couldn't verify against our policies, so I discarded it."}
              {t.retractions[0].unsupported[0] && <span className="mt-0.5 block">Unsupported: “{t.retractions[0].unsupported[0]}”</span>}
            </span>
          </div>
        )}

        {(hasText || streaming) && (
          <div className={clsj("rounded-2xl rounded-tl-md border border-line bg-panel px-4 py-3 shadow-card", m.interrupted && "opacity-90")}>
            {hasText ? (
              <div className={clsj(streaming && "caret")}><Markdown text={m.content} sources={t?.sources} /></div>
            ) : (
              <div className="space-y-2" aria-hidden><div className="shimmer h-3 w-3/4 rounded" /><div className="shimmer h-3 w-1/2 rounded" /></div>
            )}
            {m.interrupted && <p className="mt-2 flex items-center gap-1 text-xs text-muted"><Scissors className="h-3 w-3" aria-hidden /> interrupted</p>}
          </div>
        )}

        {t?.escalation && <HandoffCard e={t.escalation} />}

        {t?.status === "error" && t.error && (
          <div role="alert" data-testid="error-bubble" className="flex items-start gap-3 rounded-xl border border-bad/30 bg-badsoft px-3.5 py-3 text-sm">
            <TriangleAlert className="mt-0.5 h-4 w-4 shrink-0 text-bad" aria-hidden />
            <div className="flex-1">
              <p className="font-medium text-bad">{t.error.message}</p>
              {t.error.detail && <p className="mt-0.5 text-xs text-muted">{t.error.detail}</p>}
            </div>
            {t.error.recoverable && onRetry && (
              <button type="button" onClick={() => onRetry(m.id)} className="inline-flex items-center gap-1.5 rounded-lg border border-bad/40 px-2.5 py-1 text-xs font-medium text-bad transition hover:bg-bad hover:text-white">
                <RefreshCw className="h-3.5 w-3.5" aria-hidden /> Retry
              </button>
            )}
          </div>
        )}

        {t && !streaming && (hasText || t.grounding) && (
          <div className="flex flex-wrap items-center gap-2 pl-1 text-xs text-muted">
            <GroundingBadge g={t.grounding} />
            {t.trace?.model && <span title={t.trace.cost_note}>{t.trace.model}</span>}
            {t.trace && <button type="button" data-testid="inspect" onClick={() => useUi.getState().inspect(m.id)} title="Inspect trace" className="tabular-nums underline decoration-dotted underline-offset-2 hover:text-fg">{fmtMs(t.trace.total_ms)}</button>}
            {hasText && (
              <button type="button" onClick={copy} aria-label="Copy answer" className="ml-auto inline-flex items-center gap-1 hover:text-fg">
                {copied ? <Check className="h-3.5 w-3.5 text-ok" aria-hidden /> : <Copy className="h-3.5 w-3.5" aria-hidden />}
              </button>
            )}
          </div>
        )}
      </div>
    </motion.div>
  );
}

export function MessageView({ m, onRetry }: { m: ChatMessage; onRetry?: (id: string) => void }) {
  return m.role === "user" ? <UserBubble m={m} /> : <AssistantMessage m={m} onRetry={onRetry} />;
}
