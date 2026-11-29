import { ApiClientError } from "../../transport/apiClient";
import type { FunctionToolRunSelection } from "../../../contracts/functionTools/functionToolRuns";
import { FUNCTION_TOOL_FAMILY } from "../../../contracts/functionTools/functionTools";
import { canonicalJsonV1Bytes, type CanonicalJsonValue } from "../../../presenter/canonicalJson";
import { parseAgentSessionTurnSubmission } from "../../agents/agentSessionProjections";
import { requireExactRecord, requireRecord } from "../../agents/agenticProjectionValidation";
import { parseRoutingSubmission } from "../../routing/routingRunProjections";
import { array, identity, integer, oneOf, profileId, revision, uuid } from "../../routing/routingValidation";

/** Recover only the original Core-promoted request. No submission, retry, or presenter renewal. */
export async function readQueuedFunctionToolTurn(queue: unknown, options: {
  sessionId: string; turnId: string;
  readSubmission: (routed: boolean, inputId: string) => Promise<unknown>;
}) {
  const sessionId = uuid(options.sessionId), turnId = uuid(options.turnId);
  const snapshot = requireExactRecord(queue, ["control", "steering_turn_id", "items"]);
  if (requireRecord(snapshot.control, "Queue control").session_id !== sessionId) throw unavailable();
  const candidates = array(snapshot.items, 0, 16).map(item => requireRecord(item, "Pending input"))
    .filter(item => {
      if (item.session_id !== sessionId) throw unavailable();
      const mode = oneOf(item.mode, ["queue", "steer"]);
      const state = oneOf(item.state, ["pending", "dispatching", "running", "applied", "held"]);
      const linkedTurn = item.turn_id === null ? null : uuid(item.turn_id);
      return mode === "queue" && (state === "dispatching" || state === "running") &&
        (linkedTurn === null || linkedTurn === turnId);
    });
  if (candidates.length === 0) return "unattached" as const;
  if (candidates.length !== 1) throw unavailable();
  const item = candidates[0]!;
  const command = requireRecord(item.command, "Captured input");
  const inputId = uuid(item.input_id);
  const limits = capturedFunctionToolLimits(command);
  let submitted;
  let selection: FunctionToolRunSelection;
  if (Object.hasOwn(command, "router_profile_id")) {
    const receipt = parseRoutingSubmission(await options.readSubmission(true, inputId), sessionId);
    if (receipt.routerProfileId !== profileId(command.router_profile_id) ||
      receipt.routerProfileRevision !== revision(command.expected_revision)) throw unavailable();
    if (["reserved", "classifying", "selected", "dispatching"].includes(receipt.state)) return "pending" as const;
    if (receipt.state !== "submitted" || receipt.selectedTarget?.family !== FUNCTION_TOOL_FAMILY || !receipt.submission)
      throw unavailable();
    submitted = receipt.submission;
    selection = { ...limits, presetId: receipt.selectedTarget.presetId, presetRevision: receipt.selectedTarget.presetRevision };
  } else {
    const receipt = requireExactRecord(await options.readSubmission(false, inputId), ["state", "submission"]);
    if (receipt.state === "pending" && receipt.submission === null) return "pending" as const;
    if (receipt.state !== "accepted" || receipt.submission === null) throw unavailable();
    submitted = parseAgentSessionTurnSubmission(receipt.submission, sessionId);
    selection = { ...limits, presetId: profileId(command.preset_id), presetRevision: revision(command.expected_revision) };
  }
  if (submitted.turn.turnId !== turnId || submitted.turn.selection.presetId !== selection.presetId ||
    submitted.turn.selection.presetRevision !== selection.presetRevision) throw unavailable();
  return { submitted, selection };
}

export function capturedFunctionToolLimits(command: Record<string, unknown>): Omit<FunctionToolRunSelection, "presetId" | "presetRevision"> {
  const reads = array(command.read_requests ?? [], 0, 32).map(value => {
    const item = requireExactRecord(value, ["binding_id", "maximum_call_count", "arguments"]);
    return { bindingId: uuid(item.binding_id), maximumCallCount: integer(item.maximum_call_count, 1, 32),
      arguments: array(item.arguments, 1, 32).map(value => requireRecord(value, "Read arguments")) };
  });
  if (new Set(reads.map(item => item.bindingId)).size !== reads.length ||
    reads.reduce((n, item) => n + item.maximumCallCount, 0) > 32 ||
    reads.reduce((n, item) => n + item.arguments.length, 0) > 32 ||
    canonicalJsonV1Bytes(reads as unknown as CanonicalJsonValue).byteLength > 131_072) throw unavailable();
  let operators: string[] | undefined;
  if (command.response_construction != null) {
    const construction = requireExactRecord(command.response_construction, ["schema_id", "schema_version", "operator_provider_ids"]);
    if (construction.schema_id !== "agent.run.sequential.response_construction_selection.v1" || construction.schema_version !== 1)
      throw unavailable();
    operators = array(construction.operator_provider_ids, 0, 32).map(identity);
  }
  return { computerAllowance: integer(command.computer_allowance, 1),
    delegationLifetimeSeconds: integer(command.delegation_lifetime_seconds, 1),
    ...(reads.length ? { readRequests: reads } : {}), ...(operators === undefined ? {} : { responseOperators: operators }) };
}

function unavailable() { return new Error("Queued function-tool approval handoff is unavailable."); }

// A transport may ignore cancellation. Retire this wait without using its late
// response; the original nonce remains available for a separate receipt read.
export function waitForSubmissionResponse<T>(pending: Promise<T>, signal?: AbortSignal): Promise<T> {
  if (signal === undefined) return pending;
  return new Promise<T>((resolve, reject) => {
    const abort = () => {
      signal.removeEventListener("abort", abort);
      reject(new ApiClientError("Function-tool submission check was cancelled.", "aborted"));
    };
    pending.then(
      value => { signal.removeEventListener("abort", abort); resolve(value); },
      error => { signal.removeEventListener("abort", abort); reject(error); },
    );
    if (signal.aborted) abort();
    else signal.addEventListener("abort", abort, { once: true });
  });
}
