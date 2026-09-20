import { afterEach, beforeEach, describe, expect, test, vi } from "vitest";

import type { DomainRecordOperations } from "../../contracts/records/domainRecords";
import type {
  PluginViewOperations,
  PluginViewTypeCatalog,
  PluginViewTypeDescriptor,
} from "../../contracts/plugins/pluginViews";
import { createInstalledViewLifecycle } from "./installedViewLifecycle";
import { SandboxedPluginViewController } from "./sandboxedPluginView";

type Lifecycle = ReturnType<typeof createInstalledViewLifecycle>;
const lifecycles: Lifecycle[] = [];

describe("installed view lifecycle", () => {
  beforeEach(() => {
    vi.useFakeTimers();
    document.body.replaceChildren();
  });

  afterEach(() => {
    for (const lifecycle of lifecycles.splice(0)) lifecycle.dispose();
    vi.restoreAllMocks();
    vi.useRealTimers();
    document.body.replaceChildren();
  });

  test("keeps each exact release inert until its instance is authorized", async () => {
    const harness = setup();
    const mounts = deferMounts();
    const first = open(harness.lifecycle, harness.view);
    const second = open(harness.lifecycle, harness.view);
    harness.lifecycle.setMountTarget(first, document.createElement("div"));

    expect(second).not.toBe(first);
    expect(harness.lifecycle.instances().get(first)?.state).toBe("consent");
    expect(harness.pluginViews.readPluginViewAsset).not.toHaveBeenCalled();
    expect(mounts.controllers).toHaveLength(0);

    const authorized = harness.lifecycle.authorize(first);
    expect(mounts.controllers).toHaveLength(1);
    expect(mounts.controllers[0].options.view).toBe(harness.view);
    expect(mounts.controllers[0].options.pluginViews).toBe(harness.pluginViews);
    expect(harness.lifecycle.instances().get(first)?.state).toBe("loading");
    expect(harness.lifecycle.instances().get(second)?.state).toBe("consent");
    mounts.pending[0].resolve();
    await authorized;
    expect(harness.lifecycle.instances().get(first)?.state).toBe("mounted");
  });

  test.each(["close", "dispose"] as const)(
    "retires a pending controller on %s without resurrecting its instance",
    async (retirement) => {
      const { lifecycle, view } = setup();
      const mounts = deferMounts();
      const instanceId = open(lifecycle, view);
      lifecycle.setMountTarget(instanceId, document.createElement("div"));
      const authorized = lifecycle.authorize(instanceId);
      const disposed = vi.spyOn(mounts.controllers[0], "dispose");

      if (retirement === "close") lifecycle.close(instanceId);
      else lifecycle.dispose();
      expect(disposed).toHaveBeenCalled();
      mounts.pending[0].resolve();
      await authorized;
      expect(lifecycle.instances().size).toBe(0);
    },
  );

  test.each(["resolve", "reject"] as const)(
    "requires renewed consent after suspend and ignores a stale mount %s",
    async (completion) => {
      const { lifecycle, view } = setup();
      const mounts = deferMounts();
      const instanceId = open(lifecycle, view);
      lifecycle.setMountTarget(instanceId, document.createElement("div"));
      const firstAuthorization = lifecycle.authorize(instanceId);
      const firstDisposed = vi.spyOn(mounts.controllers[0], "dispose");

      lifecycle.suspend();
      expect(firstDisposed).toHaveBeenCalled();
      expect(lifecycle.instances().get(instanceId)).toMatchObject({
        id: instanceId, view, state: "consent", error: undefined,
      });
      const secondAuthorization = lifecycle.authorize(instanceId);
      const secondDisposed = vi.spyOn(mounts.controllers[1], "dispose");
      expect(mounts.controllers[1]).not.toBe(mounts.controllers[0]);
      if (completion === "resolve") mounts.pending[0].resolve();
      else mounts.pending[0].reject(new Error("Retired mount failed late."));
      await firstAuthorization;
      expect(lifecycle.instances().get(instanceId)?.state).toBe("loading");
      expect(secondDisposed).not.toHaveBeenCalled();

      mounts.pending[1].resolve();
      await secondAuthorization;
      expect(lifecycle.instances().get(instanceId)?.state).toBe("mounted");
    },
  );

  test("retires an authorized release when its catalog coordinate changes", async () => {
    const { lifecycle, view, pluginViews } = setup();
    const mounts = deferMounts();
    const instanceId = open(lifecycle, view);
    lifecycle.setMountTarget(instanceId, document.createElement("div"));
    const authorized = lifecycle.authorize(instanceId);
    const disposed = vi.spyOn(mounts.controllers[0], "dispose");
    vi.mocked(pluginViews.listPluginViewTypes).mockResolvedValue({
      schemaVersion: 1,
      viewTypes: [{ ...view, activationLifecycleRevision: 4 }],
    });

    await lifecycle.refreshCatalog();
    expect(disposed).toHaveBeenCalled();
    expect(lifecycle.instances().get(instanceId)).toMatchObject({
      view,
      state: "failed",
      error: expect.stringContaining("release is no longer current"),
    });
    mounts.pending[0].resolve();
    await authorized;
    expect(lifecycle.instances().get(instanceId)?.state).toBe("failed");
  });

  test("operation replacement aborts old catalog reads and retires old instances", async () => {
    const harness = setup();
    const mounts = deferMounts();
    const instanceId = open(harness.lifecycle, harness.view);
    harness.lifecycle.setMountTarget(instanceId, document.createElement("div"));
    const authorized = harness.lifecycle.authorize(instanceId);
    const disposed = vi.spyOn(mounts.controllers[0], "dispose");
    const catalog = deferred<PluginViewTypeCatalog>();
    vi.mocked(harness.pluginViews.listPluginViewTypes).mockReturnValue(catalog.promise);
    const oldRefresh = harness.lifecycle.refreshCatalog();
    const signal = vi.mocked(harness.pluginViews.listPluginViewTypes).mock.calls[0][0]?.signal;
    harness.replaceOperations({
      listPluginViewTypes: vi.fn().mockResolvedValue({ schemaVersion: 1, viewTypes: [] }),
      readPluginViewAsset: vi.fn(),
    });

    expect(harness.lifecycle.operationsChanged()).toEqual([instanceId]);
    expect(signal?.aborted).toBe(true);
    expect(disposed).toHaveBeenCalled();
    await harness.lifecycle.refreshCatalog();
    catalog.resolve({ schemaVersion: 1, viewTypes: [harness.view] });
    mounts.pending[0].resolve();
    await Promise.all([oldRefresh, authorized]);
    expect(harness.lifecycle.catalog()).toEqual([]);
    expect(harness.lifecycle.instances().size).toBe(0);
    expect(harness.lifecycle.operationsChanged()).toEqual([]);
  });

  test("stops scheduled catalog work after suspension and disposal", async () => {
    const { lifecycle, view, pluginViews } = setup();
    open(lifecycle, view);
    await vi.advanceTimersByTimeAsync(5_000);
    expect(pluginViews.listPluginViewTypes).toHaveBeenCalledTimes(1);
    lifecycle.suspend();
    await vi.advanceTimersByTimeAsync(10_000);
    expect(pluginViews.listPluginViewTypes).toHaveBeenCalledTimes(1);
    lifecycle.dispose();
    expect(lifecycle.openConsent(view)).toEqual({ kind: "unavailable" });
    await vi.advanceTimersByTimeAsync(10_000);
    expect(pluginViews.listPluginViewTypes).toHaveBeenCalledTimes(1);
    expect(document.querySelector(".domain-record-dialog")).toBeNull();
  });

  test("cannot authorize without the current records bridge or outside normal mode", async () => {
    const harness = setup();
    const mounts = deferMounts();
    const recordView = {...harness.view, recordAccess: [{recordTypeId: "example.records.v1", declarationDigest: harness.view.declarationDigest, operations: ["query" as const]}]};
    const instanceId = open(harness.lifecycle, recordView);
    harness.lifecycle.setMountTarget(instanceId, document.createElement("div"));
    harness.disableRecords();
    await harness.lifecycle.authorize(instanceId);
    expect(harness.lifecycle.instances().get(instanceId)?.state).toBe("failed");
    expect(harness.lifecycle.openConsent(recordView)).toEqual({ kind: "unavailable" });
    expect(harness.lifecycle.openConsent({...harness.view, bridgeVersion: 2})).toMatchObject({ kind: "opened" });
    expect(mounts.controllers).toHaveLength(0);
    expect(harness.pluginViews.readPluginViewAsset).not.toHaveBeenCalled();

    const safe = setup(true);
    expect(safe.lifecycle.openConsent(safe.view)).toEqual({ kind: "unavailable" });
    await safe.lifecycle.refreshCatalog();
    expect(safe.pluginViews.listPluginViewTypes).not.toHaveBeenCalled();
  });
});

function setup(safeMode = false) {
  const view: PluginViewTypeDescriptor = {
    declaringPluginId: "ai.example.records",
    pluginName: "Example records",
    pluginVersion: "1.0.0",
    viewTypeId: "example.records.view.v1",
    title: "Example records",
    description: "Browse example records.",
    declarationDigest: `sha256:${"a".repeat(64)}`,
    manifestDigest: `sha256:${"b".repeat(64)}`,
    activationLifecycleRevision: 3,
    runtimeArtifactRevision: `sha256:${"c".repeat(64)}`,
    assets: [{
      role: "script", path: "web/app.js", sizeBytes: 1,
      contentDigest: `sha256:${"d".repeat(64)}`,
    }],
    recordAccess: [],
  };
  const pluginViews: PluginViewOperations = {
    listPluginViewTypes: vi.fn().mockResolvedValue({ schemaVersion: 1, viewTypes: [view] }),
    readPluginViewAsset: vi.fn(),
  };
  let operations = pluginViews;
  let records: DomainRecordOperations | undefined = {
    listDomainRecordTypes: vi.fn(),
    queryDomainRecords: vi.fn(),
    readDomainRecord: vi.fn(),
    createDomainRecord: vi.fn(),
    replaceDomainRecord: vi.fn(),
    tombstoneDomainRecord: vi.fn(),
  };
  const lifecycle = createInstalledViewLifecycle({
    pluginViews: () => operations,
    domainRecords: () => records,
    safeMode: () => safeMode,
    onRecordsChanged: vi.fn(),
  });
  lifecycle.mountPresentations(document.createElement("div"));
  lifecycles.push(lifecycle);
  return {
    lifecycle, view, pluginViews,
    replaceOperations(next: PluginViewOperations) { operations = next; },
    disableRecords() { records = undefined; },
  };
}

function open(lifecycle: Lifecycle, view: PluginViewTypeDescriptor): string {
  const result = lifecycle.openConsent(view);
  if (result.kind !== "opened") throw new Error("Expected installed view consent.");
  return result.instanceId;
}

function deferMounts() {
  const controllers: SandboxedPluginViewController[] = [];
  const pending: ReturnType<typeof deferred<void>>[] = [];
  vi.spyOn(SandboxedPluginViewController.prototype, "mount").mockImplementation(function (
    this: SandboxedPluginViewController,
  ) {
    const completion = deferred<void>();
    controllers.push(this);
    pending.push(completion);
    return completion.promise;
  });
  return { controllers, pending };
}

function deferred<T>() {
  let resolve!: (value: T) => void;
  let reject!: (reason?: unknown) => void;
  const promise = new Promise<T>((resolvePromise, rejectPromise) => {
    resolve = resolvePromise;
    reject = rejectPromise;
  });
  return { promise, resolve, reject };
}
