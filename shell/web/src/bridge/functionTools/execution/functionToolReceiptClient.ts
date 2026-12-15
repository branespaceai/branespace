import type {
  FunctionToolReceipt,
  FunctionToolReceiptOperations,
  FunctionToolReceiptPage,
  NativeToolActivity,
} from "../../../contracts/functionTools/functionToolReceipts";
import {
  CONTEXTUAL_FUNCTION_TOOLS,
  OPTIONAL_CONTEXT_FUNCTION_TOOLS,
  INSTRUCTION_CONTEXT_FUNCTION_TOOLS,
  UNIFIED_FUNCTION_TOOLS,
  TEXT_FUNCTION_TOOLS,
} from "../../../contracts/functionTools/functionTools";
import {
  requireBoolean,
  requireExactRecord,
  requireNullableDigest,
  requireNullableIdentity,
  requireSequence,
  requireString,
} from "../../agents/agenticProjectionValidation";
import type { TrustedRouteClient } from "../../transport/trustedRouteClient";

/** Fixed read route, independent of the process-local turn presenter. */
export function createFunctionToolReceiptOperations(
  client: TrustedRouteClient,
): FunctionToolReceiptOperations {
  return {
    async getTurnReceipts(options) {
      const sessionId = uuid(options.sessionId),
        turnId = uuid(options.turnId);
      const after = count(options.afterSequence ?? 0);
      const limit = positive(options.pageLimit ?? 32);
      if (limit > 64) throw invalid();
      const value = await client.get(
        `/api/v1/agent-sessions/${sessionId}/turns/${turnId}/tool-receipts?after_sequence=${after}&page_limit=${limit}`,
        { signal: options.signal, maxResponseBytes: 262_144 },
      );
      return parsePage(value, sessionId, turnId, after, limit);
    },
  };
}

function parsePage(
  value: unknown,
  sessionId: string,
  turnId: string,
  after: number,
  limit: number,
): FunctionToolReceiptPage {
  const r = requireExactRecord(value, [
    "schema_id",
    "schema_version",
    "session_id",
    "turn_id",
    "state",
    "revision",
    "execution_profile",
    "job_id",
    "run_id",
    "invocation_id",
    "run_classification",
    "known_attempt_count",
    "known_unsuccessful_count",
    "completed_with_tool_limitations",
    "native_tool_activity",
    "items",
    "next_after_sequence",
  ]);
  if (
    r.schema_id !== "conversation.turn.tool_receipt_page.v1" ||
    r.schema_version !== 1 ||
    r.session_id !== sessionId ||
    r.turn_id !== turnId ||
    !Array.isArray(r.items) ||
    r.items.length > limit ||
    !Array.isArray(r.native_tool_activity) ||
    r.native_tool_activity.length > 4
  )
    throw invalid();
  const page: FunctionToolReceiptPage = {
    sessionId,
    turnId,
    state: choice(r.state, [
      "queued",
      "running",
      "cancellation_requested",
      "completed",
      "failed",
      "cancelled",
      "outcome_unknown",
    ]),
    revision: positive(r.revision),
    executionProfile: choice(r.execution_profile, [
      TEXT_FUNCTION_TOOLS,
      CONTEXTUAL_FUNCTION_TOOLS,
      OPTIONAL_CONTEXT_FUNCTION_TOOLS,
      INSTRUCTION_CONTEXT_FUNCTION_TOOLS,
      UNIFIED_FUNCTION_TOOLS,
    ]),
    jobId: nullableUuid(r.job_id),
    runId: nullableUuid(r.run_id),
    invocationId: nullableUuid(r.invocation_id),
    runClassification:
      r.run_classification === null
        ? null
        : choice(r.run_classification, [
            "running",
            "completed",
            "failed",
            "cancelled",
            "outcome_unknown",
            "unavailable",
            "structural_invalid",
          ]),
    knownAttemptCount: count(r.known_attempt_count),
    knownUnsuccessfulCount: count(r.known_unsuccessful_count),
    completedWithToolLimitations: requireBoolean(
      r.completed_with_tool_limitations,
      "Tool limitations",
    ),
    items: r.items.map(parseReceipt),
    nativeToolActivity: r.native_tool_activity.map(parseNativeActivity),
    nextAfterSequence:
      r.next_after_sequence === null ? null : positive(r.next_after_sequence),
  };
  let previous = after;
  const attempts = new Set<string>();
  for (const item of page.items) {
    if (item.sequence <= previous || attempts.has(item.attemptId))
      throw invalid();
    previous = item.sequence;
    attempts.add(item.attemptId);
  }
  if (
    new Set(page.nativeToolActivity.map((item) => item.kind)).size !== page.nativeToolActivity.length ||
    page.nativeToolActivity.reduce((sum, item) => sum + item.unresolved, 0) > 1 ||
    (page.jobId === null && page.nativeToolActivity.length > 0) ||
    (page.runClassification === "completed" &&
      page.nativeToolActivity.some((item) => item.unresolved > 0 || item.unsuccessful > 0)) ||
    page.knownUnsuccessfulCount > page.knownAttemptCount ||
    page.items.length > page.knownAttemptCount ||
    page.items.filter((item) => item.settlement === "failed").length >
      page.knownUnsuccessfulCount ||
    page.items.filter((item) => item.settlement === "succeeded").length >
      page.knownAttemptCount - page.knownUnsuccessfulCount ||
    page.completedWithToolLimitations !==
      (page.state === "completed" &&
        page.runClassification === "completed" &&
        page.knownUnsuccessfulCount > 0) ||
    (page.jobId === null) !== (page.runId === null) ||
    (page.jobId === null) !== (page.invocationId === null) ||
    (page.jobId === null &&
      (page.runClassification !== null || page.knownAttemptCount !== 0)) ||
    (page.nextAfterSequence !== null &&
      (page.items.length === 0 || page.nextAfterSequence !== previous))
  )
    throw invalid();
  count(page.nativeToolActivity.reduce(
    (sum, item) => sum + item.succeeded + item.unsuccessful + item.unresolved,
    page.knownAttemptCount,
  ));
  return page;
}

function parseNativeActivity(value: unknown): NativeToolActivity {
  const r = requireExactRecord(value, ["kind", "succeeded", "unsuccessful", "unresolved"]);
  const item = {
    kind: choice(r.kind, [
      "web_search", "image_generation", "computer_execution", "computer_artifact_acquisition",
    ]),
    succeeded: count(r.succeeded),
    unsuccessful: count(r.unsuccessful),
    unresolved: count(r.unresolved),
  };
  if (item.unresolved > 1 || item.succeeded + item.unsuccessful + item.unresolved === 0)
    throw invalid();
  return item;
}

function parseReceipt(value: unknown): FunctionToolReceipt {
  const r = requireExactRecord(value, [
    "attempt_id",
    "move_id",
    "source_model_move_id",
    "sequence",
    "display_name",
    "binding_digest",
    "source_class",
    "source_id",
    "connection_binding_digest",
    "settlement",
    "effect_certainty",
    "stage",
    "reason_code",
    "recovery",
    "next_action",
    "observed_at",
    "settled_at",
    "rejected_at",
  ]);
  const item: FunctionToolReceipt = {
    attemptId: uuid(r.attempt_id),
    moveId: nullableUuid(r.move_id),
    sourceModelMoveId: uuid(r.source_model_move_id),
    sequence: positive(r.sequence),
    displayName: requireString(r.display_name, 1, 255, "Tool label"),
    bindingDigest: requireNullableDigest(r.binding_digest, "Tool binding"),
    sourceClass:
      r.source_class === null
        ? null
        : choice(r.source_class, ["remote_mcp", "typed_capability"]),
    sourceId: requireNullableIdentity(r.source_id, "Tool source"),
    connectionBindingDigest: requireNullableDigest(
      r.connection_binding_digest,
      "Connection binding",
    ),
    settlement: choice(r.settlement, ["succeeded", "failed"]),
    effectCertainty: choice(r.effect_certainty, ["no_effect", "confirmed"]),
    stage: choice(r.stage, [
      "proposal",
      "binding",
      "authorization",
      "connection",
      "dispatch",
      "response",
    ]),
    reasonCode: requireNullableIdentity(r.reason_code, "Tool reason"),
    recovery: choice(r.recovery, [
      "repair_arguments",
      "engine_may_replan",
      "tool_disabled_for_run",
      "user_action_required",
      "stop",
    ]),
    nextAction: choice(r.next_action, [
      "none",
      "inspect_run",
      "revise_request",
      "review_tool_settings",
      "review_authorization",
    ]),
    observedAt: timestamp(r.observed_at),
    settledAt: r.settled_at === null ? null : timestamp(r.settled_at),
    rejectedAt: r.rejected_at === null ? null : timestamp(r.rejected_at),
  };
  const rejected = item.moveId === null;
  if (
    rejected !== (item.rejectedAt !== null) ||
    rejected === (item.settledAt !== null) ||
    (rejected &&
      (item.settlement !== "failed" || item.effectCertainty !== "no_effect")) ||
    endsBeforeObservation(item)
  )
    throw invalid();
  return item;
}

function endsBeforeObservation(item: FunctionToolReceipt): boolean {
  const end = item.settledAt ?? item.rejectedAt!;
  // Both timestamps are UTC. Core records settlements in whole seconds,
  // while reservation events may carry fractions of that same second.
  const startSecond = item.observedAt.slice(0, 19);
  const endSecond = end.slice(0, 19);
  if (endSecond !== startSecond) return endSecond < startSecond;
  if (item.settledAt && !end.includes(".")) return false;
  const micros = (value: string) => (value.match(/\.(\d+)/)?.[1] ?? "").padEnd(6, "0");
  return micros(end) < micros(item.observedAt);
}

function uuid(value: unknown): string {
  const text = requireString(value, 36, 36, "Tool receipt identity");
  if (
    !/^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/.test(text)
  )
    throw invalid();
  return text;
}
function nullableUuid(value: unknown): string | null {
  return value === null ? null : uuid(value);
}
function count(value: unknown): number {
  return requireSequence(value, "Tool receipt count");
}
function positive(value: unknown): number {
  const n = count(value);
  if (n < 1) throw invalid();
  return n;
}
function choice<const T extends string>(
  value: unknown,
  values: readonly T[],
): T {
  if (typeof value !== "string" || !values.includes(value as T))
    throw invalid();
  return value as T;
}
function timestamp(value: unknown): string {
  const text = requireString(value, 1, 40, "Tool receipt time");
  if (
    !/^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,6})?(?:Z|\+00:00)$/.test(
      text,
    ) ||
    !Number.isFinite(Date.parse(text))
  )
    throw invalid();
  return text;
}
function invalid(): TypeError {
  return new TypeError("Tool receipts are unavailable.");
}
