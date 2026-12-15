import type { ActivatedPluginRuntimeIdentity } from "../../contracts/plugins/pluginSystem";

const PLUGIN_ID = /^[a-z][a-z0-9_]*(?:\.[a-z][a-z0-9_]*)*$/;
const DECLARATION_ID = /^[a-z][a-z0-9_]*(?:\.[a-z][a-z0-9_]*)*$/;
const DIGEST = /^sha256:[0-9a-f]{64}$/;
const CANONICAL_UUID =
  /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/;
const RUNTIME_COLLECTION_LIMIT = 4_096;
const RUNTIME_IDENTITY_BYTE_LIMIT = 1_048_576;
const RUNTIME_RESPONSE_BYTE_LIMIT = 4_194_304;
const RISK_CLASSES = [
  "low",
  "medium",
  "high",
  "critical",
  "physical.observe",
  "physical.simulate",
  "physical.actuate",
  "physical.emergency_stop",
] as const;
const RUNTIME_LOAD_STATES = [
  "loaded",
  "skipped_not_activated",
  "skipped_no_runtime_entrypoint",
  "failed_import",
  "failed_entrypoint",
  "failed_provider_validation",
] as const;
const RUNTIME_LOAD_COUNT_FIELDS = {
  loaded: "loaded_plugin_count",
  skipped_not_activated: "skipped_not_activated_count",
  skipped_no_runtime_entrypoint: "skipped_no_runtime_entrypoint_count",
  failed_import: "failed_import_count",
  failed_entrypoint: "failed_entrypoint_count",
  failed_provider_validation: "failed_provider_validation_count",
} as const;

type RuntimeLoadState = (typeof RUNTIME_LOAD_STATES)[number];

interface RuntimeLoadResult {
  readonly pluginId: string;
  readonly state: RuntimeLoadState;
  readonly detail: string;
  readonly providerIds: readonly string[];
  readonly providerHandlerIds: readonly string[];
}

interface ActiveRuntimeProvider {
  readonly providerId: string;
  readonly providerPluginId: string;
  readonly capabilityName: string;
  readonly riskClass: string;
  readonly handlerRegistered: boolean;
}

interface ProviderContractRuntimeSidecar {
  readonly providerId: string;
  readonly providerPluginId: string;
  readonly capabilityName: string;
  readonly activatedManifestDigest: string;
  readonly runtimeArtifactRevision: string;
  readonly stewardPluginId: string;
  readonly contractId: string;
  readonly contractDigest: string;
}

export interface ParsedPluginRuntime {
  readonly providerContracts: readonly ProviderContractRuntimeSidecar[];
  readonly generationId: string;
  readonly sourceRoots: readonly string[];
  readonly sourceErrorCount: number;
  readonly sourceConflictCount: number;
  readonly lifecycleError: string | null;
  readonly activationError: string | null;
  readonly started: boolean;
  readonly activatedPluginOmittedCount: number;
  readonly results: readonly RuntimeLoadResult[];
  readonly activatedPlugins: readonly ActivatedPluginRuntimeIdentity[];
}

export function parsePluginRuntime(value: unknown): ParsedPluginRuntime {
  const record = requireRecord(value, "Plugin runtime");
  requireKeys(record, [
    "runtime_generation_id",
    "source_roots",
    "source_error_count",
    "source_conflict_count",
    "lifecycle_error",
    "activation_error",
    "loaded_plugin_count",
    "skipped_not_activated_count",
    "skipped_no_runtime_entrypoint_count",
    "failed_import_count",
    "failed_entrypoint_count",
    "failed_provider_validation_count",
    "active_provider_count",
    "provider_handler_count",
    "provider_contract_sidecar_count",
    "provider_contract_sidecar_omitted_count",
    "activated_plugin_count",
    "activated_plugin_omitted_count",
    "app_lifecycle_hook_count",
    "started",
    "app_lifecycle_ready_delivery",
    "plugin_results",
    "active_providers",
    "provider_contract_sidecars",
    "activated_plugins",
    "app_lifecycle_hooks",
  ]);
  const sourceRoots = requireRuntimeArray(
    record.source_roots,
    "Plugin runtime source roots",
  ).map((root) =>
    requireRuntimeOpaqueText(root, "Plugin runtime source root"),
  );
  const sourceErrorCount = requireRuntimeCount(
    record.source_error_count,
    "Plugin runtime source errors",
  );
  const sourceConflictCount = requireRuntimeCount(
    record.source_conflict_count,
    "Plugin runtime source conflicts",
  );
  const lifecycleError = requireNullableRuntimeDetail(
    record.lifecycle_error,
    "Plugin runtime lifecycle error",
  );
  const activationError = requireNullableRuntimeDetail(
    record.activation_error,
    "Plugin runtime activation error",
  );
  const results = parseRuntimeLoadResults(record.plugin_results);
  verifyRuntimeLoadStateCounts(record, results);

  const activeProviders = parseActiveRuntimeProviders(record.active_providers);
  verifyActiveProviderCounts(record, activeProviders);
  verifyProviderPublication(results, activeProviders);

  const sidecars = parseProviderContractRuntimeSidecars(
    record.provider_contract_sidecars,
  );
  verifyIdentityCollectionCount(
    sidecars.length,
    requireRuntimeCount(
      record.provider_contract_sidecar_count,
      "Provider contract sidecar count",
    ),
    requireRuntimeCount(
      record.provider_contract_sidecar_omitted_count,
      "Provider contract sidecar omitted count",
    ),
    "Provider contract sidecar count is inconsistent.",
  );
  requireIdentityByteBound(
    sidecars,
    (sidecar) => [
      sidecar.providerId,
      sidecar.providerPluginId,
      sidecar.capabilityName,
      sidecar.activatedManifestDigest,
      sidecar.runtimeArtifactRevision,
      sidecar.stewardPluginId,
      sidecar.contractId,
      sidecar.contractDigest,
    ],
    "Provider contract sidecars",
  );

  const lifecycleHooks = parseAppLifecycleRuntimeHooks(
    record.app_lifecycle_hooks,
  );
  const lifecycleHookCount = requireRuntimeCount(
    record.app_lifecycle_hook_count,
    "App lifecycle hook count",
  );
  if (lifecycleHooks.length !== lifecycleHookCount) {
    throw new TypeError("App lifecycle hook count is inconsistent.");
  }
  const started = requireBoolean(record.started, "Runtime started state");
  const readyDelivery = parseAppLifecycleReadyDelivery(
    record.app_lifecycle_ready_delivery,
  );
  if (started !== (readyDelivery !== null)) {
    throw new TypeError("Plugin runtime started state is inconsistent.");
  }
  if (
    readyDelivery !== null &&
    !sameIdentitySet(
      readyDelivery.hookIdentities,
      lifecycleHooks.map(appLifecycleHookIdentity),
    )
  ) {
    throw new TypeError("App lifecycle ready delivery is inconsistent.");
  }

  const activatedPlugins = parseActivatedPluginRuntimeIdentities(
    record.activated_plugins,
  );
  const activatedPluginCount = requireRuntimeCount(
    record.activated_plugin_count,
    "Activated plugin count",
  );
  const activatedPluginOmittedCount = requireRuntimeCount(
    record.activated_plugin_omitted_count,
    "Activated plugin runtime identity omitted count",
  );
  verifyIdentityCollectionCount(
    activatedPlugins.length,
    activatedPluginCount,
    activatedPluginOmittedCount,
    "Activated plugin runtime identity count is inconsistent.",
  );
  requireIdentityByteBound(
    activatedPlugins,
    (identity) => [
      identity.pluginId,
      identity.manifestDigest,
      identity.runtimeArtifactRevision,
    ],
    "Activated plugin runtime identities",
  );
  verifyProviderContractSidecars(sidecars, activeProviders, activatedPlugins);
  return {
    providerContracts: sidecars,
    generationId: requireRuntimeGenerationId(record.runtime_generation_id),
    sourceRoots,
    sourceErrorCount,
    sourceConflictCount,
    lifecycleError,
    activationError,
    started,
    activatedPluginOmittedCount,
    results,
    activatedPlugins,
  };
}

function parseRuntimeLoadResults(value: unknown): readonly RuntimeLoadResult[] {
  const results = requireRuntimeArray(value, "Plugin runtime results").map(
    (entry): RuntimeLoadResult => {
      const item = requireRecord(entry, "Plugin runtime result");
      requireKeys(item, [
        "plugin_id",
        "state",
        "detail",
        "provider_ids",
        "provider_handler_ids",
      ]);
      const state = requireString(item.state, 1, 64, "Runtime result state");
      if (!isRuntimeLoadState(state)) {
        throw new TypeError("Runtime result state is invalid.");
      }
      return {
        pluginId: requirePluginId(item.plugin_id),
        state,
        detail: requireRuntimeDetail(item.detail, "Runtime result detail"),
        providerIds: requireUniqueRuntimeOpaqueTexts(
          item.provider_ids,
          "Provider identities",
        ),
        providerHandlerIds: requireUniqueRuntimeOpaqueTexts(
          item.provider_handler_ids,
          "Provider handlers",
        ),
      };
    },
  );
  requireUniqueObjectPluginIds(results, "Plugin runtime results");
  return results;
}

function verifyRuntimeLoadStateCounts(
  record: Record<string, unknown>,
  results: readonly RuntimeLoadResult[],
): void {
  const stateCounts = new Map<RuntimeLoadState, number>(
    RUNTIME_LOAD_STATES.map((state) => [state, 0]),
  );
  for (const result of results) {
    stateCounts.set(result.state, (stateCounts.get(result.state) ?? 0) + 1);
  }
  for (const state of RUNTIME_LOAD_STATES) {
    const count = requireRuntimeCount(
      record[RUNTIME_LOAD_COUNT_FIELDS[state]],
      `Plugin runtime ${state} count`,
    );
    if (stateCounts.get(state) !== count) {
      throw new TypeError("Plugin runtime result counts are inconsistent.");
    }
  }
}

function parseActiveRuntimeProviders(
  value: unknown,
): readonly ActiveRuntimeProvider[] {
  const providers = requireRuntimeArray(value, "Active providers").map(
    (entry): ActiveRuntimeProvider => {
      const item = requireRecord(entry, "Active provider");
      requireKeys(item, [
        "provider_id",
        "provider_plugin_id",
        "capability_name",
        "risk_class",
        "handler_registered",
      ]);
      return {
        providerId: requireRuntimeOpaqueText(item.provider_id, "Provider identity"),
        providerPluginId: requirePluginId(item.provider_plugin_id),
        handlerRegistered: requireBoolean(
          item.handler_registered,
          "Provider handler state",
        ),
        capabilityName: requireRuntimeIdentifier(
          item.capability_name,
          "Provider capability",
        ),
        riskClass: requireRiskClass(item.risk_class),
      };
    },
  );
  if (
    new Set(providers.map((provider) => provider.providerId)).size !==
    providers.length
  ) {
    throw new TypeError("Active provider identities are duplicated.");
  }
  return providers;
}

function verifyActiveProviderCounts(
  record: Record<string, unknown>,
  activeProviders: readonly ActiveRuntimeProvider[],
): void {
  const activeProviderCount = requireRuntimeCount(
    record.active_provider_count,
    "Active provider count",
  );
  const providerHandlerCount = requireRuntimeCount(
    record.provider_handler_count,
    "Provider handler count",
  );
  const handlerBackedProviderCount = activeProviders.filter(
    (provider) => provider.handlerRegistered,
  ).length;
  // The aggregate counts registrations; several facet handlers may share one
  // active provider identity, whose projection exposes only one boolean.
  if (
    activeProviders.length !== activeProviderCount ||
    providerHandlerCount < handlerBackedProviderCount
  ) {
    throw new TypeError("Active provider runtime counts are inconsistent.");
  }
}

function verifyProviderPublication(
  results: readonly RuntimeLoadResult[],
  activeProviders: readonly ActiveRuntimeProvider[],
): void {
  const resultsByPlugin = new Map(
    results.map((result) => [result.pluginId, result]),
  );
  const providersByPlugin = new Map<string, ActiveRuntimeProvider[]>();
  for (const provider of activeProviders) {
    const owner = resultsByPlugin.get(provider.providerPluginId);
    if (owner?.state !== "loaded") {
      throw new TypeError("Plugin runtime provider publication is inconsistent.");
    }
    const owned = providersByPlugin.get(provider.providerPluginId) ?? [];
    owned.push(provider);
    providersByPlugin.set(provider.providerPluginId, owned);
  }
  for (const result of results) {
    const providers = providersByPlugin.get(result.pluginId) ?? [];
    if (
      !sameIdentitySet(
        result.providerIds,
        providers.map((provider) => provider.providerId),
      ) ||
      !sameIdentitySet(
        result.providerHandlerIds,
        providers
          .filter((provider) => provider.handlerRegistered)
          .map((provider) => provider.providerId),
      )
    ) {
      throw new TypeError("Plugin runtime provider publication is inconsistent.");
    }
  }
}

function parseProviderContractRuntimeSidecars(
  value: unknown,
): readonly ProviderContractRuntimeSidecar[] {
  const sidecars = requireRuntimeArray(value, "Provider contract sidecars").map(
    (entry): ProviderContractRuntimeSidecar => {
      const item = requireRecord(entry, "Provider contract sidecar");
      requireKeys(item, [
        "provider_id",
        "provider_plugin_id",
        "capability_name",
        "activated_manifest_digest",
        "runtime_artifact_revision",
        "steward_plugin_id",
        "contract_id",
        "contract_digest",
      ]);
      return {
        providerId: requireSidecarIdentifier(
          item.provider_id,
          "Provider sidecar provider identity",
        ),
        providerPluginId: requireSidecarIdentifier(
          item.provider_plugin_id,
          "Provider sidecar plugin identity",
        ),
        capabilityName: requireSidecarIdentifier(
          item.capability_name,
          "Provider sidecar capability",
        ),
        activatedManifestDigest: requireDigest(
          item.activated_manifest_digest,
          "Provider sidecar manifest digest",
        ),
        runtimeArtifactRevision: requireDigest(
          item.runtime_artifact_revision,
          "Provider sidecar runtime artifact revision",
        ),
        stewardPluginId: requireSidecarIdentifier(
          item.steward_plugin_id,
          "Provider sidecar steward identity",
        ),
        contractId: requireSidecarIdentifier(
          item.contract_id,
          "Provider sidecar contract identity",
        ),
        contractDigest: requireDigest(
          item.contract_digest,
          "Provider sidecar contract digest",
        ),
      };
    },
  );
  const identities = sidecars.map((sidecar) =>
    [
      sidecar.providerId,
      sidecar.stewardPluginId,
      sidecar.contractId,
      sidecar.contractDigest,
    ].join("\0"),
  );
  if (new Set(identities).size !== identities.length) {
    throw new TypeError("Provider contract sidecar identities are duplicated.");
  }
  return sidecars;
}

function verifyProviderContractSidecars(
  sidecars: readonly ProviderContractRuntimeSidecar[],
  activeProviders: readonly ActiveRuntimeProvider[],
  activatedPlugins: readonly ActivatedPluginRuntimeIdentity[],
): void {
  const providersById = new Map(
    activeProviders.map((provider) => [provider.providerId, provider]),
  );
  const activationsByPluginId = new Map(
    activatedPlugins.map((activation) => [activation.pluginId, activation]),
  );
  for (const sidecar of sidecars) {
    const provider = providersById.get(sidecar.providerId);
    const activation = activationsByPluginId.get(sidecar.providerPluginId);
    if (
      provider === undefined ||
      provider.providerPluginId !== sidecar.providerPluginId ||
      provider.capabilityName !== sidecar.capabilityName ||
      activation === undefined ||
      activation.manifestDigest !== sidecar.activatedManifestDigest ||
      activation.runtimeArtifactRevision === null ||
      activation.runtimeArtifactRevision !== sidecar.runtimeArtifactRevision ||
      !sidecar.contractId.startsWith(`${sidecar.capabilityName}.`)
    ) {
      throw new TypeError("Provider contract sidecar publication is inconsistent.");
    }
  }
}

function parseAppLifecycleRuntimeHooks(value: unknown) {
  const hooks = requireRuntimeArray(value, "App lifecycle hooks").map(
    (entry) => {
      const item = requireRecord(entry, "App lifecycle hook");
      requireKeys(item, ["hook_id", "hook_plugin_id", "signal_name"]);
      return {
        hookId: requireRuntimeOpaqueText(
          item.hook_id,
          "App lifecycle hook identity",
        ),
        pluginId: requirePluginId(item.hook_plugin_id),
        signalName: requireExactReadySignal(item.signal_name),
      };
    },
  );
  const identities = hooks.map(
    (hook) => `${hook.pluginId}\0${hook.hookId}\0${hook.signalName}`,
  );
  if (new Set(identities).size !== identities.length) {
    throw new TypeError("App lifecycle hook identities are duplicated.");
  }
  return hooks;
}

function parseAppLifecycleReadyDelivery(value: unknown) {
  if (value === null) return null;
  const record = requireRecord(value, "App lifecycle ready delivery");
  requireKeys(record, [
    "signal_name",
    "delivered_count",
    "skipped_count",
    "failed_count",
    "hook_results",
  ]);
  requireExactReadySignal(record.signal_name);
  const hookResults = requireRuntimeArray(
    record.hook_results,
    "App lifecycle ready hook results",
  ).map((entry) => {
    const item = requireRecord(entry, "App lifecycle ready hook result");
    requireKeys(item, [
      "hook_id",
      "hook_plugin_id",
      "signal_name",
      "state",
      "detail",
    ]);
    const state = requireString(
      item.state,
      1,
      64,
      "App lifecycle delivery state",
    );
    if (!["delivered", "skipped_no_handler", "failed"].includes(state)) {
      throw new TypeError("App lifecycle delivery state is invalid.");
    }
    const hookId = requireRuntimeOpaqueText(
      item.hook_id,
      "App lifecycle delivery hook identity",
    );
    const pluginId = requirePluginId(item.hook_plugin_id);
    const signalName = requireExactReadySignal(item.signal_name);
    requireRuntimeOpaqueText(item.detail, "App lifecycle delivery detail");
    return {
      state,
      identity: appLifecycleHookIdentity({ hookId, pluginId, signalName }),
    };
  });
  const hookIdentities = hookResults.map((result) => result.identity);
  if (new Set(hookIdentities).size !== hookIdentities.length) {
    throw new TypeError("App lifecycle delivery identities are duplicated.");
  }
  const expectedCounts = {
    delivered: requireRuntimeCount(
      record.delivered_count,
      "Delivered hook count",
    ),
    skipped_no_handler: requireRuntimeCount(
      record.skipped_count,
      "Skipped hook count",
    ),
    failed: requireRuntimeCount(record.failed_count, "Failed hook count"),
  };
  for (const [state, count] of Object.entries(expectedCounts)) {
    if (hookResults.filter((result) => result.state === state).length !== count) {
      throw new TypeError("App lifecycle delivery counts are inconsistent.");
    }
  }
  return { hookIdentities };
}

function appLifecycleHookIdentity(hook: {
  readonly hookId: string;
  readonly pluginId: string;
  readonly signalName: string;
}): string {
  return `${hook.pluginId}\0${hook.hookId}\0${hook.signalName}`;
}

function parseActivatedPluginRuntimeIdentities(
  value: unknown,
): readonly ActivatedPluginRuntimeIdentity[] {
  const activatedPlugins = requireRuntimeArray(
    value,
    "Activated plugin runtime identities",
  ).map((entry): ActivatedPluginRuntimeIdentity => {
    const item = requireRecord(entry, "Activated plugin runtime identity");
    requireKeys(item, [
      "plugin_id",
      "manifest_digest",
      "runtime_artifact_revision",
    ]);
    return {
      pluginId: requirePluginId(item.plugin_id),
      manifestDigest: requireDigest(
        item.manifest_digest,
        "Activated plugin manifest digest",
      ),
      runtimeArtifactRevision:
        item.runtime_artifact_revision === null
          ? null
          : requireDigest(
              item.runtime_artifact_revision,
              "Activated plugin runtime artifact revision",
            ),
    };
  });
  requireUniqueObjectPluginIds(
    activatedPlugins,
    "Activated plugin runtime identities",
  );
  return activatedPlugins;
}

function verifyIdentityCollectionCount(
  returnedCount: number,
  totalCount: number,
  omittedCount: number,
  message: string,
): void {
  if (
    !Number.isSafeInteger(returnedCount + omittedCount) ||
    returnedCount + omittedCount !== totalCount
  ) {
    throw new TypeError(message);
  }
}

function requireIdentityByteBound<T>(
  values: readonly T[],
  fields: (value: T) => readonly (string | null)[],
  label: string,
): void {
  const encoder = new TextEncoder();
  let usedBytes = 0;
  for (const value of values) {
    for (const field of fields(value)) {
      if (field !== null) usedBytes += encoder.encode(field).byteLength;
    }
    if (usedBytes > RUNTIME_IDENTITY_BYTE_LIMIT) {
      throw new TypeError(`${label} exceed the runtime inspection byte bound.`);
    }
  }
}

function isRuntimeLoadState(value: string): value is RuntimeLoadState {
  return (RUNTIME_LOAD_STATES as readonly string[]).includes(value);
}

function sameIdentitySet(
  left: readonly string[],
  right: readonly string[],
): boolean {
  if (left.length !== right.length) return false;
  const rightSet = new Set(right);
  return left.every((identity) => rightSet.has(identity));
}

function requireExactReadySignal(value: unknown): string {
  const signal = requireString(value, 1, 255, "App lifecycle signal");
  if (signal !== "app.lifecycle.ready") {
    throw new TypeError("App lifecycle signal is invalid.");
  }
  return signal;
}

function requireUniqueObjectPluginIds(
  entries: readonly { readonly pluginId: string }[],
  label: string,
): void {
  if (new Set(entries.map((entry) => entry.pluginId)).size !== entries.length) {
    throw new TypeError(`${label} are duplicated.`);
  }
}

function requireUniqueRuntimeOpaqueTexts(
  value: unknown,
  label: string,
): readonly string[] {
  const identifiers = requireRuntimeArray(value, label).map((item) =>
    requireRuntimeOpaqueText(item, label),
  );
  if (new Set(identifiers).size !== identifiers.length) {
    throw new TypeError(`${label} are duplicated.`);
  }
  return identifiers;
}

function requireRuntimeGenerationId(value: unknown): string {
  const generationId = requireString(
    value,
    36,
    36,
    "Runtime generation identity",
  );
  if (!CANONICAL_UUID.test(generationId)) {
    throw new TypeError("Runtime generation identity is invalid.");
  }
  return generationId;
}

function requireRuntimeOpaqueText(value: unknown, label: string): string {
  if (
    typeof value !== "string" ||
    value.length === 0 ||
    value !== value.trim() ||
    utf8ByteLength(value) > RUNTIME_RESPONSE_BYTE_LIMIT
  ) {
    throw new TypeError(`${label} is invalid.`);
  }
  return value;
}

function requireRuntimeDetail(value: unknown, label: string): string {
  if (
    typeof value !== "string" ||
    utf8ByteLength(value) > RUNTIME_RESPONSE_BYTE_LIMIT
  ) {
    throw new TypeError(`${label} is invalid.`);
  }
  return value;
}

function requireNullableRuntimeDetail(
  value: unknown,
  label: string,
): string | null {
  return value === null ? null : requireRuntimeDetail(value, label);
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

function requireRuntimeArray(
  value: unknown,
  label: string,
): readonly unknown[] {
  if (!Array.isArray(value) || value.length > RUNTIME_COLLECTION_LIMIT) {
    throw new TypeError(`${label} is invalid.`);
  }
  return value;
}

function requireRuntimeCount(value: unknown, label: string): number {
  if (
    typeof value !== "number" ||
    !Number.isSafeInteger(value) ||
    value < 0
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

function requirePluginId(value: unknown): string {
  const pluginId = requireRuntimeOpaqueText(value, "Plugin identity");
  if (!PLUGIN_ID.test(pluginId)) {
    throw new TypeError("Plugin identity is invalid.");
  }
  return pluginId;
}

function requireRuntimeIdentifier(value: unknown, label: string): string {
  const identifier = requireRuntimeOpaqueText(value, label);
  if (!DECLARATION_ID.test(identifier)) {
    throw new TypeError(`${label} is invalid.`);
  }
  return identifier;
}

function requireSidecarIdentifier(value: unknown, label: string): string {
  const identifier = requireRuntimeIdentifier(value, label);
  if (utf8ByteLength(identifier) > 255) {
    throw new TypeError(`${label} is invalid.`);
  }
  return identifier;
}

function utf8ByteLength(value: string): number {
  return new TextEncoder().encode(value).byteLength;
}

function requireRiskClass(value: unknown): string {
  const riskClass = requireString(value, 1, 64, "Provider risk class");
  if (!(RISK_CLASSES as readonly string[]).includes(riskClass)) {
    throw new TypeError("Provider risk class is invalid.");
  }
  return riskClass;
}

function requireDigest(value: unknown, label: string): string {
  const digest = requireString(value, 71, 71, label);
  if (!DIGEST.test(digest)) {
    throw new TypeError(`${label} is invalid.`);
  }
  return digest;
}
