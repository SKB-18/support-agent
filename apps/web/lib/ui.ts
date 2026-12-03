import { create } from "zustand";

export type Theme = "system" | "light" | "dark";
const THEME_KEY = "sa.theme.v1";

interface UiState {
  draft: string;
  focusTick: number;
  railOpen: boolean;
  drawerOpen: boolean;
  mode: "chat" | "voice";
  inspected: string | null; // message id whose trace the drawer shows (null = latest)
  theme: Theme;
  setDraft(v: string, focus?: boolean): void;
  setRail(v: boolean): void;
  setDrawer(v: boolean): void;
  setMode(m: "chat" | "voice"): void;
  inspect(id: string | null): void;
  setTheme(t: Theme): void;
  initTheme(): void;
}

export function applyTheme(t: Theme) {
  const dark = t === "dark" || (t === "system" && window.matchMedia("(prefers-color-scheme: dark)").matches);
  document.documentElement.dataset.theme = dark ? "dark" : "light";
}

export const useUi = create<UiState>((set) => ({
  draft: "",
  focusTick: 0,
  railOpen: false,
  drawerOpen: false,
  mode: "chat",
  inspected: null,
  theme: "system",
  setDraft: (draft, focus = false) => set((s) => ({ draft, focusTick: focus ? s.focusTick + 1 : s.focusTick })),
  setRail: (railOpen) => set({ railOpen }),
  setDrawer: (drawerOpen) => set({ drawerOpen }),
  setMode: (mode) => set({ mode }),
  inspect: (inspected) => set({ inspected, ...(inspected ? { drawerOpen: true } : {}) }),
  setTheme(theme) {
    try { window.localStorage.setItem(THEME_KEY, theme); } catch { /* private mode */ }
    applyTheme(theme);
    set({ theme });
  },
  initTheme() {
    let t: Theme = "system";
    try {
      const v = window.localStorage.getItem(THEME_KEY);
      if (v === "light" || v === "dark" || v === "system") t = v;
    } catch { /* ignore */ }
    applyTheme(t);
    set({ theme: t });
  },
}));

/** Theme init script injected into <head> so the page never flashes the wrong theme. */
export const THEME_INIT_SCRIPT = `(function(){try{var t=localStorage.getItem("${THEME_KEY}")||"system";var d=t==="dark"||(t==="system"&&matchMedia("(prefers-color-scheme: dark)").matches);document.documentElement.dataset.theme=d?"dark":"light"}catch(e){}})()`;
