"use client";
import { useEffect } from "react";
import { Composer } from "@/components/chat/Composer";
import { MessageList } from "@/components/chat/MessageList";
import { Drawer } from "@/components/drawer/Drawer";
import { VoicePanel } from "@/components/voice/VoicePanel";
import { CommandPalette } from "@/components/shell/CommandPalette";
import { Banners } from "@/components/shell/Banners";
import { Header } from "@/components/shell/Header";
import { LeftRail } from "@/components/shell/LeftRail";
import { useChat } from "@/lib/store";
import { useUi } from "@/lib/ui";

export default function Home() {
  const boot = useChat((s) => s.boot);
  const mode = useUi((s) => s.mode);
  const initTheme = useUi((s) => s.initTheme);
  useEffect(() => { initTheme(); void boot(); }, [boot, initTheme]);

  return (
    <div className="flex h-dvh overflow-hidden">
      <LeftRail />
      <main className="flex min-w-0 flex-1 flex-col">
        <Header />
        <Banners />
        <MessageList />
        {mode === "voice" ? <VoicePanel /> : <Composer />}
      </main>
      <Drawer />
      <CommandPalette />
    </div>
  );
}
