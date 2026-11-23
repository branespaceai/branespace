import { createRoot, createSignal } from "solid-js";
import { describe, expect, it, vi } from "vitest";
import { createConversationDock } from "./conversationDock";

function fixture(initial?: string) {
  return createRoot(dispose => {
    const [app, showApp] = createSignal<string | undefined>("board");
    const [conversation, select] = createSignal(initial);
    const [mounted, setMounted] = createSignal(true);
    const openConversation = vi.fn(async () => { select("new-chat"); showApp(undefined); });
    const dock = createConversationDock({
      activeApp: app, conversationView: conversation, appAvailable: () => mounted(),
      openConversation, showApp,
    });
    return { dock, openConversation, app, showApp, select, setMounted, dispose };
  });
}

describe("conversation beside an installed app", () => {
  it("reuses the selected conversation and never silently substitutes a different one", async () => {
    const f = fixture("existing-chat");
    try {
      expect(f.dock.visible()).toBeUndefined();
      await f.dock.toggle("board");
      expect(f.dock.visible()).toBe("existing-chat");
      expect(f.openConversation).not.toHaveBeenCalled();
      f.select("other-chat");
      expect(f.dock.visible()).toBeUndefined();
      await f.dock.toggle("board");
      expect(f.dock.visible()).toBe("other-chat");
      await f.dock.toggle("board");
      expect(f.dock.visible()).toBeUndefined();
    } finally { f.dispose(); }
  });

  it("opens one ordinary conversation on demand and hides it if the app closes", async () => {
    const f = fixture();
    try {
      await f.dock.toggle("another-app");
      expect(f.openConversation).not.toHaveBeenCalled();
      await Promise.all([f.dock.toggle("board"), f.dock.toggle("board")]);
      expect(f.openConversation).toHaveBeenCalledOnce();
      expect(f.app()).toBe("board");
      expect(f.dock.visible()).toBe("new-chat");
      f.setMounted(false);
      expect(f.dock.visible()).toBeUndefined();
    } finally { f.dispose(); }
  });
});
