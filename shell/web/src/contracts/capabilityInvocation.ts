interface SelectedProviderMetadata {
  selectedProviderId: string;
  selectedProviderPluginId: string;
  selectedCapabilityName: string;
  selectedRiskClass: string;
}

export interface CapabilityInvocationResponse {
  commandName: string;
  commandOrigin: string;
  callerPluginId: string;
  capabilityName: string;
  requestedProviderId: string | null;
  resultState: string;
  resultReason: string;
  selectedProviderId: string | null;
  selectedProviderPluginId: string | null;
  selectedCapabilityName: string | null;
  selectedRiskClass: string | null;
  responseProbe: string | null;
  traceState: string | null;
  traceReason: string | null;
  traceEventId: string | null;
  traceEventSequence: number | null;
}

export interface CapabilityInvocationPreflightResponse {
  commandName: string;
  commandOrigin: string;
  commandAllowed: boolean;
  commandReason: string;
  callerPluginId: string;
  capabilityName: string;
  requestedProviderId: string | null;
  preflightState: string;
  preflightReason: string;
  selectedProviderId: string | null;
  selectedProviderPluginId: string | null;
  selectedCapabilityName: string | null;
  selectedRiskClass: string | null;
  handlerReady: boolean | null;
}

export function parseCapabilityInvocationResponse(
  payload: unknown,
): CapabilityInvocationResponse {
  const record = requireRecord(payload, "capability invocation response");
  const selectedProvider = parseNullableSelectedProviderMetadata(
    record.request_envelope,
  );
  return {
    commandName: requireString(record.command_name, "command_name"),
    commandOrigin: requireString(record.command_origin, "command_origin"),
    callerPluginId: requireString(record.caller_plugin_id, "caller_plugin_id"),
    capabilityName: requireString(record.capability_name, "capability_name"),
    requestedProviderId: requireNullableString(
      record.requested_provider_id,
      "requested_provider_id",
    ),
    resultState: requireString(record.result_state, "result_state"),
    resultReason: requireString(record.result_reason, "result_reason"),
    selectedProviderId: selectedProvider?.selectedProviderId ?? null,
    selectedProviderPluginId: selectedProvider?.selectedProviderPluginId ?? null,
    selectedCapabilityName: selectedProvider?.selectedCapabilityName ?? null,
    selectedRiskClass: selectedProvider?.selectedRiskClass ?? null,
    responseProbe: parseNullableResponseProbe(record.response_envelope),
    traceState: requireNullableString(record.trace_state, "trace_state"),
    traceReason: requireNullableString(record.trace_reason, "trace_reason"),
    traceEventId: requireNullableString(record.trace_event_id, "trace_event_id"),
    traceEventSequence: requireNullableNumber(
      record.trace_event_sequence,
      "trace_event_sequence",
    ),
  };
}

export function parseCapabilityInvocationPreflightResponse(
  payload: unknown,
): CapabilityInvocationPreflightResponse {
  const record = requireRecord(payload, "capability invocation preflight response");
  return {
    commandName: requireString(record.command_name, "command_name"),
    commandOrigin: requireString(record.command_origin, "command_origin"),
    commandAllowed: requireBoolean(record.command_allowed, "command_allowed"),
    commandReason: requireString(record.command_reason, "command_reason"),
    callerPluginId: requireString(record.caller_plugin_id, "caller_plugin_id"),
    capabilityName: requireString(record.capability_name, "capability_name"),
    requestedProviderId: requireNullableString(
      record.requested_provider_id,
      "requested_provider_id",
    ),
    preflightState: requireString(record.preflight_state, "preflight_state"),
    preflightReason: requireString(record.preflight_reason, "preflight_reason"),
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
    handlerReady: requireNullableBoolean(record.handler_ready, "handler_ready"),
  };
}

function parseNullableSelectedProviderMetadata(
  value: unknown,
): SelectedProviderMetadata | null {
  if (value === null || value === undefined) {
    return null;
  }
  const record = requireRecord(value, "request_envelope");
  return {
    selectedProviderId: requireString(
      record.selected_provider_id,
      "request_envelope.selected_provider_id",
    ),
    selectedProviderPluginId: requireString(
      record.selected_provider_plugin_id,
      "request_envelope.selected_provider_plugin_id",
    ),
    selectedCapabilityName: requireString(
      record.selected_capability_name,
      "request_envelope.selected_capability_name",
    ),
    selectedRiskClass: requireString(
      record.selected_risk_class,
      "request_envelope.selected_risk_class",
    ),
  };
}

function parseNullableResponseProbe(value: unknown): string | null {
  if (value === null || value === undefined) {
    return null;
  }
  const record = requireRecord(value, "response_envelope");
  const data = requireRecord(record.data, "response_envelope.data");
  if (!Object.prototype.hasOwnProperty.call(data, "probe")) {
    return null;
  }
  return requireNullableString(data.probe, "response_envelope.data.probe");
}

function requireRecord(value: unknown, fieldName: string): Record<string, unknown> {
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

function requireBoolean(value: unknown, fieldName: string): boolean {
  if (typeof value !== "boolean") {
    throw new Error(`${fieldName} must be a boolean.`);
  }
  return value;
}

function requireNullableString(value: unknown, fieldName: string): string | null {
  if (value === null || value === undefined) {
    return null;
  }
  return requireString(value, fieldName);
}

function requireNullableBoolean(value: unknown, fieldName: string): boolean | null {
  if (value === null || value === undefined) {
    return null;
  }
  return requireBoolean(value, fieldName);
}

function requireNullableNumber(value: unknown, fieldName: string): number | null {
  if (value === null || value === undefined) {
    return null;
  }
  if (typeof value !== "number") {
    throw new Error(`${fieldName} must be a number.`);
  }
  return value;
}
