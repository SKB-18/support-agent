"use client";
import { Activity, Mic, Moon, Plus, Search, Sun, Zap } from "lucide-react";
import { useEffect, useMemo, useRef, useState, type ElementType } from "react";
import { clsj } from "@/lib/format";
import { SCENARIOS } from "@/lib/scenarios";
import { useChat } from "@/lib/store";
import { useUi } from "@/lib/ui";

interface Cmd { id: string; label: string; hint?: string; icon: ElementType; run: () => void }

/** Cmd/Ctrl+K: keyboard access to every action. Scenarios fill the composer so you can review before sending. */
export function CommandPalette() {
  const [open, setOpen] = useState(false);
  const [q, setQ] = useState("");
  const [i, setI] = useState(0);
  const input = useRef<HTMLInputElement>(null);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "k") { e.preventDefault(); setOpen((o) => !o); setQ(""); setI(0); }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);
  useEffect(() => { if (open) input.current?.focus(); }, [open]);

  const cmds = useMemo<Cmd[]>(() => {
    const ui = useUi.getState;
    const base: Cmd[] = [
      { id: "new", label: "New chat", icon: Plus, run: () => void useChat.getState().newChat() },
      { id: "voice", label: "Switch to voice mode", icon: Mic, run: () => ui().setMode("voice") },
      { id: "chat", label: "Switch to chat mode", icon: Mic, run: () => ui().setMode("chat") },
      { id: "drawer", label: "Toggle observability drawer", icon: Activity, run: () => ui().setDrawer(!ui().drawerOpen) },
      { id: "light", label: "Light theme", icon: Sun, run: () => ui().setTheme("light") },
      { id: "dark", label: "Dark theme", icon: Moon, run: () => ui().setTheme("dark") },
    ];
    const sc = SCENARIOS.map((s): Cmd => ({ id: `s-${s.id}`, label: s.title, hint: "scenario", icon: Zap, run: () => { ui().setMode("chat"); ui().setDraft(s.prompt, true); } }));
    return [...base, ...sc];
  }, []);

  const shown = cmds.filter((c) => c.label.toLowerCase().includes(q.trim().toLowerCase()));
  const pick = (c?: Cmd) => { if (!c) return; setOpen(false); c.run(); };
  if (!open) return null;
  return (
    <div className="fixed inset-0 z-[60] grid place-items-start bg-black/40 px-4 pt-[15vh]" onMouseDown={(e) => e.target === e.currentTarget && setOpen(false)} data-testid="palette-backdrop">
      <div role="dialog" aria-modal="true" aria-label="Command palette" className="mx-auto w-full max-w-lg overflow-hidden rounded-2xl border border-line bg-panel shadow-card">
        <div className="flex items-center gap-2 border-b border-line px-3">
          <Search className="h-4 w-4 text-muted" aria-hidden />
          <input ref={input} value={q} onChange={(e) => { setQ(e.target.value); setI(0); }} aria-label="Search commands" placeholder="Type a command or scenario…"
            role="combobox" aria-expanded="true" aria-controls="palette-list" aria-activedescendant={shown[i] ? `cmd-${shown[i].id}` : undefined}
            className="h-12 flex-1 bg-transparent text-sm outline-none"
            onKeyDown={(e) => {
              if (e.key === "Escape") setOpen(false);
              else if (e.key === "ArrowDown") { e.preventDefault(); setI((n) => Math.min(n + 1, shown.length - 1)); }
              else if (e.key === "ArrowUp") { e.preventDefault(); setI((n) => Math.max(n - 1, 0)); }
              else if (e.key === "Enter") pick(shown[i]);
            }} />
        </div>
        <ul id="palette-list" role="listbox" className="max-h-80 overflow-y-auto p-1.5">
          {shown.length === 0 && <li className="px-3 py-6 text-center text-sm text-muted">No matching command</li>}
          {shown.map((c, n) => (
            <li key={c.id} id={`cmd-${c.id}`} role="option" aria-selected={n === i} onMouseEnter={() => setI(n)} onClick={() => pick(c)}
              className={clsj("flex cursor-pointer items-center gap-2.5 rounded-lg px-3 py-2 text-sm", n === i ? "bg-accentsoft text-accent" : "")}>
              <c.icon className="h-4 w-4" aria-hidden />{c.label}{c.hint && <span className="ml-auto text-xs text-muted">{c.hint}</span>}
            </li>
          ))}
        </ul>
      </div>
    </div>
  );
}
