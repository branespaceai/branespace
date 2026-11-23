import type { AgentSessionTurnSubmissionOutcome } from "../../contracts/agents/agentic";
import type { FunctionToolRunSelection } from "../../contracts/functionTools/functionToolRuns";
import type { RoutingConversationOperations, RoutingSubmission } from "../../contracts/routing/routingRuns";
import type { WebShellPresenterSessionMetadata } from "../../contracts/governance/authority/shellAuthority";
import { ApiClientError } from "../transport/apiClient";
import type { TrustedRouteClient } from "../transport/trustedRouteClient";
import { buildRoutingTurnRequest } from "./routingRunRequests";
import { parseRoutingSubmission } from "./routingRunProjections";
import { createRoutingProfileOperations } from "./routingProfileClient";
import { uuid } from "./routingValidation";

export interface RoutingRunAuthority {
  requireStandaloneChat?(sessionId: string): void;
  current(): { readonly metadata: WebShellPresenterSessionMetadata; readonly generation: string };
  adopt(submission: AgentSessionTurnSubmissionOutcome, selection: FunctionToolRunSelection): void;
}
interface Pending {
  readonly request: ReturnType<typeof buildRoutingTurnRequest>;
  readonly nonce: string;
  readonly parentId: string;
  readonly generation: string;
  receipt: RoutingSubmission | null;
  checking: boolean;
  cancelStarted: boolean;
}
const REJECTIONS = [400, 401, 403, 404, 409, 413, 422];
const MAX_RESPONSE_BYTES = 2_097_152;
const TERMINAL_STATES = ["submitted", "failed", "outcome_unknown", "cancelled"];

/** One view's retained routing receipt and exact destination adoption; no retry loop. */
export function createRoutingConversationOperations(client: TrustedRouteClient, authority: RoutingRunAuthority): RoutingConversationOperations {
  let pending: Pending | null = null;
  let active = true;
  function current() { if (!active) throw new Error("Routing controls are unavailable."); return authority.current(); }
  function headers(mutation = false) {
    const parent = current().metadata;
    return { "Branespace-Presenter-Session-Id": parent.presenterSessionId, ...(mutation ? { Origin: parent.shellOrigin } : {}) };
  }
  function retained(sessionId: string): Pending {
    const parent = current(), value = pending;
    if (!value || value.request.sessionId !== uuid(sessionId) || value.parentId !== parent.metadata.presenterSessionId || value.generation !== parent.generation) throw new Error("The original routing submission is unavailable.");
    return value;
  }
  function accept(value: unknown, original: Pending): RoutingSubmission {
    if (retained(original.request.sessionId) !== original) throw new Error("Routing submission custody changed.");
    const result = parseRoutingSubmission(value, original.request.sessionId), previous = original.receipt;
    if (result.routerProfileId !== original.request.routerProfileId || result.routerProfileRevision !== original.request.expectedRevision || (previous && (result.attemptId !== previous.attemptId || result.revision < previous.revision || (previous.selectedTarget !== null && JSON.stringify(result.selectedTarget) !== JSON.stringify(previous.selectedTarget)) || (previous.state === "submitted" && result.state !== "submitted")))) throw new TypeError("Routing receipt does not match the original submission.");
    if (previous && TERMINAL_STATES.includes(previous.state)) {
      const { submission: _previousTurn, contextCompaction: _previousContext, ...previousRoute } = previous;
      const { submission: _currentTurn, contextCompaction: _currentContext, ...currentRoute } = result;
      if (JSON.stringify(previousRoute) !== JSON.stringify(currentRoute)) throw new TypeError("A terminal routing decision cannot change.");
    }
    if (result.submission && result.selectedTarget?.family === "agent.run.composition_preset.sequential_function_tools_trusted_host.v1") {
      authority.adopt(result.submission, { ...original.request.limits, presetId: result.selectedTarget.presetId, presetRevision: result.selectedTarget.presetRevision });
    }
    const before = previous?.contextCompaction, after = result.contextCompaction;
    if (before && after && before.progress.operation_id === after.progress.operation_id &&
        typeof before.progress.revision === "number" && typeof after.progress.revision === "number" &&
        after.progress.revision < before.progress.revision) {
      original.receipt = structuredClone({ ...result, contextCompaction: before });
      return original.receipt;
    }
    original.receipt = structuredClone(result);
    return result;
  }
  return Object.freeze({
    profiles: createRoutingProfileOperations(client, () => current().metadata),
    async submit(options) {
      authority.requireStandaloneChat?.(options.sessionId);
      let original: Pending;
      try {
        const parent = current();
        if (options.signal?.aborted || (pending && !["submitted", "failed", "cancelled"].includes(pending.receipt?.state ?? ""))) throw new TypeError("An earlier routing submission requires reconciliation.");
        const request = buildRoutingTurnRequest(options);
        original = { request, nonce: crypto.randomUUID(), parentId: parent.metadata.presenterSessionId, generation: parent.generation, receipt: null, checking: true, cancelStarted: false };
      } catch { throw new ApiClientError("Routing request is invalid or unavailable; nothing was submitted.", "invalid_request"); }
      pending = original;
      try {
        const value = await waitForResponse(client.post(`/api/v1/agent-sessions/${original.request.sessionId}/routing-turns`, { signal: options.signal, headers: { ...headers(true), "Idempotency-Key": original.nonce }, body: original.request.body, maxResponseBytes: MAX_RESPONSE_BYTES }), options.signal);
        try { return accept(value, original); }
        catch { throw new ApiClientError("Core accepted the routing request but its receipt could not be confirmed.", "invalid_json", 202); }
      } catch (error) {
        if (pending === original && error instanceof ApiClientError && error.kind === "http" && REJECTIONS.includes(error.status ?? 0)) pending = null;
        if (error instanceof ApiClientError && error.kind === "http" && error.status !== undefined && error.status >= 400 && error.status < 500 && !REJECTIONS.includes(error.status)) throw new ApiClientError("The routing submission result is unknown. Check its saved state before continuing.", "network", error.status);
        throw error;
      } finally { original.checking = false; }
    },
    async recover(options) {
      current();
      if (pending === null) return null;
      const original = retained(options.sessionId);
      if (original.checking) return null;
      original.checking = true;
      try {
        const value = await waitForResponse(client.get(`/api/v1/agent-sessions/${original.request.sessionId}/routing-turns/submission`, { signal: options.signal, headers: { ...headers(), "Idempotency-Key": original.nonce }, maxResponseBytes: MAX_RESPONSE_BYTES }), options.signal);
        return accept(value, original);
      } finally { original.checking = false; }
    },
    acknowledgeUnknown(options) {
      const original = retained(options.sessionId);
      if (original.receipt?.state !== "outcome_unknown" || original.receipt.attemptId !== uuid(options.attemptId)) throw new ApiClientError("The unknown routing receipt is unavailable.", "invalid_request");
      pending = null;
    },
    async cancel(options) {
      const original = retained(options.sessionId), attemptId = uuid(options.attemptId);
      if (options.signal?.aborted || original.cancelStarted || original.receipt?.attemptId !== attemptId) throw new ApiClientError("Routing cancellation is unavailable; nothing was submitted.", "invalid_request");
      original.cancelStarted = true;
      return accept(await waitForResponse(client.postWithoutBody(`/api/v1/agent-sessions/${original.request.sessionId}/routing-turns/${attemptId}/cancel`, { signal: options.signal, headers: { ...headers(true), "Idempotency-Key": crypto.randomUUID() }, maxResponseBytes: MAX_RESPONSE_BYTES }), options.signal), original);
    },
    async inspectTurn(options) {
      const sessionId = uuid(options.sessionId), turnId = uuid(options.turnId), parent = current();
      try {
        const value = await client.get(`/api/v1/agent-sessions/${sessionId}/turns/${turnId}/routing`, { signal: options.signal, headers: headers(), maxResponseBytes: MAX_RESPONSE_BYTES });
        if (current().generation !== parent.generation || current().metadata.presenterSessionId !== parent.metadata.presenterSessionId) throw new Error("Routing authority changed.");
        const result = parseRoutingSubmission(value, sessionId);
        if (result.submission?.turn.turnId !== turnId) throw new TypeError("Routing provenance belongs to another turn.");
        return result;
      } catch (error) { if (error instanceof ApiClientError && error.kind === "http" && error.status === 404) return null; throw error; }
    },
    clear() { active = false; pending = null; },
  } satisfies RoutingConversationOperations);
}

function waitForResponse<T>(promise: Promise<T>, signal?: AbortSignal): Promise<T> {
  if (!signal) return promise;
  return new Promise<T>((resolve, reject) => {
    const abort = () => { signal.removeEventListener("abort", abort); reject(new ApiClientError("Routing observation was cancelled; check the saved receipt.", "aborted")); };
    promise.then(value => { signal.removeEventListener("abort", abort); if (!signal.aborted) resolve(value); }, error => { signal.removeEventListener("abort", abort); reject(error); });
    if (signal.aborted) abort(); else signal.addEventListener("abort", abort, { once: true });
  });
}
