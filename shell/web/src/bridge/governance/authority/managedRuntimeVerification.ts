import type {
  PluginLifecycleMutationResult,
  PluginLifecycleOperation,
} from "../../../contracts/plugins/pluginLifecycle";
import type {
  PluginInventory,
  PluginLifecycleProjection,
} from "../../../contracts/plugins/pluginSystem";

export interface ManagedRuntimeVerificationSubject {
  readonly operation: PluginLifecycleOperation;
  readonly pluginId: string;
  readonly sourceDiscovered: boolean;
  readonly sourceVersion: string | null;
  readonly sourceManifestDigest: string | null;
  readonly installed: boolean | null;
  readonly lifecycleVersion: string | null;
  readonly lifecycleState: string | null;
  readonly enabled: boolean | null;
  readonly activated: boolean;
}

export function managedRuntimeVerificationSubject(
  plugin: PluginLifecycleProjection,
  operation: PluginLifecycleOperation,
): ManagedRuntimeVerificationSubject {
  return Object.freeze({
    operation,
    pluginId: plugin.pluginId,
    sourceDiscovered: plugin.sourceDiscovered,
    sourceVersion: plugin.sourceVersion,
    sourceManifestDigest: plugin.sourceManifestDigest,
    installed: plugin.installed,
    lifecycleVersion: plugin.lifecycleVersion,
    lifecycleState: plugin.lifecycleState,
    enabled: plugin.enabled,
    activated: plugin.activated,
  });
}

export function managedRuntimeInventoryHealthy(inventory: PluginInventory | undefined): inventory is PluginInventory {
  return inventory?.runtimeStarted === true && inventory.sourceErrorCount === 0 && inventory.sourceConflictCount === 0
    && inventory.lifecycleError === null && inventory.activationError === null && inventory.runtimeSourceErrorCount === 0
    && inventory.runtimeSourceConflictCount === 0 && inventory.runtimeLifecycleError === null && inventory.runtimeActivationError === null;
}

export function managedRuntimeSubjectVerified(
  inventory: PluginInventory | undefined,
  requestedPlugin: ManagedRuntimeVerificationSubject,
  result: PluginLifecycleMutationResult | undefined,
): boolean {
  if (!managedRuntimeInventoryHealthy(inventory)) return false;
  const plugin = inventory.entries.find(
    (entry) => entry.pluginId === requestedPlugin.pluginId,
  );
  if (requestedPlugin.operation === "uninstall") {
    if (
      !submittedSourceIdentityIsEligible(requestedPlugin) || requestedPlugin.installed !== true ||
      requestedPlugin.lifecycleVersion === null ||
      (result && (result.operation !== "uninstall" || result.pluginId !== requestedPlugin.pluginId ||
        result.version !== requestedPlugin.lifecycleVersion || result.state !== null)) ||
      inventory.activatedRuntimeIdentityOmittedCount !== 0 ||
      inventory.activatedRuntimeIdentities.some(identity => identity.pluginId === requestedPlugin.pluginId) ||
      inventory.entries.filter(entry => entry.installed === true).length !== inventory.lifecycleRecordCount ||
      inventory.entries.filter(entry => entry.sourceDiscovered).length !== inventory.sourceDiscoveredCount
    ) return false;
    if (!requestedPlugin.sourceDiscovered) return plugin === undefined;
    return plugin?.installed === false && plugin.lifecycleState === null && plugin.lifecycleVersion === null &&
      plugin.sourceDiscovered && plugin.sourceVersion === requestedPlugin.sourceVersion &&
      plugin.sourceManifestDigest === requestedPlugin.sourceManifestDigest &&
      plugin.enabled === false && !plugin.activated && !plugin.runtimeLoaded &&
      (plugin.runtimeState === null || plugin.runtimeState === "skipped_not_activated");
  }
  if (
    plugin?.installed !== true ||
    !submittedSourceIdentityIsEligible(requestedPlugin) ||
    plugin.sourceDiscovered !== requestedPlugin.sourceDiscovered ||
    plugin.sourceVersion !== requestedPlugin.sourceVersion ||
    plugin.sourceManifestDigest !== requestedPlugin.sourceManifestDigest
  ) {
    return false;
  }
  if (
    plugin.runtimeReconciliationRequired !== false &&
    (requestedPlugin.operation === "activate" ||
      (requestedPlugin.operation === "enable" && plugin.activated))
  ) {
    return false;
  }
  const runtimeIdentities = inventory.activatedRuntimeIdentities.filter(
    (identity) => identity.pluginId === requestedPlugin.pluginId,
  );
  const expectedVersion =
    result?.version ??
    (requestedPlugin.operation === "enable" ||
    requestedPlugin.operation === "disable"
      ? requestedPlugin.lifecycleVersion
      : requestedPlugin.sourceVersion);
  if (expectedVersion === null || plugin.lifecycleVersion !== expectedVersion) {
    return false;
  }

  switch (requestedPlugin.operation) {
    case "disable":
      return (
        plugin.lifecycleState === (result?.state ?? "disabled") &&
        plugin.enabled === false &&
        !plugin.activated &&
        !plugin.runtimeLoaded &&
        runtimeAbsenceStateIsCoherent(plugin, requestedPlugin) &&
        inventory.activatedRuntimeIdentityOmittedCount === 0 &&
        runtimeIdentities.length === 0
      );
    case "enable":
      if (
        plugin.lifecycleState !== (result?.state ?? "enabled") ||
        plugin.enabled !== true
      ) {
        return false;
      }
      if (!plugin.activated) {
        return (
          !plugin.runtimeLoaded &&
          runtimeAbsenceStateIsCoherent(plugin, requestedPlugin) &&
          inventory.activatedRuntimeIdentityOmittedCount === 0 &&
          runtimeIdentities.length === 0
        );
      }
      return activatedRuntimeIdentityIsReady(
        plugin,
        runtimeIdentities,
        requestedPlugin.sourceManifestDigest,
        runtimeIdentities[0]?.runtimeArtifactRevision ?? null,
      );
    case "activate":
      return activatedRuntimeIdentityIsReady(
        plugin,
        runtimeIdentities,
        result?.manifestDigest ?? requestedPlugin.sourceManifestDigest,
        result === undefined
          ? (runtimeIdentities[0]?.runtimeArtifactRevision ?? null)
          : result.runtimeArtifactRevision,
      );
    case "install":
      return (
        plugin.sourceDiscovered &&
        plugin.sourceVersion === expectedVersion &&
        plugin.sourceManifestDigest === requestedPlugin.sourceManifestDigest &&
        plugin.lifecycleState === (result?.state ?? "installed") &&
        plugin.enabled === false &&
        !plugin.activated &&
        !plugin.runtimeLoaded &&
        plugin.runtimeState === "skipped_not_activated" &&
        inventory.activatedRuntimeIdentityOmittedCount === 0 &&
        runtimeIdentities.length === 0
      );
  }
}

function submittedSourceIdentityIsEligible(
  subject: ManagedRuntimeVerificationSubject,
): boolean {
  if (subject.sourceDiscovered) {
    return (
      subject.sourceVersion !== null &&
      subject.sourceManifestDigest !== null
    );
  }
  return (
    (subject.operation === "enable" || subject.operation === "disable" || subject.operation === "uninstall") &&
    subject.installed === true &&
    subject.sourceVersion === null &&
    subject.sourceManifestDigest === null
  );
}

function runtimeAbsenceStateIsCoherent(
  plugin: PluginLifecycleProjection,
  requestedPlugin: ManagedRuntimeVerificationSubject,
): boolean {
  return (
    plugin.runtimeState === "skipped_not_activated" ||
    (!requestedPlugin.sourceDiscovered && plugin.runtimeState === null)
  );
}

function activatedRuntimeIdentityIsReady(
  plugin: PluginLifecycleProjection,
  runtimeIdentities: PluginInventory["activatedRuntimeIdentities"],
  expectedManifestDigest: string | null,
  expectedRuntimeArtifactRevision: string | null,
): boolean {
  if (
    expectedManifestDigest === null ||
    runtimeIdentities.length !== 1 ||
    runtimeIdentities[0]?.manifestDigest !== expectedManifestDigest ||
    runtimeIdentities[0]?.runtimeArtifactRevision !==
      expectedRuntimeArtifactRevision ||
    !plugin.sourceDiscovered ||
    plugin.sourceManifestDigest !== expectedManifestDigest ||
    !plugin.activated ||
    plugin.enabled !== true ||
    plugin.lifecycleState !== "enabled"
  ) {
    return false;
  }
  return (
    (expectedRuntimeArtifactRevision !== null &&
      plugin.runtimeLoaded &&
      plugin.runtimeState === "loaded") ||
    (!plugin.runtimeLoaded &&
      plugin.runtimeState === "skipped_no_runtime_entrypoint")
  );
}
