/** Bounded values admitted by the plugin inventory and contract projections. */

import type { JsonValue } from "../../contracts/plugins/pluginSettings";

const PLUGIN_ID = /^[a-z][a-z0-9_]*(?:\.[a-z][a-z0-9_]*)*$/;
const DECLARATION_ID = /^[a-z][a-z0-9_]*(?:\.[a-z][a-z0-9_]*)*$/;
const VERSION = /^[0-9]+\.[0-9]+\.[0-9]+$/;
const DIGEST = /^sha256:[0-9a-f]{64}$/;
export const MAX_COLLECTION = 2_048;
const MAX_JSON_DEPTH = 16;
const MAX_JSON_ITEMS = 4_096;
export const PLUGIN_INVENTORY_RESPONSE_BYTE_LIMIT = 4_194_304;
export const PLUGIN_PREVIEW_RESPONSE_BYTE_LIMIT = 524_288;
export const PLUGIN_PREVIEW_MEDIA_TYPES: ReadonlySet<string> = new Set([
  "image/png",
  "image/jpeg",
  "image/webp",
]);
const PREFLIGHT_STATES = ["eligible", "blocked", "skipped"] as const;
export const LIFECYCLE_STATES = ["installed", "enabled", "disabled"] as const;
const PREFLIGHT_BLOCKER_CODES = new Set([
  "source_manifest_missing",
  "source_manifest_conflict",
  "activation_manifest_invalid",
  "manifest_path_mismatch",
  "manifest_version_mismatch",
  "required_capability_unavailable",
  "activation_migration_missing",
]);

export function requireRecord(
  value: unknown,
  label: string,
): Record<string, unknown> {
  if (typeof value !== "object" || value === null || Array.isArray(value)) {
    throw new TypeError(`${label} response is invalid.`);
  }
  return value as Record<string, unknown>;
}

export function requireKeys(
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

export function requireArray(value: unknown, label: string): readonly unknown[] {
  if (!Array.isArray(value) || value.length > MAX_COLLECTION) {
    throw new TypeError(`${label} is invalid.`);
  }
  return value;
}

export function requireCount(value: unknown, label: string): number {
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

export function requireBoolean(value: unknown, label: string): boolean {
  if (typeof value !== "boolean") {
    throw new TypeError(`${label} is invalid.`);
  }
  return value;
}

export function requireNullableBoolean(
  value: unknown,
  label: string,
): boolean | null {
  return value === null ? null : requireBoolean(value, label);
}

export function requireString(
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

export function requireNullableString(
  value: unknown,
  maximum: number,
  label: string,
): string | null {
  return value === null ? null : requireString(value, 1, maximum, label);
}

export function requirePluginId(value: unknown): string {
  const pluginId = requireInventoryOpaqueText(value, "Plugin identity");
  if (!PLUGIN_ID.test(pluginId)) {
    throw new TypeError("Plugin identity is invalid.");
  }
  return pluginId;
}

export function requirePluginVersion(value: unknown, label: string): string {
  const version = requireInventoryOpaqueText(value, label);
  if (!VERSION.test(version)) {
    throw new TypeError(`${label} is invalid.`);
  }
  return version;
}

export function requireNullablePluginVersion(
  value: unknown,
  label: string,
): string | null {
  return value === null ? null : requirePluginVersion(value, label);
}

export function requireLifecycleState(value: unknown): string {
  const state = requireInventoryOpaqueText(value, "Lifecycle state");
  if (!(LIFECYCLE_STATES as readonly string[]).includes(state)) {
    throw new TypeError("Lifecycle state is invalid.");
  }
  return state;
}

export function requireNullableLifecycleState(value: unknown): string | null {
  return value === null ? null : requireLifecycleState(value);
}

export function requirePreflightState(value: unknown): string {
  const state = requireInventoryOpaqueText(value, "Preflight state");
  if (!(PREFLIGHT_STATES as readonly string[]).includes(state)) {
    throw new TypeError("Preflight state is invalid.");
  }
  return state;
}

export function requirePreflightBlockerCode(value: unknown): string {
  const code = requireInventoryOpaqueText(value, "Blocker code");
  if (!PREFLIGHT_BLOCKER_CODES.has(code)) {
    throw new TypeError("Blocker code is invalid.");
  }
  return code;
}

export function requireInventoryOpaqueText(value: unknown, label: string): string {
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

export function requireNullableInventoryOpaqueText(
  value: unknown,
  label: string,
): string | null {
  return value === null ? null : requireInventoryOpaqueText(value, label);
}

export function requireNullableInventoryDetail(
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

export function requireDeclarationId(value: unknown, label: string): string {
  const identifier = requireString(value, 1, 255, label);
  if (!DECLARATION_ID.test(identifier)) {
    throw new TypeError(`${label} is invalid.`);
  }
  return identifier;
}

export function requireUniqueDeclarationIds(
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

export function requireDigest(value: unknown, label: string): string {
  const digest = requireString(value, 71, 71, label);
  if (!DIGEST.test(digest)) {
    throw new TypeError(`${label} is invalid.`);
  }
  return digest;
}

export function validateJson(value: unknown): JsonValue {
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
