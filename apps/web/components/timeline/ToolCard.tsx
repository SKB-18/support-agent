"use client";
import { motion } from "framer-motion";
import { BookOpen, Check, ChevronDown, CreditCard, KeyRound, LifeBuoy, Loader2, ScrollText, X, Zap, type LucideIcon } from "lucide-react";
import { useEffect, useState } from "react";
import type { ToolCall } from "@/lib/events";
import { clsj, fmtMs } from "@/lib/format";

const ICONS: Record<string, LucideIcon> = {
  verify_identity: KeyRound, get_subscription: CreditCard, get_contract_status: ScrollText,
  fetch_tier_docs: BookOpen, execute_action: Zap, escalate_to_human: LifeBuoy,
};

function useElapsed(running: boolean, startedAt: number) {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    if (!running) return;
    const t = setInterval(() => setNow(Date.now()), 100);
    return () => clearInterval(t);
  }, [running]);
  return Math.max(0, now - startedAt);
}

const ERROR_TEXT: Record<string, string> = {
  upstream_500: "Upstream service error", tool_timeout: "Timed out", identity_not_verified: "Identity not verified",
  locked: "Too many attempts, locked", account_past_due: "Account past due", confirmation_required: "Needs your confirmation",
  not_eligible: "Not eligible", no_paid_plan: "No paid plan", unknown_tool: "Unknown tool", invalid_arguments: "Invalid request",
  interrupted: "Interrupted",
};

export function ToolCard({ tool }: { tool: ToolCall }) {
  const [open, setOpen] = useState(false);
  const running = tool.status === "running";
  const elapsed = useElapsed(running, tool.startedAt);
  const Icon = ICONS[tool.name] ?? Zap;
  const body = tool.status === "error" ? { error: tool.error } : tool.result;

  return (
    <motion.div
      layout
      initial={{ opacity: 0, y: 6 }}
      animate={{ opacity: 1, y: 0 }}
      transition={{ duration: 0.2 }}
      data-testid="tool-card"
      data-tool={tool.name}
      data-status={tool.status}
      className={clsj(
        "overflow-hidden rounded-xl border bg-panel text-sm",
        tool.status === "error" ? "border-bad/40" : tool.status === "success" ? "border-line" : "border-accent/40",
      )}
    >
      <button
        type="button"
        onClick={() => setOpen((o) => !o)}
        aria-expanded={open}
        className="flex w-full items-center gap-3 px-3 py-2 text-left"
      >
        <span className={clsj("grid h-7 w-7 shrink-0 place-items-center rounded-lg",
          running ? "bg-accentsoft text-accent" : tool.status === "error" ? "bg-badsoft text-bad" : "bg-oksoft text-ok")}>
          <Icon className="h-4 w-4" aria-hidden />
        </span>
        <span className="min-w-0 flex-1">
          <span className="block truncate font-medium">{tool.label}</span>
          <span className="block truncate font-mono text-[11px] text-muted">{tool.name}</span>
        </span>
        <span className="flex shrink-0 items-center gap-2 text-xs">
          {running && (<><Loader2 className="h-3.5 w-3.5 animate-spin text-accent" aria-hidden /><span className="tabular-nums text-muted">{fmtMs(elapsed)}</span><span className="sr-only">running</span></>)}
          {tool.status === "success" && (<><Check className="h-3.5 w-3.5 text-ok" aria-hidden /><span className="tabular-nums text-muted">{fmtMs(tool.latencyMs)}</span><span className="sr-only">done</span></>)}
          {tool.status === "error" && (
            <>
              <X className="h-3.5 w-3.5 text-bad" aria-hidden />
              <span className="text-bad">{ERROR_TEXT[tool.error ?? ""] ?? tool.error}</span>
              {tool.retryable && <span className="rounded-full bg-warnsoft px-1.5 py-0.5 text-[10px] font-medium text-warn">retryable</span>}
            </>
          )}
          <ChevronDown className={clsj("h-3.5 w-3.5 text-muted transition", open && "rotate-180")} aria-hidden />
        </span>
      </button>
      {open && (
        <div className="grid gap-2 border-t border-line bg-panel2 px-3 py-2 font-mono text-[11px] text-muted">
          <div><span className="text-fg">args</span> {JSON.stringify(tool.args)}</div>
          {body && <pre className="max-h-48 overflow-auto whitespace-pre-wrap break-words"><span className="text-fg">{tool.status === "error" ? "error" : "result"}</span> {JSON.stringify(body, null, 2)}</pre>}
        </div>
      )}
    </motion.div>
  );
}
