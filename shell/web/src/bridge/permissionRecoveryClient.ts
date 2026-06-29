import { ApiClientError } from "./apiClient";
import {
  type PermissionRecoveryResponse,
  parsePermissionRecoveryResponse,
} from "../contracts/permissionRecovery";

const SYSTEM_GATE_RECOVERY_PATH = "/api/v1/permission-recovery/system-gate";

interface BodylessRecoveryRequestOptions {
  apiBase?: string;
  signal?: AbortSignal;
  headers?: Record<string, string>;
}

export async function recoverPermissionGate(options: {
  authorityToken: string;
  apiBase?: string;
  signal?: AbortSignal;
}): Promise<PermissionRecoveryResponse> {
  const authorityToken = requireUnpaddedHeaderValue(
    options.authorityToken,
    "authority token",
  );

  const responseJson = await postBodylessRecoveryJson(SYSTEM_GATE_RECOVERY_PATH, {
    apiBase: options.apiBase,
    signal: options.signal,
    headers: {
      Authorization: `Bearer ${authorityToken}`,
    },
  });
  return parsePermissionRecoveryResponse(responseJson);
}

async function postBodylessRecoveryJson(
  path: string,
  options: BodylessRecoveryRequestOptions = {},
): Promise<unknown> {
  const url = requestUrl(path, options.apiBase);
  let response: Response;

  try {
    response = await fetch(url, {
      method: "POST",
      credentials: "omit",
      cache: "no-store",
      headers: {
        Accept: "application/json",
        ...options.headers,
      },
      signal: options.signal,
    });
  } catch {
    throw new ApiClientError("Unable to reach the local branespace node.", "network");
  }

  if (!response.ok) {
    throw new ApiClientError(
      `The local branespace node returned HTTP ${response.status}.`,
      "http",
      response.status,
    );
  }

  try {
    return await response.json();
  } catch {
    throw new ApiClientError(
      "The local branespace node returned invalid JSON.",
      "invalid_json",
      response.status,
    );
  }
}

function requestUrl(path: string, apiBase = ""): string {
  const normalizedPath = path.startsWith("/") ? path : `/${path}`;
  const normalizedBase = apiBase.trim().replace(/\/+$/, "");
  return `${normalizedBase}${normalizedPath}`;
}

function requireUnpaddedHeaderValue(value: string, fieldName: string): string {
  if (value.length === 0 || value !== value.trim() || /\s/.test(value)) {
    throw new Error(`${fieldName} must be an unpadded header value.`);
  }
  return value;
}
