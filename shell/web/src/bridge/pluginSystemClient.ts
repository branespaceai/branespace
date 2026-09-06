import { fetchJson, type JsonRequestOptions } from "./apiClient";
import type {
  ActivatedPluginConnectionSecretRequirement,
  ActivatedPluginConnectionType,
  ActivatedSettingsCatalog,
  ContractProfileCatalog,
  PluginInventory,
  PluginInventoryOperations,
  PluginLifecycleProjection,
} from "../contracts/pluginSystem";
import type { JsonValue } from "../contracts/pluginSettings";
import { parsePluginRuntime } from "./pluginRuntimeInventoryParser";
import type { TrustedRouteClient } from "./trustedRouteClient";

const PLUGIN_ID = /^[a-z][a-z0-9_]*(?:\.[a-z][a-z0-9_]*)*$/;
const DECLARATION_ID = /^[a-z][a-z0-9_]*(?:\.[a-z][a-z0-9_]*)*$/;
const VERSION = /^[0-9]+\.[0-9]+\.[0-9]+$/;
const DIGEST = /^sha256:[0-9a-f]{64}$/;
const MAX_COLLECTION = 2_048;
const MAX_JSON_DEPTH = 16;
const MAX_JSON_ITEMS = 4_096;
const PLUGIN_INVENTORY_RESPONSE_BYTE_LIMIT = 4_194_304;
const PREFLIGHT_STATES = ["eligible", "blocked", "skipped"] as const;
const LIFECYCLE_STATES = ["installed", "enabled", "disabled"] as const;
const PREFLIGHT_BLOCKER_CODES = new Set([
  "source_manifest_missing",
  "source_manifest_conflict",
  "activation_manifest_invalid",
  "manifest_path_mismatch",
  "manifest_version_mismatch",
  "required_capability_unavailable",
  "activation_migration_missing",
]);

export async function fetchPluginInventory(
  options: JsonRequestOptions = {},
): Promise<PluginInventory> {
  const requestOptions = pluginInventoryRequestOptions(options);
  return pluginInventoryFromDocuments(
    await Promise.all([
      fetchJson<unknown>("/api/v1/plugins", requestOptions),
      fetchJson<unknown>("/api/v1/plugins/preflight", requestOptions),
      fetchJson<unknown>("/api/v1/plugins/runtime", requestOptions),
    ]),
  );
}

export function createPluginInventoryOperations(
  client: TrustedRouteClient,
): PluginInventoryOperations {
  return Object.freeze({
    async inspectPluginInventory(options = {}) {
      const requestOptions = {
        ...options,
        maxResponseBytes: PLUGIN_INVENTORY_RESPONSE_BYTE_LIMIT,
      };
      return pluginInventoryFromDocuments(
        await Promise.all([
          client.get("/api/v1/plugins", requestOptions),
          client.get("/api/v1/plugins/preflight", requestOptions),
          client.get("/api/v1/plugins/runtime", requestOptions),
        ]),
      );
    },
  });
}

function pluginInventoryFromDocuments(
  documents: readonly [unknown, unknown, unknown],
): PluginInventory {
  const [listJson, preflightJson, runtimeJson] = documents;
  const list = parsePluginList(listJson);
  const preflight = parsePluginPreflight(preflightJson);
  const runtime = parsePluginRuntime(runtimeJson);
  requireInventoryProjectionCoherence(list, preflight, runtime.sourceRoots);
  const preflightById = new Map(
    preflight.entries.map((entry) => [entry.pluginId, entry]),
  );
  const runtimeById = new Map(
    runtime.results.map((entry) => [entry.pluginId, entry]),
  );
  return {
    runtimeGenerationId: runtime.generationId,
    sourceDiscoveredCount: list.sourceDiscoveredCount,
    sourceErrorCount: list.sourceErrorCount,
    sourceConflictCount: list.sourceConflictCount,
    lifecycleRecordCount: list.lifecycleRecordCount,
    lifecycleError: list.lifecycleError,
    activationError: list.activationError,
    runtimeSourceErrorCount: runtime.sourceErrorCount,
    runtimeSourceConflictCount: runtime.sourceConflictCount,
    runtimeLifecycleError: runtime.lifecycleError,
    runtimeActivationError: runtime.activationError,
    runtimeStarted: runtime.started,
    activatedRuntimeIdentityOmittedCount: runtime.activatedPluginOmittedCount,
    activatedRuntimeIdentities: runtime.activatedPlugins,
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

function pluginInventoryRequestOptions(
  options: JsonRequestOptions,
): JsonRequestOptions {
  return {
    ...options,
    maxResponseBytes: Math.min(
      options.maxResponseBytes ?? PLUGIN_INVENTORY_RESPONSE_BYTE_LIMIT,
      PLUGIN_INVENTORY_RESPONSE_BYTE_LIMIT,
    ),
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
  const appHome = requireInventoryOpaqueText(record.app_home, "App home");
  const sourceRoots = parseInventorySourceRoots(record.source_roots);
  const sourceErrors = parsePluginSourceErrors(record.source_errors);
  const sourceConflicts = parsePluginSourceConflicts(record.source_conflicts);
  const lifecycleError = requireNullableInventoryDetail(
    record.lifecycle_error,
    "Lifecycle error",
  );
  const activationError = requireNullableInventoryDetail(
    record.activation_error,
    "Activation error",
  );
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
      const parsed = {
        pluginId: requirePluginId(item.plugin_id),
        name: requireInventoryOpaqueText(item.name, "Plugin name"),
        version: requirePluginVersion(item.version, "Plugin version"),
        sourceDiscovered: requireBoolean(
          item.source_discovered,
          "Source discovery state",
        ),
        sourceVersion: requireNullablePluginVersion(
          item.source_version,
          "Source version",
        ),
        sourceManifestDigest:
          item.source_manifest_digest === null
            ? null
            : requireDigest(item.source_manifest_digest, "Source manifest digest"),
        installed: requireNullableBoolean(item.installed, "Installed state"),
        lifecycleVersion: requireNullablePluginVersion(
          item.lifecycle_version,
          "Lifecycle version",
        ),
        lifecycleState: requireNullableLifecycleState(item.lifecycle_state),
        enabled: requireNullableBoolean(item.enabled, "Enabled state"),
        activated: requireBoolean(item.activated, "Activated state"),
        runtimeLoaded: requireBoolean(item.runtime_loaded, "Runtime state"),
      };
      requirePluginListEntryCoherence(
        parsed,
        requireNullableInventoryOpaqueText(item.manifest_path, "Manifest path"),
        lifecycleError,
      );
      return parsed;
    },
  );
  requireUniquePluginIds(entries, "Plugin list entries");
  const sourceDiscoveredCount = requireCount(
    record.source_discovered_count,
    "Source count",
  );
  const lifecycleRecordCount = requireCount(
    record.lifecycle_record_count,
    "Lifecycle count",
  );
  if (
    entries.filter((entry) => entry.sourceDiscovered).length !==
      sourceDiscoveredCount ||
    entries.filter((entry) => entry.installed === true).length !==
      lifecycleRecordCount
  ) {
    throw new TypeError("Plugin list counts are inconsistent.");
  }
  const sourceErrorCount = requireCount(
    record.source_error_count,
    "Source errors",
  );
  const sourceConflictCount = requireCount(
    record.source_conflict_count,
    "Source conflicts",
  );
  if (
    sourceErrors.length !== sourceErrorCount ||
    sourceConflicts.length !== sourceConflictCount
  ) {
    throw new TypeError("Plugin list source diagnostic counts are inconsistent.");
  }
  if (activationError !== null && entries.some((entry) => entry.activated)) {
    throw new TypeError("Plugin list activation state is inconsistent.");
  }
  return {
    appHome,
    sourceRoots,
    sourceDiscoveredCount,
    sourceErrorCount,
    sourceConflictCount,
    sourceErrors,
    sourceConflicts,
    lifecycleRecordCount,
    lifecycleError,
    activationError,
    entries,
  };
}

function parsePluginPreflight(value: unknown) {
  const record = requireRecord(value, "Plugin preflight");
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
    "eligible_count",
    "blocked_count",
    "skipped_count",
    "entries",
  ]);
  const appHome = requireInventoryOpaqueText(record.app_home, "App home");
  const sourceRoots = parseInventorySourceRoots(record.source_roots);
  const sourceErrors = parsePluginSourceErrors(record.source_errors);
  const sourceConflicts = parsePluginSourceConflicts(record.source_conflicts);
  const lifecycleError = requireNullableInventoryDetail(
    record.lifecycle_error,
    "Lifecycle error",
  );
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
      const lifecycleState = requireLifecycleState(item.lifecycle_state);
      const state = requirePreflightState(item.preflight_state);
      const manifestVersion = requireNullablePluginVersion(
        item.manifest_version,
        "Preflight manifest version",
      );
      const manifestPath = requireNullableInventoryOpaqueText(
        item.manifest_path,
        "Preflight manifest path",
      );
      const blockers = requireArray(
        item.blockers,
        "Preflight blockers",
      ).map(
        (blocker) => {
          const blockerRecord = requireRecord(blocker, "Preflight blocker");
          requireKeys(blockerRecord, ["code", "detail"]);
          return {
            code: requirePreflightBlockerCode(blockerRecord.code),
            detail: requireInventoryOpaqueText(
              blockerRecord.detail,
              "Blocker detail",
            ),
          };
        },
      );
      const parsed = {
        pluginId: requirePluginId(item.plugin_id),
        name: requireInventoryOpaqueText(item.name, "Plugin name"),
        lifecycleState,
        lifecycleVersion: requirePluginVersion(
          item.lifecycle_version,
          "Lifecycle version",
        ),
        state,
        manifestVersion,
        manifestPath,
        blockers,
      };
      requirePluginPreflightEntryCoherence(parsed);
      return parsed;
    },
  );
  requireUniquePluginIds(entries, "Plugin preflight entries");
  const sourceDiscoveredCount = requireCount(
    record.source_discovered_count,
    "Source count",
  );
  const sourceErrorCount = requireCount(
    record.source_error_count,
    "Source errors",
  );
  const sourceConflictCount = requireCount(
    record.source_conflict_count,
    "Source conflicts",
  );
  const lifecycleRecordCount = requireCount(
    record.lifecycle_record_count,
    "Lifecycle count",
  );
  const eligibleCount = requireCount(record.eligible_count, "Eligible count");
  const blockedCount = requireCount(record.blocked_count, "Blocked count");
  const skippedCount = requireCount(record.skipped_count, "Skipped count");
  if (
    sourceErrors.length !== sourceErrorCount ||
    sourceConflicts.length !== sourceConflictCount
  ) {
    throw new TypeError(
      "Plugin preflight source diagnostic counts are inconsistent.",
    );
  }
  if (
    entries.length !== lifecycleRecordCount ||
    entries.filter((entry) => entry.state === "eligible").length !==
      eligibleCount ||
    entries.filter((entry) => entry.state === "blocked").length !==
      blockedCount ||
    entries.filter((entry) => entry.state === "skipped").length !== skippedCount
  ) {
    throw new TypeError("Plugin preflight counts are inconsistent.");
  }
  if (
    lifecycleError !== null &&
    (lifecycleRecordCount !== 0 ||
      entries.length !== 0 ||
      eligibleCount !== 0 ||
      blockedCount !== 0 ||
      skippedCount !== 0)
  ) {
    throw new TypeError("Plugin preflight lifecycle state is inconsistent.");
  }
  return {
    appHome,
    sourceRoots,
    sourceDiscoveredCount,
    sourceErrorCount,
    sourceConflictCount,
    sourceErrors,
    sourceConflicts,
    lifecycleRecordCount,
    lifecycleError,
    eligibleCount,
    blockedCount,
    skippedCount,
    entries,
  };
}

function parseInventorySourceRoots(value: unknown): readonly string[] {
  return requireArray(value, "Plugin source roots").map((root) =>
    requireInventoryOpaqueText(root, "Plugin source root"),
  );
}

function parsePluginSourceErrors(value: unknown) {
  return requireArray(value, "Plugin source errors").map((entry) => {
    const record = requireRecord(entry, "Plugin source error");
    requireKeys(record, ["manifest_path", "message"]);
    return {
      manifestPath: requireInventoryOpaqueText(
        record.manifest_path,
        "Source error manifest path",
      ),
      message: requireInventoryOpaqueText(
        record.message,
        "Source error message",
      ),
    };
  });
}

function parsePluginSourceConflicts(value: unknown) {
  return requireArray(value, "Plugin source conflicts").map((entry) => {
    const record = requireRecord(entry, "Plugin source conflict");
    requireKeys(record, ["canonical_id", "manifest_paths"]);
    const manifestPaths = requireArray(
      record.manifest_paths,
      "Source conflict manifest paths",
    ).map((path) =>
      requireInventoryOpaqueText(path, "Source conflict manifest path"),
    );
    if (manifestPaths.length < 2) {
      throw new TypeError("Plugin source conflict paths are inconsistent.");
    }
    return {
      canonicalId: requirePluginId(record.canonical_id),
      manifestPaths,
    };
  });
}

function requireInventoryProjectionCoherence(
  list: ReturnType<typeof parsePluginList>,
  preflight: ReturnType<typeof parsePluginPreflight>,
  runtimeSourceRoots: readonly string[],
): void {
  if (
    list.appHome !== preflight.appHome ||
    !sameStringSequence(list.sourceRoots, preflight.sourceRoots) ||
    !sameStringSequence(list.sourceRoots, runtimeSourceRoots) ||
    list.sourceDiscoveredCount !== preflight.sourceDiscoveredCount ||
    list.sourceErrorCount !== preflight.sourceErrorCount ||
    list.sourceConflictCount !== preflight.sourceConflictCount ||
    list.lifecycleRecordCount !== preflight.lifecycleRecordCount ||
    list.lifecycleError !== preflight.lifecycleError ||
    !sameSourceErrors(list.sourceErrors, preflight.sourceErrors) ||
    !sameSourceConflicts(list.sourceConflicts, preflight.sourceConflicts)
  ) {
    throw new TypeError("Plugin inventory projections are inconsistent.");
  }

  const lifecycleEntries = list.entries.filter(
    (entry) => entry.installed === true,
  );
  const preflightById = new Map(
    preflight.entries.map((entry) => [entry.pluginId, entry]),
  );
  if (
    lifecycleEntries.length !== preflight.entries.length ||
    lifecycleEntries.some((entry) => {
      const candidate = preflightById.get(entry.pluginId);
      return (
        candidate === undefined ||
        candidate.lifecycleVersion !== entry.lifecycleVersion ||
        candidate.lifecycleState !== entry.lifecycleState
      );
    })
  ) {
    throw new TypeError("Plugin inventory lifecycle projections are inconsistent.");
  }
}

function sameStringSequence(
  left: readonly string[],
  right: readonly string[],
): boolean {
  return (
    left.length === right.length &&
    left.every((value, index) => value === right[index])
  );
}

function sameSourceErrors(
  left: readonly { readonly manifestPath: string; readonly message: string }[],
  right: readonly { readonly manifestPath: string; readonly message: string }[],
): boolean {
  return (
    left.length === right.length &&
    left.every(
      (value, index) =>
        value.manifestPath === right[index]?.manifestPath &&
        value.message === right[index]?.message,
    )
  );
}

function sameSourceConflicts(
  left: readonly {
    readonly canonicalId: string;
    readonly manifestPaths: readonly string[];
  }[],
  right: readonly {
    readonly canonicalId: string;
    readonly manifestPaths: readonly string[];
  }[],
): boolean {
  return (
    left.length === right.length &&
    left.every(
      (value, index) =>
        value.canonicalId === right[index]?.canonicalId &&
        sameStringSequence(
          value.manifestPaths,
          right[index]?.manifestPaths ?? [],
        ),
    )
  );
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

function requirePluginListEntryCoherence(
  entry: {
    readonly version: string;
    readonly sourceDiscovered: boolean;
    readonly sourceVersion: string | null;
    readonly sourceManifestDigest: string | null;
    readonly installed: boolean | null;
    readonly lifecycleVersion: string | null;
    readonly lifecycleState: string | null;
    readonly enabled: boolean | null;
    readonly activated: boolean;
  },
  manifestPath: string | null,
  lifecycleError: string | null,
): void {
  const hasCompleteSourceIdentity =
    manifestPath !== null &&
    entry.sourceVersion !== null &&
    entry.sourceManifestDigest !== null;
  if (entry.sourceDiscovered !== hasCompleteSourceIdentity) {
    throw new TypeError("Plugin list source identity is inconsistent.");
  }
  if (
    entry.version !==
    (entry.sourceDiscovered ? entry.sourceVersion : entry.lifecycleVersion)
  ) {
    throw new TypeError("Plugin list version identity is inconsistent.");
  }

  if (lifecycleError !== null) {
    if (
      entry.installed !== null ||
      entry.lifecycleVersion !== null ||
      entry.lifecycleState !== null ||
      entry.enabled !== null ||
      entry.activated
    ) {
      throw new TypeError("Plugin list lifecycle identity is inconsistent.");
    }
  } else if (entry.installed === false) {
    if (
      entry.lifecycleVersion !== null ||
      entry.lifecycleState !== null ||
      entry.enabled !== false ||
      entry.activated
    ) {
      throw new TypeError("Plugin list lifecycle identity is inconsistent.");
    }
  } else if (entry.installed === true) {
    if (
      entry.lifecycleVersion === null ||
      entry.lifecycleState === null ||
      !(LIFECYCLE_STATES as readonly string[]).includes(entry.lifecycleState) ||
      entry.enabled !== (entry.lifecycleState === "enabled")
    ) {
      throw new TypeError("Plugin list lifecycle identity is inconsistent.");
    }
  } else {
    throw new TypeError("Plugin list lifecycle identity is inconsistent.");
  }

  if (!entry.sourceDiscovered && entry.installed !== true) {
    throw new TypeError("Plugin list entry identity is inconsistent.");
  }
  if (
    entry.activated &&
    (!entry.sourceDiscovered ||
      entry.installed !== true ||
      entry.lifecycleState !== "enabled" ||
      entry.enabled !== true)
  ) {
    throw new TypeError("Plugin list activation state is inconsistent.");
  }
}

function requirePluginPreflightEntryCoherence(entry: {
  readonly lifecycleState: string;
  readonly state: string;
  readonly manifestVersion: string | null;
  readonly manifestPath: string | null;
  readonly blockers: readonly unknown[];
}): void {
  if (
    entry.manifestVersion !== null &&
    entry.manifestPath === null
  ) {
    throw new TypeError("Plugin preflight manifest identity is inconsistent.");
  }
  if (entry.state === "eligible") {
    if (
      entry.lifecycleState !== "enabled" ||
      entry.blockers.length !== 0 ||
      entry.manifestVersion === null ||
      entry.manifestPath === null
    ) {
      throw new TypeError("Plugin preflight state is inconsistent.");
    }
    return;
  }
  if (entry.state === "skipped") {
    if (
      entry.lifecycleState === "enabled" ||
      entry.blockers.length !== 0 ||
      entry.manifestVersion !== null ||
      entry.manifestPath !== null
    ) {
      throw new TypeError("Plugin preflight state is inconsistent.");
    }
    return;
  }
  if (entry.lifecycleState !== "enabled" || entry.blockers.length === 0) {
    throw new TypeError("Plugin preflight state is inconsistent.");
  }
}

function requireUniquePluginIds(
  entries: readonly { readonly pluginId: string }[],
  label: string,
): void {
  if (new Set(entries.map((entry) => entry.pluginId)).size !== entries.length) {
    throw new TypeError(`${label} are duplicated.`);
  }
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

function requirePluginId(value: unknown): string {
  const pluginId = requireInventoryOpaqueText(value, "Plugin identity");
  if (!PLUGIN_ID.test(pluginId)) {
    throw new TypeError("Plugin identity is invalid.");
  }
  return pluginId;
}

function requirePluginVersion(value: unknown, label: string): string {
  const version = requireInventoryOpaqueText(value, label);
  if (!VERSION.test(version)) {
    throw new TypeError(`${label} is invalid.`);
  }
  return version;
}

function requireNullablePluginVersion(
  value: unknown,
  label: string,
): string | null {
  return value === null ? null : requirePluginVersion(value, label);
}

function requireLifecycleState(value: unknown): string {
  const state = requireInventoryOpaqueText(value, "Lifecycle state");
  if (!(LIFECYCLE_STATES as readonly string[]).includes(state)) {
    throw new TypeError("Lifecycle state is invalid.");
  }
  return state;
}

function requireNullableLifecycleState(value: unknown): string | null {
  return value === null ? null : requireLifecycleState(value);
}

function requirePreflightState(value: unknown): string {
  const state = requireInventoryOpaqueText(value, "Preflight state");
  if (!(PREFLIGHT_STATES as readonly string[]).includes(state)) {
    throw new TypeError("Preflight state is invalid.");
  }
  return state;
}

function requirePreflightBlockerCode(value: unknown): string {
  const code = requireInventoryOpaqueText(value, "Blocker code");
  if (!PREFLIGHT_BLOCKER_CODES.has(code)) {
    throw new TypeError("Blocker code is invalid.");
  }
  return code;
}

function requireInventoryOpaqueText(value: unknown, label: string): string {
  if (
    typeof value !== "string" ||
    value.length === 0 ||
    value !== value.trim() ||
    utf8ByteLength(value) > PLUGIN_INVENTORY_RESPONSE_BYTE_LIMIT
  ) {
    throw new TypeError(`${label} is invalid.`);
  }
  return value;
}

function requireNullableInventoryOpaqueText(
  value: unknown,
  label: string,
): string | null {
  return value === null ? null : requireInventoryOpaqueText(value, label);
}

function requireNullableInventoryDetail(
  value: unknown,
  label: string,
): string | null {
  if (value === null) return null;
  if (
    typeof value !== "string" ||
    utf8ByteLength(value) > PLUGIN_INVENTORY_RESPONSE_BYTE_LIMIT
  ) {
    throw new TypeError(`${label} is invalid.`);
  }
  return value;
}

function utf8ByteLength(value: string): number {
  return new TextEncoder().encode(value).byteLength;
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
