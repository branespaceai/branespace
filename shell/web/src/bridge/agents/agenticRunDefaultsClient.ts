import {
  AgenticRunDefaultsMutationError,
  type AgenticRunDefaults,
  type AgenticRunDefaultsOperations,
  type AgenticRunDefaultsSnapshot,
} from "../../contracts/agents/agenticRunDefaults";
import { ApiClientError } from "../transport/apiClient";
import { requireExactRecord } from "./agenticProjectionValidation";
import type { TrustedRouteClient } from "../transport/trustedRouteClient";

const PATH = "/api/v1/agent-run-defaults";
const MAX_BYTES = 16_384;
const readUnavailable = () => new Error("Run defaults are unavailable. Reload current settings.");

export function createAgenticRunDefaultsOperations(
  client: TrustedRouteClient,
  currentAuthority: () => object,
): AgenticRunDefaultsOperations {
  let writing = false;
  let writeEpoch = 0;
  let needsReconciliation = false;

  function capture(signal?: AbortSignal) {
    if (signal?.aborted) throw new DOMException("Run defaults request cancelled.", "AbortError");
    return currentAuthority();
  }
  function fence(authority: object, signal?: AbortSignal) {
    if (capture(signal) !== authority) throw readUnavailable();
  }

  return Object.freeze({
    async inspectAgenticRunDefaults(options: { readonly signal?: AbortSignal } = {}) {
      try {
        if (writing) throw readUnavailable();
        const authority = capture(options.signal);
        const epoch = writeEpoch;
        const result = snapshot(await waitForResponse(client.get(PATH, { signal: options.signal, maxResponseBytes: MAX_BYTES }), options.signal));
        fence(authority, options.signal);
        // A read begun before a write cannot reconcile that write's outcome.
        if (writing || writeEpoch !== epoch) throw readUnavailable();
        needsReconciliation = false;
        return result;
      } catch (error) {
        if (options.signal?.aborted && error instanceof DOMException && error.name === "AbortError") throw error;
        throw readUnavailable();
      }
    },
    async replaceAgenticRunDefaults(options: Parameters<AgenticRunDefaultsOperations["replaceAgenticRunDefaults"]>[0]) {
      if (needsReconciliation) throw new AgenticRunDefaultsMutationError("outcome_unknown");
      if (writing) throw new AgenticRunDefaultsMutationError("unavailable");
      let authority: object;
      let expected: number | null;
      let defaults: ReturnType<typeof wireDefaults>;
      try {
        authority = capture(options.signal);
        expected = revision(options.expectedRevision);
        defaults = wireDefaults(options.defaults);
        fence(authority, options.signal);
      } catch {
        throw new AgenticRunDefaultsMutationError("refused");
      }
      writing = true;
      writeEpoch += 1;
      try {
        const value = await waitForResponse(client.put(PATH, {
          signal: options.signal, maxResponseBytes: MAX_BYTES, acceptedStatuses: [503],
          body: { expected_revision: expected, defaults },
        }), options.signal);
        fence(authority, options.signal);
        if (typeof value === "object" && value !== null &&
          Object.keys(value).length === 1 && "detail" in value) {
          if (value.detail === "agent_run_defaults_unavailable")
            throw new AgenticRunDefaultsMutationError("unavailable");
          throw new AgenticRunDefaultsMutationError("outcome_unknown");
        }
        const result = snapshot(value);
        if (result.revision === null || (expected !== null && result.revision < expected) ||
          JSON.stringify(wireDefaults(result.defaults)) !== JSON.stringify(defaults)) throw readUnavailable();
        return result;
      } catch (error) {
        if (error instanceof AgenticRunDefaultsMutationError && error.state !== "outcome_unknown") throw error;
        if (error instanceof ApiClientError && error.kind === "http") {
          if (error.status === 409) throw new AgenticRunDefaultsMutationError("conflict");
          if ([400, 401, 403, 413, 422].includes(error.status ?? 0)) throw new AgenticRunDefaultsMutationError("refused");
        }
        needsReconciliation = true;
        throw new AgenticRunDefaultsMutationError("outcome_unknown");
      } finally {
        writing = false;
      }
    },
  });
}

function integer(value: unknown, maximum: number): number {
  if (typeof value !== "number" || !Number.isSafeInteger(value) || value < 1 || value > maximum)
    throw new TypeError("Run defaults value is invalid.");
  return value;
}
function revision(value: unknown): number | null {
  return value === null ? null : integer(value, Number.MAX_SAFE_INTEGER);
}
function operators(value: unknown): readonly string[] | null {
  if (value === null) return null;
  if (!Array.isArray(value) || value.length > 32 ||
    value.some((item) => typeof item !== "string" || item.length < 1 || item.length > 255 || /[^A-Za-z0-9_.:-]/.test(item)))
    throw new TypeError("Run defaults operators are invalid.");
  return Object.freeze([...value]);
}

function waitForResponse<T>(pending: Promise<T>, signal?: AbortSignal): Promise<T> {
  if (!signal) return pending;
  return new Promise((resolve, reject) => {
    const abort = () => reject(new DOMException("Run defaults request cancelled.", "AbortError"));
    pending.then(resolve, reject).finally(() => signal.removeEventListener("abort", abort));
    if (signal.aborted) abort();
    else signal.addEventListener("abort", abort, { once: true });
  });
}
function wireDefaults(value: AgenticRunDefaults) {
  const fields = requireExactRecord(value, ["computerAllowance", "delegationLifetimeSeconds", "responseOperators"]);
  return {
    computer_allowance: integer(fields.computerAllowance, 16),
    delegation_lifetime_seconds: integer(fields.delegationLifetimeSeconds, 3600),
    response_operators: operators(fields.responseOperators),
  };
}
function snapshot(value: unknown): AgenticRunDefaultsSnapshot {
  const fields = requireExactRecord(value, ["schema_id", "revision", "defaults"]);
  if (fields.schema_id !== "agent.run.defaults.v1") throw readUnavailable();
  const defaults = requireExactRecord(fields.defaults, ["computer_allowance", "delegation_lifetime_seconds", "response_operators"]);
  return Object.freeze({ revision: revision(fields.revision), defaults: Object.freeze({
    computerAllowance: integer(defaults.computer_allowance, 16),
    delegationLifetimeSeconds: integer(defaults.delegation_lifetime_seconds, 3600),
    responseOperators: operators(defaults.response_operators),
  }) });
}
