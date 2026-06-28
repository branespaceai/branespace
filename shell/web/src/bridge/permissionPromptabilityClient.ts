import { fetchJson } from "./apiClient";
import {
  type PermissionPromptabilityResponse,
  parsePermissionPromptabilityResponse,
} from "../contracts/permissionPromptability";

export async function fetchPermissionPromptability(options: {
  authorityToken: string;
  apiBase?: string;
  signal?: AbortSignal;
}): Promise<PermissionPromptabilityResponse> {
  const authorityToken = requireUnpaddedHeaderValue(
    options.authorityToken,
    "authority token",
  );

  const responseJson = await fetchJson<unknown>(
    "/api/v1/permission-promptability/system-gate",
    {
      apiBase: options.apiBase,
      signal: options.signal,
      headers: {
        Authorization: `Bearer ${authorityToken}`,
      },
    },
  );
  return parsePermissionPromptabilityResponse(responseJson);
}

function requireUnpaddedHeaderValue(value: string, fieldName: string): string {
  if (value.length === 0 || value !== value.trim() || /\s/.test(value)) {
    throw new Error(`${fieldName} must be an unpadded header value.`);
  }
  return value;
}
