import { createSignal, onCleanup } from "solid-js";

import type { PluginLifecycleOperation } from "../../../contracts/plugins/pluginLifecycle";
import type { PluginInventory, PluginLifecycleProjection } from "../../../contracts/plugins/pluginSystem";
import { compareRegistryRelease } from "../plugins/manager/pluginUpdateCheck";
import { pluginRuntimeReconciliationVerified } from "../plugins/manager/pluginRuntimeReconciliation";

export interface PluginUpdateBatchItem {
  readonly plugin: PluginLifecycleProjection;
  readonly status: string;
}

export interface PluginUpdateBatchState {
  readonly phase: "review" | "running" | "complete" | "stopped";
  readonly items: readonly PluginUpdateBatchItem[];
  readonly message?: string;
  readonly stopRequested: boolean;
  readonly interruptedPluginId?: string;
}

export function localPluginUpdates(inventory: PluginInventory | undefined): readonly PluginLifecycleProjection[] {
  if (!inventory || !inventoryUsable(inventory)) return [];
  return inventory.entries.filter((plugin) => plugin.sourceDiscovered && !plugin.sourceOnly
    && plugin.installed === true && plugin.enabled !== null && plugin.lifecycleState !== null
    && (!plugin.activated || plugin.enabled === true)
    && plugin.sourceVersion !== null && plugin.sourceManifestDigest !== null
    && plugin.lifecycleVersion !== null
    && compareRegistryRelease(plugin.lifecycleVersion, plugin.sourceVersion) === "higher"
    && !plugin.preflightBlockers.some((blocker) => blocker.code === "manifest_path_mismatch"));
}

function inventoryUsable(inventory: PluginInventory): boolean {
  return inventory.runtimeStarted && inventory.sourceErrorCount === 0 && inventory.sourceConflictCount === 0
    && inventory.lifecycleError === null && inventory.activationError === null
    && inventory.runtimeLifecycleError === null && inventory.runtimeActivationError === null
    && inventory.runtimeSourceErrorCount === 0 && inventory.runtimeSourceConflictCount === 0;
}

export function restoresPluginActivation(plugin: PluginLifecycleProjection): boolean {
  // Source updates make `activated` false before the batch has even started.
  // Use Core's installed-release history only to plan the reviewed activation command.
  return plugin.enabled === true && (plugin.installedReleaseActivated ?? plugin.activated);
}

function sameReviewedState(left: PluginLifecycleProjection, right: PluginLifecycleProjection): boolean {
  return left.pluginId === right.pluginId && left.sourceDiscovered === right.sourceDiscovered
    && left.sourceOnly === right.sourceOnly && left.sourceVersion === right.sourceVersion
    && left.sourceManifestDigest === right.sourceManifestDigest
    && left.installed === right.installed && left.lifecycleVersion === right.lifecycleVersion
    && left.lifecycleState === right.lifecycleState && left.enabled === right.enabled
    && left.activated === right.activated
    && left.installedReleaseActivated === right.installedReleaseActivated;
}

export function createPluginUpdateBatch(options: {
  readonly readInventory: () => Promise<PluginInventory | undefined>;
  readonly execute: (plugin: PluginLifecycleProjection, operation: PluginLifecycleOperation) => Promise<PluginInventory | undefined>;
  readonly onSettled: (pluginIds: readonly string[]) => void;
  readonly onVerified?: (pluginId: string) => void;
  readonly canSettle?: () => boolean;
}) {
  const [state, setState] = createSignal<PluginUpdateBatchState>();
  let cancelled = false;
  let disposed = false;
  let changed = new Set<string>();
  onCleanup(() => { disposed = true; cancelled = true; });

  function review(inventory: PluginInventory | undefined): void {
    if (state()?.phase === "running") return;
    const candidates = localPluginUpdates(inventory);
    if (candidates.length === 0) return;
    cancelled = false;
    setState({ phase: "review", stopRequested: false, items: candidates.map((plugin) => ({ plugin, status: "Not started" })) });
  }

  function close(): void {
    if (state()?.phase === "running") {
      cancelled = true;
      setState((current) => current && { ...current, stopRequested: true,
        message: "Stopping after the current operation is verified. Completed changes will remain applied." });
      return;
    }
    setState(undefined);
    settle();
  }

  function settle(): void {
    if (disposed || state() || options.canSettle?.() === false) return;
    const ids = [...changed];
    changed.clear();
    if (ids.length > 0) options.onSettled(ids);
  }

  function closeForInspection(): void {
    if (state()?.phase === "running") return;
    setState(undefined);
    // Keep verified changes remembered without navigating away from inspection.
  }

  function recordVerified(pluginId: string): void {
    changed.add(pluginId);
    if (!disposed) setState((current) => current?.phase === "stopped" && current.interruptedPluginId === pluginId
      ? { ...current, interruptedPluginId: undefined,
        message: "The interrupted operation was verified. Remaining updates are still stopped; no command was repeated.",
        items: current.items.map((item) => item.plugin.pluginId === pluginId
          ? { ...item, status: "Operation verified · review remaining steps" } : item) }
      : current);
    if (!disposed) options.onVerified?.(pluginId);
    // Recovery verifies only the interrupted command. It never restarts this batch.
    settle();
  }

  async function start(): Promise<void> {
    const review = state();
    if (!review || review.phase !== "review") return;
    setState({ ...review, phase: "running" });
    const expected = new Map(review.items.map(({ plugin }) => [plugin.pluginId, plugin]));
    const originals = review.items.map(({ plugin }) => plugin);
    let currentPluginId: string | undefined;
    const updateItem = (pluginId: string, status: string) => setState((current) => current && {
      ...current, items: current.items.map((item) => item.plugin.pluginId === pluginId ? { ...item, status } : item),
    });
    function validate(inventory: PluginInventory | undefined, changedId?: string): PluginInventory {
      if (!inventory || !inventoryUsable(inventory)) throw new Error("Current plugin state could not be verified. Refresh plugins before reviewing another update batch.");
      for (const [id, previous] of expected) {
        if (id === changedId) continue;
        const next = inventory.entries.find((entry) => entry.pluginId === id);
        if (!next || !sameReviewedState(previous, next)) throw new Error("A reviewed plugin release or its saved state changed. Remaining updates were stopped; review the current releases again.");
      }
      return inventory;
    }
    async function read(): Promise<PluginInventory> {
      if (cancelled || disposed) throw new Error("Updates stopped. Completed changes remain applied; no remaining command was sent.");
      const inventory = validate(await options.readInventory());
      if (cancelled || disposed) throw new Error("Updates stopped. Completed changes remain applied; no remaining command was sent.");
      return inventory;
    }
    async function apply(pluginId: string, operation: PluginLifecycleOperation, inventory: PluginInventory): Promise<void> {
      currentPluginId = pluginId;
      const plugin = inventory.entries.find((entry) => entry.pluginId === pluginId)!;
      updateItem(pluginId, operation === "install" ? "Installing reviewed release…" : operation === "enable" ? "Restoring enabled state…" : "Restoring activation…");
      const result = await options.execute(plugin, operation);
      if (!result) throw new Error("The last operation could not be verified. Remaining updates were stopped. Inspect the plugin status before making another change; no command was retried.");
      changed.add(pluginId);
      if (!disposed) options.onVerified?.(pluginId);
      const refreshed = validate(result, pluginId);
      const next = refreshed.entries.find((entry) => entry.pluginId === pluginId);
      if (!next || next.sourceVersion !== plugin.sourceVersion || next.sourceManifestDigest !== plugin.sourceManifestDigest) {
        throw new Error("The reviewed release changed during the update. Remaining updates were stopped.");
      }
      expected.set(pluginId, next);
      const original = originals.find((item) => item.pluginId === pluginId)!;
      updateItem(pluginId, operation === "activate" ? "Updated · active" : operation === "enable"
        ? restoresPluginActivation(original) ? "Updated · activation pending" : "Updated · enabled"
        : original.enabled ? "Updated · enabling pending" : "Updated · disabled");
      currentPluginId = undefined;
    }
    try {
      for (const plugin of originals) await apply(plugin.pluginId, "install", await read());
      for (const plugin of originals.filter((item) => item.enabled)) await apply(plugin.pluginId, "enable", await read());
      const activate = new Set(originals.filter(restoresPluginActivation).map((item) => item.pluginId));
      while (activate.size > 0) {
        const inventory = await read();
        const eligible = inventory.entries.find((entry) => activate.has(entry.pluginId) && entry.preflightState === "eligible");
        if (!eligible) throw new Error("Updated plugins could not pass activation checks. Review their prerequisites before activating them; completed changes remain applied.");
        await apply(eligible.pluginId, "activate", inventory);
        activate.delete(eligible.pluginId);
      }
      const finalInventory = await read();
      for (const plugin of originals) {
        const operation = restoresPluginActivation(plugin) ? "activate" : plugin.enabled ? "enable" : "install";
        if (!pluginRuntimeReconciliationVerified(finalInventory, expected.get(plugin.pluginId)!, operation, undefined)) {
          updateItem(plugin.pluginId, "Updated · runtime needs attention");
          throw new Error("An updated plugin's final runtime state could not be verified. Inspect plugin status before finishing setup.");
        }
      }
      if (cancelled || disposed) throw new Error("Updates stopped. Completed changes remain applied; no remaining command was sent.");
      setState((current) => current && { ...current, phase: "complete", message: "All reviewed updates are verified. Previously enabled and active states have been restored." });
    } catch (error) {
      if (currentPluginId) updateItem(currentPluginId, "Stopped · inspect current state");
      if (!disposed) setState((current) => current && { ...current, phase: "stopped",
        interruptedPluginId: currentPluginId,
        message: error instanceof Error ? error.message : "Updates stopped because the current state could not be verified." });
    }
  }
  return { state, review, start, close, closeForInspection, settle, recordVerified, running: () => state()?.phase === "running" };
}
