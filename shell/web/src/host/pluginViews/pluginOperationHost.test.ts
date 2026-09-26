import { webcrypto } from "node:crypto";
import { afterEach, beforeEach, describe, expect, test, vi } from "vitest";
import type { PluginViewOperation, PluginViewOperations, PluginViewTypeDescriptor } from "../../contracts/plugins/pluginViews";
import { PluginOperationHost } from "./pluginOperationHost";
import { confirmPluginOperation } from "./operationConfirmation";

const digest = `sha256:${"a".repeat(64)}`;
const target = { memory_id: "item-a", memory_scope_id: "scope", expected_revision: 2 };
function operation(id: string, memory = false): PluginViewOperation {
  return { operationId: id, providerId: `example.plugin.${id}`, capabilityName: memory ? `memory.${id}` : "game.move",
    contractReference: { stewardPluginId: memory ? "ai.branespace.core.memory" : "example.plugin",
      contractId: memory ? id === "query" ? "memory.items.query.v1" : "memory.item.forget.v1" : "game.move.v1", contractDigest: digest } };
}
function harness(memory = false, bridgeVersion: 2 | 3 = 2) {
  const view: PluginViewTypeDescriptor = { declaringPluginId: "example.plugin", pluginName: "Example plugin", pluginVersion: "1.0.0",
    viewTypeId: "example.manager.v2", title: "Manager", description: "Example", declarationDigest: digest, manifestDigest: digest,
    activationLifecycleRevision: 1, runtimeArtifactRevision: digest, assets: [], recordAccess: [], bridgeVersion,
    placement: bridgeVersion === 3 ? "contextual" : "system.module", operationAccess: memory ? [operation("query", true), operation("forget", true)] : [operation("move")] };
  const invoke = vi.fn<NonNullable<PluginViewOperations["invokePluginViewOperation"]>>().mockResolvedValue({ outcome: "completed", result: {} });
  let authority: PluginViewOperations | undefined = { listPluginViewTypes: vi.fn().mockResolvedValue({schemaVersion: 1, viewTypes: [view]}),
    readPluginViewAsset: vi.fn(), invokePluginViewOperation: invoke };
  const confirm = vi.fn<typeof confirmPluginOperation>().mockResolvedValue(true);
  const host = new PluginOperationHost({ authority: () => authority, confirm, onPendingChanged: vi.fn() });
  const controller = new AbortController();
  const isCurrent = vi.fn<() => Promise<boolean>>().mockResolvedValue(true);
  const gateway = host.forView(view, isCurrent);
  async function query() {
    invoke.mockResolvedValueOnce({ outcome: "completed", result: { items: [
      { memory_id: target.memory_id, memory_scope_id: target.memory_scope_id, revision: 2, text: "Host-read target text" },
    ] } });
    await gateway.invoke("query", { schema_version: 1, limit: 50 }, controller.signal);
  }
  return { host, view, invoke, confirm, gateway, controller, isCurrent, query, catalog: authority.listPluginViewTypes,
    revoke() { authority = undefined; host.clear(); } };
}

describe("declared plugin operation host custody", () => {
  beforeEach(() => vi.stubGlobal("crypto", webcrypto));
  afterEach(() => { vi.unstubAllGlobals(); document.body.replaceChildren(); });

  test("undeclared calls and cancelled confirmation never dispatch", async () => {
    const h = harness();
    expect(await h.gateway.invoke("foreign", {}, h.controller.signal)).toEqual({ outcome: "refused" });
    h.confirm.mockResolvedValueOnce(false);
    expect(await h.gateway.invoke("move", { square: 4 }, h.controller.signal)).toEqual({ outcome: "cancelled" });
    expect(h.invoke).not.toHaveBeenCalled();
  });

  test("host consent and current authority precede ordinary dispatch", async () => {
    const h = harness();
    await h.gateway.invoke("move", { square: 4 }, h.controller.signal);
    expect(h.invoke).toHaveBeenCalledWith(expect.objectContaining({view: h.view, operationId: "move", actionId: expect.any(String), payload: { square: 4 }}));
    h.confirm.mockImplementationOnce(async () => { h.revoke(); return true; });
    expect(await h.gateway.invoke("move", {}, h.controller.signal)).toEqual({ outcome: "refused" });
    expect(h.invoke).toHaveBeenCalledOnce();
  });

  test("v3 retains a dispatched operation after frame close without aborting or retrying", async () => {
    const h = harness(false, 3);
    let finish!: () => void;
    let executionSignal: AbortSignal | undefined;
    h.invoke.mockImplementationOnce((options) => new Promise(resolve => {
      executionSignal = options.signal;
      finish = () => resolve({ outcome: "completed", result: { saved: true } });
    }));
    const pending = h.gateway.invoke("move", { square: 4 }, h.controller.signal);
    await vi.waitFor(() => expect(finish).toBeDefined());
    expect(h.host.contextualActions(h.view)).toEqual([expect.objectContaining({ operationId: "move", outcome: "in_progress" })]);
    h.controller.abort();
    expect(executionSignal?.aborted).toBe(false);
    finish();
    expect(await pending).toEqual({ outcome: "completed", result: { saved: true } });
    expect(h.host.contextualActions(h.view)).toEqual([expect.objectContaining({ operationId: "move", outcome: "completed" })]);
    expect(h.invoke).toHaveBeenCalledOnce();
  });

  test("v3 uncertainty survives remount and changed object-key order without repeat dispatch", async () => {
    const h = harness(false, 3);
    h.invoke.mockRejectedValueOnce(new Error("lost response"));
    expect(await h.gateway.invoke("move", { square: 4, piece: "a" }, h.controller.signal)).toEqual({ outcome: "outcome_unknown" });
    h.controller.abort();
    const remounted = h.host.forView(h.view, h.isCurrent);
    expect(await remounted.invoke("move", { piece: "a", square: 4 }, new AbortController().signal)).toEqual({ outcome: "outcome_unknown" });
    expect(h.host.contextualActions(h.view)[0]?.outcome).toBe("outcome_unknown");
    expect(h.invoke).toHaveBeenCalledOnce();
    expect(h.confirm).toHaveBeenCalledOnce();
  });

  test("v3 retains bounded unresolved custody and refuses overflow without dispatch", async () => {
    const h = harness(false, 3);
    h.invoke.mockResolvedValue({ outcome: "outcome_unknown" });
    for (let square = 0; square < 16; square += 1) {
      expect(await h.gateway.invoke("move", { square }, h.controller.signal)).toEqual({ outcome: "outcome_unknown" });
    }
    expect(await h.gateway.invoke("move", { square: 16 }, h.controller.signal)).toEqual({ outcome: "refused" });
    expect(h.host.contextualActions(h.view)).toHaveLength(16);
    expect(h.invoke).toHaveBeenCalledTimes(16);
    expect(h.confirm).toHaveBeenCalledTimes(16);
  });

  test.each(["clear", "release replacement"] as const)("v3 %s preserves running and uncertain custody", async (change) => {
    const h = harness(false, 3);
    let finish!: () => void;
    h.invoke.mockImplementationOnce(() => new Promise(resolve => {
      finish = () => resolve({ outcome: "outcome_unknown" });
    }));
    const pending = h.gateway.invoke("move", { square: 4 }, h.controller.signal);
    await vi.waitFor(() => expect(finish).toBeDefined());
    if (change === "clear") h.host.clear();
    else h.host.reconcile([{ ...h.view, activationLifecycleRevision: 2 }]);
    const outstanding = h.host.outstandingContextualActions();
    expect(outstanding).toEqual([expect.objectContaining({ declaringPluginId: h.view.declaringPluginId,
      viewTypeId: h.view.viewTypeId, title: h.view.title, operationId: "move", outcome: "in_progress" })]);
    expect(outstanding[0]).not.toHaveProperty("payload");
    finish();
    expect(await pending).toEqual({ outcome: "outcome_unknown" });
    expect(h.host.outstandingContextualActions()).toEqual([expect.objectContaining({ outcome: "outcome_unknown" })]);
    h.host.clear();
    expect(await h.host.forView(h.view, h.isCurrent).invoke("move", { square: 4 }, new AbortController().signal)).toEqual({ outcome: "outcome_unknown" });
    expect(h.invoke).toHaveBeenCalledOnce();
  });

  test("v3 requires a current contextual grant before approval and after review", async () => {
    const h = harness(false, 3);
    expect(await h.host.forView(h.view).invoke("move", {}, h.controller.signal)).toEqual({ outcome: "refused" });
    h.isCurrent.mockResolvedValueOnce(false);
    expect(await h.gateway.invoke("move", {}, h.controller.signal)).toEqual({ outcome: "refused" });
    expect(h.confirm).not.toHaveBeenCalled();
    h.confirm.mockImplementationOnce(async () => { h.isCurrent.mockResolvedValue(false); return true; });
    expect(await h.gateway.invoke("move", {}, h.controller.signal)).toEqual({ outcome: "refused" });
    expect(h.invoke).not.toHaveBeenCalled();
  });

  test("v3 withholds results and retains uncertainty when contextual scope changes after dispatch", async () => {
    const h = harness(false, 3);
    h.invoke.mockImplementationOnce(async () => {
      h.isCurrent.mockResolvedValue(false);
      return { outcome: "completed", result: { privateValue: "must not be released" } };
    });
    expect(await h.gateway.invoke("move", {}, h.controller.signal)).toEqual({ outcome: "outcome_unknown" });
    expect(h.host.outstandingContextualActions()).toEqual([expect.objectContaining({ outcome: "outcome_unknown" })]);
    expect(h.invoke).toHaveBeenCalledOnce();
  });

  test("Memory forget requires host-read targets and refuses frame-supplied action identity or copy", async () => {
    const h = harness(true);
    expect(await h.gateway.invoke("forget", target, h.controller.signal)).toEqual({ outcome: "refused" });
    await h.query(); expect(h.confirm).not.toHaveBeenCalled();
    for (const extra of [{ text: "fabricated" }, { action_id: "chosen-by-frame" }] as Record<string, string>[]) {
      expect(await h.gateway.invoke("forget", { ...target, ...extra }, h.controller.signal)).toEqual({ outcome: "refused" });
    }
    await h.gateway.invoke("forget", target, h.controller.signal);
    expect(h.confirm).toHaveBeenCalledWith(expect.objectContaining({ detail: "Host-read target text" }));
    const request = h.invoke.mock.calls.at(-1)![0];
    expect(request.payload).toEqual({ schema_version: 1, action_id: request.actionId, ...target });
  });

  test("unknown forget survives lost query rows and reopening with the exact action id", async () => {
    const h = harness(true); await h.query();
    h.invoke.mockRejectedValueOnce(new Error("response lost"));
    expect(await h.gateway.invoke("forget", target, h.controller.signal)).toEqual({outcome: "outcome_unknown"});
    const actionId = h.invoke.mock.calls.at(-1)![0].actionId;
    h.invoke.mockResolvedValueOnce({ outcome: "completed", result: { items: [] } });
    await h.host.forView(h.view).invoke("query", { schema_version: 1, limit: 50 }, h.controller.signal);
    expect(h.host.pending(h.view)).toHaveLength(1);
    await h.host.retry(h.view, h.host.pending(h.view)[0]!.key, h.controller.signal);
    expect(h.invoke.mock.calls.at(-1)![0].actionId).toBe(actionId);
    expect(h.host.pending(h.view)).toHaveLength(0);
  });

  test.each(["close", "replace authority"])("%s during catalog validation prevents dispatch", async (change) => {
    const h = harness();
    vi.mocked(h.catalog).mockImplementationOnce(async () => {
      if (change === "close") h.controller.abort();
      else h.revoke();
      return { schemaVersion: 1, viewTypes: [h.view] };
    });
    expect(await h.gateway.invoke("move", {}, h.controller.signal)).toEqual({ outcome: "refused" });
    expect(h.invoke).not.toHaveBeenCalled();
  });

  test("a query during confirmation cannot replace the captured forget target", async () => {
    const h = harness(true); await h.query();
    h.confirm.mockImplementationOnce(async () => {
      h.invoke.mockResolvedValueOnce({ outcome: "completed", result: { items: [] } });
      await h.gateway.invoke("query", { schema_version: 1, limit: 50 }, h.controller.signal);
      return true;
    });
    h.invoke.mockResolvedValue({ outcome: "outcome_unknown" });
    expect(await h.gateway.invoke("forget", target, h.controller.signal)).toEqual({ outcome: "outcome_unknown" });
    expect(h.host.pending(h.view)).toEqual([expect.objectContaining({ text: "Host-read target text" })]);
    const actionId = h.invoke.mock.calls.at(-1)![0].actionId;
    await h.host.retry(h.view, h.host.pending(h.view)[0]!.key, h.controller.signal);
    expect(h.invoke.mock.calls.at(-1)![0].actionId).toBe(actionId);
  });

  test("refusing reconciliation does not resolve a previously uncertain action", async () => {
    const h = harness(true); await h.query();
    h.invoke.mockResolvedValueOnce({ outcome: "outcome_unknown" });
    await h.gateway.invoke("forget", target, h.controller.signal);
    const actionId = h.invoke.mock.calls.at(-1)![0].actionId;
    const key = h.host.pending(h.view)[0]!.key;
    h.invoke.mockResolvedValueOnce({ outcome: "refused" });
    expect(await h.host.retry(h.view, key, h.controller.signal)).toEqual({ outcome: "refused" });
    expect(h.host.pending(h.view)).toHaveLength(1);
    await h.host.retry(h.view, key, h.controller.signal);
    expect(h.invoke.mock.calls.at(-1)![0].actionId).toBe(actionId);
    expect(h.host.pending(h.view)).toHaveLength(0);
  });

  test("in-flight actions are not shown as uncertain and replacement authority drops custody", async () => {
    const h = harness(true); await h.query();
    let finish!: () => void;
    h.invoke.mockImplementationOnce(() => new Promise(resolve => { finish = () => resolve({outcome: "completed", result: {}}); }));
    const pending = h.gateway.invoke("forget", target, h.controller.signal);
    await vi.waitFor(() => expect(finish).toBeDefined());
    expect(h.host.pending(h.view)).toHaveLength(0);
    h.revoke(); finish();
    expect(await pending).toEqual({outcome: "outcome_unknown"});
    expect(h.host.pending(h.view)).toHaveLength(0);
  });

  test("exact release replacement drops old unresolved identities", async () => {
    const h = harness(true); await h.query();
    h.invoke.mockResolvedValueOnce({outcome: "outcome_unknown"});
    await h.gateway.invoke("forget", target, h.controller.signal);
    h.host.reconcile([{...h.view, activationLifecycleRevision: 2}]);
    expect(h.host.pending(h.view)).toHaveLength(0);
  });

  test("interleaved known results do not discard another target's uncertain action", async () => {
    const h = harness(true); await h.query();
    h.invoke.mockResolvedValueOnce({outcome: "outcome_unknown"});
    await h.gateway.invoke("forget", target, h.controller.signal);
    const actionId = h.invoke.mock.calls.at(-1)![0].actionId;
    h.invoke.mockResolvedValueOnce({outcome: "completed", result: {items: [{memory_id: "item-b", memory_scope_id: "scope", revision: 1, text: "B"}]}});
    await h.gateway.invoke("query", {schema_version: 1, limit: 50}, h.controller.signal);
    await h.gateway.invoke("forget", {memory_id: "item-b", memory_scope_id: "scope", expected_revision: 1}, h.controller.signal);
    expect(h.host.pending(h.view)).toHaveLength(1);
    await h.host.retry(h.view, h.host.pending(h.view)[0]!.key, h.controller.signal);
    expect(h.invoke.mock.calls.at(-1)![0].actionId).toBe(actionId);
  });

  test("a ninth uncertain target is refused before confirmation or dispatch", async () => {
    const h = harness(true);
    const items = Array.from({length: 9}, (_, index) => ({memory_id: `item-${index}`, memory_scope_id: "scope", revision: 1, text: `Item ${index}`}));
    h.invoke.mockResolvedValueOnce({outcome: "completed", result: {items}});
    await h.gateway.invoke("query", {schema_version: 1, limit: 50}, h.controller.signal);
    h.invoke.mockResolvedValue({outcome: "outcome_unknown"});
    for (const item of items) await h.gateway.invoke("forget", {memory_id: item.memory_id, memory_scope_id: item.memory_scope_id, expected_revision: 1}, h.controller.signal);
    expect(h.host.pending(h.view)).toHaveLength(8);
    expect(h.confirm).toHaveBeenCalledTimes(8);
    expect(h.invoke).toHaveBeenCalledTimes(9);
  });

  test("trusted dialog Cancel, Escape and abort do not grant authority; text is inert", async () => {
    const h = harness();
    for (const dismiss of ["cancel", "escape", "abort", "confirm"]) {
      const controller = new AbortController();
      const result = confirmPluginOperation({view: h.view, operation: operation("move"), detail: "<script>unsafe()</script>", signal: controller.signal});
      const dialog = document.querySelector('[role="alertdialog"]')!;
      expect(dialog.querySelector("script")).toBeNull();
      if (dismiss === "abort") controller.abort();
      else if (dismiss === "escape") dialog.dispatchEvent(new KeyboardEvent("keydown", {key: "Escape", bubbles: true, cancelable: true}));
      else [...dialog.querySelectorAll("button")].find(button => button.textContent === (dismiss === "confirm" ? "Confirm operation" : "Cancel"))!.click();
      expect(await result).toBe(dismiss === "confirm");
      expect(document.querySelector('[role="alertdialog"]')).toBeNull();
    }
  });
});
