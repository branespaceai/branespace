import type { TrustedRouteClient } from "../transport/trustedRouteClient";
import {
  type CapabilityInvocationPreflightResponse,
  type CapabilityInvocationResponse,
  parseCapabilityInvocationPreflightResponse,
  parseCapabilityInvocationResponse,
} from "../../contracts/capabilities/capabilityInvocation";

const SYSTEM_CALLER_PROBE_PLUGIN_ID = "ai.branespace.system.caller_probe";
const SYSTEM_PROVIDER_PROBE_CAPABILITY = "system.provider_probe.observe";
const SYSTEM_PROVIDER_PROBE_PROVIDER_ID =
  "ai.branespace.system.provider_probe.default";

export interface CapabilityInvocationOperations {
  preflightSystemProviderProbe(options?: {
    signal?: AbortSignal;
  }): Promise<CapabilityInvocationPreflightResponse>;
  invokeSystemProviderProbe(options: {
    idempotencyKey: string;
    signal?: AbortSignal;
  }): Promise<CapabilityInvocationResponse>;
}

export function createCapabilityInvocationOperations(
  client: TrustedRouteClient,
): CapabilityInvocationOperations {
  return Object.freeze({
    async preflightSystemProviderProbe(
      options: { signal?: AbortSignal } = {},
    ) {
      const query = new URLSearchParams({
        caller_plugin_id: SYSTEM_CALLER_PROBE_PLUGIN_ID,
        capability_name: SYSTEM_PROVIDER_PROBE_CAPABILITY,
        provider_id: SYSTEM_PROVIDER_PROBE_PROVIDER_ID,
      });
      const payload = await client.get(
        `/api/v1/capability-invocations/local-http-preflight?${query.toString()}`,
        { signal: options.signal },
      );
      return parseCapabilityInvocationPreflightResponse(payload);
    },

    async invokeSystemProviderProbe(options: {
      idempotencyKey: string;
      signal?: AbortSignal;
    }) {
      const idempotencyKey = requireUnpaddedHeaderValue(
        options.idempotencyKey,
        "idempotency key",
      );
      const payload = await client.post("/api/v1/capability-invocations", {
        signal: options.signal,
        headers: { "Idempotency-Key": idempotencyKey },
        body: {
          caller_plugin_id: SYSTEM_CALLER_PROBE_PLUGIN_ID,
          capability_name: SYSTEM_PROVIDER_PROBE_CAPABILITY,
          provider_id: SYSTEM_PROVIDER_PROBE_PROVIDER_ID,
          payload: {},
        },
      });
      return parseCapabilityInvocationResponse(payload);
    },
  });
}

function requireUnpaddedHeaderValue(value: string, fieldName: string): string {
  if (value.length === 0 || value !== value.trim() || /\s/.test(value)) {
    throw new Error(`${fieldName} must be an unpadded header value.`);
  }
  return value;
}
