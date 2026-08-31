import { fetchJson, type JsonRequestOptions } from "./apiClient";
import type {
  ActivatedPluginConnectionSecretRequirement,
  ActivatedPluginConnectionType,
  ActivatedSettingsCatalog,
  ContractProfileCatalog,
  PluginInventory,
  PluginLifecycleProjection,
} from "../contracts/pluginSystem";
import type { JsonValue } from "../contracts/pluginSettings";

const PLUGIN_ID = /^[a-z0-9]+(?:[._-][a-z0-9]+)*$/;
const DECLARATION_ID = /^[a-z][a-z0-9_]*(?:\.[a-z][a-z0-9_]*)*$/;
const DIGEST = /^sha256:[0-9a-f]{64}$/;
const MAX_COLLECTION = 2_048;
const MAX_JSON_DEPTH = 16;
const MAX_JSON_ITEMS = 4_096;

export async function fetchPluginInventory(
  options: JsonRequestOptions = {},
): Promise<PluginInventory> {
  const [listJson, preflightJson, runtimeJson] = await Promise.all([
    fetchJson<unknown>("/api/v1/plugins", options),
    fetchJson<unknown>("/api/v1/plugins/preflight", options),
    fetchJson<unknown>("/api/v1/plugins/runtime", options),
  ]);
  const list = parsePluginList(listJson);
  const preflight = parsePluginPreflight(preflightJson);
  const runtime = parsePluginRuntime(runtimeJson);
  const preflightById = new Map(
    preflight.entries.map((entry) => [entry.pluginId, entry]),
  );
  const runtimeById = new Map(
    runtime.results.map((entry) => [entry.pluginId, entry]),
  );
  return {
    sourceDiscoveredCount: list.sourceDiscoveredCount,
    sourceErrorCount: list.sourceErrorCount,
    sourceConflictCount: list.sourceConflictCount,
    lifecycleRecordCount: list.lifecycleRecordCount,
    lifecycleError: list.lifecycleError,
    activationError: list.activationError,
    runtimeStarted: runtime.started,
    entries: list.entries.map((entry): PluginLifecycleProjection => {
      const preflightEntry = preflightById.get(entry.pluginId);
      const runtimeEntry = runtimeById.get(entry.pluginId);
      return {
        ...entry,
        preflightState: preflightEntry?.state ?? null,
        preflightBlockers: preflightEntry?.blockers ?? [],
        runtimeState: runtimeEntry?.state ?? null,
        runtimeDetail: runtimeEntry?.detail ?? null,
      };
    }),
  };
}

export async function fetchActivatedSettingsCatalog(
  options: JsonRequestOptions = {},
): Promise<ActivatedSettingsCatalog> {
  return parseActivatedSettingsCatalog(
    await fetchJson<unknown>("/api/v1/activated-plugin-contracts", options),
  );
}

export async function fetchContractProfiles(
  options: JsonRequestOptions = {},
): Promise<ContractProfileCatalog> {
  return parseContractProfiles(
    await fetchJson<unknown>("/api/v1/plugin-contracts", options),
  );
}

function parsePluginList(value: unknown) {
  const record = requireRecord(value, "Plugin list");
  requireKeys(record, [
    "app_home",
    "source_roots",
    "source_discovered_count",
    "source_error_count",
    "source_conflict_count",
    "source_errors",
    "source_conflicts",
    "lifecycle_record_count",
    "lifecycle_error",
    "activation_error",
    "entries",
  ]);
  const entries = requireArray(record.entries, "Plugin list entries").map(
    (entry) => {
      const item = requireRecord(entry, "Plugin list entry");
      requireKeys(item, [
        "plugin_id",
        "name",
        "version",
        "source_discovered",
        "manifest_path",
        "source_version",
        "source_manifest_digest",
        "installed",
        "lifecycle_version",
        "lifecycle_state",
        "enabled",
        "activated",
        "runtime_loaded",
      ]);
      return {
        pluginId: requirePluginId(item.plugin_id),
        name: requireString(item.name, 1, 255, "Plugin name"),
        version: requireString(item.version, 1, 255, "Plugin version"),
        sourceDiscovered: requireBoolean(
          item.source_discovered,
          "Source discovery state",
        ),
        sourceVersion: requireNullableString(
          item.source_version,
          255,
          "Source version",
        ),
        sourceManifestDigest:
          item.source_manifest_digest === null
            ? null
            : requireDigest(item.source_manifest_digest, "Source manifest digest"),
        installed: requireNullableBoolean(item.installed, "Installed state"),
        lifecycleVersion: requireNullableString(
          item.lifecycle_version,
          255,
          "Lifecycle version",
        ),
        lifecycleState: requireNullableString(
          item.lifecycle_state,
          64,
          "Lifecycle state",
        ),
        enabled: requireNullableBoolean(item.enabled, "Enabled state"),
        activated: requireBoolean(item.activated, "Activated state"),
        runtimeLoaded: requireBoolean(item.runtime_loaded, "Runtime state"),
      };
    },
  );
  return {
    sourceDiscoveredCount: requireCount(
      record.source_discovered_count,
      "Source count",
    ),
    sourceErrorCount: requireCount(record.source_error_count, "Source errors"),
    sourceConflictCount: requireCount(
      record.source_conflict_count,
      "Source conflicts",
    ),
    lifecycleRecordCount: requireCount(
      record.lifecycle_record_count,
      "Lifecycle count",
    ),
    lifecycleError: requireNullableString(
      record.lifecycle_error,
      1_024,
      "Lifecycle error",
    ),
    activationError: requireNullableString(
      record.activation_error,
      1_024,
      "Activation error",
    ),
    entries,
  };
}

function parsePluginPreflight(value: unknown) {
  const record = requireRecord(value, "Plugin preflight");
  const entries = requireArray(record.entries, "Plugin preflight entries").map(
    (entry) => {
      const item = requireRecord(entry, "Plugin preflight entry");
      requireKeys(item, [
        "plugin_id",
        "name",
        "lifecycle_state",
        "lifecycle_version",
        "preflight_state",
        "manifest_version",
        "manifest_path",
        "blockers",
      ]);
      return {
        pluginId: requirePluginId(item.plugin_id),
        state: requireString(
          item.preflight_state,
          1,
          64,
          "Preflight state",
        ),
        blockers: requireArray(item.blockers, "Preflight blockers").map(
          (blocker) => {
            const blockerRecord = requireRecord(blocker, "Preflight blocker");
            requireKeys(blockerRecord, ["code", "detail"]);
            return {
              code: requireString(
                blockerRecord.code,
                1,
                128,
                "Blocker code",
              ),
              detail: requireString(
                blockerRecord.detail,
                1,
                1_024,
                "Blocker detail",
              ),
            };
          },
        ),
      };
    },
  );
  return { entries };
}

function parsePluginRuntime(value: unknown) {
  const record = requireRecord(value, "Plugin runtime");
  const results = requireArray(record.plugin_results, "Plugin runtime results").map(
    (entry) => {
      const item = requireRecord(entry, "Plugin runtime result");
      requireKeys(item, [
        "plugin_id",
        "state",
        "detail",
        "provider_ids",
        "provider_handler_ids",
      ]);
      requireStringArray(item.provider_ids, "Provider identities");
      requireStringArray(item.provider_handler_ids, "Provider handlers");
      return {
        pluginId: requirePluginId(item.plugin_id),
        state: requireString(item.state, 1, 64, "Runtime result state"),
        detail: requireString(item.detail, 1, 1_024, "Runtime result detail"),
      };
    },
  );
  return {
    started: requireBoolean(record.started, "Runtime started state"),
    results,
  };
}

function parseActivatedSettingsCatalog(value: unknown): ActivatedSettingsCatalog {
  const record = requireRecord(value, "Activated contract catalog");
  const schemas = requireArray(
    record.settings_schemas,
    "Activated settings schemas",
  ).map((entry) => {
    const item = requireRecord(entry, "Activated settings schema");
    requireKeys(item, ["plugin_id", "schema"]);
    return {
      pluginId: requirePluginId(item.plugin_id),
      schema: validateJson(item.schema),
    };
  });
  const settingsSchemaCount = requireCount(
    record.settings_schema_count,
    "Activated settings schema count",
  );
  if (schemas.length !== settingsSchemaCount) {
    throw new TypeError("Activated settings schema count is inconsistent.");
  }
  const connectionTypes = requireArray(
    record.connection_types,
    "Activated connection types",
  ).map(parseActivatedConnectionType);
  const connectionTypeCount = requireCount(
    record.connection_type_count,
    "Activated connection type count",
  );
  if (connectionTypes.length !== connectionTypeCount) {
    throw new TypeError("Activated connection type count is inconsistent.");
  }
  return {
    activatedPluginCount: requireCount(
      record.activated_plugin_count,
      "Activated plugin count",
    ),
    settingsSchemaCount,
    connectionTypeCount,
    lifecycleError: requireNullableString(
      record.lifecycle_error,
      1_024,
      "Lifecycle error",
    ),
    activationError: requireNullableString(
      record.activation_error,
      1_024,
      "Activation error",
    ),
    schemas,
    connectionTypes,
  };
}

function parseActivatedConnectionType(
  value: unknown,
): ActivatedPluginConnectionType {
  const record = requireRecord(value, "Activated connection type");
  requireKeys(record, [
    "plugin_id",
    "connection_type_id",
    "display_name",
    "aliases",
    "settings_schema",
    "secret_requirements",
    "advertised_roles",
    "default_recommended",
    "digest",
  ]);
  const settingsSchema = validateJson(record.settings_schema);
  if (
    typeof settingsSchema !== "object" ||
    settingsSchema === null ||
    Array.isArray(settingsSchema)
  ) {
    throw new TypeError("Connection settings schema is invalid.");
  }
  return {
    pluginId: requirePluginId(record.plugin_id),
    connectionTypeId: requireDeclarationId(
      record.connection_type_id,
      "Connection type identity",
    ),
    displayName: requireString(
      record.display_name,
      1,
      255,
      "Connection type name",
    ),
    aliases: requireUniqueDeclarationIds(record.aliases, "Connection aliases"),
    settingsSchema,
    secretRequirements: parseSecretRequirements(record.secret_requirements),
    advertisedRoles: requireUniqueDeclarationIds(
      record.advertised_roles,
      "Connection advertised roles",
    ),
    defaultRecommended: requireBoolean(
      record.default_recommended,
      "Connection default recommendation",
    ),
    digest: requireDigest(record.digest, "Connection type digest"),
  };
}

function parseSecretRequirements(
  value: unknown,
): readonly ActivatedPluginConnectionSecretRequirement[] {
  const record = requireRecord(value, "Connection secret requirements");
  if (Object.keys(record).length > MAX_COLLECTION) {
    throw new TypeError("Connection secret requirements are invalid.");
  }
  return Object.entries(record)
    .sort(([left], [right]) => left.localeCompare(right))
    .map(([name, requirement]) => {
      const item = requireRecord(requirement, "Connection secret requirement");
      requireKeys(item, ["kind", "required", "display_name"]);
      return {
        name: requireDeclarationId(name, "Connection secret requirement name"),
        kind: requireDeclarationId(
          item.kind,
          "Connection secret requirement kind",
        ),
        required: requireBoolean(
          item.required,
          "Connection secret requirement state",
        ),
        displayName: requireString(
          item.display_name,
          1,
          255,
          "Connection secret requirement name",
        ),
      };
    });
}

function parseContractProfiles(value: unknown): ContractProfileCatalog {
  const record = requireRecord(value, "Plugin contract catalog");
  const profiles = requireArray(
    record.capability_contract_packages,
    "Capability contract packages",
  ).map((entry) => {
    const item = requireRecord(entry, "Capability contract package");
    requireKeys(item, [
      "source_root",
      "manifest_path",
      "declared_steward_plugin_id",
      "contract_id",
      "capability_name",
      "contract_digest",
      "profile_id",
      "media_type",
      "semantic_profile_digest",
      "request_schema_id",
      "request_schema_language",
      "request_schema_digest",
      "response_schema_id",
      "response_schema_language",
      "response_schema_digest",
    ]);
    return {
      profileId: requireString(item.profile_id, 1, 255, "Profile identity"),
      contractId: requireString(item.contract_id, 1, 255, "Contract identity"),
      capabilityName: requireString(
        item.capability_name,
        1,
        255,
        "Capability name",
      ),
      stewardPluginId: requirePluginId(item.declared_steward_plugin_id),
      mediaType: requireString(item.media_type, 1, 255, "Media type"),
      contractDigest: requireDigest(item.contract_digest, "Contract digest"),
      requestSchemaId: requireString(
        item.request_schema_id,
        1,
        255,
        "Request schema",
      ),
      responseSchemaId: requireString(
        item.response_schema_id,
        1,
        255,
        "Response schema",
      ),
    };
  });
  return {
    structurallyValid: requireBoolean(
      record.capability_contract_catalog_structurally_valid,
      "Contract catalog validity",
    ),
    allReferencesResolved: requireBoolean(
      record.capability_contract_all_references_resolved,
      "Contract references state",
    ),
    profiles,
  };
}

function requireRecord(
  value: unknown,
  label: string,
): Record<string, unknown> {
  if (typeof value !== "object" || value === null || Array.isArray(value)) {
    throw new TypeError(`${label} response is invalid.`);
  }
  return value as Record<string, unknown>;
}

function requireKeys(
  record: Record<string, unknown>,
  keys: readonly string[],
): void {
  const actual = Object.keys(record);
  if (
    actual.length !== keys.length ||
    !keys.every((key) => Object.hasOwn(record, key))
  ) {
    throw new TypeError("Core projection shape is invalid.");
  }
}

function requireArray(value: unknown, label: string): readonly unknown[] {
  if (!Array.isArray(value) || value.length > MAX_COLLECTION) {
    throw new TypeError(`${label} is invalid.`);
  }
  return value;
}

function requireCount(value: unknown, label: string): number {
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

function requireBoolean(value: unknown, label: string): boolean {
  if (typeof value !== "boolean") {
    throw new TypeError(`${label} is invalid.`);
  }
  return value;
}

function requireNullableBoolean(
  value: unknown,
  label: string,
): boolean | null {
  return value === null ? null : requireBoolean(value, label);
}

function requireString(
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

function requireNullableString(
  value: unknown,
  maximum: number,
  label: string,
): string | null {
  return value === null ? null : requireString(value, 1, maximum, label);
}

function requireStringArray(value: unknown, label: string): readonly string[] {
  return requireArray(value, label).map((item) =>
    requireString(item, 1, 255, label),
  );
}

function requirePluginId(value: unknown): string {
  const pluginId = requireString(value, 1, 255, "Plugin identity");
  if (!PLUGIN_ID.test(pluginId)) {
    throw new TypeError("Plugin identity is invalid.");
  }
  return pluginId;
}

function requireDeclarationId(value: unknown, label: string): string {
  const identifier = requireString(value, 1, 255, label);
  if (!DECLARATION_ID.test(identifier)) {
    throw new TypeError(`${label} is invalid.`);
  }
  return identifier;
}

function requireUniqueDeclarationIds(
  value: unknown,
  label: string,
): readonly string[] {
  const identifiers = requireArray(value, label).map((item) =>
    requireDeclarationId(item, label),
  );
  if (new Set(identifiers).size !== identifiers.length) {
    throw new TypeError(`${label} is invalid.`);
  }
  return identifiers;
}

function requireDigest(value: unknown, label: string): string {
  const digest = requireString(value, 71, 71, label);
  if (!DIGEST.test(digest)) {
    throw new TypeError(`${label} is invalid.`);
  }
  return digest;
}

function validateJson(value: unknown): JsonValue {
  const counter = { items: 0 };
  return validateJsonAtDepth(value, 0, counter);
}

function validateJsonAtDepth(
  value: unknown,
  depth: number,
  counter: { items: number },
): JsonValue {
  counter.items += 1;
  if (depth > MAX_JSON_DEPTH || counter.items > MAX_JSON_ITEMS) {
    throw new TypeError("Settings schema exceeds Shell bounds.");
  }
  if (
    value === null ||
    typeof value === "boolean" ||
    typeof value === "string"
  ) {
    return value;
  }
  if (typeof value === "number" && Number.isFinite(value)) {
    return value;
  }
  if (Array.isArray(value)) {
    return value.map((item) => validateJsonAtDepth(item, depth + 1, counter));
  }
  const record = requireRecord(value, "JSON value");
  const result: Record<string, JsonValue> = {};
  for (const [key, item] of Object.entries(record)) {
    result[requireString(key, 1, 255, "JSON key")] = validateJsonAtDepth(
      item,
      depth + 1,
      counter,
    );
  }
  return result;
}
