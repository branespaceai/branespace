import { fetchJson, postJson } from "./apiClient";
import {
  type CapabilityInvocationPreflightResponse,
  type CapabilityInvocationResponse,
  parseCapabilityInvocationPreflightResponse,
  parseCapabilityInvocationResponse,
} from "../contracts/capabilityInvocation";

const SYSTEM_CALLER_PROBE_PLUGIN_ID = "ai.branespace.system.caller_probe";
const SYSTEM_PROVIDER_PROBE_CAPABILITY = "system.provider_probe.observe";
const SYSTEM_PROVIDER_PROBE_PROVIDER_ID =
  "ai.branespace.system.provider_probe.default";

export async function invokeSystemProviderProbe(options: {
  authorityToken: string;
  idempotencyKey: string;
  apiBase?: string;
}): Promise<CapabilityInvocationResponse> {
  const authorityToken = requireUnpaddedHeaderValue(
    options.authorityToken,
    "authority token",
  );
  const idempotencyKey = requireUnpaddedHeaderValue(
    options.idempotencyKey,
    "idempotency key",
  );

  const payload = await postJson<unknown>("/api/v1/capability-invocations", {
    apiBase: options.apiBase,
    headers: {
      Authorization: `Bearer ${authorityToken}`,
      "Idempotency-Key": idempotencyKey,
    },
    body: {
      caller_plugin_id: SYSTEM_CALLER_PROBE_PLUGIN_ID,
      capability_name: SYSTEM_PROVIDER_PROBE_CAPABILITY,
      provider_id: SYSTEM_PROVIDER_PROBE_PROVIDER_ID,
      payload: {},
    },
  });
  return parseCapabilityInvocationResponse(payload);
}

export async function preflightSystemProviderProbe(options: {
  authorityToken: string;
  apiBase?: string;
}): Promise<CapabilityInvocationPreflightResponse> {
  const authorityToken = requireUnpaddedHeaderValue(
    options.authorityToken,
    "authority token",
  );
  const query = new URLSearchParams({
    caller_plugin_id: SYSTEM_CALLER_PROBE_PLUGIN_ID,
    capability_name: SYSTEM_PROVIDER_PROBE_CAPABILITY,
    provider_id: SYSTEM_PROVIDER_PROBE_PROVIDER_ID,
  });
  const payload = await fetchJson<unknown>(
    `/api/v1/capability-invocations/local-http-preflight?${query.toString()}`,
    {
      apiBase: options.apiBase,
      headers: {
        Authorization: `Bearer ${authorityToken}`,
      },
    },
  );
  return parseCapabilityInvocationPreflightResponse(payload);
}

function requireUnpaddedHeaderValue(value: string, fieldName: string): string {
  if (value.length === 0 || value !== value.trim() || /\s/.test(value)) {
    throw new Error(`${fieldName} must be an unpadded header value.`);
  }
  return value;
}
