import type { PluginSettingsOperations } from "../../contracts/plugins/pluginSettings";
import type {
  JsonValue,
  PluginSettingsList,
  PluginSettingsSnapshot,
} from "../../contracts/plugins/pluginSettings";
import type { TrustedRouteClient } from "../transport/trustedRouteClient";

const PLUGIN_ID = /^[a-z0-9]+(?:[._-][a-z0-9]+)*$/;
const DIGEST = /^sha256:[0-9a-f]{64}$/;
const TIMESTAMP = /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{3})?Z$/;
const SETTINGS_LIST_LIMIT = 100;
const MAX_JSON_DEPTH = 16;
const MAX_JSON_ITEMS = 2_048;

export function createPluginSettingsOperations(
  client: TrustedRouteClient,
): PluginSettingsOperations {
  return Object.freeze({
    async getPluginSettings(options: { pluginId: string; signal?: AbortSignal }) {
      if (!PLUGIN_ID.test(options.pluginId)) throw new TypeError("Plugin settings identity is invalid.");
      const result = parsePluginSettingsSnapshot(await client.get(`/api/v1/plugin-settings/${encodeURIComponent(options.pluginId)}`, { signal: options.signal }));
      if (result.pluginId !== options.pluginId) throw new TypeError("Plugin settings owner changed.");
      return result;
    },
    async listPluginSettings(options: { signal?: AbortSignal } = {}) {
      const responseJson = await client.get(
        `/api/v1/plugin-settings?limit=${SETTINGS_LIST_LIMIT}`,
        { signal: options.signal },
      );
      return parsePluginSettingsList(responseJson);
    },

    async replacePluginSettings(options: {
      pluginId: string;
      expectedRevision: string | null;
      expectedManifestDigest?: string;
      settings: Readonly<Record<string, JsonValue>>;
      signal?: AbortSignal;
    }) {
      if (!PLUGIN_ID.test(options.pluginId)) {
        throw new TypeError("Plugin settings identity is invalid.");
      }
      if (
        options.expectedRevision !== null &&
        !isBoundedString(options.expectedRevision, 1, 255)
      ) {
        throw new TypeError("Plugin settings revision is invalid.");
      }
      if (options.expectedManifestDigest !== undefined && !DIGEST.test(options.expectedManifestDigest)) {
        throw new TypeError("Reviewed plugin release is invalid.");
      }
      const settings = validateJsonObject(options.settings);
      const responseJson = await client.put(
        `/api/v1/plugin-settings/${encodeURIComponent(options.pluginId)}`,
        {
          signal: options.signal,
          body: {
            expected_revision: options.expectedRevision,
            ...(options.expectedManifestDigest !== undefined ? { expected_manifest_digest: options.expectedManifestDigest } : {}),
            settings,
          },
        },
      );
      return parsePluginSettingsSnapshot(responseJson);
    },
  });
}

export function parsePluginSettingsList(value: unknown): PluginSettingsList {
  if (
    !isExactRecord(value, [
      "limit",
      "returned_count",
      "snapshots",
    ]) ||
    !Number.isInteger(value.limit) ||
    typeof value.limit !== "number" ||
    value.limit < 1 ||
    value.limit > SETTINGS_LIST_LIMIT ||
    !Number.isInteger(value.returned_count) ||
    typeof value.returned_count !== "number" ||
    value.returned_count < 0 ||
    !Array.isArray(value.snapshots) ||
    value.snapshots.length !== value.returned_count ||
    value.snapshots.length > value.limit
  ) {
    throw new TypeError("Plugin settings list response is invalid.");
  }
  return {
    limit: value.limit,
    returnedCount: value.returned_count,
    snapshots: value.snapshots.map(parsePluginSettingsSnapshot),
  };
}

export function parsePluginSettingsSnapshot(
  value: unknown,
): PluginSettingsSnapshot {
  if (
    !isExactRecord(value, [
      "plugin_id",
      "plugin_version",
      "manifest_digest",
      "revision",
      "settings",
      "created_at",
      "updated_at",
    ]) ||
    typeof value.plugin_id !== "string" ||
    !PLUGIN_ID.test(value.plugin_id) ||
    !isBoundedString(value.plugin_version, 1, 255) ||
    typeof value.manifest_digest !== "string" ||
    !DIGEST.test(value.manifest_digest) ||
    !isBoundedString(value.revision, 1, 255) ||
    typeof value.created_at !== "string" ||
    typeof value.updated_at !== "string" ||
    !TIMESTAMP.test(value.created_at) ||
    !TIMESTAMP.test(value.updated_at)
  ) {
    throw new TypeError("Plugin settings response is invalid.");
  }
  return {
    pluginId: value.plugin_id,
    pluginVersion: value.plugin_version,
    manifestDigest: value.manifest_digest,
    revision: value.revision,
    settings: validateJsonObject(value.settings),
    createdAt: value.created_at,
    updatedAt: value.updated_at,
  };
}

function validateJsonObject(
  value: unknown,
): Readonly<Record<string, JsonValue>> {
  const counter = { items: 0 };
  const validated = validateJsonValue(value, 0, counter);
  if (
    typeof validated !== "object" ||
    validated === null ||
    Array.isArray(validated)
  ) {
    throw new TypeError("Plugin settings document must be a JSON object.");
  }
  return validated as Readonly<Record<string, JsonValue>>;
}

function validateJsonValue(
  value: unknown,
  depth: number,
  counter: { items: number },
): JsonValue {
  counter.items += 1;
  if (depth > MAX_JSON_DEPTH || counter.items > MAX_JSON_ITEMS) {
    throw new TypeError("Plugin settings document exceeds Shell bounds.");
  }
  if (
    value === null ||
    typeof value === "boolean" ||
    typeof value === "string"
  ) {
    return value;
  }
  if (typeof value === "number") {
    if (!Number.isFinite(value)) {
      throw new TypeError("Plugin settings document contains an invalid number.");
    }
    return value;
  }
  if (Array.isArray(value)) {
    return value.map((item) => validateJsonValue(item, depth + 1, counter));
  }
  if (typeof value !== "object" || value === null) {
    throw new TypeError("Plugin settings document contains a non-JSON value.");
  }
  const result: Record<string, JsonValue> = {};
  for (const [key, item] of Object.entries(value)) {
    if (!isBoundedString(key, 1, 255)) {
      throw new TypeError("Plugin settings key is invalid.");
    }
    result[key] = validateJsonValue(item, depth + 1, counter);
  }
  return result;
}

function isBoundedString(
  value: unknown,
  minimum: number,
  maximum: number,
): value is string {
  return (
    typeof value === "string" &&
    value.length >= minimum &&
    value.length <= maximum &&
    value === value.trim() &&
    !value.includes("\0")
  );
}

function isExactRecord(
  value: unknown,
  keys: readonly string[],
): value is Record<string, unknown> {
  if (typeof value !== "object" || value === null || Array.isArray(value)) {
    return false;
  }
  const actual = Object.keys(value);
  return (
    actual.length === keys.length &&
    keys.every((key) => Object.hasOwn(value, key))
  );
}
