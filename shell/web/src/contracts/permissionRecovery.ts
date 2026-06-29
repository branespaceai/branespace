export interface PermissionRecoveryResponse {
  recoveryState: string;
  recoveryReason: string;
  callerPluginId: string;
  capabilityName: string;
  selectedProviderId: string | null;
  selectedRiskClass: string | null;
  promptability: string;
  promptabilityReason: string;
  effectiveGrantStateBefore: string;
  grantStatus: string | null;
  grantedBy: string | null;
  grantedAt: string | null;
  alreadyGranted: boolean;
  reactivated: boolean;
}

export function parsePermissionRecoveryResponse(
  payload: unknown,
): PermissionRecoveryResponse {
  const record = requireRecord(payload, "permission recovery response");
  return {
    recoveryState: requireString(record.recovery_state, "recovery_state"),
    recoveryReason: requireString(record.recovery_reason, "recovery_reason"),
    callerPluginId: requireString(
      record.caller_plugin_id,
      "caller_plugin_id",
    ),
    capabilityName: requireString(
      record.capability_name,
      "capability_name",
    ),
    selectedProviderId: requireNullableString(
      record.selected_provider_id,
      "selected_provider_id",
    ),
    selectedRiskClass: requireNullableString(
      record.selected_risk_class,
      "selected_risk_class",
    ),
    promptability: requireString(record.promptability, "promptability"),
    promptabilityReason: requireString(
      record.promptability_reason,
      "promptability_reason",
    ),
    effectiveGrantStateBefore: requireString(
      record.effective_grant_state_before,
      "effective_grant_state_before",
    ),
    grantStatus: requireNullableString(record.grant_status, "grant_status"),
    grantedBy: requireNullableString(record.granted_by, "granted_by"),
    grantedAt: requireNullableString(record.granted_at, "granted_at"),
    alreadyGranted: requireBoolean(record.already_granted, "already_granted"),
    reactivated: requireBoolean(record.reactivated, "reactivated"),
  };
}

function requireRecord(
  value: unknown,
  fieldName: string,
): Record<string, unknown> {
  if (typeof value !== "object" || value === null || Array.isArray(value)) {
    throw new Error(`${fieldName} must be a JSON object.`);
  }
  return value as Record<string, unknown>;
}

function requireString(value: unknown, fieldName: string): string {
  if (typeof value !== "string") {
    throw new Error(`${fieldName} must be a string.`);
  }
  return value;
}

function requireNullableString(
  value: unknown,
  fieldName: string,
): string | null {
  if (value === null) {
    return null;
  }
  return requireString(value, fieldName);
}

function requireBoolean(value: unknown, fieldName: string): boolean {
  if (typeof value !== "boolean") {
    throw new Error(`${fieldName} must be a boolean.`);
  }
  return value;
}
