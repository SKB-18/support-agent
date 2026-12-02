"use client";
import { motion } from "framer-motion";
import { Sparkles } from "lucide-react";
import { SCENARIOS } from "@/lib/scenarios";
import { useChat } from "@/lib/store";

export function EmptyState() {
  const send = useChat((s) => s.send);
  const ready = useChat((s) => s.connection === "ready");
  return (
    <div className="flex flex-col items-center pt-8 text-center sm:pt-14" data-testid="empty-state">
      <motion.span initial={{ scale: 0.8, opacity: 0 }} animate={{ scale: 1, opacity: 1 }}
        className="grid h-14 w-14 place-items-center rounded-2xl bg-gradient-to-br from-accent to-accent2 text-white shadow-card">
        <Sparkles className="h-7 w-7" aria-hidden />
      </motion.span>
      <h1 className="mt-5 text-2xl font-semibold tracking-tight sm:text-3xl">How can I help today?</h1>
      <p className="mt-2 max-w-md text-sm text-muted">
        I answer from Loopwise&apos;s support policies, check your account with tools, and hand off to a person when I&apos;m not sure.
      </p>
      <div className="mt-8 grid w-full max-w-2xl gap-3 sm:grid-cols-2">
        {SCENARIOS.slice(0, 4).map((s, i) => (
          <motion.button key={s.id} type="button" disabled={!ready} onClick={() => void send(s.prompt)}
            initial={{ opacity: 0, y: 10 }} animate={{ opacity: 1, y: 0 }} transition={{ delay: 0.05 * i }}
            data-testid={`scenario-${s.id}`}
            className="group flex items-start gap-3 rounded-2xl border border-line bg-panel p-4 text-left shadow-card transition hover:-translate-y-0.5 hover:border-accent/50 disabled:opacity-50">
            <span className="grid h-9 w-9 shrink-0 place-items-center rounded-xl bg-accentsoft text-accent transition group-hover:bg-accent group-hover:text-white"><s.icon className="h-5 w-5" aria-hidden /></span>
            <span><span className="block text-sm font-semibold">{s.title}</span><span className="mt-0.5 block text-xs text-muted">{s.blurb}</span></span>
          </motion.button>
        ))}
      </div>
    </div>
  );
}
