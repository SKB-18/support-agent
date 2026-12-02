"use client";
import { Check, Copy, KeyRound, X } from "lucide-react";
import { useEffect, useState } from "react";
import type { DemoAccount } from "@/lib/api";
import { clsj, TIER_LABEL } from "@/lib/format";
import { SCENARIOS } from "@/lib/scenarios";
import { useChat } from "@/lib/store";
import { useUi } from "@/lib/ui";

const NO_ACCOUNTS: DemoAccount[] = []; // stable reference: a fresh [] per render would loop zustand's selector

function DemoAccounts() {
  const accounts = useChat((s) => s.meta?.demo_accounts) ?? NO_ACCOUNTS;
  const setDraft = useUi((s) => s.setDraft);
  const setRail = useUi((s) => s.setRail);
  const [copied, setCopied] = useState<string | null>(null);
  if (!accounts.length) return null;
  const tone: Record<string, string> = { free: "bg-panel2 text-muted", pro: "bg-accentsoft text-accent", enterprise: "bg-oksoft text-ok" };
  return (
    <section aria-labelledby="demo-h">
      <h2 id="demo-h" className="mb-2 flex items-center gap-1.5 text-[11px] font-semibold uppercase tracking-wider text-muted"><KeyRound className="h-3.5 w-3.5" aria-hidden />Demo accounts</h2>
      <ul className="space-y-1.5">
        {accounts.map((a) => (
          <li key={a.email} className="rounded-xl border border-line bg-panel p-2.5 text-xs">
            <div className="flex items-center gap-2">
              <span className={clsj("rounded-full px-1.5 py-0.5 text-[10px] font-semibold", tone[a.tier])}>{TIER_LABEL[a.tier]}</span>
              {a.status !== "active" && <span className="rounded-full bg-warnsoft px-1.5 py-0.5 text-[10px] font-semibold text-warn">{a.status.replace("_", " ")}</span>}
              <span className="ml-auto text-muted">{a.note}</span>
            </div>
            <p className="mt-1.5 truncate font-mono" title={a.email}>{a.email}</p>
            <div className="mt-1 flex items-center justify-between">
              <span className="font-mono text-muted">PIN {a.pin}</span>
              <span className="flex gap-1">
                <button type="button" aria-label={`Copy ${a.email}`} className="grid h-6 w-6 place-items-center rounded-md text-muted hover:bg-panel2 hover:text-fg"
                  onClick={async () => { try { await navigator.clipboard.writeText(a.email); setCopied(a.email); setTimeout(() => setCopied(null), 1200); } catch { /* ignore */ } }}>
                  {copied === a.email ? <Check className="h-3.5 w-3.5 text-ok" aria-hidden /> : <Copy className="h-3.5 w-3.5" aria-hidden />}
                </button>
                <button type="button" data-testid={`use-${a.tier}-${a.note}`} onClick={() => { setDraft(`My email is ${a.email} and my PIN is ${a.pin}.`, true); setRail(false); }}
                  className="rounded-md bg-accentsoft px-2 text-[11px] font-medium text-accent hover:bg-accent hover:text-white">Use</button>
              </span>
            </div>
          </li>
        ))}
      </ul>
    </section>
  );
}

function Scenarios() {
  const { send, busy, connection } = useChat();
  const setRail = useUi((s) => s.setRail);
  return (
    <section aria-labelledby="scn-h">
      <h2 id="scn-h" className="mb-2 text-[11px] font-semibold uppercase tracking-wider text-muted">Try a scenario</h2>
      <ul className="space-y-1">
        {SCENARIOS.map((s) => (
          <li key={s.id}>
            <button type="button" disabled={busy || connection !== "ready"} data-testid={`rail-${s.id}`} onClick={() => { void send(s.prompt); setRail(false); }}
              className="flex w-full items-start gap-2.5 rounded-xl px-2.5 py-2 text-left transition hover:bg-panel2 disabled:opacity-50">
              <s.icon className="mt-0.5 h-4 w-4 shrink-0 text-accent" aria-hidden />
              <span><span className="block text-[13px] font-medium">{s.title}</span><span className="block text-[11px] leading-snug text-muted">{s.blurb}</span></span>
            </button>
          </li>
        ))}
      </ul>
    </section>
  );
}

export function LeftRail() {
  const { railOpen, setRail } = useUi();
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => { if (e.key === "Escape") setRail(false); };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [setRail]);

  const body = (
    <div className="flex h-full flex-col gap-6 overflow-y-auto p-4">
      <Scenarios />
      <DemoAccounts />
    </div>
  );
  return (
    <>
      <aside aria-label="Scenarios and demo accounts" className="hidden w-72 shrink-0 border-r border-line bg-bg lg:block">{body}</aside>
      {railOpen && (
        <div className="fixed inset-0 z-50 lg:hidden" role="dialog" aria-modal="true" aria-label="Menu">
          <button type="button" aria-label="Close menu" className="absolute inset-0 bg-black/40" onClick={() => setRail(false)} />
          <div className="absolute inset-y-0 left-0 w-80 max-w-[88%] border-r border-line bg-bg shadow-card">
            <button type="button" aria-label="Close menu" onClick={() => setRail(false)} className="absolute right-3 top-3 grid h-8 w-8 place-items-center rounded-lg text-muted hover:bg-panel2"><X className="h-5 w-5" aria-hidden /></button>
            {body}
          </div>
        </div>
      )}
    </>
  );
}
