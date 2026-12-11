// @vitest-environment node
import { createRoot } from "solid-js";
import { afterEach, describe, expect, test, vi } from "vitest";
import type { PluginLifecycleOperation } from "../../../contracts/plugins/pluginLifecycle";
import type { PluginInventory, PluginLifecycleProjection } from "../../../contracts/plugins/pluginSystem";
import { createPluginUpdateBatch, localPluginUpdates } from "./pluginUpdateBatch";

const cleanups: Array<() => void> = [];
afterEach(() => { for (const dispose of cleanups.splice(0)) dispose(); });

function plugin(id: string, overrides: Partial<PluginLifecycleProjection> = {}): PluginLifecycleProjection {
  return { pluginId: id, name: id, version: "2.0.0", sourceDiscovered: true, sourceVersion: "2.0.0",
    sourceManifestDigest: `sha256:${"a".repeat(64)}`, installed: true, lifecycleVersion: "1.0.0",
    lifecycleState: "enabled", enabled: true, activated: true, runtimeLoaded: true,
    runtimeReconciliationRequired: false, preflightState: "eligible", preflightBlockers: [],
    runtimeState: "loaded", runtimeDetail: null, ...overrides };
}
function inventory(entries: readonly PluginLifecycleProjection[]): PluginInventory {
  return { runtimeGenerationId: "generation", sourceDiscoveredCount: entries.length, sourceErrorCount: 0,
    sourceConflictCount: 0, lifecycleRecordCount: entries.length, lifecycleError: null, activationError: null,
    runtimeSourceErrorCount: 0, runtimeSourceConflictCount: 0, runtimeLifecycleError: null, runtimeActivationError: null,
    runtimeStarted: true, activatedRuntimeIdentityOmittedCount: 0,
    activatedRuntimeIdentities: entries.filter((entry) => entry.activated).map((entry) => ({ pluginId: entry.pluginId,
      manifestDigest: entry.sourceManifestDigest!, runtimeArtifactRevision: `sha256:${"b".repeat(64)}` })), entries };
}
function harness(entries: readonly PluginLifecycleProjection[]) {
  let current = inventory(entries);
  const execute = vi.fn(async (entry: PluginLifecycleProjection, operation: PluginLifecycleOperation): Promise<PluginInventory | undefined> => {
    current = inventory(current.entries.map((candidate) => candidate.pluginId !== entry.pluginId ? candidate : {
      ...candidate, lifecycleVersion: candidate.sourceVersion, lifecycleState: operation === "install" ? "installed" : "enabled",
      enabled: operation !== "install", activated: operation === "activate", runtimeLoaded: operation === "activate",
      installedReleaseActivated: operation === "activate",
      runtimeState: operation === "activate" ? "loaded" : "skipped_not_activated",
    }));
    return current;
  });
  const readInventory = vi.fn(async () => current);
  const onSettled = vi.fn(), onVerified = vi.fn();
  const batch = createRoot((dispose) => { cleanups.push(dispose); return createPluginUpdateBatch({ execute, readInventory, onSettled, onVerified }); });
  batch.review(current);
  return { batch, execute, readInventory, onSettled, onVerified, current: () => current,
    replace: (value: PluginInventory) => { current = value; } };
}

describe("reviewed local plugin update batches", () => {
  test("includes only strictly newer local releases with known lifecycle state", () => {
    const available = plugin("update");
    const excluded = [plugin("same", { sourceVersion: "1.0.0" }), plugin("downgrade", { sourceVersion: "0.9.0" }),
      plugin("unknown version", { sourceVersion: "preview" }), plugin("registry only", { sourceDiscovered: false, sourceVersion: null }),
      plugin("definitions", { sourceOnly: true }), plugin("uninstalled", { installed: false }),
      plugin("unknown state", { enabled: null }), plugin("path repair", { preflightBlockers: [{ code: "manifest_path_mismatch", detail: "repair" }] })];
    expect(localPluginUpdates(inventory([available, ...excluded]))).toEqual([available]);
    expect(localPluginUpdates({ ...inventory([available]), sourceConflictCount: 1 })).toEqual([]);
    expect(localPluginUpdates({ ...inventory([available]), lifecycleError: "unavailable" })).toEqual([]);
  });

  test("one confirmation installs all before restoring only their previous enabled and active states", async () => {
    const h = harness([plugin("active"), plugin("enabled", { activated: false }),
      plugin("disabled", { enabled: false, activated: false, lifecycleState: "disabled" })]);
    expect(h.execute).not.toHaveBeenCalled();
    await h.batch.start();
    expect(h.execute.mock.calls.map(([p, op]) => [p.pluginId, op])).toEqual([
      ["active", "install"], ["enabled", "install"], ["disabled", "install"],
      ["active", "enable"], ["enabled", "enable"], ["active", "activate"],
    ]);
    expect(h.batch.state()?.phase).toBe("complete");
    expect(h.onSettled).not.toHaveBeenCalled();
    expect(new Set(h.onVerified.mock.calls.map(([id]) => id))).toEqual(new Set(["active", "enabled", "disabled"]));
    h.batch.close();
    expect(h.onSettled).toHaveBeenCalledExactlyOnceWith(["active", "enabled", "disabled"]);
    h.batch.close();
    expect(h.onSettled).toHaveBeenCalledOnce();
  });

  test("restores installed-release activation when newer source invalidates current activation before review", async () => {
    const h = harness([plugin("previously-active", { activated: false, installedReleaseActivated: true,
      runtimeLoaded: false, runtimeState: "skipped_not_activated" })]);
    await h.batch.start();
    expect(h.execute.mock.calls.map(([, op]) => op)).toEqual(["install", "enable", "activate"]);
    expect(h.batch.state()?.phase).toBe("complete");
    expect(h.batch.state()?.items[0]?.status).toBe("Updated · active");
    expect(h.current().entries[0]?.activated).toBe(true);
  });

  test.each([false, undefined])("does not infer prior activation from a loaded runtime without installed-release evidence (%s)", async (installedReleaseActivated) => {
    const h = harness([plugin("enabled-only", { activated: false, installedReleaseActivated, runtimeLoaded: true })]);
    await h.batch.start();
    expect(h.execute.mock.calls.map(([, op]) => op)).toEqual(["install", "enable"]);
    expect(h.batch.state()?.phase).toBe("complete");
  });

  test("stops if installed-release activation history changes after review", async () => {
    const original = plugin("previously-active", { activated: false, installedReleaseActivated: true });
    const h = harness([original]);
    h.replace(inventory([{ ...original, installedReleaseActivated: false }]));
    await h.batch.start();
    expect(h.execute).not.toHaveBeenCalled();
    expect(h.batch.state()?.phase).toBe("stopped");
  });

  test("does not send a command after a reviewed source or lifecycle changes", async () => {
    for (const patch of [{ sourceManifestDigest: "changed" }, { enabled: false }, { sourceVersion: "3.0.0" }]) {
      const h = harness([plugin("active")]);
      h.replace(inventory([plugin("active", patch)]));
      await h.batch.start();
      expect(h.execute).not.toHaveBeenCalled();
      expect(h.batch.state()?.phase).toBe("stopped");
      expect(h.batch.state()?.message).toContain("reviewed plugin release or its saved state changed");
    }
  });

  test("stops on uncertain result without replay or advancing; retains verified partial changes", async () => {
    const h = harness([plugin("first"), plugin("second")]);
    const apply = h.execute.getMockImplementation()!;
    h.execute.mockImplementation(async (p, op) => p.pluginId === "second" ? undefined : apply(p, op));
    await h.batch.start();
    await h.batch.start();
    expect(h.execute.mock.calls.map(([p, op]) => [p.pluginId, op])).toEqual([["first", "install"], ["second", "install"]]);
    expect(h.batch.state()?.phase).toBe("stopped");
    expect(h.batch.state()?.items[0]?.status).toBe("Updated · enabling pending");
    expect(h.batch.state()?.items[1]?.status).toBe("Stopped · inspect current state");
    expect(h.batch.state()?.interruptedPluginId).toBe("second");
    expect(h.onVerified).toHaveBeenCalledExactlyOnceWith("first");
    h.batch.close();
    expect(h.onSettled).toHaveBeenCalledExactlyOnceWith(["first"]);
  });

  test.each(["continue", "changed source", "changed sibling"])("checks the verified plan before continuing after offline preparation (%s)", async (action) => {
    const h = harness([plugin("studio"), plugin("editor")]);
    const apply = h.execute.getMockImplementation()!;
    h.execute.mockImplementation(async (entry, operation) => {
      const result = await apply(entry, operation);
      if (entry.pluginId === "studio" && operation === "activate") {
        h.batch.preparing("studio");
        expect(h.batch.state()?.items[0]?.status).toContain("Preparing database");
        return undefined;
      }
      return result;
    });
    await h.batch.start();
    expect(h.execute).toHaveBeenCalledTimes(5);
    await h.batch.start();
    expect(h.execute).toHaveBeenCalledTimes(5);
    h.batch.recordVerified("studio", h.current());
    expect(h.batch.state()).toMatchObject({ phase: "stopped", canContinue: true });
    expect(h.batch.state()?.items.map((item) => item.status)).toEqual(["Updated · active", "Updated · activation pending"]);
    expect(h.onSettled).not.toHaveBeenCalled();
    expect(h.execute).toHaveBeenCalledTimes(5);
    if (action !== "continue") {
      h.replace(inventory(h.current().entries.map((p) => p.pluginId !== "editor" ? p
        : action === "changed source" ? { ...p, sourceManifestDigest: "changed" } : { ...p, enabled: false })));
    }
    await Promise.all([h.batch.start(), h.batch.start()]);
    if (action === "continue") {
      expect(h.batch.state()?.phase).toBe("complete");
      expect(h.execute.mock.calls.slice(4).map(([p, op]) => [p.pluginId, op])).toEqual([["studio", "activate"], ["editor", "activate"]]);
    } else {
      expect(h.batch.state()).toMatchObject({ phase: "stopped", canContinue: false });
      expect(h.execute).toHaveBeenCalledTimes(5);
    }
  });

  test("read-only verification of the last pending operation finishes the batch", async () => {
    const h = harness([plugin("disabled", { enabled: false, activated: false, lifecycleState: "disabled" })]);
    const apply = h.execute.getMockImplementation()!;
    h.execute.mockImplementation(async (p, op) => { await apply(p, op); return undefined; });
    await h.batch.start();
    h.batch.recordVerified("disabled", h.current());
    expect(h.batch.state()).toMatchObject({ phase: "complete", canContinue: false });
    expect(h.batch.state()?.items[0]?.status).toBe("Updated · disabled");
    expect(h.execute).toHaveBeenCalledOnce();
  });

  test("resuming a stopped native attempt leaves subsequent plugins paused until Continue updates", async () => {
    const h = harness([plugin("studio"), plugin("editor")]);
    const apply = h.execute.getMockImplementation()!;
    h.execute.mockImplementation(async (entry, operation) => {
      if (entry.pluginId === "studio" && operation === "activate") h.batch.stopPreparation();
      return apply(entry, operation);
    });
    await h.batch.start();
    expect(h.batch.state()).toMatchObject({ phase: "stopped", canContinue: true });
    expect(h.execute).toHaveBeenCalledTimes(5);
    await h.batch.start();
    expect(h.batch.state()?.phase).toBe("complete");
    expect(h.execute.mock.calls.slice(5).map(([p, operation]) => [p.pluginId, operation])).toEqual([["editor", "activate"]]);
  });

  test("resuming from Core requires an explicit reviewed activation without reinstalling", async () => {
    const h = harness([plugin("studio"), plugin("editor")]);
    const apply = h.execute.getMockImplementation()!;
    let paused = false;
    h.execute.mockImplementation(async (entry, operation) => {
      if (!paused && entry.pluginId === "studio" && operation === "activate") {
        paused = true;
        h.batch.preparationInterrupted("studio", "stopped");
        return undefined;
      }
      return apply(entry, operation);
    });
    await h.batch.start();
    expect(h.batch.state()).toMatchObject({ phase: "stopped", canContinue: true, resumePreparation: true });
    expect(h.execute).toHaveBeenCalledTimes(5);
    await h.batch.start();
    expect(h.batch.state()?.phase).toBe("complete");
    expect(h.execute.mock.calls.slice(5).map(([p, op]) => [p.pluginId, op])).toEqual([["studio", "activate"], ["editor", "activate"]]);
  });

  test("a changed approval stops the old batch and requires a fresh review", async () => {
    const h = harness([plugin("studio")]);
    const apply = h.execute.getMockImplementation()!;
    h.execute.mockImplementation(async (entry, operation) => {
      if (operation !== "activate") return apply(entry, operation);
      h.batch.preparationInterrupted(entry.pluginId, "failed", true);
      return undefined;
    });
    await h.batch.start();
    expect(h.batch.state()).toMatchObject({ phase: "stopped", canContinue: false, resumePreparation: false, interruptedPluginId: "studio" });
    await h.batch.start();
    expect(h.execute).toHaveBeenCalledTimes(3);
  });

  test("an inventory that does not prove the interrupted operation cannot advance it", async () => {
    const h = harness([plugin("interrupted")]);
    h.execute.mockResolvedValue(undefined);
    await h.batch.start();
    h.batch.recordVerified("interrupted", h.current());
    expect(h.batch.state()).toMatchObject({ phase: "stopped", canContinue: false });
    await h.batch.start();
    expect(h.execute).toHaveBeenCalledOnce();
  });

  test("respects Stop remaining updates even when the interrupted command verifies later", async () => {
    const h = harness([plugin("first"), plugin("second")]);
    const apply = h.execute.getMockImplementation()!;
    h.execute.mockImplementation(async (entry, operation) => {
      h.batch.close();
      await apply(entry, operation);
      return undefined;
    });
    await h.batch.start();
    h.batch.recordVerified("first", h.current());
    expect(h.batch.state()).toMatchObject({ phase: "stopped", canContinue: false, stopRequested: true });
    await h.batch.start();
    expect(h.execute).toHaveBeenCalledOnce();
  });

  test("inspection retains verified changes without opening setup", async () => {
    const h = harness([plugin("first"), plugin("second")]);
    const apply = h.execute.getMockImplementation()!;
    h.execute.mockImplementation(async (p, op) => p.pluginId === "second" ? undefined : apply(p, op));
    await h.batch.start();
    h.batch.closeForInspection();
    expect(h.batch.state()).toBeUndefined();
    expect(h.onSettled).not.toHaveBeenCalled();
    expect(h.onVerified).toHaveBeenCalledExactlyOnceWith("first");
    h.batch.close();
    expect(h.onSettled).toHaveBeenCalledExactlyOnceWith(["first"]);
  });

  test("waits for the current operation before stopping; cancellation never replays it", async () => {
    const h = harness([plugin("first"), plugin("second")]);
    const apply = h.execute.getMockImplementation()!;
    let finish!: () => void;
    h.execute.mockImplementation(async (p, op) => { await new Promise<void>((resolve) => { finish = resolve; }); return apply(p, op); });
    const running = h.batch.start();
    await vi.waitFor(() => expect(h.execute).toHaveBeenCalledOnce());
    h.batch.close();
    expect(h.batch.state()?.phase).toBe("running");
    expect(h.batch.state()?.stopRequested).toBe(true);
    finish();
    await running;
    expect(h.execute).toHaveBeenCalledOnce();
    expect(h.batch.state()?.phase).toBe("stopped");
    expect(h.batch.state()?.items[1]?.status).toBe("Not started");
  });

  test("uses fresh activation preflight rather than candidate order", async () => {
    const h = harness([plugin("dependent"), plugin("provider")]);
    const apply = h.execute.getMockImplementation()!;
    h.execute.mockImplementation(async (p, op) => {
      await apply(p, op);
      const providerActive = h.current().entries.some((entry) => entry.pluginId === "provider" && entry.activated);
      h.replace(inventory(h.current().entries.map((entry) => entry.pluginId === "dependent"
        ? { ...entry, preflightState: providerActive ? "eligible" : "blocked" } : entry)));
      return h.current();
    });
    await h.batch.start();
    expect(h.execute.mock.calls.filter(([, op]) => op === "activate").map(([p]) => p.pluginId)).toEqual(["provider", "dependent"]);
    expect(h.batch.state()?.phase).toBe("complete");
  });

  test("stops with explicit partial state when activation remains blocked", async () => {
    const h = harness([plugin("blocked", { preflightState: "blocked" })]);
    await h.batch.start();
    expect(h.execute.mock.calls.map(([, op]) => op)).toEqual(["install", "enable"]);
    expect(h.batch.state()?.phase).toBe("stopped");
    expect(h.batch.state()?.message).toContain("activation checks");
  });

  test("does not claim completion when a later restart loses an earlier plugin runtime", async () => {
    const h = harness([plugin("first"), plugin("second")]);
    const apply = h.execute.getMockImplementation()!;
    h.execute.mockImplementation(async (p, operation) => {
      await apply(p, operation);
      if (p.pluginId === "second" && operation === "activate") h.replace(inventory(h.current().entries.map((entry) =>
        entry.pluginId === "first" ? { ...entry, runtimeLoaded: false, runtimeState: "failed_import" } : entry)));
      return h.current();
    });
    await h.batch.start();
    expect(h.batch.state()?.phase).toBe("stopped");
    expect(h.batch.state()?.message).toContain("final runtime state could not be verified");
    expect(h.batch.state()?.items[0]?.status).toBe("Updated · runtime needs attention");
  });

  test("cannot continue after its Shell owner is disposed", async () => {
    const h = harness([plugin("first"), plugin("second")]);
    const apply = h.execute.getMockImplementation()!;
    h.execute.mockImplementation(async (p, op) => { cleanups.at(-1)!(); return apply(p, op); });
    await h.batch.start();
    expect(h.execute).toHaveBeenCalledOnce();
    expect(h.onSettled).not.toHaveBeenCalled();
    expect(h.onVerified).not.toHaveBeenCalled();
  });

  test("defers setup during a pending runtime hold and includes later verified recovery without restarting", async () => {
    let maySettle = false;
    const settled = vi.fn();
    const execute = vi.fn(async () => undefined);
    const current = inventory([plugin("recovering")]);
    const batch = createRoot((dispose) => { cleanups.push(dispose); return createPluginUpdateBatch({
      readInventory: async () => current, execute, onSettled: settled, canSettle: () => maySettle,
    }); });
    batch.review(current);
    await batch.start();
    batch.close();
    batch.recordVerified("recovering", current);
    expect(settled).not.toHaveBeenCalled();
    maySettle = true;
    batch.settle();
    batch.settle();
    expect(settled).toHaveBeenCalledExactlyOnceWith(["recovering"]);
    expect(execute).toHaveBeenCalledOnce();
    expect(batch.state()).toBeUndefined();
  });
});
