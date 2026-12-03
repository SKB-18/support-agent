"use client";
import { Check, Copy, LifeBuoy } from "lucide-react";
import { useState } from "react";
import type { Escalation } from "@/lib/events";
import { ESCALATION_REASONS } from "@/lib/format";

export function HandoffCard({ e }: { e: Escalation }) {
  const [copied, setCopied] = useState(false);
  const copy = async () => {
    try {
      await navigator.clipboard.writeText(e.ticket_id);
      setCopied(true);
      setTimeout(() => setCopied(false), 1500);
    } catch { /* clipboard unavailable: the id is still visible */ }
  };
  return (
    <div data-testid="handoff-card" className="flex items-start gap-3 rounded-xl border border-accent/30 bg-accentsoft p-3.5">
      <span className="grid h-9 w-9 shrink-0 place-items-center rounded-lg bg-accent text-white"><LifeBuoy className="h-5 w-5" aria-hidden /></span>
      <div className="min-w-0 flex-1 text-sm">
        <p className="font-semibold">Handed to a human teammate</p>
        <p className="mt-0.5 text-muted">{ESCALATION_REASONS[e.reason] ?? "A teammate will take it from here."}</p>
        <div className="mt-2 flex items-center gap-2">
          <code data-testid="ticket-id" className="rounded-md bg-panel px-2 py-0.5 font-mono text-xs">{e.ticket_id}</code>
          <button type="button" onClick={copy} aria-label="Copy ticket id" className="inline-flex items-center gap-1 text-xs text-muted hover:text-fg">
            {copied ? <Check className="h-3.5 w-3.5 text-ok" aria-hidden /> : <Copy className="h-3.5 w-3.5" aria-hidden />}
            {copied ? "Copied" : "Copy"}
          </button>
        </div>
      </div>
    </div>
  );
}
