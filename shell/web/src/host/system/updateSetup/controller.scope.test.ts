import { createRoot, createSignal } from "solid-js";
import { afterEach, beforeEach, describe, expect, test, vi } from "vitest";
import type { UpdatePermissionReview, UpdateSetupItem, UpdateSetupOperations, UpdateSetupSnapshot } from "../../../contracts/plugins/updateSetup";
import { createUpdateSetupController } from "./controller";
import { affectedProfileScope, readUpdateScope, updateScopeKey, writeUpdateScope } from "./scopePreference";

const disposers: (() => void)[] = [];
const tick = async () => { await new Promise(resolve => setTimeout(resolve, 0)); };
function row(state: UpdateSetupItem["state"] = "permissions", ownerId = "profile"): UpdateSetupItem {
  return { ownerKind: "basic_profile", ownerId, displayName: ownerId, state,
    dependencyPluginIds: ["plugin.one"], reasonCodes: [], target: { kind: "basic_profile",
      profileId: ownerId, profileRevision: "revision", family: "family", pluginId: null,
      connectionId: null, connectionTypeId: null, sourcePluginId: null, focusSessionId: null, focusTurnId: null } };
}
function snapshot(...items: UpdateSetupItem[]): UpdateSetupSnapshot {
  return { complete: items.every(item => item.state === "ready"), checkedOwnerCount: items.length, items };
}
function operations(scope = "home-one", result = snapshot(row())) {
  return { preferenceScope: scope,
    inspectUpdateSetup: vi.fn<UpdateSetupOperations["inspectUpdateSetup"]>().mockResolvedValue(result) };
}
function mount(source: () => UpdateSetupOperations | undefined, onOpen = vi.fn(async (_item: UpdateSetupItem) => {})) {
  let dispose!: () => void;
  const controller = createRoot(cleanup => {
    dispose = cleanup;
    return createUpdateSetupController({ operations: source, controls: () => undefined,
      preferenceScope: () => (source() as { preferenceScope?: string } | undefined)?.preferenceScope,
      enabled: () => true, focus: () => undefined, onOpen });
  });
  disposers.push(dispose);
  return { controller, dispose, onOpen };
}
function deferred<T>() {
  let resolve!: (value: T) => void;
  const promise = new Promise<T>(done => { resolve = done; });
  return { promise, resolve };
}
beforeEach(() => window.localStorage.clear());
afterEach(() => { disposers.splice(0).forEach(dispose => dispose()); vi.restoreAllMocks(); });

describe("browser-local update scope", () => {
  test("a late ready review cannot clear updates remembered since its request started", async () => {
    const response = deferred<UpdatePermissionReview>(), review = vi.fn(() => response.promise);
    const api = { ...operations("home-one", snapshot()), permissions: { review, authorize: vi.fn() } };
    const { controller } = mount(() => api);
    controller.open(["plugin.one"]);
    await vi.waitFor(() => expect(review).toHaveBeenCalledOnce());
    controller.rememberUpdate(["plugin.one", "plugin.two"]);
    response.resolve({ reviewId: "earlier", expiresInSeconds: 300, setupComplete: true, entries: [] });
    await vi.waitFor(() => expect(controller.busy()).toBe(false));
    expect(controller.opened()).toBe(true);
    expect(readUpdateScope(updateScopeKey("home-one"))).toEqual(["plugin.one", "plugin.two"]);
  });

  test("missing hint opens a chooser and refresh never makes a broad request", async () => {
    const api = operations(), { controller } = mount(() => api);
    controller.open(); await tick(); await controller.refresh();
    expect(controller.scope()).toBe("choose"); expect(controller.opened()).toBe(true);
    expect(controller.hasPendingUpdate()).toBe(false);
    expect(api.inspectUpdateSetup).not.toHaveBeenCalled();
    controller.openAll(); await tick();
    expect(controller.scope()).toBe("all");
    expect(api.inspectUpdateSetup).toHaveBeenCalledExactlyOnceWith(expect.objectContaining({ updatedPluginIds: undefined }));
  });
  test("verified updates remember without opening or inspecting, merge and survive Later/reload", async () => {
    const api = operations(), first = mount(() => api);
    first.controller.rememberUpdate(["plugin.two", "plugin.one", "plugin.two"]);
    expect(first.controller.hasPendingUpdate()).toBe(true); expect(first.controller.opened()).toBe(false);
    expect(api.inspectUpdateSetup).not.toHaveBeenCalled();
    first.controller.open(["plugin.three"]); await tick(); first.controller.close(); first.dispose();
    const second = mount(() => api);
    expect(second.controller.hasPendingUpdate()).toBe(true);
    second.controller.open(); await tick();
    expect(second.controller.scope()).toBe("update");
    expect(second.controller.updatedPluginIds()).toEqual(["plugin.one", "plugin.three", "plugin.two"]);
    expect(api.inspectUpdateSetup).toHaveBeenCalledTimes(2);
    expect(api.inspectUpdateSetup.mock.calls[1]?.[0]?.updatedPluginIds).toEqual(["plugin.one", "plugin.three", "plugin.two"]);
    const stored = JSON.parse(window.localStorage.getItem(updateScopeKey("home-one")!)!);
    expect(stored).toEqual({ version: 1, pluginIds: ["plugin.one", "plugin.three", "plugin.two"] });
  });
  test("explicit full completion leaves pending update hints, scoped completion clears only its hint", async () => {
    const api = operations(), { controller } = mount(() => api);
    controller.rememberUpdate(["plugin.one"]);
    api.inspectUpdateSetup.mockResolvedValue(snapshot(row("ready")));
    controller.openAll(); await tick();
    expect(controller.hasPendingUpdate()).toBe(true); expect(controller.opened()).toBe(true);
    controller.open(); await tick();
    expect(controller.hasPendingUpdate()).toBe(false); expect(controller.opened()).toBe(true);
    expect(readUpdateScope(updateScopeKey("home-one"))).toEqual([]);
  });
  test("automatic ready check hides, manual selected-plugin ready check stays visible", async () => {
    const api = operations("home-one", snapshot(row("ready"))), { controller } = mount(() => api);
    controller.open(["plugin.one"]); await tick();
    expect(controller.opened()).toBe(false); expect(controller.hasPendingUpdate()).toBe(false);
    controller.chooseUpdate(["plugin.one"]); await tick();
    expect(controller.opened()).toBe(true); expect(controller.snapshot()?.complete).toBe(true);
    expect(controller.updatedPluginIds()).toEqual(["plugin.one"]);
  });
  test("new verified update during an older read cannot be cleared by its result", async () => {
    const result = deferred<UpdateSetupSnapshot>(), api = operations();
    api.inspectUpdateSetup.mockReturnValueOnce(result.promise);
    const { controller } = mount(() => api);
    controller.open(["plugin.one"]); await tick(); controller.rememberUpdate(["plugin.one", "plugin.two"]);
    result.resolve(snapshot(row("ready"))); await tick();
    expect(controller.hasPendingUpdate()).toBe(true);
    expect(controller.opened()).toBe(true);
    expect(readUpdateScope(updateScopeKey("home-one"))).toEqual(["plugin.one", "plugin.two"]);
  });
  test("completion preserves another window's additional pending IDs", async () => {
    const result = deferred<UpdateSetupSnapshot>(), api = operations();
    api.inspectUpdateSetup.mockReturnValueOnce(result.promise);
    const { controller } = mount(() => api);
    controller.open(["plugin.one"]); await tick();
    window.localStorage.setItem(updateScopeKey("home-one")!, JSON.stringify({ version: 1, pluginIds: ["plugin.one", "plugin.two"] }));
    result.resolve(snapshot(row("ready"))); await tick();
    expect(readUpdateScope(updateScopeKey("home-one"))).toEqual(["plugin.two"]);
    expect(controller.hasPendingUpdate()).toBe(true);
  });
  test("a review in another window that drops a last tool stays in scope during a pending readiness check", async () => {
    const check = deferred<UpdateSetupSnapshot>();
    const id = "preset_" + "b".repeat(32);
    const api = operations("home-one", snapshot(row("permissions", id)));
    api.inspectUpdateSetup.mockReturnValueOnce(check.promise);
    const { controller } = mount(() => api);
    controller.open(["plugin.one"]);
    await tick();
    affectedProfileScope(() => updateScopeKey("home-one")).remember(["plugin.one"], id);
    check.resolve(snapshot());
    await tick();
    expect(api.inspectUpdateSetup).toHaveBeenLastCalledWith(expect.objectContaining({ affectedProfileIds: [id] }));
    expect(controller.opened()).toBe(true);
    expect(controller.pending().map(item => item.ownerId)).toEqual([id]);
    expect(controller.hasPendingUpdate()).toBe(true);
  });
  test("authority namespace replacement rejects late results and never broadens the check", async () => {
    const result = deferred<UpdateSetupSnapshot>(), old = operations(); old.inspectUpdateSetup.mockReturnValue(result.promise);
    const replacement = operations("home-two"), [current, setCurrent] = createSignal<UpdateSetupOperations>(old);
    const { controller } = mount(current);
    controller.open(["plugin.one"]); await tick();
    const oldSignal = old.inspectUpdateSetup.mock.calls[0]?.[0]?.signal;
    setCurrent(replacement); await tick();
    expect(oldSignal?.aborted).toBe(true); expect(controller.scope()).toBe("choose");
    result.resolve(snapshot(row("ready"))); await tick();
    expect(controller.snapshot()).toBeUndefined(); expect(replacement.inspectUpdateSetup).not.toHaveBeenCalled();
    expect(readUpdateScope(updateScopeKey("home-one"))).toEqual(["plugin.one"]);
    controller.rememberUpdate(["plugin.two"]); controller.open(); await tick();
    expect(replacement.inspectUpdateSetup.mock.calls[0]?.[0]?.updatedPluginIds).toEqual(["plugin.two"]);
  });
  test("same stable namespace survives a new operations/presenter object and always rechecks", async () => {
    const old = operations(), [current, setCurrent] = createSignal<UpdateSetupOperations>(old);
    const { controller } = mount(current);
    controller.open(["plugin.one"]); await tick();
    const replacement = operations(); setCurrent(replacement); await tick();
    expect(replacement.inspectUpdateSetup).toHaveBeenCalledExactlyOnceWith(expect.objectContaining({ updatedPluginIds: ["plugin.one"] }));
  });
  test("a reactive stable getter changing authority also switches namespace", async () => {
    const [authority, setAuthority] = createSignal("home-one"), api = operations();
    const delegated = { get preferenceScope() { return authority(); }, inspectUpdateSetup: api.inspectUpdateSetup };
    const { controller } = mount(() => delegated);
    controller.open(["plugin.one"]); await tick(); setAuthority("home-two"); await tick();
    expect(controller.scope()).toBe("choose"); expect(controller.snapshot()).toBeUndefined();
    expect(controller.hasPendingUpdate()).toBe(false); expect(api.inspectUpdateSetup).toHaveBeenCalledOnce();
  });
  test("malformed, oversized and wrong-origin hints do not trigger broad scans", async () => {
    const key = updateScopeKey("home-one")!;
    for (const raw of ["broken", JSON.stringify({ version: 1, pluginIds: ["../private"] }),
      JSON.stringify({ version: 1, pluginIds: ["plugin.one"], grant: "active" }),
      JSON.stringify({ version: 1, pluginIds: Array.from({ length: 65 }, (_, i) => `plugin.p${i}`) }), "x".repeat(32_769)]) {
      window.localStorage.setItem(key, raw);
      const api = operations(), { controller, dispose } = mount(() => api);
      controller.open(); await tick(); expect(controller.scope()).toBe("choose");
      expect(api.inspectUpdateSetup).not.toHaveBeenCalled(); dispose();
    }
    window.localStorage.clear();
    window.localStorage.setItem('branespace.update-setup.scope.v1:["https://other.example","home-one"]', JSON.stringify({ version: 1, pluginIds: ["plugin.one"] }));
    const api = operations(), { controller } = mount(() => api);
    controller.open(); await tick(); expect(api.inspectUpdateSetup).not.toHaveBeenCalled();
  });
  test("storage failures keep the live scoped hint usable without mutation or broad fallback", async () => {
    vi.spyOn(Storage.prototype, "getItem").mockImplementation(() => { throw new Error("blocked"); });
    vi.spyOn(Storage.prototype, "setItem").mockImplementation(() => { throw new Error("blocked"); });
    const api = operations(), { controller } = mount(() => api);
    controller.open(["plugin.one"]); await tick(); controller.close(); controller.open(); await tick();
    expect(api.inspectUpdateSetup).toHaveBeenCalledTimes(2);
    expect(api.inspectUpdateSetup.mock.calls.every(call => call[0]?.updatedPluginIds?.[0] === "plugin.one")).toBe(true);
  });
  test("invalid explicit selection makes no request and cannot become all setup", async () => {
    const api = operations(), { controller } = mount(() => api);
    for (const ids of [["plugin one"], ["plugin.one", "../bad"], Array.from({ length: 65 }, (_, i) => `plugin.p${i}`)]) controller.open(ids);
    await tick(); expect(api.inspectUpdateSetup).not.toHaveBeenCalled(); expect(controller.hasPendingUpdate()).toBe(false);
  });
  test("a profile that dropped its last plugin tool survives reload in that update until Core confirms readiness", async () => {
    const key = updateScopeKey("home-one");
    const id = "preset_" + "a".repeat(32);
    writeUpdateScope(key, ["plugin.one"]);
    affectedProfileScope(() => key).remember(["plugin.one"], id);
    const other = affectedProfileScope(() => updateScopeKey("home-two"));
    expect(other.ids(["plugin.one"])).toEqual([]);
    expect(affectedProfileScope(() => key).ids(["plugin.two"])).toEqual([]);
    const api = operations("home-one", snapshot(row("permissions", id)));
    const { controller } = mount(() => api);
    controller.open(); await tick();
    expect(api.inspectUpdateSetup).toHaveBeenCalledWith(expect.objectContaining({
      updatedPluginIds: ["plugin.one"], affectedProfileIds: [id],
    }));
    expect(controller.hasPendingUpdate()).toBe(true);
    api.inspectUpdateSetup.mockResolvedValue(snapshot(row("ready", id)));
    await controller.refresh();
    expect(controller.hasPendingUpdate()).toBe(false);
    expect(affectedProfileScope(() => key).ids(["plugin.one"])).toEqual([]);
  });
  test("a large plugin update checks every affected profile in bounded requests before it finishes", async () => {
    const key = updateScopeKey("home-one"), plugins = ["plugin.one"];
    const ids = Array.from({ length: 257 }, (_, index) => `preset_${index.toString(16).padStart(32, "0")}`);
    const writer = affectedProfileScope(() => key);
    for (const id of ids) writer.remember(plugins, id);
    const api = operations("home-one", snapshot());
    const { controller } = mount(() => api);
    controller.open(plugins);
    await tick();
    const batches = api.inspectUpdateSetup.mock.calls.map(([options]) => options?.affectedProfileIds ?? []);
    expect(batches.length).toBeGreaterThan(1);
    expect(batches.every(batch => batch.length <= 64)).toBe(true);
    expect(batches.flat().sort()).toEqual(ids);
    expect(controller.hasPendingUpdate()).toBe(false);
    expect(affectedProfileScope(() => key).ids(plugins)).toEqual([]);
  });
  test("only a current item with an available action can open a review", async () => {
    const unavailable = row("unavailable", "unavailable"), review = row("permissions", "review");
    const api = operations("home-one", snapshot(unavailable, row("ready", "ready"), review));
    const onOpen = vi.fn(async () => {});
    const { controller } = mount(() => api, onOpen); controller.openAll(); await tick();
    expect(controller.needsReview()).toEqual([review]); expect(controller.unavailable()).toEqual([unavailable]);
    expect(controller.pending()[0]).toEqual(review);
    await controller.review(unavailable);
    await controller.review({ ...review });
    expect(onOpen).not.toHaveBeenCalled();
    await controller.review(review);
    expect(onOpen).toHaveBeenCalledExactlyOnceWith(review);
  });
  test("closing/disposal ignores a late successful read and retains the unfinished hint", async () => {
    const result = deferred<UpdateSetupSnapshot>(), api = operations(); api.inspectUpdateSetup.mockReturnValue(result.promise);
    const { controller, dispose } = mount(() => api); controller.open(["plugin.one"]); await tick();
    controller.close(); dispose(); result.resolve(snapshot(row("ready"))); await tick();
    expect(controller.snapshot()).toBeUndefined(); expect(controller.opened()).toBe(false);
    expect(readUpdateScope(updateScopeKey("home-one"))).toEqual(["plugin.one"]);
    controller.rememberUpdate(["plugin.two"]); controller.openAll(); await controller.refresh();
    expect(readUpdateScope(updateScopeKey("home-one"))).toEqual(["plugin.one"]);
    expect(api.inspectUpdateSetup).toHaveBeenCalledOnce();
  });
  test("a late child return after authority replacement cannot refresh or clear the replacement", async () => {
    const child = deferred<void>(), onOpen = vi.fn(() => child.promise), old = operations();
    const [current, setCurrent] = createSignal<UpdateSetupOperations>(old);
    const { controller } = mount(current, onOpen); controller.open(["plugin.one"]); await tick();
    const navigation = controller.review(controller.pending()[0]!); const replacement = operations("home-two"); setCurrent(replacement); await tick();
    child.resolve(); await navigation; await tick();
    expect(controller.navigating()).toBe(false); expect(controller.scope()).toBe("choose");
    expect(replacement.inspectUpdateSetup).not.toHaveBeenCalled();
    expect(readUpdateScope(updateScopeKey("home-one"))).toEqual(["plugin.one"]);
  });
  test("same-home operations replacement while a child is open checks fresh owners on return", async () => {
    const child = deferred<void>(), onOpen = vi.fn(() => child.promise), old = operations();
    const [current, setCurrent] = createSignal<UpdateSetupOperations>(old);
    const { controller } = mount(current, onOpen); controller.open(["plugin.one"]); await tick();
    const navigation = controller.review(controller.pending()[0]!), replacement = operations("home-one", snapshot(row("ready")));
    setCurrent(replacement); await tick();
    expect(replacement.inspectUpdateSetup).not.toHaveBeenCalled();
    child.resolve(); await navigation;
    expect(replacement.inspectUpdateSetup).toHaveBeenCalledExactlyOnceWith(expect.objectContaining({ updatedPluginIds: ["plugin.one"] }));
    expect(controller.snapshot()?.complete).toBe(true); expect(controller.hasPendingUpdate()).toBe(false);
  });
});
