import { createMemo, createSignal } from "solid-js";
import type { WorkspaceConversation, WorkspaceDocument } from "../../../contracts/plugins/workspaceDocument";

export const conversationTitleId = (viewId: string) => `workspace-conversation-title-${viewId}`;

/** Show only the conversation Core opened for the active window and document. */
export function createConversationDock(options: {
  activeApp(): string | undefined;
  document(id: string): WorkspaceDocument | undefined;
  openConversation(doc: WorkspaceDocument): Promise<WorkspaceConversation>;
  viewFor(sessionId: string): string | undefined;
  createView(chat: WorkspaceConversation): string | undefined;
  error(): void;
}) {
  const shown = new WeakMap<WorkspaceDocument, WorkspaceConversation>();
  const opening = new WeakSet<WorkspaceDocument>();
  const [revision, update] = createSignal(0);
  const visible = createMemo(() => {
    revision();
    const app = options.activeApp();
    const doc = app && options.document(app);
    if (!doc || doc.signal.aborted) return;
    const chat = shown.get(doc);
    const viewId = chat && options.viewFor(chat.sessionId);
    if (viewId) return { viewId, app, doc, placementKey: JSON.stringify([doc.view.declaringPluginId, doc.view.viewTypeId]) };
  });
  function focus(viewId: string) {
    queueMicrotask(() => {
      if (visible()?.viewId === viewId) document.getElementById(conversationTitleId(viewId))?.focus({ preventScroll: true });
    });
  }
  return {
    visible,
    async open(id: string, doc: WorkspaceDocument) {
      const current = () => !doc.signal.aborted && options.activeApp() === id && options.document(id) === doc;
      if (!current() || opening.has(doc)) return;
      const existing = visible();
      if (existing) { focus(existing.viewId); return; }
      opening.add(doc);
      try {
        const chat = await options.openConversation(doc);
        if (!current()) return;
        const viewId = options.viewFor(chat.sessionId) ?? options.createView(chat);
        if (viewId) {
          shown.set(doc, chat);
          update(value => value + 1);
          focus(viewId);
        }
      } catch {
        if (current()) options.error();
      } finally { opening.delete(doc); }
    },
    hide() {
      const current = visible();
      if (!current) return;
      shown.delete(current.doc);
      update(value => value + 1);
      document.getElementById(`workspace-panel-${current.app}`)?.querySelector("iframe")?.focus({ preventScroll: true });
    },
  };
}
