import { fetchJson } from "./apiClient";
import type { KernelStatus, StatusCheck, StatusState } from "../contracts/status";

export async function fetchKernelStatus(apiBase?: string): Promise<KernelStatus> {
  const payload = await fetchJson<unknown>("/api/v1/status", { apiBase });
  return parseKernelStatus(payload);
}

function parseKernelStatus(payload: unknown): KernelStatus {
  if (!isRecord(payload)) {
    throw new Error("Status response must be a JSON object.");
  }
  if (typeof payload.healthy !== "boolean") {
    throw new Error("Status response healthy field must be a boolean.");
  }
  if (!Array.isArray(payload.checks)) {
    throw new Error("Status response checks field must be an array.");
  }

  return {
    healthy: payload.healthy,
    checks: payload.checks.map(parseStatusCheck),
  };
}

function parseStatusCheck(payload: unknown): StatusCheck {
  if (!isRecord(payload)) {
    throw new Error("Status check must be a JSON object.");
  }
  if (typeof payload.name !== "string") {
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
