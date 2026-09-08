import type { FunctionToolGrantReview } from "../contracts/functionToolGrants";
import type { FunctionToolProfile } from "../contracts/functionTools";

/** Match a read-only review to the exact saved selection before displaying readiness. */
export function functionToolGrantReviewMatchesProfile(
  review: FunctionToolGrantReview,
  profile: FunctionToolProfile,
  allowance: number,
  lifetime: number,
): boolean {
  const required = review.requirements;
  const modelScope = profile.executionProfile.includes("contextual_")
    ? "model.infer.contextual_tools.authority_scope.v1"
    : "model.infer.tools.authority_scope.v1";
  return (
    review.computerSelectionId === profile.computerSelectionId &&
    review.presetId === profile.presetId &&
    review.presetRevision === profile.revision &&
    review.computerAllowance === allowance &&
    review.delegationLifetimeSeconds === lifetime &&
    required[0]?.grant.authorityScopeSchemaId === modelScope &&
    required.every(
      (item) => item.grant.callerPluginId === profile.agentProviderPluginId,
    ) &&
    required.length === 2 + profile.functionToolBindings.length * 2 &&
    profile.functionToolBindings.every(
      (tool, i) =>
        tool.sourceClass === "remote_mcp" &&
        required[2 + i * 2]?.toolBindingId === tool.bindingId &&
        required[3 + i * 2]?.toolBindingId === tool.bindingId,
    )
  );
}
