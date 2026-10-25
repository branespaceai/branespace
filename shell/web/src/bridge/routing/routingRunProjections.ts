import type { RoutingSubmission, RoutingTarget } from "../../contracts/routing/routingRuns";
import { parseAgentSessionTurnSubmission, parseDurableCompaction } from "../agents/agentSessionProjections";
import { family, integer, nullable, oneOf, profileId, record, revision, text, uuid } from "./routingValidation";

export function parseRoutingSubmission(value: unknown, sessionId: string): RoutingSubmission {
  const item = record(value, ["schema_id", "schema_version", "attempt_id", "session_id", "router_profile_id", "router_profile_revision", "revision", "state", "reason_code", "selected_target", "router_invocation_id", "classifier_invocation_id", "submission", ...(value && typeof value === "object" && Object.hasOwn(value, "context_compaction") ? ["context_compaction"] : [])]);
  if (item.schema_id !== "conversation.routing_submission.v1" || item.schema_version !== 1 || item.session_id !== sessionId) throw new TypeError("Routing submission does not match its request.");
  const state = oneOf(item.state, ["reserved", "classifying", "selected", "dispatching", "submitted", "failed", "outcome_unknown", "cancelled"]);
  const selectedTarget = nullable(item.selected_target, parseRoutingTarget);
  const submission = item.submission === null ? null : parseAgentSessionTurnSubmission(item.submission, sessionId);
  const reasonCode = nullable(item.reason_code, value => {
    const code = text(value, 96);
    if (!/^[a-z0-9_.]+$/.test(code)) throw new TypeError("Routing reason is invalid.");
    return code;
  });
  if ((state === "submitted") !== (submission !== null) ||
    (["selected", "dispatching", "submitted"].includes(state) && selectedTarget === null) ||
    (["reserved", "classifying"].includes(state) && selectedTarget !== null) ||
    (["failed", "outcome_unknown", "cancelled"].includes(state) && reasonCode === null)) throw new TypeError("Routing submission state is inconsistent.");
  if (submission !== null && (submission.turn.selection.presetId !== selectedTarget?.presetId || submission.turn.selection.presetRevision !== selectedTarget.presetRevision)) throw new TypeError("Routing destination does not match its accepted turn.");
  return {
    attemptId: uuid(item.attempt_id), sessionId: uuid(item.session_id),
    routerProfileId: profileId(item.router_profile_id), routerProfileRevision: revision(item.router_profile_revision),
    revision: integer(item.revision, 1, 12), state, reasonCode, selectedTarget,
    contextCompaction: item.context_compaction == null ? null : parseDurableCompaction(item.context_compaction),
    routerInvocationId: nullable(item.router_invocation_id, uuid), classifierInvocationId: nullable(item.classifier_invocation_id, uuid), submission,
  };
}

function parseRoutingTarget(value: unknown): RoutingTarget {
  const item = record(value, ["alias", "family", "preset_id", "preset_revision"]);
  return { alias: text(item.alias, 64), family: family(item.family), presetId: profileId(item.preset_id), presetRevision: revision(item.preset_revision) };
}
