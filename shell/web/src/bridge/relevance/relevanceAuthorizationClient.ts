import { ApiClientError } from "../transport/apiClient";
import type { TrustedRouteClient } from "../transport/trustedRouteClient";
import {
  RelevanceAuthorizationMutationError,
  type RelevanceAuthorizationDisclosureClass,
  type RelevanceAuthorizationFocus,
  type RelevanceAuthorizationInspection,
  type RelevanceMaintenanceAuthorizationInspection,
  type RelevanceMaintenanceAuthorizationRoute,
  type RelevanceMaintenanceAuthorizationState,
  type RelevanceAuthorizationOperations,
  type RelevanceAuthorizationRoute,
  type RelevanceAuthorizationRouteKind,
  type RelevanceAuthorizationRouteState,
} from "../../contracts/relevance/relevanceAuthorizations";

const MAX_RESPONSE_BYTES = 524_288;
const MAX_ROUTES = 64;
const MAX_ID_LENGTH = 255;
const MAX_AUTHORITY_ID_LENGTH = 511;
const IDENTIFIER = /^[a-z][a-z0-9_]*(?:\.[a-z][a-z0-9_]*)*$/;
const AUTHORITY_IDENTIFIER =
  /^[a-z][a-z0-9_]*(?:\.[a-z][a-z0-9_]*)*\/[a-z][a-z0-9_]*(?:\.[a-z][a-z0-9_]*)*$/;
const SHA256 = /^sha256:[0-9a-f]{64}$/;
const UUID =
  /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/;
const ROUTE_STATES = new Set<RelevanceAuthorizationRouteState>([
  "not_declared",
  "not_participating",
  "unavailable",
  "permission_needed",
  "authorized",
]);
const ROUTE_KINDS = new Set<RelevanceAuthorizationRouteKind>([
  "not_participating",
  "host_local_projection",
  "authority_local_provider",
]);
const DISCLOSURE_CLASSES = new Set<RelevanceAuthorizationDisclosureClass>([
  "query_content",
  "query_vector",
]);
const MAINTENANCE_STATES = new Set<RelevanceMaintenanceAuthorizationState>([
  "unavailable",
  "permission_needed",
  "authorized",
]);
const MAINTENANCE_ROUTE_KEYS = Object.freeze([
  "source_plugin_id",
  "state",
  "reason_code",
  "authority_id",
  "authority_mode_id",
  "authority_scope_digest",
  "destination_id",
  "data_egress_class",
  "embedding_recipient_id",
  "embedding_data_egress_class",
  "embedding_target_digest",
  "embedding_binding_digest",
  "embedding_permission",
  "settings_review",
] as const);
const ROUTE_KEYS = Object.freeze([
  "source_plugin_id",
  "authority_id",
  "authority_mode_id",
  "route_kind",
  "state",
  "reason_code",
  "authority_scope_digest",
  "disclosure_class",
  "destination_id",
  "data_egress_class",
] as const);

type GrantOptions = Parameters<
  RelevanceAuthorizationOperations["grantRelevanceAuthorization"]
>[0];
type InspectOptions = Parameters<
  RelevanceAuthorizationOperations["inspectRelevanceAuthorizations"]
>[0];
type RevokeOptions = Parameters<
  RelevanceAuthorizationOperations["revokeRelevanceAuthorization"]
>[0];
type MaintenanceGrantOptions = Parameters<
  RelevanceAuthorizationOperations["grantRelevanceMaintenanceAuthorization"]
>[0];
type MaintenanceInspectOptions = NonNullable<Parameters<
  RelevanceAuthorizationOperations["inspectRelevanceMaintenanceAuthorizations"]
>[0]>;
type MaintenanceRevokeOptions = Parameters<
  RelevanceAuthorizationOperations["revokeRelevanceMaintenanceAuthorization"]
>[0];
type EmbeddingGrantOptions = Parameters<RelevanceAuthorizationOperations["grantRelevanceEmbeddingAuthorization"]>[0];

export function createRelevanceAuthorizationOperations(
  client: TrustedRouteClient,
): RelevanceAuthorizationOperations {
  return Object.freeze({
    async inspectRelevanceAuthorizations(options: InspectOptions) {
      const focus = requireFocus(options.focus);
      return parseRelevanceAuthorizationInspection(
        await client.get(authorizationPath(focus), {
          signal: options.signal,
          maxResponseBytes: MAX_RESPONSE_BYTES,
        }),
      );
    },

    async grantRelevanceAuthorization(options: GrantOptions) {
      return mutate(client, options, "grant");
    },

    async revokeRelevanceAuthorization(options: RevokeOptions) {
      return mutate(client, options, "revoke");
    },

    async inspectRelevanceMaintenanceAuthorizations(
      options: MaintenanceInspectOptions = {},
    ) {
      const sourcePluginId = options.sourcePluginId === undefined
        ? undefined
        : requireIdentifier(options.sourcePluginId, "Relevance source module");
      const query = sourcePluginId === undefined
        ? ""
        : `?${new URLSearchParams({ source_plugin_id: sourcePluginId })}`;
      const inspection = parseRelevanceMaintenanceAuthorizationInspection(
        await client.get(
          `/api/v1/relevance-federations/maintenance-authorizations${query}`,
          {
            signal: options.signal,
            maxResponseBytes: MAX_RESPONSE_BYTES,
          },
        ),
      );
      if (sourcePluginId !== undefined && inspection.routes.some(route => route.sourcePluginId !== sourcePluginId)) {
        throw new TypeError("Relevance maintenance authorization source changed.");
      }
      return inspection;
    },

    async grantRelevanceMaintenanceAuthorization(options: MaintenanceGrantOptions) {
      return mutateMaintenance(client, options, "grant");
    },

    async grantRelevanceEmbeddingAuthorization(options: EmbeddingGrantOptions) {
      return mutateMaintenance(client, options, "grant_embedding");
    },

    async revokeRelevanceMaintenanceAuthorization(options: MaintenanceRevokeOptions) {
      return mutateMaintenance(client, options, "revoke");
    },
  });
}

export function parseRelevanceAuthorizationInspection(
  value: unknown,
): RelevanceAuthorizationInspection {
  const record = exactRecord(
    value,
    ["routes"],
    "Relevance authorization response is invalid.",
  );
  const routes = boundedArray(
    record.routes,
    0,
    MAX_ROUTES,
    "Relevance authorization routes",
  ).map(parseRoute);
  const sourceIds = routes.map((route) => route.sourcePluginId);
  if (
    new Set(sourceIds).size !== sourceIds.length ||
    sourceIds.some((sourceId, index) => index > 0 && sourceId < sourceIds[index - 1]!)
  ) {
    throw new TypeError(
      "Relevance authorization routes must be uniquely sorted.",
    );
  }
  return Object.freeze({ routes: Object.freeze(routes) });
}

export function parseRelevanceMaintenanceAuthorizationInspection(
  value: unknown,
): RelevanceMaintenanceAuthorizationInspection {
  const record = exactRecord(
    value,
    ["routes"],
    "Relevance maintenance authorization response is invalid.",
  );
  const routes = boundedArray(
    record.routes,
    0,
    MAX_ROUTES,
    "Relevance maintenance authorization routes",
  ).map(parseMaintenanceRoute);
  const sourceIds = routes.map((route) => route.sourcePluginId);
  if (
    new Set(sourceIds).size !== sourceIds.length ||
    sourceIds.some((sourceId, index) => index > 0 && sourceId < sourceIds[index - 1]!)
  ) {
    throw new TypeError(
      "Relevance maintenance authorization routes must be uniquely sorted.",
    );
  }
  return Object.freeze({ routes: Object.freeze(routes) });
}

async function mutateMaintenance(
  client: TrustedRouteClient,
  options: MaintenanceGrantOptions | MaintenanceRevokeOptions | EmbeddingGrantOptions,
  action: "grant" | "revoke" | "grant_embedding",
): Promise<RelevanceMaintenanceAuthorizationInspection> {
  let sourcePluginId: string;
  let authorityScopeDigest: string;
  let embeddingBindingDigest: string | undefined;
  try {
    sourcePluginId = requireIdentifier(
      options.sourcePluginId,
      "Relevance source module",
    );
    authorityScopeDigest = requireDigest(options.authorityScopeDigest);
    if (action === "grant_embedding") {
      embeddingBindingDigest = requireDigest("embeddingBindingDigest" in options ? options.embeddingBindingDigest : undefined);
    }
    if (
      (action !== "revoke" &&
        (!("authorizeExactScope" in options) ||
          options.authorizeExactScope !== true)) ||
      (action === "revoke" &&
        (!("revokeExactScope" in options) || options.revokeExactScope !== true))
    ) {
      throw new TypeError("Exact maintenance authority scope was not confirmed.");
    }
  } catch (error) {
    throw refusedMutation(error);
  }
  let response: unknown;
  try {
    response = await client.post(
      action === "grant_embedding" ? "/api/v1/relevance-federations/embedding-authorizations/grant"
        : `/api/v1/relevance-federations/maintenance-authorizations/${action}`,
      {
        body: {
          source_plugin_id: sourcePluginId,
          authority_scope_digest: authorityScopeDigest,
          ...(embeddingBindingDigest ? { embedding_binding_digest: embeddingBindingDigest } : {}),
          ...(action !== "revoke"
            ? { authorize_exact_scope: true }
            : { revoke_exact_scope: true }),
        },
        signal: options.signal,
        maxResponseBytes: MAX_RESPONSE_BYTES,
      },
    );
  } catch (error) {
    throw classifyMutationFailure(error);
  }
  try {
    const inspection = parseRelevanceMaintenanceAuthorizationInspection(response);
    const route = inspection.routes.find(
      (candidate) => candidate.sourcePluginId === sourcePluginId,
    );
    const expectedState = action === "grant" ? "authorized" : "permission_needed";
    if (action === "grant_embedding") {
      if (!route || route.embeddingBindingDigest !== embeddingBindingDigest ||
        (route.state !== "permission_needed" && route.state !== "authorized")) {
        throw new TypeError("Embedding authorization result is inconsistent.");
      }
    } else if (
      route?.authorityScopeDigest !== authorityScopeDigest ||
      route.state !== expectedState
    ) {
      throw new TypeError("Maintenance authorization result is inconsistent.");
    }
    return inspection;
  } catch {
    throw unknownMutation();
  }
}

async function mutate(
  client: TrustedRouteClient,
  options: GrantOptions | RevokeOptions,
  action: "grant" | "revoke",
): Promise<RelevanceAuthorizationInspection> {
  let focus: RelevanceAuthorizationFocus;
  let sourcePluginId: string;
  let authorityScopeDigest: string;
  try {
    focus = requireFocus(options.focus);
    sourcePluginId = requireIdentifier(
      options.sourcePluginId,
      "Relevance source module",
    );
    authorityScopeDigest = requireDigest(options.authorityScopeDigest);
    if (
      (action === "grant" &&
        (!("authorizeExactScope" in options) ||
          options.authorizeExactScope !== true)) ||
      (action === "revoke" &&
        (!("revokeExactScope" in options) || options.revokeExactScope !== true))
    ) {
      throw new TypeError("Exact relevance authority scope was not confirmed.");
    }
  } catch (error) {
    throw refusedMutation(error);
  }

  const body: Record<string, unknown> = {
    focus_session_id: focus.sessionId,
    source_plugin_id: sourcePluginId,
    authority_scope_digest: authorityScopeDigest,
    ...(action === "grant"
      ? { authorize_exact_scope: true }
      : { revoke_exact_scope: true }),
  };
  if (focus.turnId !== undefined) body.focus_turn_id = focus.turnId;

  let response: unknown;
  try {
    response = await client.post(
      `/api/v1/relevance-federations/authorizations/${action}`,
      {
        body,
        signal: options.signal,
        maxResponseBytes: MAX_RESPONSE_BYTES,
      },
    );
  } catch (error) {
    throw classifyMutationFailure(error);
  }

  try {
    const inspection = parseRelevanceAuthorizationInspection(response);
    const route = inspection.routes.find(
      (candidate) => candidate.sourcePluginId === sourcePluginId,
    );
    const expectedState = action === "grant" ? "authorized" : "permission_needed";
    if (
      route?.authorityScopeDigest !== authorityScopeDigest ||
      route.state !== expectedState
    ) {
      throw new TypeError("Relevance authorization result is inconsistent.");
    }
    return inspection;
  } catch {
    throw unknownMutation();
  }
}

function authorizationPath(focus: RelevanceAuthorizationFocus): string {
  let path =
    "/api/v1/relevance-federations/authorizations" +
    `?focus_session_id=${encodeURIComponent(focus.sessionId)}`;
  if (focus.turnId !== undefined) {
    path += `&focus_turn_id=${encodeURIComponent(focus.turnId)}`;
  }
  return path;
}

function parseRoute(value: unknown): RelevanceAuthorizationRoute {
  const record = allowedRecord(
    value,
    ROUTE_KEYS,
    ["source_plugin_id", "state"],
    "Relevance authorization route is invalid.",
  );
  const sourcePluginId = requireIdentifier(
    record.source_plugin_id,
    "Relevance source module",
  );
  const state = requireEnum(
    record.state,
    ROUTE_STATES,
    "Relevance authorization route state",
  );
  const authorityId = optionalAuthorityId(record.authority_id);
  const authorityModeId = optionalIdentifier(
    record.authority_mode_id,
    "Relevance authority mode",
  );
  const routeKind = optionalEnum(
    record.route_kind,
    ROUTE_KINDS,
    "Relevance route kind",
  );
  const reasonCode = optionalIdentifier(record.reason_code, "Relevance reason");
  const authorityScopeDigest = optionalDigest(record.authority_scope_digest);
  const disclosureClass = optionalEnum(
    record.disclosure_class,
    DISCLOSURE_CLASSES,
    "Relevance disclosure class",
  );
  const destinationId = optionalIdentifier(
    record.destination_id,
    "Relevance destination",
  );
  const dataEgressClass = optionalIdentifier(
    record.data_egress_class,
    "Relevance data-egress class",
  );

  const coordinateFacts = [authorityId, authorityModeId, routeKind];
  const hasCoordinate = coordinateFacts.every((fact) => fact !== undefined);
  if (!hasCoordinate && coordinateFacts.some((fact) => fact !== undefined)) {
    throw new TypeError("Relevance route coordinate is incomplete.");
  }
  const scopeFacts = [
    authorityScopeDigest,
    disclosureClass,
    destinationId,
    dataEgressClass,
  ];
  const hasScope = scopeFacts.every((fact) => fact !== undefined);
  if (!hasScope && scopeFacts.some((fact) => fact !== undefined)) {
    throw new TypeError("Relevance authorization scope is incomplete.");
  }
  if (
    (state === "not_declared" &&
      (hasCoordinate || hasScope || reasonCode !== undefined)) ||
    (state === "not_participating" &&
      (!hasCoordinate || routeKind !== "not_participating" || hasScope || reasonCode !== undefined)) ||
    (state === "unavailable" && reasonCode === undefined) ||
    ((state === "permission_needed" || state === "authorized") &&
      (!hasCoordinate ||
        !hasScope ||
        routeKind === "not_participating" ||
        reasonCode !== undefined)) ||
    (hasScope && (!hasCoordinate || routeKind === "not_participating")) ||
    (routeKind === "not_participating" && state !== "not_participating")
  ) {
    throw new TypeError("Relevance authorization route is inconsistent.");
  }

  return Object.freeze({
    sourcePluginId,
    ...(authorityId === undefined ? {} : { authorityId }),
    ...(authorityModeId === undefined ? {} : { authorityModeId }),
    ...(routeKind === undefined ? {} : { routeKind }),
    state,
    ...(reasonCode === undefined ? {} : { reasonCode }),
    ...(authorityScopeDigest === undefined ? {} : { authorityScopeDigest }),
    ...(disclosureClass === undefined ? {} : { disclosureClass }),
    ...(destinationId === undefined ? {} : { destinationId }),
    ...(dataEgressClass === undefined ? {} : { dataEgressClass }),
  });
}

function parseMaintenanceRoute(value: unknown): RelevanceMaintenanceAuthorizationRoute {
  const record = allowedRecord(
    value,
    MAINTENANCE_ROUTE_KEYS,
    ["source_plugin_id", "state"],
    "Relevance maintenance authorization route is invalid.",
  );
  const sourcePluginId = requireIdentifier(
    record.source_plugin_id,
    "Relevance source module",
  );
  const state = requireEnum(
    record.state,
    MAINTENANCE_STATES,
    "Relevance maintenance authorization state",
  );
  const reasonCode = optionalIdentifier(record.reason_code, "Relevance reason");
  const authorityId = optionalAuthorityId(record.authority_id);
  const authorityModeId = optionalIdentifier(
    record.authority_mode_id,
    "Relevance authority mode",
  );
  const authorityScopeDigest = optionalDigest(record.authority_scope_digest);
  const destinationId = optionalIdentifier(
    record.destination_id,
    "Relevance destination",
  );
  const dataEgressClass = optionalIdentifier(
    record.data_egress_class,
    "Relevance data egress",
  );
  const embeddingRecipientId = optionalIdentifier(
    record.embedding_recipient_id,
    "Embedding recipient",
  );
  const embeddingDataEgressClass = optionalIdentifier(
    record.embedding_data_egress_class,
    "Embedding data egress",
  );
  const embeddingTargetDigest = optionalDigest(record.embedding_target_digest);
  const embeddingBindingDigest = optionalDigest(record.embedding_binding_digest);
  const embeddingPermission = record.embedding_permission === undefined ? undefined : parseEmbeddingPermission(record.embedding_permission);
  const settingsReview = record.settings_review === undefined ? undefined : parseSettingsReview(record.settings_review);
  if ((settingsReview !== undefined) !==
    (state === "unavailable" && reasonCode === "relevance.maintenance.settings_release_stale")) {
    throw new TypeError("Settings review prerequisite is inconsistent.");
  }
  if ((embeddingPermission !== undefined) !==
    (state === "unavailable" && reasonCode === "relevance.maintenance.embedding_permission_needed")) {
    throw new TypeError("Embedding permission prerequisite is inconsistent.");
  }
  const facts = [
    authorityId,
    authorityModeId,
    authorityScopeDigest,
    destinationId,
    dataEgressClass,
    embeddingRecipientId,
    embeddingDataEgressClass,
    embeddingTargetDigest,
    embeddingBindingDigest,
  ];
  const hasFacts = facts.every((fact) => fact !== undefined);
  if (
    (state === "unavailable" &&
      (reasonCode === undefined || facts.some((fact) => fact !== undefined))) ||
    (state !== "unavailable" &&
      (reasonCode !== undefined ||
        !hasFacts ||
        authorityId !== `${sourcePluginId}/${authorityModeId}`))
  ) {
    throw new TypeError("Relevance maintenance authorization route is inconsistent.");
  }
  return Object.freeze({
    sourcePluginId,
    state,
    ...(reasonCode === undefined ? {} : { reasonCode }),
    ...(authorityId === undefined ? {} : { authorityId }),
    ...(authorityModeId === undefined ? {} : { authorityModeId }),
    ...(authorityScopeDigest === undefined ? {} : { authorityScopeDigest }),
    ...(destinationId === undefined ? {} : { destinationId }),
    ...(dataEgressClass === undefined ? {} : { dataEgressClass }),
    ...(embeddingRecipientId === undefined ? {} : { embeddingRecipientId }),
    ...(embeddingDataEgressClass === undefined
      ? {}
      : { embeddingDataEgressClass }),
    ...(embeddingTargetDigest === undefined ? {} : { embeddingTargetDigest }),
    ...(embeddingBindingDigest === undefined ? {} : { embeddingBindingDigest }),
    ...(embeddingPermission === undefined ? {} : { embeddingPermission }),
    ...(settingsReview === undefined ? {} : { settingsReview }),
  });
}

function parseSettingsReview(value: unknown) {
  const keys = ["plugin_id", "saved_version", "current_version"] as const;
  const record = allowedRecord(value, keys, keys, "Settings review prerequisite is invalid.");
  return Object.freeze({
    pluginId: requireIdentifier(record.plugin_id, "Relevance module"),
    savedVersion: boundedString(record.saved_version, 1, 128, "Saved settings version"),
    currentVersion: boundedString(record.current_version, 1, 128, "Active plugin version"),
  });
}

function parseEmbeddingPermission(value: unknown) {
  const record = allowedRecord(value, ["caller_plugin_id", "provider_id", "model_id", "data_egress_class", "authority_scope_digest", "binding_digest", "includes_images"],
    ["caller_plugin_id", "provider_id", "model_id", "data_egress_class", "authority_scope_digest", "binding_digest"],
    "Embedding permission prerequisite is invalid.");
  if (record.includes_images !== undefined && typeof record.includes_images !== "boolean") {
    throw new TypeError("Embedding input modalities are invalid.");
  }
  return Object.freeze({
    ...(record.includes_images === undefined ? {} : { includesImages: record.includes_images as boolean }),
    callerPluginId: requireIdentifier(record.caller_plugin_id, "Embedding caller"),
    providerId: requireIdentifier(record.provider_id, "Embedding provider"),
    modelId: boundedString(record.model_id, 1, 255, "Embedding model"),
    dataEgressClass: requireIdentifier(record.data_egress_class, "Embedding data sharing"),
    authorityScopeDigest: requireDigest(record.authority_scope_digest),
    bindingDigest: requireDigest(record.binding_digest),
  });
}

function requireFocus(value: unknown): RelevanceAuthorizationFocus {
  if (typeof value !== "object" || value === null || Array.isArray(value)) {
    throw new TypeError("Relevance authorization focus is invalid.");
  }
  const record = value as Record<string, unknown>;
  const keys = Object.keys(record);
  if (
    !Object.hasOwn(record, "sessionId") ||
    keys.some((key) => key !== "sessionId" && key !== "turnId")
  ) {
    throw new TypeError("Relevance authorization focus is invalid.");
  }
  const sessionId = requireUuid(record.sessionId, "Focus session");
  const turnId = optionalUuid(record.turnId, "Focus turn");
  return Object.freeze({
    sessionId,
    ...(turnId === undefined ? {} : { turnId }),
  });
}

function classifyMutationFailure(
  error: unknown,
): RelevanceAuthorizationMutationError {
  if (error instanceof RelevanceAuthorizationMutationError) return error;
  if (error instanceof ApiClientError && error.status === 409) {
    return new RelevanceAuthorizationMutationError(
      "conflict",
      "This relevance route changed before the command completed. Refresh its current scope before deciding again.",
    );
  }
  if (
    error instanceof ApiClientError &&
    (error.status === 404 || error.status === 422)
  ) {
    return new RelevanceAuthorizationMutationError(
      "refused",
      "Core refused the exact relevance-authorization command before it completed.",
    );
  }
  return unknownMutation();
}

function refusedMutation(error: unknown): RelevanceAuthorizationMutationError {
  return new RelevanceAuthorizationMutationError(
    "refused",
    error instanceof Error
      ? error.message
      : "The relevance-authorization command was refused before transport.",
  );
}

function unknownMutation(): RelevanceAuthorizationMutationError {
  return new RelevanceAuthorizationMutationError(
    "outcome_unknown",
    "The relevance-authorization outcome is unknown. The command was not retried; refresh the current route before deciding again.",
  );
}

function requireUuid(value: unknown, label: string): string {
  const uuid = boundedString(value, 36, 36, label);
  if (!UUID.test(uuid)) throw new TypeError(`${label} is invalid.`);
  return uuid;
}

function optionalUuid(value: unknown, label: string): string | undefined {
  return value === undefined ? undefined : requireUuid(value, label);
}

function requireIdentifier(value: unknown, label: string): string {
  const identifier = boundedString(value, 1, MAX_ID_LENGTH, label);
  if (!IDENTIFIER.test(identifier)) {
    throw new TypeError(`${label} is invalid.`);
  }
  return identifier;
}

function optionalIdentifier(value: unknown, label: string): string | undefined {
  return value === undefined ? undefined : requireIdentifier(value, label);
}

function optionalAuthorityId(value: unknown): string | undefined {
  if (value === undefined) return undefined;
  const identifier = boundedString(
    value,
    3,
    MAX_AUTHORITY_ID_LENGTH,
    "Relevance authority",
  );
  if (!AUTHORITY_IDENTIFIER.test(identifier)) {
    throw new TypeError("Relevance authority is invalid.");
  }
  return identifier;
}

function requireDigest(value: unknown): string {
  const digest = boundedString(value, 71, 71, "Authority scope digest");
  if (!SHA256.test(digest)) {
    throw new TypeError("Authority scope digest is invalid.");
  }
  return digest;
}

function optionalDigest(value: unknown): string | undefined {
  return value === undefined ? undefined : requireDigest(value);
}

function requireEnum<T extends string>(
  value: unknown,
  values: ReadonlySet<T>,
  label: string,
): T {
  if (typeof value !== "string" || !values.has(value as T)) {
    throw new TypeError(`${label} is invalid.`);
  }
  return value as T;
}

function optionalEnum<T extends string>(
  value: unknown,
  values: ReadonlySet<T>,
  label: string,
): T | undefined {
  return value === undefined ? undefined : requireEnum(value, values, label);
}

function boundedString(
  value: unknown,
  minimum: number,
  maximum: number,
  label: string,
): string {
  if (
    typeof value !== "string" ||
    value.length < minimum ||
    value.length > maximum ||
    value !== value.trim() ||
    value.includes("\0")
  ) {
    throw new TypeError(`${label} is invalid.`);
  }
  return value;
}

function boundedArray(
  value: unknown,
  minimum: number,
  maximum: number,
  label: string,
): unknown[] {
  if (
    !Array.isArray(value) ||
    value.length < minimum ||
    value.length > maximum
  ) {
    throw new TypeError(`${label} are invalid.`);
  }
  return value;
}

function exactRecord(
  value: unknown,
  expectedKeys: readonly string[],
  message: string,
): Record<string, unknown> {
  if (typeof value !== "object" || value === null || Array.isArray(value)) {
    throw new TypeError(message);
  }
  const record = value as Record<string, unknown>;
  const actualKeys = Object.keys(record);
  if (
    actualKeys.length !== expectedKeys.length ||
    !expectedKeys.every((key) => Object.hasOwn(record, key))
  ) {
    throw new TypeError(message);
  }
  return record;
}

function allowedRecord(
  value: unknown,
  allowedKeys: readonly string[],
  requiredKeys: readonly string[],
  message: string,
): Record<string, unknown> {
  if (typeof value !== "object" || value === null || Array.isArray(value)) {
    throw new TypeError(message);
  }
  const record = value as Record<string, unknown>;
  const actualKeys = Object.keys(record);
  if (
    actualKeys.some((key) => !allowedKeys.includes(key)) ||
    requiredKeys.some((key) => !Object.hasOwn(record, key))
  ) {
    throw new TypeError(message);
  }
  return record;
}
