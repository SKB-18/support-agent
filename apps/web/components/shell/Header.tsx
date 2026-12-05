"use client";
import { motion } from "framer-motion";
import { Activity, FlaskConical, Menu, Mic, Monitor, Moon, MessageSquare, Plus, ShieldCheck, Sun, UserX } from "lucide-react";
import { clsj, TIER_LABEL } from "@/lib/format";
import { useChat } from "@/lib/store";
import { useUi, type Theme } from "@/lib/ui";

const CHAOS = [
  { key: "tool_500", label: "Tool failures", hint: "Every tool call returns a 500" },
  { key: "tool_timeout", label: "Tool timeouts", hint: "Every tool call times out" },
  { key: "llm_429", label: "LLM rate limit", hint: "Primary model returns 429 (fallback kicks in)" },
  { key: "llm_timeout", label: "LLM timeout", hint: "Primary model times out (fallback kicks in)" },
];

function IdentityChip() {
  const id = useChat((s) => s.identity);
  return (
    <motion.span layout data-testid="identity-chip" data-verified={id.verified}
      className={clsj("inline-flex items-center gap-1.5 whitespace-nowrap rounded-full px-2.5 py-1 text-xs font-medium",
        id.verified ? "bg-oksoft text-ok" : "bg-panel2 text-muted")}>
      {id.verified ? <ShieldCheck className="h-3.5 w-3.5" aria-hidden /> : <UserX className="h-3.5 w-3.5" aria-hidden />}
      {id.verified ? `Verified · ${TIER_LABEL[id.tier ?? ""] ?? id.tier} · ${id.user_id}` : "Not verified"}
    </motion.span>
  );
}

const THEMES: { t: Theme; icon: typeof Sun; label: string }[] = [
  { t: "light", icon: Sun, label: "Light" }, { t: "system", icon: Monitor, label: "System" }, { t: "dark", icon: Moon, label: "Dark" },
];

function ThemeToggle() {
  const { theme, setTheme } = useUi();
  return (
    <div role="radiogroup" aria-label="Theme" className="hidden items-center rounded-lg bg-panel2 p-0.5 sm:flex">
      {THEMES.map(({ t, icon: Icon, label }) => (
        <button key={t} type="button" role="radio" aria-checked={theme === t} aria-label={`${label} theme`} onClick={() => setTheme(t)}
          className={clsj("grid h-7 w-7 place-items-center rounded-md transition", theme === t ? "bg-panel text-fg shadow-sm" : "text-muted hover:text-fg")}>
          <Icon className="h-3.5 w-3.5" aria-hidden />
        </button>
      ))}
    </div>
  );
}

function DevTools() {
  const { chaos, setChaos, meta } = useChat();
  const drawerOpen = useUi((s) => s.drawerOpen);
  if (!meta?.chaos_enabled) return null;
  const active = Object.values(chaos).filter(Boolean).length;
  return (
    <details className="group relative">
      <summary data-testid="devtools" aria-label="Chaos dev tools"
        className="flex h-8 cursor-pointer list-none items-center gap-1.5 rounded-lg px-2 text-xs text-muted transition hover:bg-panel2 hover:text-fg [&::-webkit-details-marker]:hidden">
        <FlaskConical className="h-4 w-4" aria-hidden />
        <span className={clsj("hidden sm:inline", drawerOpen && "xl:max-2xl:hidden")}>Chaos</span>
        {active > 0 && <span className="rounded-full bg-warn px-1.5 text-[10px] font-semibold text-bg">{active}</span>}
      </summary>
      <div className="absolute right-0 z-40 mt-2 w-72 rounded-2xl border border-line bg-panel p-3 shadow-card">
        <p className="text-xs font-semibold">Simulate failures</p>
        <p className="mb-2 mt-0.5 text-[11px] text-muted">Watch retries, fallbacks and graceful degradation. Applies to your next message.</p>
        {CHAOS.map((c) => (
          <label key={c.key} className="flex cursor-pointer items-start gap-2.5 rounded-lg px-1.5 py-1.5 text-xs hover:bg-panel2">
            <input type="checkbox" className="mt-0.5 accent-[var(--accent)]" checked={!!chaos[c.key]} onChange={(e) => setChaos(c.key, e.target.checked)} data-testid={`chaos-${c.key}`} />
            <span><span className="block font-medium">{c.label}</span><span className="text-muted">{c.hint}</span></span>
          </label>
        ))}
      </div>
    </details>
  );
}

export function Header() {
  const { newChat, busy } = useChat();
  const setRail = useUi((s) => s.setRail);
  const { drawerOpen, setDrawer, mode, setMode } = useUi();
  return (
    <header className="relative z-30 flex h-14 shrink-0 items-center gap-2 border-b border-line bg-panel/80 px-3 backdrop-blur sm:px-4">
      <button type="button" onClick={() => setRail(true)} aria-label="Open menu" className="grid h-8 w-8 place-items-center rounded-lg text-muted hover:bg-panel2 lg:hidden">
        <Menu className="h-5 w-5" aria-hidden />
      </button>
      <div className="flex items-center gap-2">
        <span className={clsj("hidden whitespace-nowrap text-sm font-semibold tracking-tight sm:block", drawerOpen && "xl:max-2xl:hidden")}>Loopwise Support</span>
      </div>
      <div className="ml-1"><IdentityChip /></div>
      <div className="flex-1" />
      <div role="group" aria-label="Mode" className="flex items-center rounded-lg bg-panel2 p-0.5 text-xs">
        {([["chat", MessageSquare, "Chat"], ["voice", Mic, "Voice"]] as const).map(([k, Icon, label]) => (
          <button key={k} type="button" onClick={() => setMode(k)} aria-pressed={mode === k} data-testid={`mode-${k}`}
            className={clsj("inline-flex items-center gap-1.5 whitespace-nowrap rounded-md px-2.5 py-1 transition", mode === k ? "bg-panel font-medium shadow-sm" : "text-muted hover:text-fg")}>
            <Icon className="h-3.5 w-3.5" aria-hidden />{label}
          </button>
        ))}
      </div>
      <button type="button" onClick={() => setDrawer(!drawerOpen)} aria-pressed={drawerOpen} aria-label="Toggle observability" data-testid="drawer-toggle"
        className={clsj("grid h-8 w-8 place-items-center rounded-lg transition hover:bg-panel2", drawerOpen ? "bg-accentsoft text-accent" : "text-muted")}>
        <Activity className="h-4 w-4" aria-hidden />
      </button>
      <button type="button" onClick={() => window.dispatchEvent(new KeyboardEvent("keydown", { key: "k", ctrlKey: true }))} aria-label="Ctrl K command palette" title="Command palette (Ctrl/⌘ K)"
        className={clsj("hidden h-8 items-center whitespace-nowrap rounded-lg px-2 text-[11px] text-muted transition hover:bg-panel2 hover:text-fg xl:inline-flex", drawerOpen && "xl:max-2xl:hidden")}><kbd className="font-sans">Ctrl K</kbd></button>
      <DevTools />
      <ThemeToggle />
      <button type="button" onClick={() => void newChat()} disabled={busy} aria-label="New chat" data-testid="new-chat"
        className="inline-flex h-8 items-center gap-1.5 whitespace-nowrap rounded-lg bg-fg px-2.5 text-xs font-medium text-bg transition hover:opacity-85 disabled:opacity-50">
        <Plus className="h-4 w-4" aria-hidden /><span className="hidden sm:inline">New chat</span>
      </button>
    </header>
  );
}
