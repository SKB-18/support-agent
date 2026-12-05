"use client";
import { Activity, Gauge, HeartPulse, ListTree, ScrollText, Search, ShieldCheck, X } from "lucide-react";
import { useEffect, useState } from "react";
import { fetchStats, type Stats } from "@/lib/api";
import type { Span, Trace } from "@/lib/events";
import { clsj, fmtCost, fmtMs } from "@/lib/format";
import { useChat } from "@/lib/store";
import { useUi } from "@/lib/ui";

const TABS = [
  { id: "timeline", label: "Timeline", icon: ListTree },
  { id: "prompts", label: "Prompts", icon: ScrollText },
  { id: "retrieval", label: "Retrieval", icon: Search },
  { id: "metrics", label: "Metrics", icon: Gauge },
  { id: "guardrails", label: "Guardrails", icon: ShieldCheck },
  { id: "system", label: "System", icon: HeartPulse },
] as const;
type TabId = (typeof TABS)[number]["id"];

const Empty = ({ children }: { children: string }) => <p className="p-4 text-sm text-muted" data-testid="drawer-empty">{children}</p>;

export function Waterfall({ trace }: { trace: Trace }) {
  const total = Math.max(trace.total_ms, 1);
  return (
    <ol className="space-y-1.5 p-3" data-testid="waterfall">
      {trace.spans.map((sp, i) => (
        <li key={i} className="text-xs" data-testid="span-row">
          <div className="mb-0.5 flex justify-between gap-2">
            <span className={clsj("truncate font-mono", sp.parent && "pl-3", sp.status === "error" && "text-bad")}>{sp.name}</span>
            <span className="tabular-nums text-muted">{fmtMs(sp.duration_ms)}</span>
          </div>
          <div className="relative h-2 rounded bg-panel2">
            <div className={clsj("absolute h-2 rounded", sp.status === "error" ? "bg-bad" : "bg-accent")}
              style={{ left: `${(sp.start_ms / total) * 100}%`, width: `${Math.max((sp.duration_ms / total) * 100, 1)}%` }} />
          </div>
          {sp.error && <p className="mt-0.5 text-bad">{sp.error}</p>}
        </li>
      ))}
    </ol>
  );
}

function Prompts({ trace }: { trace: Trace }) {
  const calls = trace.spans.filter((s) => s.name.startsWith("llm_call"));
  if (!calls.length) return <Empty>No model calls were made for this turn.</Empty>;
  return (
    <div className="space-y-2 p-3">
      {calls.map((sp: Span) => (
        <details key={sp.name} className="rounded-xl border border-line" data-testid="prompt-call">
          <summary className="cursor-pointer px-3 py-2 text-xs font-medium">{sp.name} · {fmtMs(sp.duration_ms)}</summary>
          <pre className="max-h-72 overflow-auto whitespace-pre-wrap break-words border-t border-line p-3 font-mono text-[11px]">{JSON.stringify(sp.attrs.prompt ?? sp.attrs, null, 2)}</pre>
        </details>
      ))}
    </div>
  );
}

function Retrieval({ trace }: { trace: Trace }) {
  if (!trace.sources.length) return <Empty>No documents were retrieved for this turn.</Empty>;
  const g = trace.guardrails;
  return (
    <div className="space-y-2 p-3">
      <p className="text-xs text-muted">Top score {g.top_score?.toFixed(3) ?? "–"} · threshold τ {g.tau}</p>
      {trace.sources.map((s) => (
        <div key={s.id} className="rounded-xl border border-line p-2.5 text-xs" data-testid="retrieval-row">
          <div className="flex justify-between gap-2"><span className="font-medium">[{s.n}] {s.title}</span><span className="tabular-nums">{s.score.toFixed(3)}</span></div>
          <div className="mt-0.5 text-muted">{s.section} · {s.tiers.join(", ")}</div>
          <div className="mt-1.5 h-1.5 rounded bg-panel2"><div className="h-1.5 rounded bg-accent" style={{ width: `${Math.min(s.score, 1) * 100}%` }} /></div>
        </div>
      ))}
    </div>
  );
}

function Metrics({ trace }: { trace: Trace }) {
  const rows: [string, string][] = [
    ["Total latency", fmtMs(trace.total_ms)], ["Time to first token", fmtMs(trace.ttft_ms)],
    ["Tokens in", String(trace.tokens_in)], ["Tokens out", String(trace.tokens_out)],
    ["Est. cost", fmtCost(trace.est_cost_usd)], ["Model", trace.model ?? "–"], ["Provider", trace.provider ?? "–"],
    ["Outcome", trace.outcome], ["Degraded", trace.degraded ? "yes" : "no"],
  ];
  return (
    <dl className="grid grid-cols-2 gap-2 p-3" data-testid="metrics">
      {rows.map(([k, v]) => (
        <div key={k} className="rounded-xl border border-line p-2.5"><dt className="text-[11px] text-muted">{k}</dt><dd className="mt-0.5 break-words text-sm font-medium tabular-nums">{v}</dd></div>
      ))}
      {trace.cost_note && <p className="col-span-2 text-[11px] text-muted">{trace.cost_note}</p>}
    </dl>
  );
}

function Guardrails({ trace }: { trace: Trace }) {
  const g = trace.guardrails;
  const gr = g.grounding;
  return (
    <div className="space-y-3 p-3 text-xs" data-testid="guardrails">
      <p>Retrieval gate: <b>{g.gate_passed == null ? "not applied" : g.gate_passed ? "passed" : "blocked"}</b> (top {g.top_score?.toFixed(3) ?? "–"} vs τ {g.tau})</p>
      <p>Verifier: <b>{gr ? gr.status : "not run"}</b>{gr?.score != null && ` · score ${gr.score.toFixed(2)}`}{gr && ` · ${gr.attempts} attempt(s)`}</p>
      {g.escalation && <p>Escalated: <b>{g.escalation.reason}</b> → {g.escalation.ticket_id}</p>}
      {trace.fallbacks.length > 0 && <p>Fallbacks: {trace.fallbacks.map((f) => `${f.from}→${f.to} (${f.reason})`).join(", ")}</p>}
      {gr?.claims.map((c, i) => (
        <div key={i} className={clsj("rounded-lg px-2.5 py-1.5", c.supported ? "bg-oksoft text-ok" : "bg-badsoft text-bad")} data-testid="claim">
          {c.supported ? "✓" : "✗"} {c.text}
        </div>
      ))}
    </div>
  );
}

export function SystemTab() {
  const [st, setSt] = useState<Stats | null>(null);
  const [err, setErr] = useState(false);
  useEffect(() => {
    let live = true;
    const load = () => fetchStats().then((x) => { if (live) { setSt(x); setErr(false); } }).catch(() => live && setErr(true));
    void load();
    const t = setInterval(load, 5000);
    return () => { live = false; clearInterval(t); };
  }, []);
  if (err && !st) return <Empty>Service stats are unavailable right now.</Empty>;
  if (!st) return <Empty>Loading…</Empty>;
  const b = st.daily_budget;
  const rows: [string, string][] = [
    ["Turns served", String(st.turns)], ["Latency p50 / p95", `${fmtMs(st.latency_ms.p50)} / ${fmtMs(st.latency_ms.p95)}`],
    ["TTFT p50 / p95", `${fmtMs(st.ttft_ms.p50)} / ${fmtMs(st.ttft_ms.p95)}`], ["Fallback turns", String(st.fallback_turns)],
    ["Degraded turns", String(st.degraded_turns)], ["Tokens in / out", `${st.tokens_in} / ${st.tokens_out}`],
    ["Est. cost", fmtCost(st.est_cost_usd)], ["Uptime", `${Math.floor(st.uptime_s / 60)} min`],
  ];
  return (
    <div className="space-y-3 p-3" data-testid="system">
      <dl className="grid grid-cols-2 gap-2">
        {rows.map(([k, v]) => <div key={k} className="rounded-xl border border-line p-2.5"><dt className="text-[11px] text-muted">{k}</dt><dd className="mt-0.5 text-sm font-medium tabular-nums">{v}</dd></div>)}
      </dl>
      <div className="text-xs"><p className="mb-1">Daily capacity: {b.total ? `${b.used} / ${b.total} turns` : "unlimited"}</p>
        {b.total > 0 && <div className="h-1.5 rounded bg-panel2"><div className="h-1.5 rounded bg-accent" style={{ width: `${Math.min(b.used / b.total, 1) * 100}%` }} /></div>}</div>
      <p className="text-xs text-muted">Outcomes: {Object.entries(st.by_outcome).map(([k, v]) => `${k} ${v}`).join(" · ") || "none yet"}</p>
    </div>
  );
}

export function Drawer() {
  const open = useUi((s) => s.drawerOpen);
  const inspected = useUi((s) => s.inspected);
  const setDrawer = useUi((s) => s.setDrawer);
  const close = () => setDrawer(false);
  const messages = useChat((s) => s.messages);
  const [tab, setTab] = useState<TabId>("timeline");
  if (!open) return null;
  const withTrace = messages.filter((m) => m.role === "assistant" && m.turn?.trace);
  const m = withTrace.find((x) => x.id === inspected) ?? withTrace[withTrace.length - 1];
  const trace = m?.turn?.trace;
  return (
    <aside aria-label="Observability" data-testid="drawer" className="fixed inset-y-0 right-0 z-50 flex w-full max-w-md flex-col border-l border-line bg-panel shadow-card xl:static xl:z-auto xl:w-[400px] xl:max-w-none xl:shrink-0">
      <div className="flex h-14 items-center gap-2 border-b border-line px-3">
        <Activity className="h-4 w-4 text-accent" aria-hidden /><h2 className="text-sm font-semibold">Observability</h2>
        <button type="button" onClick={close} aria-label="Close observability" className="ml-auto grid h-8 w-8 place-items-center rounded-lg text-muted hover:bg-panel2"><X className="h-4 w-4" aria-hidden /></button>
      </div>
      <div role="tablist" aria-label="Trace views" className="flex gap-0.5 overflow-x-auto border-b border-line px-2 py-1.5">
        {TABS.map(({ id, label, icon: Icon }) => (
          <button key={id} type="button" role="tab" aria-selected={tab === id} aria-label={label} title={label} onClick={() => setTab(id)}
            className={clsj("inline-flex items-center gap-1.5 whitespace-nowrap rounded-lg px-2.5 py-1.5 text-xs font-medium", tab === id ? "bg-accentsoft text-accent" : "text-muted hover:text-fg")}>
            <Icon className="h-3.5 w-3.5" aria-hidden />{tab === id && label}
          </button>
        ))}
      </div>
      <div role="tabpanel" className="min-h-0 flex-1 overflow-y-auto">
        {tab === "system" ? <SystemTab />
          : !trace ? <Empty>Send a message to see its trace here.</Empty>
          : tab === "timeline" ? <Waterfall trace={trace} /> : tab === "prompts" ? <Prompts trace={trace} />
          : tab === "retrieval" ? <Retrieval trace={trace} /> : tab === "metrics" ? <Metrics trace={trace} /> : <Guardrails trace={trace} />}
      </div>
    </aside>
  );
}
