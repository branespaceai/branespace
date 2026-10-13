import type { ManagedContext, ManagedContextAttempt, ManagedContextConfiguration, ManagedContextOperations, ManagedContextReview, ManagedContextStart } from "../../contracts/onboarding/managedContexts";
import type { TrustedRouteClient } from "../transport/trustedRouteClient";

const BASE = "/api/v1/identity/contexts";
const OPTIONS = { maxResponseBytes: 131_072, errorDetails: {
  409: ["managed_context.outcome_unknown"], 422: ["managed_context.invalid_configuration"],
  503: ["managed_context.unavailable", "managed_context.identity_unavailable"],
} };
function requestOptions(signal?: AbortSignal) {
  const deadline = AbortSignal.timeout(30_000);
  return { ...OPTIONS, signal: signal ? AbortSignal.any([signal, deadline]) : deadline };
}
const CONFIGURATION_FIELDS = ["service_origin", "store_id", "history_id", "context_id", "issuer", "discovery_url", "client_id", "redirect_uri", "signing_algorithm", "resource", "issuer_ca_file", "service_ca_file"] as const;

function invalid(): never { throw new Error("Managed workspace response is invalid."); }
function record(value: unknown, fields: readonly string[]): Record<string, unknown> {
  if (value === null || typeof value !== "object" || Array.isArray(value) ||
    Object.keys(value).length !== fields.length || fields.some(key => !Object.hasOwn(value, key))) return invalid();
  return value as Record<string, unknown>;
}
function text(value: unknown, maximum: number): string {
  if (typeof value !== "string" || value.length < 1 || value.length > maximum || /[\x00-\x1f\x7f]/.test(value)) return invalid();
  return value;
}
function uuid(value: unknown): string {
  if (typeof value !== "string" || !/^[a-f0-9]{8}-(?:[a-f0-9]{4}-){3}[a-f0-9]{12}$/.test(value)) return invalid();
  return value;
}
function revision(value: unknown): number {
  if (typeof value !== "number" || !Number.isSafeInteger(value) || value < 1) return invalid();
  return value;
}
function oneOf<const T extends string>(value: unknown, options: readonly T[]): T {
  if (typeof value !== "string" || !options.includes(value as T)) return invalid();
  return value as T;
}
function digest(value: unknown): string {
  if (typeof value !== "string" || !/^[a-f0-9]{64}$/.test(value)) return invalid();
  return value;
}
function configuration(value: unknown): ManagedContextConfiguration {
  const v = record(value, CONFIGURATION_FIELDS);
  return Object.freeze({ service_origin: text(v.service_origin, 2048), store_id: uuid(v.store_id), history_id: uuid(v.history_id),
    context_id: text(v.context_id, 255), issuer: text(v.issuer, 2048), discovery_url: text(v.discovery_url, 2048),
    client_id: text(v.client_id, 255), redirect_uri: text(v.redirect_uri, 2048),
    signing_algorithm: oneOf(v.signing_algorithm, ["RS256", "ES256", "PS256"]), resource: text(v.resource, 2048),
    issuer_ca_file: v.issuer_ca_file === null ? null : text(v.issuer_ca_file, 4096),
    service_ca_file: v.service_ca_file === null ? null : text(v.service_ca_file, 4096) });
}
function context(value: unknown): ManagedContext {
  const v = record(value, ["context_id", "ownership_relation_id", "local_principal_id", "configuration", "remote_principal_id", "remote_private_space_id", "state", "revision"]);
  return Object.freeze({ context_id: uuid(v.context_id), ownership_relation_id: uuid(v.ownership_relation_id),
    local_principal_id: uuid(v.local_principal_id), configuration: configuration(v.configuration),
    remote_principal_id: uuid(v.remote_principal_id), remote_private_space_id: uuid(v.remote_private_space_id),
    state: oneOf(v.state, ["active", "left"]), revision: revision(v.revision) });
}
function attempt(value: unknown, expectedId: string): ManagedContextAttempt {
  const v = record(value, ["attempt_id", "state", "reason", "context"]);
  if (uuid(v.attempt_id) !== expectedId) return invalid();
  const result: ManagedContextAttempt = { attempt_id: expectedId,
    state: oneOf(v.state, ["checking", "signing_in", "ready", "completing", "completed", "cancelled", "failed", "outcome_unknown"]),
    reason: v.reason === null ? null : oneOf(v.reason, ["cancelled", "sign_in_unavailable", "admission_unavailable", "inspect_contexts"]),
    context: v.context === null ? null : context(v.context) };
  if ((result.state === "completed") !== (result.context !== null) ||
    (result.context !== null && result.context.state !== "active")) return invalid();
  return Object.freeze(result);
}

export function createManagedContextOperations(client: TrustedRouteClient): ManagedContextOperations {
  async function decision(id: string, action: "complete" | "cancel") {
    uuid(id);
    return attempt(await client.post(`${BASE}/attempts/${id}/${action}`, { ...requestOptions(), body: {} }), id);
  }
  return Object.freeze({
    async list(options?: { signal?: AbortSignal }) {
      const v = record(await client.post(`${BASE}/query`, { ...requestOptions(options?.signal), body: {} }), ["contexts"]);
      if (!Array.isArray(v.contexts) || v.contexts.length > 128) return invalid();
      const result = v.contexts.map(context);
      if (new Set(result.map(item => item.context_id)).size !== result.length) return invalid();
      return Object.freeze(result);
    },
    async review(value: unknown, options?: { signal?: AbortSignal }): Promise<ManagedContextReview> {
      const request = configuration(value);
      const v = record(await client.post(`${BASE}/review`, { ...requestOptions(options?.signal), body: { configuration: request } }), ["configuration", "configuration_digest"]);
      return Object.freeze({ configuration: configuration(v.configuration), configuration_digest: digest(v.configuration_digest) });
    },
    async start(value: ManagedContextStart) {
      const id = uuid(value.attempt_id);
      const configuration_digest = digest(value.configuration_digest);
      const body = value.action === "join"
        ? { attempt_id: id, action: "join", configuration_digest, configuration: configuration(value.configuration) }
        : { attempt_id: id, action: oneOf(value.action, ["rejoin"]), configuration_digest,
          context_id: uuid(value.context_id), expected_revision: revision(value.expected_revision) };
      return attempt(await client.post(`${BASE}/attempts`, { ...requestOptions(), acceptedStatuses: [202], body }), id);
    },
    async inspect(id: string, options?: { signal?: AbortSignal }) {
      uuid(id);
      return attempt(await client.post(`${BASE}/attempts/${id}/inspect`, { ...requestOptions(options?.signal), body: {} }), id);
    },
    complete: (id: string) => decision(id, "complete"),
    cancel: (id: string) => decision(id, "cancel"),
    async leave(id: string, expectedRevision: number) {
      uuid(id);
      const expected_revision = revision(expectedRevision);
      const result = context(await client.post(`${BASE}/${id}/leave`, { ...requestOptions(), body: { expected_revision } }));
      if (result.context_id !== id || result.state !== "left" || result.revision !== expected_revision + 1) return invalid();
      return result;
    },
  });
}
