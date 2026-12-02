"use client";
import { AnimatePresence, motion } from "framer-motion";
import { AlertTriangle, Info, Loader2, WifiOff, X } from "lucide-react";
import { useChat } from "@/lib/store";

function Banner({ tone, children, testid }: { tone: "warn" | "bad" | "info"; children: React.ReactNode; testid: string }) {
  const cls = { warn: "bg-warnsoft text-warn", bad: "bg-badsoft text-bad", info: "bg-accentsoft text-accent" }[tone];
  return (
    <motion.div initial={{ height: 0, opacity: 0 }} animate={{ height: "auto", opacity: 1 }} exit={{ height: 0, opacity: 0 }} className="overflow-hidden">
      <div role="status" data-testid={testid} className={`flex items-center gap-2 px-4 py-2 text-xs font-medium ${cls}`}>{children}</div>
    </motion.div>
  );
}

export function Banners() {
  const connection = useChat((s) => s.connection);
  const notice = useChat((s) => s.notice);
  const dismiss = useChat((s) => s.dismissNotice);
  const boot = useChat((s) => s.boot);
  const degraded = useChat((s) => {
    const last = [...s.messages].reverse().find((m) => m.role === "assistant" && m.turn);
    return last?.turn?.fallbacks.length ? last.turn.fallbacks[last.turn.fallbacks.length - 1].to : null;
  });
  return (
    <AnimatePresence initial={false}>
      {connection === "warming" && (
        <Banner key="warm" tone="info" testid="banner-warming">
          <Loader2 className="h-3.5 w-3.5 animate-spin" aria-hidden /> Waking up the server. Free-tier hosts sleep when idle, so this can take up to a minute…
        </Banner>
      )}
      {connection === "offline" && (
        <Banner key="off" tone="bad" testid="banner-offline">
          <WifiOff className="h-3.5 w-3.5" aria-hidden /> Can&apos;t reach the server.
          <button type="button" onClick={() => void boot()} className="ml-1 underline underline-offset-2">Try again</button>
        </Banner>
      )}
      {degraded && (
        <Banner key="deg" tone="warn" testid="banner-degraded">
          <AlertTriangle className="h-3.5 w-3.5" aria-hidden /> Running on a backup model ({degraded}). Answers may be a little slower.
        </Banner>
      )}
      {notice && (
        <Banner key="note" tone="info" testid="banner-notice">
          <Info className="h-3.5 w-3.5" aria-hidden /> {notice}
          <button type="button" onClick={dismiss} aria-label="Dismiss" className="ml-auto"><X className="h-3.5 w-3.5" aria-hidden /></button>
        </Banner>
      )}
    </AnimatePresence>
  );
}
