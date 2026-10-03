import type { RoutingTurnInput } from "../../contracts/routing/routingRuns";
import type { FunctionToolRunSelection } from "../../contracts/functionTools/functionToolRuns";
import { canonicalJsonV1Bytes, type CanonicalJsonValue } from "../../presenter/canonicalJson";
import { buildAgentSessionAttachmentRequest } from "../agents/agentSessionClient";
import { array, identity, integer, profileId, record, revision, text, uuid } from "./routingValidation";

export function buildRoutingTurnRequest(options: RoutingTurnInput) {
  const sessionId = uuid(options.sessionId);
  const routerProfileId = profileId(options.routerProfileId);
  const expectedRevision = revision(options.expectedRevision);
  const computerAllowance = integer(options.computerAllowance, 1);
  const delegationLifetimeSeconds = integer(options.delegationLifetimeSeconds, 1);
  const goal = array(options.goalTextBlocks, 1, 32).map(value => {
    if (typeof value !== "string" || Array.from(value).length > 16_384 || value.includes("\0")) throw new TypeError("Routing goal is invalid.");
    return { type: "text", text: text(value, 262_144) };
  });
  if (new TextEncoder().encode(goal.map(block => block.text).join("\n")).length > 262_144) throw new TypeError("Routing task exceeds its disclosure limit.");
  const readRequests = array(options.readRequests ?? [], 0, 32).map(value => {
    const item = record(value, ["bindingId", "maximumCallCount", "arguments"]);
    return {
      binding_id: uuid(item.bindingId), maximum_call_count: integer(item.maximumCallCount, 1, 32),
      arguments: array(item.arguments, 1, 32).map(value => {
        if (value === null || typeof value !== "object" || Array.isArray(value)) throw new TypeError("Routing read arguments are invalid.");
        return value as Record<string, CanonicalJsonValue>;
      }),
    };
  });
  if (new Set(readRequests.map(item => item.binding_id)).size !== readRequests.length || readRequests.reduce((sum, item) => sum + item.maximum_call_count, 0) > 32 || readRequests.reduce((sum, item) => sum + item.arguments.length, 0) > 32 || canonicalJsonV1Bytes(readRequests).length > 131_072) throw new TypeError("Routing read request set is invalid.");
  const operators = options.responseOperators === undefined ? undefined : array(options.responseOperators, 0, 32).map(identity);
  const body = {
    router_profile_id: routerProfileId, expected_revision: expectedRevision, goal,
    ...buildAgentSessionAttachmentRequest(options), computer_allowance: computerAllowance,
    delegation_lifetime_seconds: delegationLifetimeSeconds, read_requests: readRequests,
    ...(operators === undefined ? {} : { response_construction: { schema_id: "agent.run.sequential.response_construction_selection.v1", schema_version: 1, operator_provider_ids: operators } }),
  };
  const bytes = canonicalJsonV1Bytes(body);
  if (bytes.length > 2_000_000) throw new TypeError("Routing request is too large.");
  // Own the exact submitted values before an asynchronous response or later view edit.
  const owned: typeof body = JSON.parse(new TextDecoder().decode(bytes));
  const limits: Omit<FunctionToolRunSelection, "presetId" | "presetRevision"> = {
    computerAllowance, delegationLifetimeSeconds,
    ...(readRequests.length === 0 ? {} : { readRequests: owned.read_requests.map(item => ({ bindingId: item.binding_id, maximumCallCount: item.maximum_call_count, arguments: item.arguments })) }),
    ...(operators === undefined ? {} : { responseOperators: owned.response_construction!.operator_provider_ids }),
  };
  return { sessionId, routerProfileId, expectedRevision, body: owned, limits };
}
