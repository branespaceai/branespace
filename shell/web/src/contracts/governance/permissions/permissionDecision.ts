import {
  requireBoolean,
  requireNullableBoolean,
  requireNullableString,
  requireNumber,
  requireRecord,
  requireString,
} from "./permissionValues";

export interface PermissionDecisionResponse {
  appHome: string;
  databaseError: string | null;
  runtimeLifecycleError: string | null;
  runtimeActivationError: string | null;
  runtimeFailedImportCount: number;
  runtimeFailedEntrypointCount: number;
  runtimeFailedProviderValidationCount: number;
  sourceErrorCount: number;
  sourceConflictCount: number;
  callerPluginId: string;
  capabilityName: string;
  decisionAvailable: boolean;
  allowed: boolean | null;
  reason: string | null;
  providerStatus: string;
  providerCount: number;
  providerId: string | null;
  providerPluginId: string | null;
  riskClass: string | null;
  callerActive: boolean;
  callerDeclaresCapability: boolean;
}

export function parsePermissionDecisionResponse(
  payload: unknown,
): PermissionDecisionResponse {
  const record = requireRecord(payload, "permission decision response");
  return {
    appHome: requireString(record.app_home, "app_home"),
    databaseError: requireNullableString(record.database_error, "database_error"),
    runtimeLifecycleError: requireNullableString(
      record.runtime_lifecycle_error,
      "runtime_lifecycle_error",
    ),
    runtimeActivationError: requireNullableString(
      record.runtime_activation_error,
      "runtime_activation_error",
    ),
    runtimeFailedImportCount: requireNumber(
      record.runtime_failed_import_count,
      "runtime_failed_import_count",
    ),
    runtimeFailedEntrypointCount: requireNumber(
      record.runtime_failed_entrypoint_count,
      "runtime_failed_entrypoint_count",
    ),
    runtimeFailedProviderValidationCount: requireNumber(
      record.runtime_failed_provider_validation_count,
      "runtime_failed_provider_validation_count",
    ),
    sourceErrorCount: requireNumber(record.source_error_count, "source_error_count"),
    sourceConflictCount: requireNumber(record.source_conflict_count, "source_conflict_count"),
    callerPluginId: requireString(
      record.caller_plugin_id,
      "caller_plugin_id",
    ),
    capabilityName: requireString(
      record.capability_name,
      "capability_name",
    ),
    decisionAvailable: requireBoolean(record.decision_available, "decision_available"),
    allowed: requireNullableBoolean(record.allowed, "allowed"),
    reason: requireNullableString(record.reason, "reason"),
    providerStatus: requireString(record.provider_status, "provider_status"),
    providerCount: requireNumber(record.provider_count, "provider_count"),
    providerId: requireNullableString(record.provider_id, "provider_id"),
    providerPluginId: requireNullableString(record.provider_plugin_id, "provider_plugin_id"),
    riskClass: requireNullableString(record.risk_class, "risk_class"),
    callerActive: requireBoolean(record.caller_active, "caller_active"),
    callerDeclaresCapability: requireBoolean(
      record.caller_declares_capability,
      "caller_declares_capability",
    ),
  };
}
