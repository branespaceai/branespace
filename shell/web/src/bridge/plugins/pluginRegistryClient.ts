import type {
  PluginRegistryCatalogItem,
  PluginRegistryCatalogPage,
  PluginRegistryKind,
  PluginRegistryList,
  PluginRegistryOperations,
  PluginRegistryProbe,
  PluginRegistrySource,
  PluginRegistryStatus,
  PluginRegistryTrustedKey,
  PluginRegistryTrustMode,
  PluginRegistryVerification,
} from "../../contracts/plugins/pluginRegistry";
import type { TrustedRouteClient } from "../transport/trustedRouteClient";
import { requireDigest, requireLifecycleState, requirePluginVersion } from "./pluginSystemResponseValues";

const MAX_RESPONSE_BYTES = 1_048_576;
const MAX_SOURCES = 100;
const MAX_KEYS = 16;
const MAX_CATALOG_PAGE_SIZE = 50;
const DIGEST = /^sha256:[0-9a-f]{64}$/;
const PLUGIN_ID = /^[a-z0-9]+(?:[._-][a-z0-9]+)*$/;
const REGISTRY_ID = /^[a-z][a-z0-9]*(?:[._-][a-z0-9]+)*$/;
const KEY_ID = /^[A-Za-z0-9][A-Za-z0-9._:-]*$/;
const SOURCE_ID = /^registry_source_[0-9a-f]{32}$/;
const REVISION = /^rev_[0-9a-f]{32}$/;
type AcquireInput = Parameters<NonNullable<PluginRegistryOperations["acquireRegistryPlugin"]>>[0];
type ProbeInput = Parameters<PluginRegistryOperations["probePluginRegistry"]>[0];
type InspectInput = Parameters<PluginRegistryOperations["inspectPluginRegistry"]>[0];
type AddInput = Parameters<PluginRegistryOperations["addPluginRegistry"]>[0];
type UpdateInput = Parameters<PluginRegistryOperations["updatePluginRegistry"]>[0];
type DeleteInput = Parameters<PluginRegistryOperations["deletePluginRegistry"]>[0];
type CatalogInput = Parameters<
  PluginRegistryOperations["listPluginRegistryCatalog"]
>[0];

export function createPluginRegistryOperations(
  client: TrustedRouteClient,
): PluginRegistryOperations {
  return Object.freeze({
    async probeRegistryAcquisition(input: { sourceId: string; expectedRevision: string }) {
      const sourceId = sourceIdValue(input.sourceId);
      const response = exactRecord(await client.post(
        `/api/v1/plugin-registries/${encodeURIComponent(sourceId)}/acquisition/probe`,
        { body: { expected_revision: revision(input.expectedRevision) }, maxResponseBytes: 8192 },
      ), ["source_id", "source_revision", "registry_id", "root_sha256", "requires_explicit_confirmation"],
      "Registry signing-root response is invalid.");
      if (response.source_id !== sourceId || response.source_revision !== input.expectedRevision
        || response.requires_explicit_confirmation !== true) throw new TypeError("Registry trust identity changed.");
      return { sourceId, sourceRevision: revision(response.source_revision), rootSha256: packageDigest(response.root_sha256) };
    },
    async trustRegistryAcquisition(input: { sourceId: string; expectedRevision: string; expectedRootSha256: string }) {
      const sourceId = sourceIdValue(input.sourceId);
      const response = exactRecord(await client.post(
        `/api/v1/plugin-registries/${encodeURIComponent(sourceId)}/acquisition/trust`,
        { body: { expected_revision: revision(input.expectedRevision), expected_root_sha256: packageDigest(input.expectedRootSha256) },
          maxResponseBytes: 8192 },
      ), ["source_id", "source_revision", "root_sha256", "changed"], "Registry signing-root confirmation is invalid.");
      if (response.source_id !== sourceId || response.root_sha256 !== input.expectedRootSha256) {
        throw new TypeError("Registry signing-root confirmation changed identity.");
      }
      bool(response.changed);
      return { sourceId, sourceRevision: revision(response.source_revision) };
    },
    async acquireRegistryPlugin(input: AcquireInput) {
      const sourceId = sourceIdValue(input.sourceId);
      const pluginId = boundedString(input.pluginId, 1, 128);
      if (!PLUGIN_ID.test(pluginId)) throw new TypeError("Plugin id is invalid.");
      const version = boundedString(input.version, 1, 128);
      const response = exactRecord(await client.post(
        `/api/v1/plugin-registries/${encodeURIComponent(sourceId)}/acquisition/install`,
        {
          body: {
            expected_revision: revision(input.expectedRevision), plugin_id: pluginId, version,
            ...(Object.hasOwn(input, "replaceStarter") && input.replaceStarter !== undefined
              ? { replace_starter: starterReplacement(input.replaceStarter) }
              : {}),
          },
          maxResponseBytes: 8192,
        },
      ), ["source_id", "source_revision", "plugin_id", "version", "package_sha256", "state", "acquired", "activation_changed", "runtime_reconciliation"],
      "Registry installation response is invalid.");
      if (response.source_id !== sourceId || response.plugin_id !== pluginId || response.version !== version
        || response.acquired !== true || response.activation_changed !== false) {
        throw new TypeError("Registry installation identity or outcome is invalid.");
      }
      closed(response.state, ["installed", "enabled", "disabled"]);
      const runtimeReconciliation = closed(response.runtime_reconciliation, [
        "managed_reconnect", "manual_development_restart", "not_required",
      ]);
      const sourceRevision = revision(response.source_revision);
      packageDigest(response.package_sha256);
      return { pluginId, version, sourceRevision, runtimeReconciliation };
    },
    async listPluginRegistries(options: { signal?: AbortSignal } = {}) {
      return parsePluginRegistryList(
        await client.get("/api/v1/plugin-registries", {
          signal: options.signal,
          maxResponseBytes: MAX_RESPONSE_BYTES,
        }),
      );
    },
    async inspectPluginRegistry(input: InspectInput) {
      const sourceId = sourceIdValue(input.sourceId);
      const response = exactRecord(
        await client.get(
          `/api/v1/plugin-registries/${encodeURIComponent(sourceId)}`,
          {
            signal: input.signal,
            maxResponseBytes: MAX_RESPONSE_BYTES,
          },
        ),
        ["schema_version", "source"],
        "Plugin registry inspection response is invalid.",
      );
      if (response.schema_version !== 1) {
        throw new TypeError("Plugin registry inspection version is unsupported.");
      }
      const source = parseSource(response.source);
      if (source.sourceId !== sourceId) {
        throw new TypeError("Plugin registry inspection identity is inconsistent.");
      }
      return source;
    },
    async probePluginRegistry(input: ProbeInput) {
      const response = exactRecord(
        await client.post("/api/v1/plugin-registries/probe", {
          signal: input.signal,
          body: {
            base_url: registryUrl(input.baseUrl, input.allowInsecureHttp),
            allow_insecure_http: input.allowInsecureHttp,
          },
          maxResponseBytes: MAX_RESPONSE_BYTES,
        }),
        ["schema_version", "probe"],
        "Plugin registry probe response is invalid.",
      );
      if (response.schema_version !== 1) {
        throw new TypeError("Plugin registry probe version is unsupported.");
      }
      return parseProbe(response.probe, input.allowInsecureHttp);
    },
    async addPluginRegistry(input: AddInput) {
      const response = exactRecord(
        await client.post("/api/v1/plugin-registries", {
          signal: input.signal,
          body: {
            kind: registryKind(input.kind),
            base_url: registryUrl(input.baseUrl, input.allowInsecureHttp),
            allow_insecure_http: input.allowInsecureHttp,
            display_name: utf8BoundedString(input.displayName, 1, 128),
            enabled: input.enabled,
            priority: priority(input.priority),
            expected_registry_id: registryId(input.expectedRegistryId),
            expected_identity_digest: digest(input.expectedIdentityDigest),
          },
          maxResponseBytes: MAX_RESPONSE_BYTES,
        }),
        ["source", "changed"],
        "Plugin registry mutation response is invalid.",
      );
      const source = parseSource(response.source);
      if (
        source.registryId !== input.expectedRegistryId ||
        source.identityDigest !== input.expectedIdentityDigest ||
        source.kind !== input.kind ||
        source.displayName !== input.displayName ||
        source.enabled !== input.enabled ||
        source.priority !== input.priority
      ) {
        throw new TypeError("Plugin registry mutation identity is inconsistent.");
      }
      return { source, changed: bool(response.changed) };
    },
    async updatePluginRegistry(input: UpdateInput) {
      const sourceId = sourceIdValue(input.sourceId);
      const response = exactRecord(
        await client.put(
          `/api/v1/plugin-registries/${encodeURIComponent(sourceId)}`,
          {
            signal: input.signal,
            body: {
              expected_revision: revision(input.expectedRevision),
              display_name: utf8BoundedString(input.displayName, 1, 128),
              enabled: input.enabled,
              priority: priority(input.priority),
            },
            maxResponseBytes: MAX_RESPONSE_BYTES,
          },
        ),
        ["source", "changed"],
        "Plugin registry mutation response is invalid.",
      );
      const source = parseSource(response.source);
      if (
        source.sourceId !== sourceId ||
        source.displayName !== input.displayName ||
        source.enabled !== input.enabled ||
        source.priority !== input.priority
      ) {
        throw new TypeError("Plugin registry mutation identity is inconsistent.");
      }
      return { source, changed: bool(response.changed) };
    },
    async deletePluginRegistry(input: DeleteInput) {
      const sourceId = sourceIdValue(input.sourceId);
      const response = exactRecord(
        await client.delete(
          `/api/v1/plugin-registries/${encodeURIComponent(sourceId)}`,
          {
            signal: input.signal,
            body: {
              expected_revision: revision(input.expectedRevision),
            },
            maxResponseBytes: MAX_RESPONSE_BYTES,
          },
        ),
        ["source", "changed"],
        "Plugin registry mutation response is invalid.",
      );
      const source = parseSource(response.source);
      if (source.sourceId !== sourceId || source.status !== "deleted") {
        throw new TypeError("Plugin registry mutation identity is inconsistent.");
      }
      return { source, changed: bool(response.changed) };
    },
    async listPluginRegistryCatalog(input: CatalogInput) {
      const sourceId = sourceIdValue(input.sourceId);
      const page = positiveInteger(input.page ?? 1, 10_000);
      const pageSize = positiveInteger(
        input.pageSize ?? 12,
        MAX_CATALOG_PAGE_SIZE,
      );
      const query = input.query?.trim() ?? "";
      if (
        new TextEncoder().encode(query).byteLength > 128 ||
        [...query].some(forbiddenQueryCharacter)
      ) {
        throw new TypeError("Plugin registry search query is invalid.");
      }
      const parameters = new URLSearchParams({
        page: String(page),
        page_size: String(pageSize),
      });
      if (query) parameters.set("q", query);
      const catalog = parseCatalogPage(
        await client.get(
          `/api/v1/plugin-registries/${encodeURIComponent(sourceId)}/catalog?${parameters.toString()}`,
          { signal: input.signal, maxResponseBytes: MAX_RESPONSE_BYTES },
        ),
      );
      if (catalog.sourceId !== sourceId) {
        throw new TypeError("Plugin registry catalog identity is inconsistent.");
      }
      return catalog;
    },
  });
}

function starterReplacement(value: unknown) {
  const identity = exactRecord(value, [
    "expectedSourceVersion", "expectedSourceManifestDigest", "expectedLifecycleVersion", "expectedLifecycleState",
  ], "Bundled starter replacement identity is invalid.");
  return {
    expected_source_version: requirePluginVersion(identity.expectedSourceVersion, "Expected source version"),
    expected_source_manifest_digest: requireDigest(identity.expectedSourceManifestDigest, "Expected source manifest digest"),
    expected_lifecycle_version: requirePluginVersion(identity.expectedLifecycleVersion, "Expected lifecycle version"),
    expected_lifecycle_state: requireLifecycleState(identity.expectedLifecycleState),
  };
}

export function parsePluginRegistryList(value: unknown): PluginRegistryList {
  const source = exactRecord(
    value,
    [
      "schema_version",
      "recommended",
      "acquisition_available",
      "acquisition_unavailable_reason",
      "sources",
    ],
    "Plugin registry list response is invalid.",
  );
  if (source.schema_version !== 1) {
    throw new TypeError("Plugin registry list version is unsupported.");
  }
  const recommended = exactRecord(
    source.recommended,
    ["kind", "display_name", "base_url", "allow_insecure_http"],
    "Plugin registry recommendation is invalid.",
  );
  const sources = boundedArray(source.sources, MAX_SOURCES).map(parseSource);
  if (sources.some((item) => item.status !== "active")) {
    throw new TypeError("Plugin registry list contains a deleted source.");
  }
  if (new Set(sources.map((item) => item.sourceId)).size !== sources.length) {
    throw new TypeError("Plugin registry source identities are ambiguous.");
  }
  return {
    recommended: {
      kind: registryKind(recommended.kind),
      displayName: utf8BoundedString(recommended.display_name, 1, 128),
      baseUrl: registryUrl(
        recommended.base_url,
        bool(recommended.allow_insecure_http),
      ),
      allowInsecureHttp: bool(recommended.allow_insecure_http),
    },
    acquisitionAvailable: bool(source.acquisition_available),
    acquisitionUnavailableReason: boundedString(
      source.acquisition_unavailable_reason,
      1,
      1_000,
    ),
    sources,
  };
}

function parseSource(value: unknown): PluginRegistrySource {
  const source = exactRecord(
    value,
    [
      "source_id",
      "kind",
      "registry_id",
      "display_name",
      "base_url",
      "api_base_url",
      "protocol_version",
      "anonymous_access",
      "enabled",
      "priority",
      "allow_insecure_http",
      "identity_digest",
      "revision",
      "status",
      "created_at",
      "updated_at",
      "deleted_at",
      "acquisition_ready",
      "acquisition_available",
      "acquisition_unavailable_reason",
      "trusted_keys",
    ],
    "Plugin registry source response is invalid.",
  );
  const allowInsecureHttp = bool(source.allow_insecure_http);
  const endpoints = registryEndpointPair(
    source.base_url,
    source.api_base_url,
    allowInsecureHttp,
  );
  const status = registryStatus(source.status);
  const createdAt = timestamp(source.created_at);
  const updatedAt = timestamp(source.updated_at);
  const deletedAt = source.deleted_at === null ? null : timestamp(source.deleted_at);
  if (
    (status === "active" && deletedAt !== null) ||
    (status === "deleted" && deletedAt !== updatedAt)
  ) {
    throw new TypeError("Plugin registry tombstone projection is invalid.");
  }
  return {
    sourceId: sourceIdValue(source.source_id),
    kind: registryKind(source.kind),
    registryId: registryId(source.registry_id),
    displayName: utf8BoundedString(source.display_name, 1, 128),
    baseUrl: endpoints.baseUrl,
    apiBaseUrl: endpoints.apiBaseUrl,
    protocolVersion: protocolVersion(source.protocol_version),
    anonymousAccess: bool(source.anonymous_access),
    enabled: bool(source.enabled),
    priority: priority(source.priority),
    allowInsecureHttp,
    identityDigest: digest(source.identity_digest),
    revision: revision(source.revision),
    status,
    createdAt,
    updatedAt,
    deletedAt,
    acquisitionReady: bool(source.acquisition_ready),
    acquisitionAvailable: bool(source.acquisition_available),
    acquisitionUnavailableReason: boundedString(
      source.acquisition_unavailable_reason,
      1,
      1_000,
    ),
    trustedKeys: parseTrustedKeys(source.trusted_keys),
  };
}

function parseProbe(
  value: unknown,
  allowInsecureHttp: boolean,
): PluginRegistryProbe {
  const source = exactRecord(
    value,
    [
      "registry_id",
      "registry_name",
      "base_url",
      "api_base_url",
      "protocol_version",
      "anonymous_access",
      "identity_digest",
      "acquisition_ready",
      "acquisition_available",
      "acquisition_unavailable_reason",
      "trusted_keys",
    ],
    "Plugin registry probe response is invalid.",
  );
  const endpoints = registryEndpointPair(
    source.base_url,
    source.api_base_url,
    allowInsecureHttp,
  );
  return {
    registryId: registryId(source.registry_id),
    registryName: utf8BoundedString(source.registry_name, 1, 128),
    baseUrl: endpoints.baseUrl,
    apiBaseUrl: endpoints.apiBaseUrl,
    protocolVersion: protocolVersion(source.protocol_version),
    anonymousAccess: bool(source.anonymous_access),
    identityDigest: digest(source.identity_digest),
    acquisitionReady: bool(source.acquisition_ready),
    acquisitionAvailable: bool(source.acquisition_available),
    acquisitionUnavailableReason: boundedString(
      source.acquisition_unavailable_reason,
      1,
      1_000,
    ),
    trustedKeys: parseTrustedKeys(source.trusted_keys),
  };
}

function parseTrustedKeys(value: unknown): readonly PluginRegistryTrustedKey[] {
  const keys = boundedArray(value, MAX_KEYS).map(parseTrustedKey);
  const keyIds = new Set(keys.map((key) => key.keyId));
  if (keyIds.size !== keys.length) {
    throw new TypeError("Plugin registry trusted key identities are ambiguous.");
  }
  return keys.sort((left, right) =>
    left.keyId < right.keyId ? -1 : left.keyId > right.keyId ? 1 : 0,
  );
}

function parseTrustedKey(value: unknown): PluginRegistryTrustedKey {
  const key = exactRecord(
    value,
    ["key_id", "algorithm", "fingerprint", "status"],
    "Plugin registry trusted key response is invalid.",
  );
  return {
    keyId: keyId(key.key_id),
    algorithm: closed(key.algorithm, ["ed25519"]),
    fingerprint: digest(key.fingerprint),
    status: closed(key.status, ["active", "retired", "prototype-placeholder"]),
  };
}

function parseCatalogPage(value: unknown): PluginRegistryCatalogPage {
  const source = exactRecord(
    value,
    [
      "schema_version",
      "source_id",
      "registry_id",
      "page",
      "page_size",
      "total",
      "total_pages",
      "acquisition_available",
      "items",
    ],
    "Plugin registry catalog response is invalid.",
  );
  if (source.schema_version !== 1) {
    throw new TypeError("Plugin registry catalog version is unsupported.");
  }
  const pageSize = positiveInteger(source.page_size, MAX_CATALOG_PAGE_SIZE);
  const items = boundedArray(source.items, pageSize).map(parseCatalogItem);
  return {
    sourceId: sourceIdValue(source.source_id),
    registryId: registryId(source.registry_id),
    page: positiveInteger(source.page, 10_000),
    pageSize,
    total: nonnegativeInteger(source.total, 1_000_000_000),
    totalPages: positiveInteger(source.total_pages, 1_000_000_000),
    acquisitionAvailable: bool(source.acquisition_available),
    items,
  };
}

function parseCatalogItem(value: unknown): PluginRegistryCatalogItem {
  const item = exactRecord(
    value,
    [
      "plugin_id",
      "display_name",
      "summary",
      "current_version",
      "release_channel",
      "publisher_id",
      "publisher_name",
      "publisher_verification",
      "trust_mode",
      "verification",
      "categories",
    ],
    "Plugin registry catalog item is invalid.",
  );
  const pluginId = boundedString(item.plugin_id, 1, 255);
  if (!PLUGIN_ID.test(pluginId)) {
    throw new TypeError("Plugin registry catalog plugin identity is invalid.");
  }
  return {
    pluginId,
    displayName: boundedString(item.display_name, 1, 200),
    summary: boundedString(item.summary, 0, 2_000),
    currentVersion: boundedString(item.current_version, 1, 255),
    releaseChannel: closed(item.release_channel, ["stable", "beta", "alpha"]),
    publisherId: boundedString(item.publisher_id, 1, 255),
    publisherName: boundedString(item.publisher_name, 1, 200),
    publisherVerification: verification(item.publisher_verification),
    trustMode: closed<PluginRegistryTrustMode>(item.trust_mode, [
      "trusted-native",
      "sandbox-only",
      "backend-only",
    ]),
    verification: verification(item.verification),
    categories: boundedArray(item.categories, 32).map((category) =>
      boundedString(category, 1, 100),
    ),
  };
}

function verification(value: unknown): PluginRegistryVerification {
  return closed<PluginRegistryVerification>(value, [
    "official",
    "verified",
    "community",
    "unverified",
  ]);
}

function registryKind(value: unknown): PluginRegistryKind {
  return closed<PluginRegistryKind>(value, ["official", "custom"]);
}

function registryStatus(value: unknown): PluginRegistryStatus {
  return closed<PluginRegistryStatus>(value, ["active", "deleted"]);
}

function protocolVersion(value: unknown): string {
  if (value !== "1.0") {
    throw new TypeError("Plugin registry protocol version is unsupported.");
  }
  return value;
}

function registryId(value: unknown): string {
  const result = boundedString(value, 1, 255);
  if (!REGISTRY_ID.test(result)) {
    throw new TypeError("Plugin registry identity is invalid.");
  }
  return result;
}

function keyId(value: unknown): string {
  const result = boundedString(value, 1, 128);
  if (!KEY_ID.test(result)) {
    throw new TypeError("Plugin registry key identity is invalid.");
  }
  return result;
}

function sourceIdValue(value: unknown): string {
  if (typeof value !== "string" || !SOURCE_ID.test(value)) {
    throw new TypeError("Plugin registry source identity is invalid.");
  }
  return value;
}

function revision(value: unknown): string {
  if (typeof value !== "string" || !REVISION.test(value)) {
    throw new TypeError("Plugin registry source revision is invalid.");
  }
  return value;
}

function closed<T extends string>(value: unknown, values: readonly T[]): T {
  if (typeof value !== "string" || !values.includes(value as T)) {
    throw new TypeError("Plugin registry response enum is unsupported.");
  }
  return value as T;
}

function registryUrl(value: unknown, allowInsecureHttp: boolean): string {
  const raw = boundedString(value, 1, 2_048);
  let parsed: URL;
  try {
    parsed = new URL(raw);
  } catch {
    throw new TypeError("Plugin registry URL is invalid.");
  }
  if (
    (parsed.protocol !== "https:" &&
      !(allowInsecureHttp && parsed.protocol === "http:")) ||
    parsed.username !== "" ||
    parsed.password !== "" ||
    parsed.search !== "" ||
    parsed.hash !== ""
  ) {
    throw new TypeError("Plugin registry URL is invalid.");
  }
  return raw;
}

function registryEndpointPair(
  baseValue: unknown,
  apiValue: unknown,
  allowInsecureHttp: boolean,
): { readonly baseUrl: string; readonly apiBaseUrl: string } {
  const baseUrl = registryUrl(baseValue, allowInsecureHttp);
  const apiBaseUrl = registryUrl(apiValue, allowInsecureHttp);
  const base = new URL(baseUrl);
  const api = new URL(apiBaseUrl);
  if (
    baseUrl !== base.origin ||
    api.origin !== base.origin ||
    apiBaseUrl !== `${base.origin}/api/registry/v1`
  ) {
    throw new TypeError("Plugin registry endpoint projection is invalid.");
  }
  return { baseUrl, apiBaseUrl };
}

function exactRecord(
  value: unknown,
  keys: readonly string[],
  error: string,
): Record<string, unknown> {
  if (typeof value !== "object" || value === null || Array.isArray(value)) {
    throw new TypeError(error);
  }
  const record = value as Record<string, unknown>;
  const actual = Object.keys(record);
  if (
    actual.length !== keys.length ||
    !keys.every((key) => Object.hasOwn(record, key))
  ) {
    throw new TypeError(error);
  }
  return record;
}

function boundedArray(value: unknown, maximum: number): readonly unknown[] {
  if (!Array.isArray(value) || value.length > maximum) {
    throw new TypeError("Plugin registry response array is invalid.");
  }
  return value;
}

function boundedString(value: unknown, minimum: number, maximum: number): string {
  if (
    typeof value !== "string" ||
    value.length < minimum ||
    value.length > maximum ||
    value !== value.trim() ||
    value.includes("\0")
  ) {
    throw new TypeError("Plugin registry response string is invalid.");
  }
  return value;
}

function utf8BoundedString(
  value: unknown,
  minimum: number,
  maximum: number,
): string {
  const result = boundedString(value, minimum, maximum);
  const size = new TextEncoder().encode(result).byteLength;
  if (size < minimum || size > maximum) {
    throw new TypeError("Plugin registry response string is invalid.");
  }
  return result;
}

function digest(value: unknown): string {
  if (typeof value !== "string" || !DIGEST.test(value)) {
    throw new TypeError("Plugin registry digest is invalid.");
  }
  return value;
}

function packageDigest(value: unknown): string {
  if (typeof value !== "string" || !/^[0-9a-f]{64}$/.test(value)) {
    throw new TypeError("Registry package digest is invalid.");
  }
  return value;
}

function bool(value: unknown): boolean {
  if (typeof value !== "boolean") {
    throw new TypeError("Plugin registry response boolean is invalid.");
  }
  return value;
}

function priority(value: unknown): number {
  return nonnegativeInteger(value, 1_000);
}

function positiveInteger(value: unknown, maximum: number): number {
  const result = nonnegativeInteger(value, maximum);
  if (result < 1) throw new TypeError("Plugin registry integer is invalid.");
  return result;
}

function nonnegativeInteger(value: unknown, maximum: number): number {
  if (
    typeof value !== "number" ||
    !Number.isInteger(value) ||
    value < 0 ||
    value > maximum
  ) {
    throw new TypeError("Plugin registry integer is invalid.");
  }
  return value;
}

function timestamp(value: unknown): string {
  const result = boundedString(value, 20, 40);
  if (
    !/^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{3}Z$/.test(result) ||
    !Number.isFinite(Date.parse(result)) ||
    new Date(result).toISOString() !== result
  ) {
    throw new TypeError("Plugin registry timestamp is invalid.");
  }
  return result;
}

function forbiddenQueryCharacter(character: string): boolean {
  const codepoint = character.codePointAt(0) ?? 0;
  return (
    codepoint <= 0x1f ||
    (codepoint >= 0x7f && codepoint <= 0x9f) ||
    (codepoint >= 0xd800 && codepoint <= 0xdfff)
  );
}
