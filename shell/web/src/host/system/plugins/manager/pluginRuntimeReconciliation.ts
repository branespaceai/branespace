import type {
  PluginLifecycleMutationResult,
  PluginLifecycleOperation,
} from "../../../../contracts/plugins/pluginLifecycle";
import type {
  PluginInventory,
  PluginLifecycleProjection,
} from "../../../../contracts/plugins/pluginSystem";
import {
  managedRuntimeSubjectVerified,
  managedRuntimeVerificationSubject,
} from "../../../../bridge/governance/authority/managedRuntimeVerification";

export function pluginRuntimeReconciliationVerified(
  inventory: PluginInventory | undefined,
  requestedPlugin: PluginLifecycleProjection,
  operation: PluginLifecycleOperation,
  result: PluginLifecycleMutationResult | undefined,
): boolean {
  return managedRuntimeSubjectVerified(
    inventory,
    managedRuntimeVerificationSubject(requestedPlugin, operation),
    result,
  );
}

export function pluginRuntimeInventoryMatchesCandidate(
  inventory: PluginInventory,
  runtimeGenerationId: string,
  requestedPlugin: PluginLifecycleProjection,
  operation: PluginLifecycleOperation,
  result: PluginLifecycleMutationResult | undefined,
): boolean {
  return (
    inventory.runtimeGenerationId === runtimeGenerationId &&
    pluginRuntimeReconciliationVerified(
      inventory,
      requestedPlugin,
      operation,
      result,
    )
  );
}
