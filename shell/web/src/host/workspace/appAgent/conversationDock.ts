import { createMemo, createSignal } from "solid-js";

/** Show the existing conversation pane beside one installed app. */
export function createConversationDock(options: {
  activeApp(): string | undefined;
  conversationView(): string | undefined;
  appAvailable(id: string): boolean;
  openConversation(): Promise<void>;
  showApp(id: string): void;
}) {
  const [pair, setPair] = createSignal<{ app: string; conversation: string }>();
  const [opening, setOpening] = createSignal(false);
  const visible = createMemo(() => {
    const selected = pair();
    if (selected && options.activeApp() === selected.app && options.appAvailable(selected.app) &&
        options.conversationView() === selected.conversation) return selected.conversation;
  });
  return {
    visible,
    async toggle(id: string) {
      if (opening() || options.activeApp() !== id || !options.appAvailable(id)) return;
      if (visible()) { setPair(undefined); return; }
      if (!options.conversationView()) {
        setOpening(true);
        try { await options.openConversation(); } finally { setOpening(false); }
        if (!options.appAvailable(id) || !options.conversationView()) return;
        // Creating the ordinary conversation activates its tab.
        if (options.activeApp() && options.activeApp() !== id) return;
        options.showApp(id);
      }
      const conversation = options.conversationView();
      if (conversation) setPair({ app: id, conversation });
    },
  };
}
