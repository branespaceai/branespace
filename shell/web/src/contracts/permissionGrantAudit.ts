export interface PermissionGrantAuditEntry {
  sequence: number;
  eventId: string;
  actorId: string | null;
  source: string;
  createdAt: string;
  action: string;
  callerPluginId: string;
  capabilityName: string;
  riskClass: string;
}

export interface InvalidPermissionGrantAuditEntry {
  sequence: number;
  eventId: string;
  createdAt: string;
  eventType: string;
  error: string;
}

export interface PermissionGrantAuditResponse {
  appHome: string;
  databaseError: string | null;
  afterSequence: number;
  limit: number;
  callerPluginId: string | null;
  capabilityName: string | null;
  returnedCount: number;
  invalidEntryCount: number;
  entries: PermissionGrantAuditEntry[];
  invalidEntries: InvalidPermissionGrantAuditEntry[];
}

export function parsePermissionGrantAuditResponse(
  payload: unknown,
): PermissionGrantAuditResponse {
  const record = requireRecord(payload, "permission grant audit response");
  return {
    appHome: requireString(record.app_home, "app_home"),
    databaseError: requireNullableString(record.database_error, "database_error"),
    afterSequence: requireNumber(record.after_sequence, "after_sequence"),
    limit: requireNumber(record.limit, "limit"),
    callerPluginId: requireNullableString(
      record.caller_plugin_id,
      "caller_plugin_id",
    ),
    capabilityName: requireNullableString(
      record.capability_name,
      "capability_name",
    ),
    returnedCount: requireNumber(record.returned_count, "returned_count"),
    invalidEntryCount: requireNumber(
      record.invalid_entry_count,
      "invalid_entry_count",
    ),
    entries: requireArray(record.entries, "entries").map((entry) =>
      parsePermissionGrantAuditEntry(entry),
    ),
    invalidEntries: requireArray(record.invalid_entries, "invalid_entries").map(
      (entry) => parseInvalidPermissionGrantAuditEntry(entry),
    ),
  };
}

function parsePermissionGrantAuditEntry(
  value: unknown,
): PermissionGrantAuditEntry {
  const record = requireRecord(value, "permission grant audit entry");
  return {
    sequence: requireNumber(record.sequence, "entries.sequence"),
    eventId: requireString(record.event_id, "entries.event_id"),
    actorId: requireNullableString(record.actor_id, "entries.actor_id"),
    source: requireString(record.source, "entries.source"),
    createdAt: requireString(record.created_at, "entries.created_at"),
    action: requireString(record.action, "entries.action"),
    callerPluginId: requireString(
      record.caller_plugin_id,
      "entries.caller_plugin_id",
    ),
    capabilityName: requireString(
      record.capability_name,
      "entries.capability_name",
    ),
    riskClass: requireString(record.risk_class, "entries.risk_class"),
  };
}

function parseInvalidPermissionGrantAuditEntry(
  value: unknown,
): InvalidPermissionGrantAuditEntry {
  const record = requireRecord(value, "invalid permission grant audit entry");
  return {
    sequence: requireNumber(record.sequence, "invalid_entries.sequence"),
    eventId: requireString(record.event_id, "invalid_entries.event_id"),
    createdAt: requireString(record.created_at, "invalid_entries.created_at"),
    eventType: requireString(record.event_type, "invalid_entries.event_type"),
    error: requireString(record.error, "invalid_entries.error"),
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
  if (value === null || value === undefined) {
    return null;
  }
  return requireString(value, fieldName);
}

function requireNumber(value: unknown, fieldName: string): number {
  if (typeof value !== "number") {
    throw new Error(`${fieldName} must be a number.`);
  }
  return value;
}

function requireArray(value: unknown, fieldName: string): unknown[] {
  if (!Array.isArray(value)) {
    throw new Error(`${fieldName} must be an array.`);
  }
  return value;
}
