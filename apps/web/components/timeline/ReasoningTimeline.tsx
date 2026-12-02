"use client";
import { Check, ChevronRight, Loader2 } from "lucide-react";
import { useState } from "react";
import type { Step, TurnStatus } from "@/lib/events";
import { clsj, fmtMs } from "@/lib/format";

/** Live stepper while the agent works; collapses to a one-line summary when finished. */
export function ReasoningTimeline({ steps, status, totalMs }: { steps: Step[]; status: TurnStatus; totalMs?: number | null }) {
  const [open, setOpen] = useState(false);
  const visible = steps.filter((s) => s.id !== "intake");
  if (!visible.length) return null;
  const live = status === "streaming";
  const active = visible.find((s) => s.status === "active");

  if (!live && !open) {
    return (
      <button type="button" onClick={() => setOpen(true)} data-testid="timeline-summary"
        className="flex items-center gap-1.5 text-xs text-muted transition hover:text-fg">
        <ChevronRight className="h-3.5 w-3.5" aria-hidden />
        <Check className="h-3.5 w-3.5 text-ok" aria-hidden />
        <span>Reasoned in {visible.length} steps{totalMs ? ` · ${fmtMs(totalMs)}` : ""}</span>
      </button>
    );
  }

  return (
    <div data-testid="timeline" className="rounded-xl border border-line bg-panel px-3 py-2">
      {!live && (
        <button type="button" onClick={() => setOpen(false)} className="mb-1.5 flex items-center gap-1 text-xs text-muted hover:text-fg">
          <ChevronRight className="h-3.5 w-3.5 rotate-90" aria-hidden /> Hide steps
        </button>
      )}
      <ol className="flex flex-wrap items-center gap-x-1.5 gap-y-1">
        {visible.map((s, i) => (
          <li key={s.id} data-testid="step" data-status={s.status} className="flex items-center gap-1.5">
            {i > 0 && <span className="h-px w-3 bg-line" aria-hidden />}
            <span className={clsj("flex items-center gap-1.5 rounded-full px-2 py-0.5 text-xs",
              s.status === "active" ? "bg-accentsoft text-accent" : "text-muted")}>
              {s.status === "active" ? <Loader2 className="h-3 w-3 animate-spin" aria-hidden /> : <Check className="h-3 w-3 text-ok" aria-hidden />}
              {s.label}
            </span>
          </li>
        ))}
      </ol>
      <span className="sr-only" role="status" aria-live="polite">{live && active ? `${active.label}…` : ""}</span>
    </div>
  );
}
