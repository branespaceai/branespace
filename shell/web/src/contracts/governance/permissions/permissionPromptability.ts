import {
  requireArray,
  requireBoolean,
  requireNullableBoolean,
  requireNullableString,
  requireNumber,
  requireRecord,
  requireString,
} from "./permissionValues";

export interface PermissionPromptabilityResponse {
  appHome: string | null;
  sourceSurface: string;
  diagnosticSource: string;
  callerPluginId: string;
  capabilityName: string;
  requestedProviderId: string | null;
  selectedProviderId: string | null;
  selectedProviderPluginId: string | null;
  selectedCapabilityName: string | null;
  selectedRiskClass: string | null;
  preflightState: string;
  preflightReason: string;
  admissionState: string | null;
  admissionReason: string | null;
  permissionAllowed: boolean | null;
  permissionReason: string | null;
  callerActive: boolean;
  callerDeclaresCapability: boolean;
  handlerReady: boolean | null;
  effectiveGrantState: string;
  promptability: string;
  promptabilityReason: string;
  missingSubjectFacts: string[];
  databaseError: string | null;
  grantReadError: string | null;
  runtimeLifecycleError: string | null;
  runtimeActivationError: string | null;
  runtimeFailedImportCount: number;
  runtimeFailedEntrypointCount: number;
  runtimeFailedProviderValidationCount: number;
  sourceErrorCount: number;
  sourceConflictCount: number;
}

export function parsePermissionPromptabilityResponse(
  payload: unknown,
): PermissionPromptabilityResponse {
  const record = requireRecord(payload, "permission promptability response");
  return {
    appHome: requireNullableString(record.app_home, "app_home"),
    sourceSurface: requireString(record.source_surface, "source_surface"),
    diagnosticSource: requireString(record.diagnostic_source, "diagnostic_source"),
    callerPluginId: requireString(
      record.caller_plugin_id,
      "caller_plugin_id",
    ),
    capabilityName: requireString(
      record.capability_name,
      "capability_name",
    ),
    requestedProviderId: requireNullableString(
      record.requested_provider_id,
      "requested_provider_id",
    ),
    selectedProviderId: requireNullableString(
      record.selected_provider_id,
      "selected_provider_id",
    ),
    selectedProviderPluginId: requireNullableString(
      record.selected_provider_plugin_id,
      "selected_provider_plugin_id",
    ),
    selectedCapabilityName: requireNullableString(
      record.selected_capability_name,
      "selected_capability_name",
    ),
    selectedRiskClass: requireNullableString(
      record.selected_risk_class,
      "selected_risk_class",
    ),
    preflightState: requireString(record.preflight_state, "preflight_state"),
    preflightReason: requireString(record.preflight_reason, "preflight_reason"),
    admissionState: requireNullableString(record.admission_state, "admission_state"),
    admissionReason: requireNullableString(record.admission_reason, "admission_reason"),
    permissionAllowed: requireNullableBoolean(
      record.permission_allowed,
      "permission_allowed",
    ),
    permissionReason: requireNullableString(record.permission_reason, "permission_reason"),
    callerActive: requireBoolean(record.caller_active, "caller_active"),
    callerDeclaresCapability: requireBoolean(
      record.caller_declares_capability,
      "caller_declares_capability",
    ),
    handlerReady: requireNullableBoolean(record.handler_ready, "handler_ready"),
    effectiveGrantState: requireString(
      record.effective_grant_state,
      "effective_grant_state",
    ),
    promptability: requireString(record.promptability, "promptability"),
    promptabilityReason: requireString(record.promptability_reason, "promptability_reason"),
    missingSubjectFacts: requireArray(
      record.missing_subject_facts,
      "missing_subject_facts",
    ).map((fact) => requireString(fact, "missing_subject_facts")),
    databaseError: requireNullableString(record.database_error, "database_error"),
    grantReadError: requireNullableString(record.grant_read_error, "grant_read_error"),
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
  };
}
