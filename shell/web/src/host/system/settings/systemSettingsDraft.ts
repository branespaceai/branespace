import { ApiClientError } from "../../../bridge/transport/apiClient";
import type { JsonValue } from "../../../contracts/plugins/pluginSettings";

const MAX_DRAFT_BYTES = 65_536;

export function parseSettingsDraft(
  source: string,
): Readonly<Record<string, JsonValue>> {
  if (new TextEncoder().encode(source).byteLength > MAX_DRAFT_BYTES) {
    throw new Error("Settings draft exceeds the 64 KiB Shell editor bound.");
  }
  let parsed: unknown;
  try {
    parsed = JSON.parse(source);
  } catch {
    throw new Error("Settings draft is not valid JSON.");
  }
  if (typeof parsed !== "object" || parsed === null || Array.isArray(parsed)) {
    throw new Error("Settings draft must be one JSON object.");
  }
  return parsed as Readonly<Record<string, JsonValue>>;
}

export function formatSettings(
  settings: Readonly<Record<string, JsonValue>>,
): string {
  return JSON.stringify(settings, null, 2);
}

export function systemErrorMessage(error: unknown): string {
  if (error instanceof ApiClientError) return error.message;
  if (error instanceof Error && error.message.startsWith("Settings draft"))
    return error.message;
  return "Core returned an unavailable or invalid system projection.";
}
