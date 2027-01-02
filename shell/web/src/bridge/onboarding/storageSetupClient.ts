import type { StorageSetupAuthority, StorageSetupOperation } from "./storageSetupAuthority";
import { StorageSetupUnavailable } from "./storageSetupAuthority";
import type { CoreStorageInfo, CoreStorageOperations } from "../../contracts/onboarding/coreStorage";
import type { TrustedRouteClient } from "../transport/trustedRouteClient";
import type { BootCredentialState, StorageSetupChoice, StorageSetupDestination, StorageSetupErrorCode, StorageSetupField, StorageSetupIntent, StorageSetupOperations, StorageSetupSnapshot } from "../../contracts/onboarding/storageSetup";

const PROFILES = ["personal-core.v1", "managed-core.model-only.v1"] as const;

/** Normal Shell authority can inspect the running Core, never invoke setup. */
export function createCoreStorageOperations(client: TrustedRouteClient): CoreStorageOperations {
  return Object.freeze({
    async inspect(options: { signal?: AbortSignal } = {}) {
      return parseCoreStorageInfo(await client.get("/api/v1/core-storage", { ...options, maxResponseBytes: 32_768 }));
    },
  });
}

export function parseCoreStorageInfo(value: unknown): CoreStorageInfo {
  try {
    const v = record(value, ["engine", "provider_id", "profile", "available", "home", "store_id", "history_id", "selection_revision", "details"]);
    if (typeof v.available !== "boolean" || !Array.isArray(v.details) || v.details.length > 16) invalid();
    return Object.freeze({
      engine: identifier(v.engine), provider_id: identifier(v.provider_id), profile: identifier(v.profile),
      available: v.available, home: text(v.home, 4096), store_id: uuid(v.store_id), history_id: uuid(v.history_id),
      selection_revision: integer(v.selection_revision),
      details: Object.freeze(v.details.map(item => {
        const row = record(item, ["label", "value", "help"]);
        return Object.freeze({ label: text(row.label, 160), value: text(row.value, 4096), help: text(row.help, 1024, true) });
      })),
    });
  } catch { throw new TypeError("Core storage details are invalid."); }
}
const ERRORS: readonly StorageSetupErrorCode[] = ["setup_busy", "setup_conflict", "setup_recovery_required", "credential_unavailable", "credential_outcome_unknown", "credential_ownership_conflict", "target_unavailable", "postgresql_version_unsupported", "oracle_version_unsupported", "sqlserver_version_unsupported", "sqlserver_snapshot_isolation_required", "operator_permissions_required", "runtime_permissions_required", "runtime_permissions_excessive", "namespace_not_empty", "storage_outcome_unknown", "maintenance_required", "setup_capacity"];
const CREDENTIAL_STATES: readonly BootCredentialState[] = ["unentered", "write_entered", "verified", "delete_entered", "deleted"];
const RESERVED = ["schema", "runtime_secret_ref", "operator_secret_ref"];
const MAX_INTEGER = 2 ** 31 - 1;
function invalid(): never { throw new StorageSetupUnavailable(); }
function record(value: unknown, keys: readonly string[]): Record<string, unknown> {
  if (!value || typeof value !== "object" || Array.isArray(value) ||
    Object.keys(value).sort().join() !== [...keys].sort().join()) invalid();
  return value as Record<string, unknown>;
}
function text(value: unknown, max = 255, empty = false): string {
  if (typeof value !== "string" || (!empty && !value) || value.trim() !== value || value.length > max || /[\x00-\x1f\x7f\uD800-\uDFFF]/u.test(value)) invalid();
  return value;
}
function identifier(value: unknown): string {
  const result = text(value, 128); if (!/^[a-z0-9_.-]+$/.test(result)) invalid(); return result;
}
function fieldKey(value: unknown): string {
  const result = text(value, 64); if (!/^[a-z][a-z0-9_]*$/.test(result) || RESERVED.includes(result)) invalid(); return result;
}
function uuid(value: unknown): string {
  const result = text(value, 36); if (!/^[a-f0-9]{8}-(?:[a-f0-9]{4}-){3}[a-f0-9]{12}$/.test(result)) invalid(); return result;
}
function digest(value: unknown): string {
  const result = text(value, 64); if (!/^[a-f0-9]{64}$/.test(result)) invalid(); return result;
}
function integer(value: unknown, max = Number.MAX_SAFE_INTEGER, min = 1): number {
  if (typeof value !== "number" || !Number.isSafeInteger(value) || value < min || value > max) invalid(); return value;
}
function choice<T extends string>(value: unknown, choices: readonly T[]): T {
  if (typeof value !== "string" || !choices.includes(value as T)) invalid(); return value as T;
}
function parseField(value: unknown): StorageSetupField {
  if (!value || typeof value !== "object" || !("kind" in value)) invalid();
  const guidanceKeys = ["help", "section", "optional", "when"].filter(key => key in value);
  const guidance = value as Record<string, unknown>;
  const help = guidance.help === undefined ? "" : text(guidance.help, 1024, true);
  const section = guidance.section === undefined ? "connection" : choice(guidance.section, ["connection", "accounts", "security"] as const);
  if (guidance.optional !== undefined && typeof guidance.optional !== "boolean") invalid();
  const optional = guidance.optional === true;
  const condition = guidance.when == null ? null : record(guidance.when, ["key", "value"]);
  const when = condition ? { key: fieldKey(condition.key), value: text(condition.value, 64) } : null;
  if (value.kind === "choice") {
    const v = record(value, ["key", "label", "kind", "default", "choices", ...guidanceKeys]);
    if (!Array.isArray(v.choices) || v.choices.length < 1 || v.choices.length > 8) invalid();
    const choices = v.choices.map(item => { const c = record(item, ["value", "label"]); return { value: text(c.value, 64), label: text(c.label, 160) }; });
    if (new Set(choices.map(item => item.value)).size !== choices.length) invalid();
    return Object.freeze({ help, section, optional, when, key: fieldKey(v.key), label: text(v.label, 160), kind: "choice", default: choice(v.default, choices.map(item => item.value)), choices });
  }
  if (value.kind === "text" || value.kind === "certificate") {
    const v = record(value, ["key", "label", "kind", "default", "limit", ...guidanceKeys]);
    const limit = integer(v.limit, value.kind === "certificate" ? 24576 : 1024);
    return Object.freeze({ help, section, optional, when, key: fieldKey(v.key), label: text(v.label, 160), kind: value.kind, default: text(v.default, limit, true), limit });
  }
  const v = record(value, ["key", "label", "kind", "default", "minimum", "maximum", ...guidanceKeys]);
  if (v.kind !== "integer") invalid();
  const minimum = integer(v.minimum, MAX_INTEGER, 0); const maximum = integer(v.maximum, MAX_INTEGER, minimum);
  return Object.freeze({ help, section, optional, when, key: fieldKey(v.key), label: text(v.label, 160), kind: "integer", default: integer(v.default, maximum, minimum), minimum, maximum });
}
function parseChoice(value: unknown): StorageSetupChoice {
  const v = record(value, ["id", "provider_id", "artifact_digest", "label", "engine", "destination_kind", "fields", "available", "unavailable_reason", "is_default"]);
  if (!Array.isArray(v.fields) || v.fields.length > 16 || typeof v.available !== "boolean" || typeof v.is_default !== "boolean") invalid();
  const fields = v.fields.map(parseField); const kind = choice(v.destination_kind, ["local-path", "coordinates"] as const);
  const id = choice(v.id, PROFILES);
  const unavailable_reason = v.unavailable_reason === null ? null : text(v.unavailable_reason, 240);
  if (new Set(fields.map(field => field.key)).size !== fields.length ||
    (v.available && unavailable_reason !== null) ||
    (v.available && ((kind === "local-path") !== (fields.length === 0))) ||
    (v.is_default && (!v.available || id !== "personal-core.v1" || kind !== "local-path"))) invalid();
  return Object.freeze({ id, provider_id: identifier(v.provider_id), artifact_digest: digest(v.artifact_digest), label: text(v.label, 160),
    engine: identifier(v.engine), destination_kind: kind, fields: Object.freeze(fields), available: v.available, unavailable_reason, is_default: v.is_default });
}
export function parseSetupDestination(value: unknown, fields?: readonly StorageSetupField[]): StorageSetupDestination {
  if (!value || typeof value !== "object" || Array.isArray(value)) invalid();
  const entries = Object.entries(value); if (entries.length < 1 || entries.length > 16) invalid();
  const result = Object.fromEntries(entries.map(([key, item]) => [fieldKey(key), typeof item === "string" ? text(item, 24576, true) : integer(item, MAX_INTEGER, 0)]));
  if (fields) {
    record(result, fields.map(field => field.key));
    for (const field of fields) {
      if (field.when && result[field.when.key] !== field.when.value) {
        if (result[field.key] !== field.default) invalid();
        continue;
      }
      if (field.kind === "text" || field.kind === "certificate") text(result[field.key], field.limit, field.optional);
      else if (field.kind === "choice") choice(result[field.key], field.choices.map(item => item.value));
      else if (field.kind === "integer") integer(result[field.key], field.maximum, field.minimum);
    }
  }
  return Object.freeze(result);
}
function parseIntent(value: unknown): StorageSetupIntent {
  const v = record(value, ["intent_id", "revision", "profile", "engine", "provider_id", "artifact_digest", "state", "credentials", "destination"]);
  const destination = v.destination === null ? null : parseSetupDestination(v.destination);
  const credentials = record(v.credentials, destination === null ? [] : ["runtime", "operator"]);
  return Object.freeze({ intent_id: uuid(v.intent_id), revision: integer(v.revision), profile: choice(v.profile, PROFILES),
    engine: identifier(v.engine), provider_id: identifier(v.provider_id), artifact_digest: digest(v.artifact_digest),
    state: choice(v.state, ["planned", "writing", "credentials_verified", "storage_entered", "published", "abandoned"] as const),
    credentials: Object.freeze(destination === null ? {} : {
      runtime: choice(credentials.runtime, CREDENTIAL_STATES), operator: choice(credentials.operator, CREDENTIAL_STATES),
    }), destination });
}
export function parseStorageSetupSnapshot(value: unknown, generationId: string): StorageSetupSnapshot {
  const v = record(value, ["schema", "generation_id", "state", "profiles", "intent", "retained_intents", "recovery", "operation"]);
  if (v.schema !== "branespace.storage_setup.snapshot.v1" || uuid(v.generation_id) !== generationId ||
    !Array.isArray(v.profiles) || v.profiles.length < 1 || v.profiles.length > 19 || !Array.isArray(v.retained_intents) || v.retained_intents.length > 8) invalid();
  const profiles = v.profiles.map(parseChoice);
  if (new Set(profiles.map(profile => `${profile.id}/${profile.provider_id}`)).size !== profiles.length || profiles.filter(profile => profile.is_default).length !== 1) invalid();
  const intent = v.intent === null ? null : parseIntent(v.intent);
  const retained = v.retained_intents.map(parseIntent);
  if (retained.some(row => row.state !== "abandoned") || retained.length + (intent ? 1 : 0) > 8 ||
    new Set([...retained, ...(intent ? [intent] : [])].map(row => row.intent_id)).size !== retained.length + (intent ? 1 : 0)) invalid();
  const testKeys = v.operation && typeof v.operation === "object" && "connection_test_id" in v.operation ? ["connection_test_id"] : [];
  const indexKeys = v.operation && typeof v.operation === "object" && "native_index" in v.operation ? ["native_index"] : [];
  const operation = record(v.operation, ["state", "error_code", ...testKeys, ...indexKeys]);
  const nativeIndex = operation.native_index == null ? null : record(operation.native_index, ["state", "guidance"]);
  if (nativeIndex !== null && (operation.state !== "completed" || operation.error_code !== null)) invalid();
  const recovery = v.recovery === null ? null : record(v.recovery, ["profile", "engine", "provider_id", "artifact_digest", "binding_digest"]);
  return Object.freeze({ schema: "branespace.storage_setup.snapshot.v1", generation_id: generationId,
    state: choice(v.state, ["blank", "setup", "personal_ready", "managed_storage_ready", "recovery_required"] as const),
    profiles: Object.freeze(profiles), intent, retained_intents: Object.freeze(retained),
    recovery: recovery === null ? null : Object.freeze({ profile: choice(recovery.profile, PROFILES), engine: identifier(recovery.engine),
      provider_id: identifier(recovery.provider_id), artifact_digest: digest(recovery.artifact_digest), binding_digest: digest(recovery.binding_digest) }),
    operation: Object.freeze({
      state: choice(operation.state, ["idle", "running", "completed", "unavailable", "outcome_unknown"] as const),
      error_code: operation.error_code === null ? null : choice(operation.error_code, ERRORS),
      ...(operation.connection_test_id == null ? {} : { connection_test_id: uuid(operation.connection_test_id) }),
      ...(nativeIndex === null ? {} : { native_index: Object.freeze({
        state: choice(nativeIndex.state, ["ready", "configuration_required", "unavailable"] as const),
        guidance: choice(nativeIndex.guidance, ["oracle_vector_pool"] as const),
      }) }),
    }) });
}
export function createStorageSetupOperations(authority: StorageSetupAuthority): StorageSetupOperations {
  let renewal: Promise<StorageSetupSnapshot> | undefined;
  async function call(operation: StorageSetupOperation, body: unknown): Promise<StorageSetupSnapshot> {
    const value = await authority.request(operation, body);
    try { return parseStorageSetupSnapshot(value, authority.generationId); }
    catch { throw new StorageSetupUnavailable(operation !== "inspect"); }
  }
  function target(intent: StorageSetupIntent) { return { intent_id: uuid(intent.intent_id), expected_revision: integer(intent.revision) }; }
  return Object.freeze({
    get expiresAt() { return authority.expiresAt; },
    get renewalExpiresAt() { return authority.renewalExpiresAt; },
    canRenew: () => authority.canRenew(), expire: () => authority.expire(), dispose: () => authority.dispose(),
    renew() {
      if (renewal) return Promise.reject(new StorageSetupUnavailable());
      const pending = authority.renew().then(() => call("inspect", {})).finally(() => {
        if (renewal === pending) renewal = undefined;
      });
      renewal = pending;
      return pending;
    },
    // A replacement view may arrive while the original explicit renewal is
    // settling. Join its status read; never issue another renewal or effect.
    inspect: () => renewal ?? call("inspect", {}),
    prepare(provider: StorageSetupChoice, destination: StorageSetupDestination | null) {
      const selected = parseChoice(provider);
      if (!selected.available || (selected.destination_kind === "local-path") !== (destination === null)) invalid();
      return call("prepare", { profile: selected.id, provider_id: selected.provider_id, artifact_digest: selected.artifact_digest,
        destination: destination === null ? null : parseSetupDestination(destination, selected.fields) });
    },
    testConnection(provider: StorageSetupChoice, destination: StorageSetupDestination, passwords: Readonly<Record<"runtime" | "operator", string>>, testId: string) {
      const selected = parseChoice(provider);
      if (!selected.available || selected.destination_kind !== "coordinates") invalid();
      const input = record(passwords, ["runtime", "operator"]);
      for (const value of Object.values(input)) if (typeof value !== "string" || !value || new TextEncoder().encode(value).length > 4096 || value.includes("\0")) invalid();
      return call("test-connection", { profile: selected.id, provider_id: selected.provider_id, artifact_digest: selected.artifact_digest,
        destination: parseSetupDestination(destination, selected.fields), passwords: input, test_id: uuid(testId) }).then(snapshot => {
          if (snapshot.operation.connection_test_id !== testId) throw new StorageSetupUnavailable(true);
          return snapshot;
        });
    },
    create(intent: StorageSetupIntent, passwords: Partial<Record<"runtime" | "operator", string>>) {
      const required = Object.entries(intent.credentials).filter(([, state]) => state === "unentered").map(([role]) => role);
      const input = record(passwords, required);
      for (const value of Object.values(input)) if (typeof value !== "string" || !value || new TextEncoder().encode(value).length > 4096 || value.includes("\0")) invalid();
      return call("create", { ...target(intent), passwords: input });
    },
    reconcile: intent => call("reconcile", target(intent)),
    cleanup: intent => call("cleanup", target(intent)),
    abandon: intent => call("abandon", target(intent)),
    maintain: bindingDigest => call("maintain", { expected_binding_digest: digest(bindingDigest) }),
    async continueToCore(target) {
      let body: object;
      if ("expected_binding_digest" in target) {
        const v = record(target, ["expected_binding_digest"]); body = { expected_binding_digest: digest(v.expected_binding_digest) };
      } else {
        const v = record(target, ["intent_id", "expected_revision"]); body = { intent_id: uuid(v.intent_id), expected_revision: integer(v.expected_revision) };
      }
      const value = await authority.request("continue", body);
      try {
        const v = record(value, ["schema", "generation_id", "state"]);
        if (v.schema !== "branespace.storage_setup.continue.v1" || uuid(v.generation_id) !== authority.generationId || v.state !== "personal_handoff_requested") invalid();
      } catch { throw new StorageSetupUnavailable(true); }
      authority.dispose();
    },
  } satisfies StorageSetupOperations);
}
