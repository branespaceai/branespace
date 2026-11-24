import {
  ConnectionMutationError,
  type ConnectionDefaultProjection,
  type ConnectionDefaultSelection,
  type ConnectionList,
  type ConnectionOperations,
  type ConnectionRecord,
  type ConnectionStatus,
} from "../../contracts/connections/connections";
import type { JsonValue } from "../../contracts/plugins/pluginSettings";
import { ApiClientError } from "../transport/apiClient";
import type { TrustedRouteClient } from "../transport/trustedRouteClient";

const MAX_RESPONSE_BYTES = 4_194_304;
const MAX_COLLECTION = 500;
const MAX_MAP_ENTRIES = 256;
const MAX_JSON_DEPTH = 16;
const MAX_JSON_ITEMS = 4_096;
const CONNECTION_ID = /^conn_[0-9a-f]{32}$/;
const IDENTIFIER = /^[a-z][a-z0-9_]*(?:\.[a-z][a-z0-9_]*)*$/;
const DIGEST = /^sha256:[0-9a-f]{64}$/;
const SECRET_REF = /^[A-Za-z0-9._-]+:[A-Za-z0-9._-]+$/;
const TIMESTAMP =
  /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,6})?Z$/;
const CONNECTION_STATUSES = new Set<ConnectionStatus>([
  "active",
  "disabled",
  "deleted",
]);
const MUTATION_ACCEPTED_STATUSES = [202, 409, 503] as const;

type ListOptions = Parameters<ConnectionOperations["listConnections"]>[0];
type CreateOptions = Parameters<ConnectionOperations["createConnection"]>[0];
type UpdateOptions = Parameters<ConnectionOperations["updateConnection"]>[0];
type DefaultOptions = Parameters<
  ConnectionOperations["setDefaultConnection"]
>[0];
type ConnectionIdOptions = Parameters<
  ConnectionOperations["disableConnection"]
>[0];

export function createConnectionOperations(
  client: TrustedRouteClient,
): ConnectionOperations {
  return Object.freeze({
    async listConnections(options: ListOptions = {}) {
      return parseConnectionList(
        await client.get("/api/v1/connections", {
          signal: options.signal,
          maxResponseBytes: MAX_RESPONSE_BYTES,
        }),
      );
    },

    async createConnection(options: CreateOptions) {
      let connectionTypeId: string;
      let displayName: string;
      let settings: Readonly<Record<string, JsonValue>>;
      let secretValues: Readonly<Record<string, string>>;
      let explicitSecretRefs: Readonly<Record<string, string>>;
      try {
        connectionTypeId = identifier(
          options.connectionTypeId,
          "Connection type",
        );
        displayName = boundedString(
          options.displayName,
          1,
          255,
          "Connection name",
        );
        settings = jsonObject(options.settings, "Connection settings");
        secretValues = secretValueMap(options.secretValues);
        explicitSecretRefs = secretRefMap(options.explicitSecretRefs);
        if (typeof options.setDefault !== "boolean") {
          throw new TypeError("Connection default selection is invalid.");
        }
      } catch (error) {
        throw refusedMutation(error);
      }
      const response = await mutationRequest(
        () =>
        client.post("/api/v1/connections/onboard", {
          headers: idempotencyHeaders(),
          acceptedStatuses: MUTATION_ACCEPTED_STATUSES,
          body: {
            connection_type_id: connectionTypeId,
            display_name: displayName,
            settings,
            secret_values: secretValues,
            explicit_secret_refs: explicitSecretRefs,
            set_default: options.setDefault,
          },
          signal: options.signal,
          maxResponseBytes: MAX_RESPONSE_BYTES,
        }),
        { ambiguousHttp422: true },
      );
      return proveMutation(() => parseConnectionMutation(response, {
        commandName: "kernel.connections.onboard",
        connectionTypeId,
        expectedStatuses: ["active"],
        onboardingSetDefault: options.setDefault,
      }));
    },

    async updateConnection(options: UpdateOptions) {
      let connectionId: string;
      let displayName: string;
      let settings: Readonly<Record<string, JsonValue>>;
      let secretRefs: Readonly<Record<string, string>>;
      let review: { saved_digest: string; current_digest: string; updated_at: string } | undefined;
      try {
        connectionId = connectionIdentity(options.connectionId);
        displayName = boundedString(
          options.displayName,
          1,
          255,
          "Connection name",
        );
        settings = jsonObject(options.settings, "Connection settings");
        secretRefs = secretRefMap(options.secretRefs);
        if (options.definitionReview) {
          review = {
            saved_digest: digest(options.definitionReview.savedDigest, "Saved connection definition"),
            current_digest: digest(options.definitionReview.currentDigest, "Current connection definition"),
            updated_at: timestamp(options.definitionReview.updatedAt, "Reviewed connection update"),
          };
        }
      } catch (error) {
        throw refusedMutation(error);
      }
      const response = await mutationRequest(() =>
        client.put(`/api/v1/connections/${encodeURIComponent(connectionId)}`, {
          headers: idempotencyHeaders(),
          acceptedStatuses: MUTATION_ACCEPTED_STATUSES,
          body: {
            display_name: displayName,
            settings,
            secret_refs: secretRefs,
            ...(review ? { definition_review: review } : {}),
          },
          signal: options.signal,
          maxResponseBytes: MAX_RESPONSE_BYTES,
        }),
      );
      return proveMutation(() => parseConnectionMutation(response, {
        commandName: "kernel.connections.update",
        connectionId,
        expectedStatuses: ["active", "disabled"],
      }));
    },

    async setDefaultConnection(options: DefaultOptions) {
      let connectionTypeId: string;
      let connectionId: string;
      try {
        connectionTypeId = identifier(
          options.connectionTypeId,
          "Connection type",
        );
        connectionId = connectionIdentity(options.connectionId);
      } catch (error) {
        throw refusedMutation(error);
      }
      const response = await mutationRequest(() =>
        client.put("/api/v1/connection-defaults/global", {
          headers: idempotencyHeaders(),
          acceptedStatuses: MUTATION_ACCEPTED_STATUSES,
          body: {
            connection_type_id: connectionTypeId,
            connection_id: connectionId,
          },
          signal: options.signal,
          maxResponseBytes: MAX_RESPONSE_BYTES,
        }),
      );
      return proveMutation(() =>
        parseDefaultMutation(response, connectionTypeId, connectionId),
      );
    },

    async disableConnection(options: ConnectionIdOptions) {
      let connectionId: string;
      try {
        connectionId = connectionIdentity(options.connectionId);
      } catch (error) {
        throw refusedMutation(error);
      }
      const response = await mutationRequest(() =>
        client.postWithoutBody(
          `/api/v1/connections/${encodeURIComponent(connectionId)}/disable`,
          {
            headers: idempotencyHeaders(),
            acceptedStatuses: MUTATION_ACCEPTED_STATUSES,
            signal: options.signal,
            maxResponseBytes: MAX_RESPONSE_BYTES,
          },
        ),
      );
      return proveMutation(() => parseConnectionMutation(response, {
        commandName: "kernel.connections.disable",
        connectionId,
        expectedStatuses: ["disabled", "deleted"],
      }));
    },

    async deleteConnection(options: ConnectionIdOptions) {
      let connectionId: string;
      try {
        connectionId = connectionIdentity(options.connectionId);
      } catch (error) {
        throw refusedMutation(error);
      }
      const response = await mutationRequest(
        () =>
          client.delete(
            `/api/v1/connections/${encodeURIComponent(connectionId)}`,
            {
              headers: idempotencyHeaders(),
              acceptedStatuses: MUTATION_ACCEPTED_STATUSES,
              body: {},
              signal: options.signal,
              maxResponseBytes: MAX_RESPONSE_BYTES,
            },
          ),
        { ambiguousHttp422: true },
      );
      return proveMutation(() => parseConnectionMutation(response, {
        commandName: "kernel.connections.delete",
        connectionId,
        expectedStatuses: ["deleted"],
      }));
    },
  });
}

export function parseConnectionList(value: unknown): ConnectionList {
  const record = exactRecord(
    value,
    [
      "schema_version",
      "returned_count",
      "default_count",
      "connections",
      "defaults",
    ],
    "Connection list response is invalid.",
  );
  if (record.schema_version !== 1) {
    throw new TypeError("Connection list response version is unsupported.");
  }
  const connections = array(record.connections, "Connection records").map(
    parseConnectionRecord,
  );
  const defaults = array(record.defaults, "Connection defaults").map(
    parseConnectionDefault,
  );
  const returnedCount = count(record.returned_count, "Connection count");
  const defaultCount = count(record.default_count, "Connection default count");
  if (
    connections.length !== returnedCount ||
    defaults.length !== defaultCount ||
    new Set(connections.map((item) => item.connectionId)).size !==
      connections.length ||
    new Set(defaults.map((item) => item.connectionTypeId)).size !==
      defaults.length
  ) {
    throw new TypeError("Connection list response counts are inconsistent.");
  }
  const connectionsById = new Map(
    connections.map((connection) => [connection.connectionId, connection]),
  );
  for (const selection of defaults) {
    if (!selection.available) continue;
    const connection = connectionsById.get(selection.connectionId ?? "");
    if (
      connection === undefined ||
      connection.status !== "active" ||
      connection.connectionTypeId !== selection.connectionTypeId
    ) {
      throw new TypeError("Connection default response is inconsistent.");
    }
  }
  return {
    schemaVersion: 1,
    returnedCount,
    defaultCount,
    connections,
    defaults,
  };
}

export function parseConnectionRecord(value: unknown): ConnectionRecord {
  const record = exactRecord(
    value,
    [
      "connection_id",
      "display_name",
      "connection_type_id",
      "declaring_plugin_id",
      "connection_type_digest",
      "status",
      "settings",
      "secret_refs",
      "created_at",
      "updated_at",
      "disabled_at",
      "deleted_at",
    ],
    "Connection record response is invalid.",
  );
  const status = connectionStatus(record.status);
  const disabledAt = nullableTimestamp(
    record.disabled_at,
    "Connection disable time",
  );
  const deletedAt = nullableTimestamp(record.deleted_at, "Connection delete time");
  if (
    (status === "active" && (disabledAt !== null || deletedAt !== null)) ||
    (status === "disabled" && (disabledAt === null || deletedAt !== null)) ||
    (status === "deleted" && deletedAt === null)
  ) {
    throw new TypeError("Connection record lifecycle is inconsistent.");
  }
  return {
    connectionId: connectionIdentity(record.connection_id),
    displayName: boundedString(
      record.display_name,
      1,
      255,
      "Connection name",
    ),
    connectionTypeId: identifier(record.connection_type_id, "Connection type"),
    declaringPluginId: identifier(
      record.declaring_plugin_id,
      "Connection declaring plugin",
    ),
    connectionTypeDigest: digest(
      record.connection_type_digest,
      "Connection type digest",
    ),
    status,
    settings: jsonObject(record.settings, "Connection settings"),
    secretRefs: secretRefMap(record.secret_refs),
    createdAt: timestamp(record.created_at, "Connection creation time"),
    updatedAt: timestamp(record.updated_at, "Connection update time"),
    disabledAt,
    deletedAt,
  };
}

function parseConnectionDefault(value: unknown): ConnectionDefaultProjection {
  const record = exactRecord(
    value,
    ["connection_type_id", "connection_id", "available", "reason"],
    "Connection default response is invalid.",
  );
  const available = boolean(record.available, "Connection default availability");
  const connectionId =
    record.connection_id === null
      ? null
      : connectionIdentity(record.connection_id);
  const reason = nullableBoundedString(
    record.reason,
    1_024,
    "Connection default reason",
  );
  if (
    (available && (connectionId === null || reason !== null)) ||
    (!available && reason === null)
  ) {
    throw new TypeError("Connection default response is inconsistent.");
  }
  return {
    connectionTypeId: identifier(record.connection_type_id, "Connection type"),
    connectionId,
    available,
    reason,
  };
}

interface ConnectionMutationExpectation {
  readonly commandName: string;
  readonly connectionId?: string;
  readonly connectionTypeId?: string;
  readonly expectedStatuses: readonly ConnectionStatus[];
  readonly onboardingSetDefault?: boolean;
}

function parseConnectionMutation(
  value: unknown,
  expected: ConnectionMutationExpectation,
): ConnectionRecord {
  const onboarding = expected.onboardingSetDefault !== undefined;
  const keys = [
    "command_name",
    "command_origin",
    "result_state",
    "result_reason",
    "idempotency_state",
    "idempotency_reason",
    "idempotency_record_state",
    "idempotency_failure_category",
    "idempotency_failure_reason",
    "event_type",
    ...(onboarding ? ["secret_event_types", "default_set"] : []),
    "already_disabled",
    "already_deleted",
    "connection",
  ];
  const record = exactRecord(
    value,
    keys,
    "Connection mutation response is invalid.",
  );
  parseMutationEnvelope(record, expected.commandName);
  if (onboarding) {
    array(record.secret_event_types, "Connection secret events").forEach(
      (eventType) => identifier(eventType, "Connection secret event"),
    );
    if (record.default_set !== expected.onboardingSetDefault) {
      throw unknownMutation();
    }
  }
  const eventType = nullableIdentifier(record.event_type, "Connection event");
  const alreadyDisabled = nullableBoolean(
    record.already_disabled,
    "Connection disable state",
  );
  const alreadyDeleted = nullableBoolean(
    record.already_deleted,
    "Connection delete state",
  );
  if (record.connection === null) throw unknownMutation();
  const connection = parseConnectionRecord(record.connection);
  if (
    !expected.expectedStatuses.includes(connection.status) ||
    (expected.connectionId !== undefined &&
      connection.connectionId !== expected.connectionId) ||
    (expected.connectionTypeId !== undefined &&
      connection.connectionTypeId !== expected.connectionTypeId)
  ) {
    throw unknownMutation();
  }
  requireConnectionMutationSemantics(
    expected.commandName,
    connection.status,
    eventType,
    alreadyDisabled,
    alreadyDeleted,
  );
  return connection;
}

function requireConnectionMutationSemantics(
  commandName: string,
  status: ConnectionStatus,
  eventType: string | null,
  alreadyDisabled: boolean | null,
  alreadyDeleted: boolean | null,
): void {
  if (alreadyDisabled === null || alreadyDeleted === null) {
    throw unknownMutation();
  }
  if (commandName === "kernel.connections.onboard") {
    if (
      status !== "active" ||
      eventType !== "kernel.connection.created" ||
      alreadyDisabled ||
      alreadyDeleted
    ) {
      throw unknownMutation();
    }
    return;
  }
  if (commandName === "kernel.connections.update") {
    if (
      eventType !== "kernel.connection.updated" ||
      alreadyDisabled ||
      alreadyDeleted
    ) {
      throw unknownMutation();
    }
    return;
  }
  if (commandName === "kernel.connections.disable") {
    const normal =
      status === "disabled" &&
      eventType === "kernel.connection.disabled" &&
      !alreadyDisabled &&
      !alreadyDeleted;
    const previouslyDisabled =
      status === "disabled" &&
      eventType === null &&
      alreadyDisabled &&
      !alreadyDeleted;
    const previouslyDeleted =
      status === "deleted" &&
      eventType === null &&
      !alreadyDisabled &&
      alreadyDeleted;
    if (!normal && !previouslyDisabled && !previouslyDeleted) {
      throw unknownMutation();
    }
    return;
  }
  const normalDelete =
    status === "deleted" &&
    eventType === "kernel.connection.deleted" &&
    !alreadyDisabled &&
    !alreadyDeleted;
  const previouslyDeleted =
    status === "deleted" &&
    eventType === null &&
    !alreadyDisabled &&
    alreadyDeleted;
  if (!normalDelete && !previouslyDeleted) throw unknownMutation();
}

function parseDefaultMutation(
  value: unknown,
  expectedConnectionTypeId: string,
  expectedConnectionId: string,
): ConnectionDefaultSelection {
  const record = exactRecord(
    value,
    [
      "command_name",
      "command_origin",
      "result_state",
      "result_reason",
      "idempotency_state",
      "idempotency_reason",
      "idempotency_record_state",
      "idempotency_failure_category",
      "idempotency_failure_reason",
      "connection_type_id",
      "connection_id",
      "set_at",
    ],
    "Connection default mutation response is invalid.",
  );
  parseMutationEnvelope(record, "kernel.connections.default_set");
  const connectionTypeId = identifier(
    record.connection_type_id,
    "Connection type",
  );
  const connectionId = connectionIdentity(record.connection_id);
  if (
    connectionTypeId !== expectedConnectionTypeId ||
    connectionId !== expectedConnectionId
  ) {
    throw unknownMutation();
  }
  return {
    connectionTypeId,
    connectionId,
    setAt: timestamp(record.set_at, "Connection default selection time"),
  };
}

function parseMutationEnvelope(
  record: Record<string, unknown>,
  expectedCommandName: string,
): void {
  if (
    record.command_name !== expectedCommandName ||
    record.command_origin !== "local.http"
  ) {
    throw unknownMutation();
  }
  const resultState = boundedString(
    record.result_state,
    1,
    64,
    "Connection mutation state",
  );
  boundedString(record.result_reason, 1, 1_024, "Connection mutation reason");
  for (const [value, label] of [
    [record.idempotency_state, "Idempotency state"],
    [record.idempotency_reason, "Idempotency reason"],
    [record.idempotency_record_state, "Idempotency record state"],
    [record.idempotency_failure_category, "Idempotency failure category"],
    [record.idempotency_failure_reason, "Idempotency failure reason"],
  ] as const) {
    nullableBoundedString(value, 1_024, label);
  }
  if (resultState === "idempotency_conflict") {
    throw new ConnectionMutationError(
      "refused",
      "Connection update was refused by the local authority.",
    );
  }
  if (resultState !== "completed") throw unknownMutation();
  if (
    record.idempotency_state !== "reserved" ||
    record.idempotency_record_state !== "completed" ||
    record.idempotency_failure_category !== null ||
    record.idempotency_failure_reason !== null
  ) {
    throw unknownMutation();
  }
}

interface MutationRequestOptions {
  readonly ambiguousHttp422?: boolean;
}

async function mutationRequest(
  request: () => Promise<unknown>,
  options: MutationRequestOptions = {},
): Promise<unknown> {
  try {
    return await request();
  } catch (error) {
    if (error instanceof ConnectionMutationError) throw error;
    throw classifyMutationTransportFailure(error, options);
  }
}

function proveMutation<T>(parser: () => T): T {
  try {
    return parser();
  } catch (error) {
    if (error instanceof ConnectionMutationError) throw error;
    throw unknownMutation();
  }
}

function idempotencyHeaders(): Record<string, string> {
  try {
    return { "Idempotency-Key": crypto.randomUUID() };
  } catch {
    throw new ConnectionMutationError(
      "refused",
      "Connection update could not start.",
    );
  }
}

function classifyMutationTransportFailure(
  error: unknown,
  options: MutationRequestOptions,
): ConnectionMutationError {
  const definitelyRefused =
    error instanceof ApiClientError &&
    (error.kind === "invalid_request" ||
      (error.kind === "http" &&
        error.status !== undefined &&
        [400, 401, 403, 404, 409, 422].includes(error.status) &&
        !(error.status === 422 && options.ambiguousHttp422 === true)));
  if (!definitelyRefused) return new ConnectionMutationError(
    "outcome_unknown", "Connection update outcome is unknown. Refresh before deciding whether to retry.",
  );
  if (error.status === 401 || error.status === 403) return new ConnectionMutationError(
    "refused", "Reconnect to Branespace to manage connections.",
  );
  return new ConnectionMutationError(
    "refused", "Branespace couldn’t apply this change. Reopen the connection to review its current settings.",
  );
}

function refusedMutation(error: unknown): ConnectionMutationError {
  return new ConnectionMutationError(
    "refused",
    error instanceof TypeError
      ? error.message
      : "Connection update was refused before transport.",
  );
}

function unknownMutation(): ConnectionMutationError {
  return new ConnectionMutationError(
    "outcome_unknown",
    "Connection update response could not prove the outcome. Refresh before deciding whether to retry.",
  );
}

function exactRecord(
  value: unknown,
  keys: readonly string[],
  message: string,
): Record<string, unknown> {
  if (typeof value !== "object" || value === null || Array.isArray(value)) {
    throw new TypeError(message);
  }
  const record = value as Record<string, unknown>;
  const actual = Object.keys(record);
  if (
    actual.length !== keys.length ||
    keys.some((key) => !Object.hasOwn(record, key))
  ) {
    throw new TypeError(message);
  }
  return record;
}

function array(value: unknown, label: string): readonly unknown[] {
  if (!Array.isArray(value) || value.length > MAX_COLLECTION) {
    throw new TypeError(`${label} is invalid.`);
  }
  return value;
}

function count(value: unknown, label: string): number {
  if (
    typeof value !== "number" ||
    !Number.isInteger(value) ||
    value < 0 ||
    value > MAX_COLLECTION
  ) {
    throw new TypeError(`${label} is invalid.`);
  }
  return value;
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

function nullableBoundedString(
  value: unknown,
  maximum: number,
  label: string,
): string | null {
  return value === null ? null : boundedString(value, 1, maximum, label);
}

function identifier(value: unknown, label: string): string {
  const result = boundedString(value, 1, 255, label);
  if (!IDENTIFIER.test(result)) throw new TypeError(`${label} is invalid.`);
  return result;
}

function nullableIdentifier(value: unknown, label: string): string | null {
  return value === null ? null : identifier(value, label);
}

function connectionIdentity(value: unknown): string {
  if (typeof value !== "string" || !CONNECTION_ID.test(value)) {
    throw new TypeError("Connection identity is invalid.");
  }
  return value;
}

function digest(value: unknown, label: string): string {
  if (typeof value !== "string" || !DIGEST.test(value)) {
    throw new TypeError(`${label} is invalid.`);
  }
  return value;
}

function connectionStatus(value: unknown): ConnectionStatus {
  if (
    typeof value !== "string" ||
    !CONNECTION_STATUSES.has(value as ConnectionStatus)
  ) {
    throw new TypeError("Connection status is invalid.");
  }
  return value as ConnectionStatus;
}

function boolean(value: unknown, label: string): boolean {
  if (typeof value !== "boolean") throw new TypeError(`${label} is invalid.`);
  return value;
}

function nullableBoolean(value: unknown, label: string): boolean | null {
  return value === null ? null : boolean(value, label);
}

function timestamp(value: unknown, label: string): string {
  const result = boundedString(value, 20, 40, label);
  if (!TIMESTAMP.test(result) || !Number.isFinite(Date.parse(result))) {
    throw new TypeError(`${label} is invalid.`);
  }
  return result;
}

function nullableTimestamp(value: unknown, label: string): string | null {
  return value === null ? null : timestamp(value, label);
}

function jsonObject(
  value: unknown,
  label: string,
): Readonly<Record<string, JsonValue>> {
  const counter = { items: 0 };
  const result = jsonValue(value, 0, counter, label);
  if (typeof result !== "object" || result === null || Array.isArray(result)) {
    throw new TypeError(`${label} must be a JSON object.`);
  }
  return result as Readonly<Record<string, JsonValue>>;
}

function jsonValue(
  value: unknown,
  depth: number,
  counter: { items: number },
  label: string,
): JsonValue {
  counter.items += 1;
  if (depth > MAX_JSON_DEPTH || counter.items > MAX_JSON_ITEMS) {
    throw new TypeError(`${label} exceeds Shell bounds.`);
  }
  if (
    value === null ||
    typeof value === "boolean" ||
    typeof value === "string"
  ) {
    return value;
  }
  if (typeof value === "number" && Number.isFinite(value)) return value;
  if (Array.isArray(value)) {
    return value.map((item) => jsonValue(item, depth + 1, counter, label));
  }
  if (typeof value !== "object" || value === null) {
    throw new TypeError(`${label} contains a non-JSON value.`);
  }
  const result: Record<string, JsonValue> = {};
  const entries = Object.entries(value);
  if (entries.length > MAX_MAP_ENTRIES) {
    throw new TypeError(`${label} exceeds Shell bounds.`);
  }
  for (const [key, item] of entries) {
    result[boundedString(key, 1, 255, `${label} key`)] = jsonValue(
      item,
      depth + 1,
      counter,
      label,
    );
  }
  return result;
}

function secretRefMap(value: unknown): Readonly<Record<string, string>> {
  if (typeof value !== "object" || value === null || Array.isArray(value)) {
    throw new TypeError("Connection secret references are invalid.");
  }
  const entries = Object.entries(value);
  if (entries.length > MAX_MAP_ENTRIES) {
    throw new TypeError("Connection secret references are invalid.");
  }
  const result: Record<string, string> = {};
  for (const [name, reference] of entries) {
    const requirementName = identifier(name, "Connection secret requirement");
    if (typeof reference !== "string" || !SECRET_REF.test(reference)) {
      throw new TypeError("Connection secret reference is invalid.");
    }
    result[requirementName] = reference;
  }
  return result;
}

function secretValueMap(value: unknown): Readonly<Record<string, string>> {
  if (typeof value !== "object" || value === null || Array.isArray(value)) {
    throw new TypeError("Connection secret input is invalid.");
  }
  const entries = Object.entries(value);
  if (entries.length > MAX_MAP_ENTRIES) {
    throw new TypeError("Connection secret input is invalid.");
  }
  const result: Record<string, string> = {};
  for (const [name, secret] of entries) {
    const requirementName = identifier(name, "Connection secret requirement");
    if (
      typeof secret !== "string" ||
      secret.length < 1 ||
      secret.length > 65_536 ||
      secret !== secret.trim() ||
      secret.includes("\0")
    ) {
      throw new TypeError("Connection secret input is invalid.");
    }
    result[requirementName] = secret;
  }
  return result;
}
