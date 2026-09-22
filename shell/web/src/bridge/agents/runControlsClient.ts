import {
  AGENT_RUN_AUTHORITY_PROFILE,
  AGENT_RUN_CAPABILITY,
  COMPUTER_DELEGATION_AUTHORITY_PROFILE,
  COMPUTER_DELEGATION_CAPABILITY,
  RunControlsMutationError,
  type CapabilityPolicySchema,
  type CapabilityPolicyValues,
  type CapabilityPolicySnapshot,
  type ResponseConstructionSelectionSnapshot,
  type RunControlsOperations,
} from "../../contracts/agents/runRequestControls";
import { ApiClientError } from "../transport/apiClient";
import { requireExactRecord, requireRecord, requireString } from "./agenticProjectionValidation";
import type { TrustedRouteClient } from "../transport/trustedRouteClient";

const MAX_BYTES = 16_384;
const readUnavailable = () => new Error("Run controls are unavailable. Reload current controls.");

export function createRunControlsOperations(
  client: TrustedRouteClient,
  currentAuthority: () => object,
): RunControlsOperations {
  const policy = resourceOperations({
    client, currentAuthority, path: "/api/v1/computer-delegation-policy",
    unavailable: "computer_delegation_policy_unavailable", field: "policy",
    wireValue: wirePolicy, snapshot: value => policySnapshot(value, {
      schemaId: "computer.delegation.policy.v1", capabilityName: COMPUTER_DELEGATION_CAPABILITY,
      authorityProfileId: COMPUTER_DELEGATION_AUTHORITY_PROFILE,
    }), value: (snapshot) => snapshot.policy,
  });
  const agentPolicy = resourceOperations({
    client, currentAuthority, path: "/api/v1/agent-run-policy",
    unavailable: "agent_run_policy_unavailable", field: "policy",
    wireValue: wirePolicy, snapshot: value => policySnapshot(value, {
      schemaId: "agent.run.policy.v1", capabilityName: AGENT_RUN_CAPABILITY,
      authorityProfileId: AGENT_RUN_AUTHORITY_PROFILE,
    }), value: (snapshot) => snapshot.policy,
  });
  const selection = resourceOperations({
    client, currentAuthority, path: "/api/v1/response-construction-selection",
    unavailable: "response_construction_selection_unavailable", field: "operator_provider_ids",
    wireValue: operators, snapshot: selectionSnapshot, value: (snapshot) => snapshot.operatorProviderIds,
  });
  return Object.freeze({
    inspectPolicy: policy.inspect,
    replacePolicy: (options) => policy.replace({ ...options, value: options.policy }),
    inspectAgentPolicy: agentPolicy.inspect,
    replaceAgentPolicy: (options) => agentPolicy.replace({ ...options, value: options.policy }),
    inspectSelection: selection.inspect,
    replaceSelection: (options) => selection.replace({ ...options, value: options.operatorProviderIds }),
  } satisfies RunControlsOperations);
}

/** Each resource has its own CAS and uncertain-write reconciliation fence. */
function resourceOperations<Value, Snapshot extends { readonly revision: number | null }>(options: {
  client: TrustedRouteClient;
  currentAuthority: () => object;
  path: string;
  unavailable: string;
  field: string;
  wireValue: (value: Value) => unknown;
  snapshot: (value: unknown) => Snapshot;
  value: (snapshot: Snapshot) => Value;
}) {
  let writing = false;
  let writeEpoch = 0;
  let needsReconciliation = false;

  function capture(signal?: AbortSignal) {
    if (signal?.aborted) throw new DOMException("Run controls request cancelled.", "AbortError");
    return options.currentAuthority();
  }
  function fence(authority: object, signal?: AbortSignal) {
    if (capture(signal) !== authority) throw readUnavailable();
  }

  return {
    async inspect(request: { readonly signal?: AbortSignal } = {}): Promise<Snapshot> {
      try {
        if (writing) throw readUnavailable();
        const authority = capture(request.signal);
        const epoch = writeEpoch;
        const result = options.snapshot(await waitForResponse(options.client.get(options.path, {
          signal: request.signal, maxResponseBytes: MAX_BYTES,
        }), request.signal));
        fence(authority, request.signal);
        // A read begun before a write cannot reconcile that write's outcome.
        if (writing || writeEpoch !== epoch) throw readUnavailable();
        needsReconciliation = false;
        return result;
      } catch (error) {
        if (request.signal?.aborted && error instanceof DOMException && error.name === "AbortError") throw error;
        throw readUnavailable();
      }
    },
    async replace(request: { expectedRevision: number | null; value: Value; signal?: AbortSignal }): Promise<Snapshot> {
      if (needsReconciliation) throw new RunControlsMutationError("outcome_unknown");
      if (writing) throw new RunControlsMutationError("unavailable");
      let authority: object;
      let expected: number | null;
      let wire: unknown;
      try {
        authority = capture(request.signal);
        expected = revision(request.expectedRevision);
        wire = options.wireValue(request.value);
        fence(authority, request.signal);
      } catch {
        throw new RunControlsMutationError("refused");
      }
      writing = true;
      writeEpoch += 1;
      try {
        const value = await waitForResponse(options.client.put(options.path, {
          signal: request.signal, maxResponseBytes: MAX_BYTES, acceptedStatuses: [503],
          body: { expected_revision: expected, [options.field]: wire },
        }), request.signal);
        fence(authority, request.signal);
        if (typeof value === "object" && value !== null && Object.keys(value).length === 1 && "detail" in value) {
          if (value.detail === options.unavailable) throw new RunControlsMutationError("unavailable");
          throw new RunControlsMutationError("outcome_unknown");
        }
        const result = options.snapshot(value);
        if (result.revision === null || (expected !== null && result.revision < expected) ||
          JSON.stringify(options.wireValue(options.value(result))) !== JSON.stringify(wire)) throw readUnavailable();
        return result;
      } catch (error) {
        if (error instanceof RunControlsMutationError && error.state !== "outcome_unknown") throw error;
        if (error instanceof ApiClientError && error.kind === "http") {
          if (error.status === 409) throw new RunControlsMutationError("conflict");
          if ([400, 401, 403, 413, 422].includes(error.status ?? 0)) throw new RunControlsMutationError("refused");
        }
        needsReconciliation = true;
        throw new RunControlsMutationError("outcome_unknown");
      } finally {
        writing = false;
      }
    },
  };
}

function integer(value: unknown, maximum: number): number {
  if (typeof value !== "number" || !Number.isSafeInteger(value) || value < 1 || value > maximum)
    throw new TypeError("Run controls value is invalid.");
  return value;
}
function revision(value: unknown): number | null {
  return value === null ? null : integer(value, Number.MAX_SAFE_INTEGER);
}
function operators(value: unknown): readonly string[] | null {
  if (value === null) return null;
  if (!Array.isArray(value) || value.length > 32 ||
    value.some((item) => typeof item !== "string" || item.length < 1 || item.length > 255 || /[^A-Za-z0-9_.:-]/.test(item)))
    throw new TypeError("Response operator selection is invalid.");
  return Object.freeze([...value]);
}
function wirePolicy(value: CapabilityPolicyValues) {
  const fields = requireRecord(value, "Policy values");
  const keys = policyKeys(fields);
  return Object.fromEntries(keys.sort().map(key => {
    const field = fields[key];
    if (typeof field !== "number" || !Number.isSafeInteger(field)) throw readUnavailable();
    return [key, field];
  }));
}
function policySnapshot(value: unknown, identity: {
  schemaId: string; capabilityName: string; authorityProfileId: string;
}): CapabilityPolicySnapshot {
  const fields = requireExactRecord(value, ["schema_id", "revision", "capability_name", "authority_profile_id", "policy", "policy_schema"]);
  if (fields.schema_id !== identity.schemaId || fields.capability_name !== identity.capabilityName ||
    fields.authority_profile_id !== identity.authorityProfileId) throw readUnavailable();
  const policySchema = policySchemaProjection(fields.policy_schema);
  const values = requireExactRecord(fields.policy, Object.keys(policySchema.properties));
  const policy = wirePolicy(values as CapabilityPolicyValues);
  for (const [key, field] of Object.entries(policySchema.properties)) {
    if (policy[key]! < field.minimum || (field.maximum !== undefined && policy[key]! > field.maximum)) throw readUnavailable();
  }
  return Object.freeze({ revision: revision(fields.revision), policy: Object.freeze(policy), policySchema });
}

function policyKeys(value: Record<string, unknown>): string[] {
  const keys = Object.keys(value);
  if (!keys.length || keys.length > 32 || keys.some(key => !/^[a-z][a-z0-9_]{0,127}$/.test(key) ||
    ["constructor", "prototype"].includes(key))) throw readUnavailable();
  return keys;
}

/** Unknown schema features fail closed; the Shell does not reinterpret authority rules. */
function policySchemaProjection(value: unknown): CapabilityPolicySchema {
  const schema = requireExactRecord(value, ["type", "title", "description", "additionalProperties", "required", "properties"]);
  if (schema.type !== "object" || schema.additionalProperties !== false) throw readUnavailable();
  const properties = requireRecord(schema.properties, "Policy schema properties");
  const keys = policyKeys(properties);
  if (!Array.isArray(schema.required) || schema.required.length !== keys.length ||
    new Set(schema.required).size !== keys.length || !keys.every(key => (schema.required as unknown[]).includes(key))) throw readUnavailable();
  const parsed = Object.fromEntries(keys.map(key => {
    const candidate = requireRecord(properties[key], "Policy field schema");
    const hasMaximum = Object.hasOwn(candidate, "maximum");
    const field = requireExactRecord(candidate, ["type", "title", "description", "minimum", ...(hasMaximum ? ["maximum"] : [])]);
    if (field.type !== "integer" || typeof field.minimum !== "number" || !Number.isSafeInteger(field.minimum) ||
      (hasMaximum && (typeof field.maximum !== "number" || !Number.isSafeInteger(field.maximum) || field.minimum > field.maximum))) throw readUnavailable();
    return [key, Object.freeze({ type: "integer" as const,
      title: requireString(field.title, 1, 255, "Policy field title"),
      description: requireString(field.description, 1, 2048, "Policy field description"),
      minimum: field.minimum, ...(hasMaximum ? { maximum: field.maximum as number } : {}) })];
  }));
  return Object.freeze({ type: "object", additionalProperties: false,
    title: requireString(schema.title, 1, 255, "Policy title"),
    description: requireString(schema.description, 1, 4096, "Policy description"),
    properties: Object.freeze(parsed), required: Object.freeze([...schema.required]) as readonly string[] });
}
function selectionSnapshot(value: unknown): ResponseConstructionSelectionSnapshot {
  const fields = requireExactRecord(value, ["schema_id", "revision", "operator_provider_ids"]);
  if (fields.schema_id !== "response.construction.selection.v1") throw readUnavailable();
  return Object.freeze({ revision: revision(fields.revision), operatorProviderIds: operators(fields.operator_provider_ids) });
}

function waitForResponse<T>(pending: Promise<T>, signal?: AbortSignal): Promise<T> {
  if (!signal) return pending;
  return new Promise((resolve, reject) => {
    const abort = () => reject(new DOMException("Run controls request cancelled.", "AbortError"));
    pending.then(resolve, reject).finally(() => signal.removeEventListener("abort", abort));
    if (signal.aborted) abort();
    else signal.addEventListener("abort", abort, { once: true });
  });
}
