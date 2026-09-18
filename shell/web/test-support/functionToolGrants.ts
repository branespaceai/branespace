import type {
  FunctionToolGrantRequirement,
  FunctionToolGrantReview,
} from "../src/contracts/functionTools/functionToolGrants";
import {
  DIGEST,
  DRAFT,
  PRESET_ID,
  REVISION,
  TOOL_OPTIONS,
  UUID,
  fixtureProfile,
} from "./functionTools";

export const GRANT_PROFILE = fixtureProfile({
  functionToolBindings: [
    {
      ...TOOL_OPTIONS[1]!,
      ordinal: 1,
      catalogOperationId: null,
      connectionId: null,
    },
  ],
});
function requirement(
  role: FunctionToolGrantRequirement["role"],
  digit: string,
): FunctionToolGrantRequirement {
  const model = role === "model_tools" || role === "conversation_context";
  const capability = model
    ? "model.infer"
    : role === "agent_use"
      ? "agent.run.tool_use"
      : "mcp.tool.invoke";
  return {
    requirementId: UUID(digit),
    role,
    grant: {
      callerPluginId: DRAFT.agentProviderPluginId,
      capabilityName: capability,
      riskClass: model ? "low" : "critical",
      authorityScopeSchemaId:
        role === "model_tools"
          ? "model.infer.tools.authority_scope.v1"
          : role === "conversation_context"
            ? "agent.run.conversation_context_egress_authority_scope.v4"
            : `${capability}.authority_scope.v1`,
      authorityScopeDigest: `sha256:${digit.repeat(64)}`,
    },
    grantStatus: "missing",
    grantRevision: null,
    toolBindingId: model ? null : TOOL_OPTIONS[1]!.bindingId,
    destination: model ? "Fixture local model" : "https://mcp.example/tools",
    effectClass: model ? "model_inference" : "unclassified_external",
    dataEgressClass: model ? "none" : "external_provider",
    operationApprovalClass: model ? null : "per_operation",
    revocationScope: "all_exact_grant_dependents",
    authenticationClass: model ? null : "none",
  };
}
export const GRANT_REVIEW: FunctionToolGrantReview = {
  grantRequirementsSnapshotId: UUID("a"),
  presetId: PRESET_ID,
  presetRevision: REVISION,
  bindingDigest: DIGEST,
  requirements: [
    requirement("model_tools", "1"),
    requirement("conversation_context", "2"),
    requirement("agent_use", "3"),
    requirement("leaf_effect", "4"),
  ],
  expiresInSeconds: 60,
  presenterSessionId: UUID("b"),
  computerSelectionId: DIGEST,
  computerResourceReference: UUID("7"),
  computerDisplayLabel: "Fixture computer",
  computerAllowance: 16,
  delegationLifetimeSeconds: 1800,
  predicateCount: 1,
  computerApprovalClass: "per_operation",
};
export const ACTIVE_GRANT_REVIEW: FunctionToolGrantReview = {
  ...GRANT_REVIEW,
  requirements: GRANT_REVIEW.requirements.map((item) => ({
    ...item,
    grantStatus: "active",
    grantRevision: 3,
  })),
};
