import type {
  RemoteCatalogAccess, RemoteCatalogAccessMutation, RemoteCatalogLatest,
  RemoteCatalogOperation, RemoteClientOptions, RemoteClientSelection,
  RemoteClientSelectionMutation, RemoteSource, RemoteSourceMutation,
  RemoteSourcePage, RemoteTarget,
  StaticMcpRecipientReview,
} from "../../contracts/connections/remoteTools";

const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/;
const CONNECTION = /^conn_[0-9a-f]{32}$/;
const SOURCE = /^[a-zA-Z0-9][a-zA-Z0-9._-]*$/;
const AUTH = ["none", "static_bearer", "oauth_bearer"] as const;

export function invalidRemoteResponse(): never {
  throw new TypeError("Remote tool response is invalid.");
}

export function remoteRecord(value: unknown, keys: readonly string[]): Record<string, unknown> {
  if (typeof value !== "object" || value === null || Array.isArray(value)) return invalidRemoteResponse();
  const record = value as Record<string, unknown>;
  if (Object.keys(record).length !== keys.length || keys.some((key) => !Object.hasOwn(record, key))) {
    return invalidRemoteResponse();
  }
  return record;
}

export function remoteString(value: unknown, maximum = 255): string {
  if (typeof value !== "string" || value.length < 1 || value.length > maximum || /[\u0000-\u001f\u007f]/.test(value)) {
    return invalidRemoteResponse();
  }
  return value;
}

export function remoteInteger(value: unknown, minimum = 0, maximum = Number.MAX_SAFE_INTEGER): number {
  if (typeof value !== "number" || !Number.isSafeInteger(value) || value < minimum || value > maximum) {
    return invalidRemoteResponse();
  }
  return value;
}

export function remoteOneOf<const T extends string>(value: unknown, choices: readonly T[]): T {
  if (typeof value !== "string" || !choices.includes(value as T)) return invalidRemoteResponse();
  return value as T;
}

export function remoteBoolean(value: unknown): boolean {
  if (typeof value !== "boolean") return invalidRemoteResponse();
  return value;
}

export function remoteIdentity(value: unknown): string {
  const result = remoteString(value, 36);
  if (!UUID.test(result)) return invalidRemoteResponse();
  return result;
}

export function remoteSourceIdentity(value: unknown): string {
  const result = remoteString(value);
  if (!SOURCE.test(result)) return invalidRemoteResponse();
  return result;
}

export function remoteConnectionIdentity(value: unknown): string {
  const result = remoteString(value, 37);
  if (!CONNECTION.test(result)) return invalidRemoteResponse();
  return result;
}

function target(record: Record<string, unknown>): RemoteTarget {
  return {
    sourceId: remoteSourceIdentity(record.source_id),
    connectionId: remoteConnectionIdentity(record.connection_id),
  };
}

export function matchRemoteTarget<T extends RemoteTarget>(value: T, expected: RemoteTarget): T {
  if (value.sourceId !== expected.sourceId || value.connectionId !== expected.connectionId) return invalidRemoteResponse();
  return value;
}

function nullable<T>(value: unknown, parse: (value: unknown) => T): T | null {
  return value === null ? null : parse(value);
}

function positive(value: unknown): number {
  return remoteInteger(value, 1);
}

function collection(value: unknown, maximum: number): unknown[] {
  if (!Array.isArray(value) || value.length > maximum) return invalidRemoteResponse();
  return value;
}

export function parseRemoteSource(value: unknown): RemoteSource {
  const record = remoteRecord(value, ["source_id", "origin_class", "public_name", "state", "revision",
    "connection_type_id", "endpoint_setting_field", "authentication_class", "connection_id", "owner_plugin_id"]);
  const result: RemoteSource = {
    sourceId: remoteSourceIdentity(record.source_id),
    originClass: remoteOneOf(record.origin_class, ["plugin_facet", "custom_brane"]),
    publicName: remoteString(record.public_name, 128),
    state: remoteOneOf(record.state, ["declared", "active", "disabled", "deleted"]),
    revision: nullable(record.revision, positive),
    connectionTypeId: remoteString(record.connection_type_id),
    endpointSettingField: remoteString(record.endpoint_setting_field, 128),
    authenticationClass: remoteOneOf(record.authentication_class, AUTH),
    connectionId: nullable(record.connection_id, remoteConnectionIdentity),
    ownerPluginId: nullable(record.owner_plugin_id, remoteString),
  };
  if (result.originClass === "plugin_facet") {
    if (result.state !== "declared" || result.revision !== null || result.connectionId !== null || result.ownerPluginId === null) return invalidRemoteResponse();
  } else {
    remoteIdentity(result.sourceId);
    if (result.state === "declared" || result.revision === null || result.connectionId === null || result.ownerPluginId !== null) return invalidRemoteResponse();
  }
  return result;
}

export function parseRemoteSourcePage(value: unknown): RemoteSourcePage {
  const record = remoteRecord(value, ["sources", "limit", "returned_count", "next_after_source_id"]);
  const sources = collection(record.sources, 100).map(parseRemoteSource);
  const result = {
    sources,
    limit: remoteInteger(record.limit, 1, 100),
    returnedCount: remoteInteger(record.returned_count, 0, 100),
    nextAfterSourceId: nullable(record.next_after_source_id, remoteSourceIdentity),
  };
  if (result.returnedCount !== sources.length || sources.length > result.limit ||
      sources.some((source, index) => index > 0 && sources[index - 1].sourceId >= source.sourceId) ||
      (result.nextAfterSourceId !== null && result.nextAfterSourceId !== sources.at(-1)?.sourceId)) return invalidRemoteResponse();
  return result;
}

export function parseRemoteSourceMutation(value: unknown): RemoteSourceMutation {
  const record = remoteRecord(value, ["source", "duplicate"]);
  const source = parseRemoteSource(record.source);
  if (source.originClass !== "custom_brane") return invalidRemoteResponse();
  return { source, duplicate: remoteBoolean(record.duplicate) };
}

export function parseRemoteClientOptions(value: unknown, includeRenewal = false): RemoteClientOptions {
  const hasRenewal = includeRenewal && typeof value === "object" && value !== null && Object.hasOwn(value, "renewal");
  const record = remoteRecord(value, ["schema_id", "remote_client_options_snapshot_id", "source_id",
    "connection_id", "source_public_name", "authentication_class", "options", "selection_revision", "expires_in_seconds",
    ...(hasRenewal ? ["renewal"] : [])]);
  remoteOneOf(record.schema_id, ["agent.tool.remote_client_options.v1"]);
  const options = collection(record.options, 256).map((value) => {
    const option = remoteRecord(value, ["option_id", "client_id", "public_name", "provider_plugin_id"]);
    return { optionId: remoteIdentity(option.option_id), clientId: remoteString(option.client_id),
      publicName: remoteString(option.public_name, 128), providerPluginId: remoteString(option.provider_plugin_id) };
  });
  if (new Set(options.map((option) => option.optionId)).size !== options.length ||
      new Set(options.map((option) => option.clientId)).size !== options.length) return invalidRemoteResponse();
  const result = { ...target(record), snapshotId: remoteIdentity(record.remote_client_options_snapshot_id),
    sourcePublicName: remoteString(record.source_public_name, 128), authenticationClass: remoteOneOf(record.authentication_class, AUTH),
    options, selectionRevision: remoteInteger(record.selection_revision), expiresInSeconds: remoteInteger(record.expires_in_seconds, 0, 60) };
  if (!hasRenewal || record.renewal === null) return result;
  const renewal = matchRemoteTarget(parseRemoteCatalogAccess(record.renewal), result);
  if (renewal.authenticationClass === "static_bearer" || renewal.authenticationClass !== result.authenticationClass ||
      !result.selectionRevision || renewal.selectionRevision !== result.selectionRevision + 1 ||
      !options.some(option => option.clientId === renewal.clientId && option.providerPluginId === renewal.providerPluginId)) return invalidRemoteResponse();
  return { ...result, renewal };
}

export function parseRemoteClientSelection(value: unknown): RemoteClientSelection {
  const record = remoteRecord(value, ["source_id", "connection_id", "selection_id", "revision", "state", "client_id", "provider_plugin_id"]);
  const result: RemoteClientSelection = { ...target(record), selectionId: nullable(record.selection_id, remoteIdentity),
    revision: remoteInteger(record.revision), state: remoteOneOf(record.state, ["unselected", "selected", "cleared"]),
    clientId: nullable(record.client_id, remoteString), providerPluginId: nullable(record.provider_plugin_id, remoteString) };
  if (result.state === "unselected") {
    if (result.revision !== 0 || result.selectionId !== null || result.clientId !== null || result.providerPluginId !== null) return invalidRemoteResponse();
  } else if (result.revision < 1 || result.selectionId === null || result.clientId === null || result.providerPluginId === null) return invalidRemoteResponse();
  return result;
}

export function parseRemoteClientMutation(value: unknown): RemoteClientSelectionMutation {
  const record = remoteRecord(value, ["selection", "duplicate"]);
  return { selection: parseRemoteClientSelection(record.selection), duplicate: remoteBoolean(record.duplicate) };
}

export function parseRemoteCatalogAccess(value: unknown): RemoteCatalogAccess {
  const optional = typeof value === "object" && value !== null && Object.hasOwn(value, "recipient_review") ? ["recipient_review"] : [];
  const record = remoteRecord(value, ["authority_requirement_id", "source_id", "connection_id", "client_id", "endpoint",
    "authentication_class", "selection_revision", "grant_revision", "grant_status", "caller_plugin_id", "capability_name", "risk_class",
    "authority_scope_schema_id", "authority_scope_digest", "provider_id", "provider_plugin_id", "network_policy_class", "data_egress_class", "expires_in_seconds", ...optional]);
  remoteOneOf(record.authority_scope_schema_id, ["mcp.catalog.read.authority_scope.v1"]);
  const digest = remoteString(record.authority_scope_digest, 71);
  if (!/^sha256:[0-9a-f]{64}$/.test(digest)) return invalidRemoteResponse();
  const endpoint = remoteString(record.endpoint, 2048);
  let url: URL;
  try { url = new URL(endpoint); } catch { return invalidRemoteResponse(); }
  if (!["http:", "https:"].includes(url.protocol) || url.username || url.password || url.hash) return invalidRemoteResponse();
  const result: RemoteCatalogAccess = { ...target(record), requirementId: remoteIdentity(record.authority_requirement_id),
    clientId: remoteString(record.client_id), endpoint, authenticationClass: remoteOneOf(record.authentication_class, AUTH),
    ...(record.recipient_review == null ? {} : { recipientReview: parseStaticRecipientReview(record.recipient_review) }),
    selectionRevision: positive(record.selection_revision), grantRevision: nullable(record.grant_revision, positive),
    grantStatus: remoteOneOf(record.grant_status, ["missing", "active", "revoked"]),
    callerPluginId: remoteOneOf(record.caller_plugin_id, ["ai.branespace.core.remote_tool_catalog_caller"]),
    capabilityName: remoteOneOf(record.capability_name, ["mcp.catalog.read"]), riskClass: remoteOneOf(record.risk_class, ["high", "critical"]),
    authorityScopeDigest: digest, providerId: remoteString(record.provider_id), providerPluginId: remoteString(record.provider_plugin_id),
    networkPolicyClass: remoteString(record.network_policy_class, 128), dataEgressClass: remoteString(record.data_egress_class, 128),
    expiresInSeconds: remoteInteger(record.expires_in_seconds, 0, 60) };
  if ((result.grantStatus === "missing") !== (result.grantRevision === null)) return invalidRemoteResponse();
  if ((result.authenticationClass === "static_bearer") !== (result.recipientReview !== undefined) ||
      (result.recipientReview !== undefined && result.recipientReview.authority_requirement_id !== result.requirementId)) return invalidRemoteResponse();
  return Object.freeze(result);
}

function parseStaticRecipientReview(value: unknown): StaticMcpRecipientReview {
  const record = remoteRecord(value, ["schema_id", "schema_version", "authority_requirement_id", "acceptance_digest",
    "canonical_request_digest", "trusted_rendering_digest", "fingerprint", "issued_at", "expires_at", "rendering"]);
  remoteOneOf(record.schema_id, ["agent.tool.static_mcp_recipient_review.v1"]);
  remoteInteger(record.schema_version, 1, 1);
  remoteIdentity(record.authority_requirement_id);
  for (const field of ["acceptance_digest", "canonical_request_digest", "trusted_rendering_digest"]) {
    if (!/^sha256:[0-9a-f]{64}$/.test(remoteString(record[field], 71))) return invalidRemoteResponse();
  }
  if (record.fingerprint !== (record.trusted_rendering_digest as string).slice(7, 23)) return invalidRemoteResponse();
  for (const field of ["issued_at", "expires_at"]) {
    if (!/^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$/.test(remoteString(record[field], 20)) ||
      !Number.isFinite(Date.parse(record[field] as string))) return invalidRemoteResponse();
  }
  const lifetime = Date.parse(record.expires_at as string) - Date.parse(record.issued_at as string);
  if (lifetime <= 0 || lifetime > 60_000 || typeof record.rendering !== "string" || record.rendering.length === 0 ||
    record.rendering.length > 16_384 || /[^\x20-\x7e\n]/.test(record.rendering)) return invalidRemoteResponse();
  return Object.freeze({ ...record }) as unknown as StaticMcpRecipientReview;
}

export function parseRemoteCatalogMutation(value: unknown): RemoteCatalogAccessMutation {
  const record = remoteRecord(value, ["authority_requirement_id", "source_id", "connection_id", "action", "duplicate"]);
  return { ...target(record), requirementId: remoteIdentity(record.authority_requirement_id),
    action: remoteOneOf(record.action, ["authorize", "revoke"]), duplicate: remoteBoolean(record.duplicate) };
}

export function parseRemoteCatalogOperation(value: unknown): RemoteCatalogOperation {
  const countsPresent = typeof value === "object" && value !== null &&
    (Object.hasOwn(value, "accepted_count") || Object.hasOwn(value, "rejected_count"));
  const record = remoteRecord(value, ["operation_id", "source_id", "connection_id", "status", "dispatch_status",
    "diagnostic_code", "expires_at_epoch_ms", "duplicate", "catalog_available",
    ...(countsPresent ? ["accepted_count", "rejected_count"] : [])]);
  const result: RemoteCatalogOperation = { ...target(record), operationId: remoteIdentity(record.operation_id),
    status: remoteOneOf(record.status, ["reserved", "dispatch_started", "observed", "rejected", "unavailable"]),
    dispatchStatus: remoteOneOf(record.dispatch_status, ["started", "not_started", "unknown"]),
    diagnosticCode: record.diagnostic_code === null ? null : remoteOneOf(record.diagnostic_code, ["provider_unavailable", "catalog_invalid",
      "catalog_limit_exceeded", "endpoint_rejected", "authorization_required", "credential_reflection_blocked"]),
    expiresAtEpochMs: nullable(record.expires_at_epoch_ms, positive), duplicate: remoteBoolean(record.duplicate),
    catalogAvailable: remoteBoolean(record.catalog_available),
    acceptedCount: countsPresent ? nullable(record.accepted_count, value => remoteInteger(value, 0, 128)) : null,
    rejectedCount: countsPresent ? nullable(record.rejected_count, value => remoteInteger(value, 0, 128)) : null };
  if (result.catalogAvailable && (result.status !== "observed" || result.dispatchStatus !== "started" || result.expiresAtEpochMs === null)) return invalidRemoteResponse();
  if ((result.acceptedCount === null) !== (result.rejectedCount === null) ||
      result.acceptedCount !== null && result.status !== "observed") return invalidRemoteResponse();
  return result;
}

export function parseRemoteCatalogLatest(value: unknown): RemoteCatalogLatest {
  const record = remoteRecord(value, ["source_id", "connection_id", "operation"]);
  const scope = target(record);
  return { ...scope, operation: record.operation === null ? null : matchRemoteTarget(parseRemoteCatalogOperation(record.operation), scope) };
}
