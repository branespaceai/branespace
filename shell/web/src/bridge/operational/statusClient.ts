import { fetchJson } from "../transport/apiClient";
import type { KernelStatus, StatusCheck, StatusState } from "../../contracts/operational/status";

const MAX_STATUS_CHECKS = 64;
const MAX_STATUS_NAME_BYTES = 128;

export async function fetchKernelStatus(
  apiBase?: string,
  options: { readonly signal?: AbortSignal; readonly fetchImpl?: typeof fetch } = {},
): Promise<KernelStatus> {
  const payload = await fetchJson<unknown>("/api/v1/status", {
    apiBase,
    signal: options.signal,
    fetchImpl: options.fetchImpl,
  });
  return parseKernelStatus(payload);
}

function parseKernelStatus(payload: unknown): KernelStatus {
  if (!isRecord(payload) || !hasExactKeys(payload, ["healthy", "checks"])) {
    throw new Error("Status response must be a JSON object.");
  }
  if (typeof payload.healthy !== "boolean") {
    throw new Error("Status response healthy field must be a boolean.");
  }
  if (
    !Array.isArray(payload.checks) ||
    payload.checks.length > MAX_STATUS_CHECKS
  ) {
    throw new Error("Status response checks field must be an array.");
  }

  const checks = payload.checks.map(parseStatusCheck);
  if (new Set(checks.map((check) => check.name)).size !== checks.length) {
    throw new Error("Status check names must be unique.");
  }

  return {
    healthy: payload.healthy,
    checks,
  };
}

function parseStatusCheck(payload: unknown): StatusCheck {
  if (
    !isRecord(payload) ||
    !hasExactKeys(payload, ["name", "state", "detail"])
  ) {
    throw new Error("Status check must be a JSON object.");
  }
  if (
    typeof payload.name !== "string" ||
    payload.name.length === 0 ||
    payload.name !== payload.name.trim() ||
    new TextEncoder().encode(payload.name).byteLength > MAX_STATUS_NAME_BYTES
  ) {
    throw new Error("Status check name must be a string.");
  }
  if (!isStatusState(payload.state)) {
    throw new Error("Status check state must be pass, warn, or fail.");
  }
  if (typeof payload.detail !== "string") {
    throw new Error("Status check detail must be a string.");
  }

  return {
    name: payload.name,
    state: payload.state,
    detail: payload.detail,
  };
}

function isStatusState(value: unknown): value is StatusState {
  return value === "pass" || value === "warn" || value === "fail";
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function hasExactKeys(
  value: Readonly<Record<string, unknown>>,
  expected: readonly string[],
): boolean {
  const observed = Object.keys(value);
  return (
    observed.length === expected.length &&
    expected.every((key) => Object.hasOwn(value, key))
  );
}
