import { createSignal, onCleanup } from "solid-js";

import type { PluginLifecycleOperation } from "../../../contracts/plugins/pluginLifecycle";
import type { PluginInventory, PluginLifecycleProjection } from "../../../contracts/plugins/pluginSystem";
import { compareRegistryRelease } from "../plugins/manager/pluginUpdateCheck";
import { pluginRuntimeReconciliationVerified } from "../plugins/manager/pluginRuntimeReconciliation";

export interface PluginUpdateBatchItem {
  readonly plugin: PluginLifecycleProjection;
  readonly status: string;
}

type UpdateOperation = Extract<PluginLifecycleOperation, "install" | "enable" | "activate">;

interface ReviewedUpdate {
  readonly original: PluginLifecycleProjection;
  current: PluginLifecycleProjection;
  completed?: UpdateOperation;
}

export interface PluginUpdateBatchState {
  readonly phase: "review" | "running" | "complete" | "stopped";
  readonly items: readonly PluginUpdateBatchItem[];
  readonly message?: string;
  readonly stopRequested: boolean;
  readonly interruptedPluginId?: string;
  readonly canContinue?: boolean;
  readonly resumePreparation?: boolean;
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
  let pauseAfterPreparation = false;
  let disposed = false;
  const changed = new Set<string>();
  const plan = new Map<string, ReviewedUpdate>();
  let pending: { plugin: PluginLifecycleProjection; operation: UpdateOperation } | undefined;
  onCleanup(() => { disposed = true; cancelled = true; });

  function review(inventory: PluginInventory | undefined): void {
    if (state()?.phase === "running") return;
    const candidates = localPluginUpdates(inventory);
    if (candidates.length === 0) return;
    cancelled = false;
    pauseAfterPreparation = false;
    pending = undefined;
    plan.clear();
    for (const plugin of candidates) plan.set(plugin.pluginId, { original: plugin, current: plugin });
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

  function announceVerified(pluginId: string): void {
    changed.add(pluginId);
    if (!disposed) options.onVerified?.(pluginId);
  }

  function updateItem(pluginId: string, status: string): void {
    setState((current) => current && {
      ...current, items: current.items.map((item) => item.plugin.pluginId === pluginId ? { ...item, status } : item),
    });
  }

  function validate(inventory: PluginInventory | undefined, changedId?: string): PluginInventory {
    if (!inventory || !inventoryUsable(inventory)) throw new Error("Current plugin state could not be verified. Refresh plugins before reviewing another update batch.");
    for (const [id, update] of plan) {
      if (id === changedId) continue;
      const next = inventory.entries.find((entry) => entry.pluginId === id);
      if (!next || !sameReviewedState(update.current, next)) throw new Error("A reviewed plugin release or its saved state changed. Remaining updates were stopped; review the current releases again.");
    }
    return inventory;
  }

  function finalOperation(plugin: PluginLifecycleProjection): UpdateOperation {
    return restoresPluginActivation(plugin) ? "activate" : plugin.enabled ? "enable" : "install";
  }

  function accept(inventory: PluginInventory, plugin: PluginLifecycleProjection, operation: UpdateOperation): void {
    validate(inventory, plugin.pluginId);
    const update = plan.get(plugin.pluginId);
    const next = inventory.entries.find((entry) => entry.pluginId === plugin.pluginId);
    if (!update || !next || !pluginRuntimeReconciliationVerified(inventory, plugin, operation, undefined)) {
      throw new Error("The reviewed plugin release or runtime state changed during the update. Review its current state.");
    }
    update.current = next;
    update.completed = operation;
    const original = update.original;
    updateItem(plugin.pluginId, operation === "activate" ? "Updated · active" : operation === "enable"
      ? restoresPluginActivation(original) ? "Updated · activation pending" : "Updated · enabled"
      : original.enabled ? "Updated · enabling pending" : "Updated · disabled");
    pending = undefined;
  }

  function finish(inventory: PluginInventory): void {
    for (const { current, original } of plan.values()) {
      if (!pluginRuntimeReconciliationVerified(inventory, current, finalOperation(original), undefined)) {
        updateItem(original.pluginId, "Updated · runtime needs attention");
        throw new Error("An updated plugin's final runtime state could not be verified. Inspect plugin status before finishing setup.");
      }
    }
    setState((current) => current && { ...current, phase: "complete", canContinue: false, interruptedPluginId: undefined,
      message: "All reviewed updates are verified. Previously enabled and active states have been restored." });
  }

  function recordVerified(pluginId: string, inventory: PluginInventory): void {
    announceVerified(pluginId);
    const current = state();
    if (!disposed && current?.phase === "stopped" && current.interruptedPluginId === pluginId && pending?.plugin.pluginId === pluginId) {
      try {
        accept(inventory, pending.plugin, pending.operation);
        if ([...plan.values()].every((item) => item.completed === finalOperation(item.original))) {
          finish(inventory);
        } else {
          setState((row) => row && { ...row, interruptedPluginId: undefined, canContinue: !cancelled,
            message: cancelled ? "Updates stopped. Completed changes remain applied."
              : "The interrupted update is verified. Continue to finish the remaining updates." });
        }
      } catch (error) {
        stop(error);
      }
    }
    settle();
  }

  function stop(error: unknown): void {
    if (disposed) return;
    const interruptedPluginId = pending?.plugin.pluginId;
    if (interruptedPluginId) updateItem(interruptedPluginId, "Stopped · inspect current state");
    setState((current) => current && { ...current, phase: "stopped", interruptedPluginId, canContinue: false,
      message: error instanceof Error ? error.message : "Updates stopped because the current state could not be verified." });
  }

  async function start(): Promise<void> {
    const review = state();
    if (disposed || !review || (review.phase !== "review" && !(review.phase === "stopped" && review.canContinue))) return;
    cancelled = false;
    setState({ ...review, phase: "running", stopRequested: false, message: undefined, canContinue: false, resumePreparation: false, interruptedPluginId: undefined });
    async function read(): Promise<PluginInventory> {
      if (cancelled || disposed) throw new Error("Updates stopped. Completed changes remain applied; no remaining command was sent.");
      const inventory = validate(await options.readInventory());
      if (cancelled || disposed) throw new Error("Updates stopped. Completed changes remain applied; no remaining command was sent.");
      return inventory;
    }
    async function apply(pluginId: string, operation: UpdateOperation, inventory: PluginInventory): Promise<void> {
      const plugin = inventory.entries.find((entry) => entry.pluginId === pluginId)!;
      pending = { plugin, operation };
      updateItem(pluginId, operation === "install" ? "Installing reviewed release…" : operation === "enable" ? "Restoring enabled state…" : "Restoring activation…");
      const result = await options.execute(plugin, operation);
      if (state()?.resumePreparation) return;
      if (!result) throw new Error("The last operation could not be verified. Remaining updates were stopped. Inspect the plugin status before making another change; no command was retried.");
      announceVerified(pluginId);
      accept(result, plugin, operation);
      if (pauseAfterPreparation && operation === "activate") {
        pauseAfterPreparation = false;
        if ([...plan.values()].every((item) => item.completed === finalOperation(item.original))) finish(result);
        else setState((current) => current && { ...current, phase: "stopped", canContinue: true,
          message: "The plugin is active. Continue when you’re ready to update the remaining plugins." });
      }
    }
    try {
      for (const [id, item] of plan) {
        if (!item.completed) await apply(id, "install", await read());
      }
      for (const [id, item] of plan) {
        if (item.original.enabled && item.completed === "install") await apply(id, "enable", await read());
      }
      const activate = new Set([...plan.values()]
        .filter((item) => restoresPluginActivation(item.original) && item.completed !== "activate")
        .map((item) => item.original.pluginId));
      while (activate.size > 0) {
        const inventory = await read();
        const eligible = inventory.entries.find((entry) => activate.has(entry.pluginId) && entry.preflightState === "eligible");
        if (!eligible) throw new Error("Updated plugins could not pass activation checks. Review their prerequisites before activating them; completed changes remain applied.");
        await apply(eligible.pluginId, "activate", inventory);
        if (state()?.phase !== "running") return;
        activate.delete(eligible.pluginId);
      }
      finish(await read());
    } catch (error) {
      if (state()?.phase === "running") stop(error);
    }
  }
  function preparing(pluginId: string): void {
    if (state()?.phase === "running" && pending?.plugin.pluginId === pluginId) updateItem(pluginId, "Preparing database · waiting for Core to reconnect…");
  }
  function preparationInterrupted(pluginId: string, phase: "stopped" | "failed", reviewChanged = false): void {
    if (pending?.plugin.pluginId !== pluginId || pending.operation !== "activate") return;
    pending = undefined;
    pauseAfterPreparation = false;
    updateItem(pluginId, phase === "stopped" ? "Activation stopped" : "Database preparation needs attention");
    setState((current) => current && { ...current, phase: "stopped", interruptedPluginId: pluginId, resumePreparation: !reviewChanged,
      canContinue: !reviewChanged, message: reviewChanged ? "The plugin or selected database changed. Review the current release before updating."
        : "The release is installed and enabled. Resume to finish preparing and activating it." });
  }
  return { state, review, start, close, closeForInspection, settle, recordVerified, preparing, preparationInterrupted,
    stopPreparation: () => { pauseAfterPreparation = true; close(); },
    running: () => state()?.phase === "running" };
}
