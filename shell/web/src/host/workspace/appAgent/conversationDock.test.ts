import { createRoot, createSignal } from "solid-js";
import { describe, expect, it, vi } from "vitest";
import type { WorkspaceDocument } from "../../../contracts/plugins/workspaceDocument";
import { createConversationDock } from "./conversationDock";

function fixture() {
  return createRoot(dispose => {
    const [app, show] = createSignal("A");
    const doc = () => ({ signal: new AbortController().signal, view: { declaringPluginId: "studio", viewTypeId: "scene" } }) as WorkspaceDocument;
    const [docs, setDocs] = createSignal(new Map([["A", doc()], ["B", doc()]]));
    const views = new Map([["crm", "selected-crm-tab"]]);
    const openConversation = vi.fn(async (document: WorkspaceDocument) => {
      const id = [...docs()].find(([, item]) => item === document)![0];
      return { sessionId: id, title: "Shumbark · Scene" };
    });
    const dock = createConversationDock({
      activeApp: app, document: id => docs().get(id), openConversation,
      viewFor: session => views.get(session),
      createView: chat => { views.set(chat.sessionId, "tab-" + chat.sessionId); return views.get(chat.sessionId); },
      error: () => { throw new Error("Unexpected dock error"); },
    });
    return { dock, open: (id: string) => dock.open(id, docs().get(id)!), openConversation, show, docs, setDocs, dispose, doc, views };
  });
}
describe("a conversation owned by its app window", () => {
  it("docks each window’s exact conversation even when a CRM tab is already selected", async () => {
    const f = fixture();
    try {
      await Promise.all([f.open("A"), f.open("A")]);
      expect(f.openConversation).toHaveBeenCalledOnce();
      expect(f.dock.visible()?.viewId).toBe("tab-A");
      await f.open("A");
      expect(f.dock.visible()?.viewId).toBe("tab-A");
      expect(f.openConversation).toHaveBeenCalledOnce();
      f.dock.hide();
      expect(f.dock.visible()).toBeUndefined();
      await f.open("A");
      expect(f.dock.visible()?.viewId).toBe("tab-A");
      f.show("B"); expect(f.dock.visible()).toBeUndefined();
      await f.open("B"); expect(f.dock.visible()?.viewId).toBe("tab-B");
      f.show("A"); expect(f.dock.visible()?.viewId).toBe("tab-A");
      f.show("B"); expect(f.dock.visible()?.viewId).toBe("tab-B");
      expect(f.views.get("crm")).toBe("selected-crm-tab");
      f.setDocs(new Map([["B", f.doc()]])); expect(f.dock.visible()).toBeUndefined();
    } finally { f.dispose(); }
  });
  it("discards a late open result when the user switches windows or replaces the document", async () => {
    const f = fixture();
    try {
      const opening = f.open("A"); f.show("B"); await opening;
      expect(f.dock.visible()).toBeUndefined();
      expect(f.views.has("A")).toBe(false);
      const replacing = f.open("B"); f.setDocs(new Map([["B", f.doc()]])); await replacing;
      expect(f.views.has("B")).toBe(false);
    } finally { f.dispose(); }
  });
});
