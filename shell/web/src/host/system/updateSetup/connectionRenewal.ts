import { ConnectionMutationError, type ConnectionOperations, type ConnectionRecord } from "../../../contracts/connections/connections";
import type { ActivatedPluginConnectionType, ActivatedSettingsCatalog } from "../../../contracts/plugins/pluginSystem";
import { UpdatePermissionAuthorizationError, type UpdatePermissionEntry } from "../../../contracts/plugins/updateSetup";
import { jsonObject, schemaValuesIssue } from "../../ui/SchemaFields";

export interface ConnectionRenewalServices {
  connections: Pick<ConnectionOperations, "listConnections" | "updateConnection">;
  catalog(options: { signal: AbortSignal }): Promise<ActivatedSettingsCatalog>;
}
export interface ConnectionRenewal { saved: ConnectionRecord; definition: ActivatedPluginConnectionType }

export async function inspectConnectionRenewals(entries: readonly UpdatePermissionEntry[], services: ConnectionRenewalServices, signal: AbortSignal) {
  const plans = new Map<string, ConnectionRenewal>();
  const changed = entries.filter(row => row.ownerKind === "connection" && row.state === "needs_attention" && row.reasonCode === "connection_definition_changed");
  if (!changed.length) return plans;
  const [records, catalog] = await Promise.all([services.connections.listConnections({ signal }), services.catalog({ signal })]);
  if (catalog.activationError || catalog.lifecycleError) return plans;
  for (const row of changed) {
    const saved = records.connections.find(record => record.connectionId === row.target.connectionId && record.status === "active" &&
      record.declaringPluginId === row.target.pluginId && record.connectionTypeId === row.target.connectionTypeId && record.displayName === row.displayName);
    if (!saved) continue;
    const definition = catalog.connectionTypes.find(type => type.pluginId === saved.declaringPluginId && type.connectionTypeId === saved.connectionTypeId);
    if (!definition || saved.connectionTypeDigest === definition.digest || !jsonObject(definition.settingsSchema) ||
      schemaValuesIssue(definition.settingsSchema, saved.settings)) continue;
    const properties = definition.settingsSchema.properties;
    if (definition.settingsSchema.additionalProperties === false && Object.keys(saved.settings).some(name => !jsonObject(properties) || !Object.hasOwn(properties, name))) continue;
    if (definition.secretRequirements.some(secret => secret.required && !Object.hasOwn(saved.secretRefs, secret.name)) ||
      Object.keys(saved.secretRefs).some(name => !definition.secretRequirements.some(secret => secret.name === name))) continue;
    plans.set(row.ownerKey, { saved, definition });
  }
  return plans;
}

export async function applyConnectionRenewal(plan: ConnectionRenewal, services: ConnectionRenewalServices, signal: AbortSignal) {
  const { saved, definition } = plan;
  try {
    const result = await services.connections.updateConnection({ connectionId: saved.connectionId, displayName: saved.displayName,
      settings: saved.settings, secretRefs: saved.secretRefs, signal,
      definitionReview: { savedDigest: saved.connectionTypeDigest, currentDigest: definition.digest, updatedAt: saved.updatedAt } });
    if (result.connectionId !== saved.connectionId || result.status !== "active" || result.declaringPluginId !== saved.declaringPluginId ||
      result.connectionTypeId !== saved.connectionTypeId || result.connectionTypeDigest !== definition.digest) throw new UpdatePermissionAuthorizationError("unknown");
  } catch (error) {
    throw new UpdatePermissionAuthorizationError(error instanceof ConnectionMutationError && error.outcome === "refused" ? "rejected" : "unknown");
  }
}
