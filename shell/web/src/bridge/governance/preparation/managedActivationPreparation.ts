import type { PluginInventory, PluginInventoryOperations } from "../../../contracts/plugins/pluginSystem";
import { newPreparationToken, type RecordPreparationFailure, type RecordPreparationMonitor, type RecordPreparationReceipt, type RecordPreparationStatus } from "../../../contracts/plugins/recordPreparation";
import { createRecordPreparationMonitor } from "./recordPreparationMonitor";
import { startRequestDeadline } from "../../transport/apiClient";
import { managedRuntimeInventoryHealthy, managedRuntimeSubjectVerified, type ManagedRuntimeVerificationSubject } from "../authority/managedRuntimeVerification";

/** Only a matching owner receipt plus fresh inventory can release an inactive activation hold. */
export async function verifiedInterruptedPreparation(
  monitor: RecordPreparationMonitor, subject: ManagedRuntimeVerificationSubject,
  inventory: PluginInventoryOperations, generation: string,
): Promise<{ phase: "stopped" | "failed"; reason?: RecordPreparationFailure } | false | undefined> {
  if (subject.operation !== "activate" || subject.sourceVersion !== subject.lifecycleVersion) return;
  const status = await monitor.read().catch(() => undefined);
  if (!status) return;
  const { phase, reason } = status;
  if ((phase !== "stopped" && phase !== "failed") || status.resumeId !== null) return;
  const controller = new AbortController();
  const clear = startRequestDeadline(controller, 8_000);
  try {
    const view = await inventory.inspectPluginInventory({ signal: controller.signal });
    if (interruptedPreparationMatches(view, subject, generation, status)) return { phase, reason };
    // A terminal failure cannot be reclassified as successful by unrelated later inventory.
    return false;
  } finally {
    clear();
  }
}

export function interruptedPreparationMatches(view: PluginInventory, subject: ManagedRuntimeVerificationSubject,
  generation: string, status: RecordPreparationStatus): boolean {
  if (subject.operation !== "activate" || subject.lifecycleVersion !== subject.sourceVersion || view.runtimeGenerationId !== generation
    || status.resumeId !== null || status.attemptId !== null || (status.phase !== "failed" && status.phase !== "stopped")) return false;
  const plugin = view.entries.find((item) => item.pluginId === subject.pluginId);
  if (status.phase === "failed" && status.reason === "approval_changed") {
    // A definitive owner failure retires only the old request. An edited or removed release requires a new review.
    if (!managedRuntimeInventoryHealthy(view) || view.activatedRuntimeIdentityOmittedCount !== 0
      || view.activatedRuntimeIdentities.some((item) => item.pluginId === subject.pluginId)
      || view.entries.filter((item) => item.pluginId === subject.pluginId).length > 1
      || view.entries.filter((item) => item.installed === true).length !== view.lifecycleRecordCount
      || view.entries.filter((item) => item.sourceDiscovered).length !== view.sourceDiscoveredCount) return false;
    if (!plugin) return true;
    const validSource = plugin.sourceDiscovered
      ? plugin.sourceVersion !== null && plugin.sourceManifestDigest !== null
      : plugin.sourceVersion === null && plugin.sourceManifestDigest === null;
    const unmounted = plugin.runtimeState === "skipped_not_activated"
      || (plugin.runtimeState === null && (plugin.installed === false || !plugin.sourceDiscovered));
    if (!validSource || !unmounted || plugin.activated || plugin.runtimeLoaded || plugin.runtimeReconciliationRequired !== false) return false;
    if (plugin.installed === false) return plugin.lifecycleVersion === null && plugin.lifecycleState === null && plugin.enabled === false;
    if (plugin.installed !== true || plugin.lifecycleVersion === null) return false;
    return plugin.enabled === true ? plugin.lifecycleState === "enabled"
      : plugin.enabled === false && (plugin.lifecycleState === "installed" || plugin.lifecycleState === "disabled");
  }
  return plugin?.activated === false && !plugin.runtimeLoaded && plugin.runtimeReconciliationRequired === false
    && managedRuntimeSubjectVerified(view, { ...subject, operation: "enable" }, undefined);
}

export class ManagedActivationPreparation {
  readonly token = newPreparationToken();
  monitor = createRecordPreparationMonitor({ monitorToken: this.token });
  confirmed = false;
  available?: RecordPreparationMonitor;
  private previousAttempt?: string;
  private stopReported = false;

  constructor(readonly subject: ManagedRuntimeVerificationSubject, private readonly announce: (monitor?: RecordPreparationMonitor) => void,
    private readonly onStop?: () => void) {}

  private pauseBatch(): void {
    if (this.stopReported) return;
    this.stopReported = true;
    try { this.onStop?.(); } catch { /* A disposable view cannot prevent an explicit stop. */ }
  }

  private observe(status: RecordPreparationStatus): RecordPreparationStatus {
    if (status.stopRequested || status.phase === "stopped" || status.phase === "failed"
      || (this.previousAttempt && status.attemptId && this.previousAttempt !== status.attemptId)) this.pauseBatch();
    if (status.attemptId) this.previousAttempt = status.attemptId;
    return status;
  }

  private reportAvailable(): void {
    const monitor = this.monitor;
    this.available = {
      read: async () => this.observe(await monitor.read()),
      stop: (attemptId) => { this.pauseBatch(); return monitor.stop(attemptId); },
      resume: (resumeId) => monitor.resume(resumeId),
    };
    this.announce(this.available);
  }

  accept(receipt?: RecordPreparationReceipt): void {
    if (receipt) this.monitor = createRecordPreparationMonitor(receipt);
    this.confirmed = true;
    if (receipt) this.reportAvailable();
    else this.announce();
  }
  async check(): Promise<boolean> {
    const status = this.observe(await this.monitor.read());
    if (!this.confirmed) {
      this.confirmed = true;
      this.reportAvailable();
    }
    return status.phase === "checking" || status.phase === "preparing" || status.phase === "activating" || status.resumeId !== null;
  }
}
