import type { FunctionToolGrantReview } from "../contracts/functionTools/functionToolGrants";
import {
  CONTEXTUAL_FUNCTION_TOOLS,
  OPTIONAL_CONTEXT_FUNCTION_TOOLS,
  INSTRUCTION_CONTEXT_FUNCTION_TOOLS,
  UNIFIED_FUNCTION_TOOLS,
  TEXT_FUNCTION_TOOLS,
  type FunctionToolProfile,
} from "../contracts/functionTools/functionTools";

/** Match a read-only review to the exact saved selection before displaying readiness. */
export function functionToolGrantReviewMatchesProfile(
  review: FunctionToolGrantReview,
  profile: FunctionToolProfile,
  allowance: number,
  lifetime: number,
): boolean {
  const required = review.requirements;
  let modelScope: string;
  switch (profile.executionProfile) {
    case TEXT_FUNCTION_TOOLS:
      modelScope = "model.infer.tools.authority_scope.v1";
      break;
    case CONTEXTUAL_FUNCTION_TOOLS:
      modelScope = "model.infer.contextual_tools.authority_scope.v1";
      break;
    case OPTIONAL_CONTEXT_FUNCTION_TOOLS:
      modelScope = "model.infer.contextual_tools.authority_scope.v2";
      break;
    case INSTRUCTION_CONTEXT_FUNCTION_TOOLS:
      modelScope = "model.infer.contextual_tools.authority_scope.v3";
      break;
    case UNIFIED_FUNCTION_TOOLS:
      modelScope = "model.infer.contextual_tools.authority_scope.v4";
      break;
    default:
      return false;
  }
  const expected = [
    { role: "model_tools", caller: profile.agentProviderPluginId, binding: null },
    { role: "conversation_context", caller: profile.agentProviderPluginId, binding: null },
    ...(profile.compactionProviderId ? [
      { role: "context_compaction", caller: profile.agentProviderPluginId, binding: null },
      { role: "compaction_summary", caller: profile.compactionProviderPluginId, binding: null },
    ] : []),
    ...profile.functionToolBindings.flatMap((tool) => [
      { role: "agent_use", caller: profile.agentProviderPluginId, binding: tool.bindingId },
      { role: "leaf_effect", caller: profile.agentProviderPluginId, binding: tool.bindingId },
    ]),
    ...(profile.imageGenerationProviderId === null ? [] : [
      { role: "native_image_generation", caller: profile.agentProviderPluginId, binding: null },
    ]),
    ...(profile.webSearchProviderId === null ? [] : [
      { role: "native_web_search", caller: profile.agentProviderPluginId, binding: null },
    ]),
    ...(profile.memoryMode !== "bound" ? [] : [
      { role: "memory_retention", caller: profile.memoryPluginId, binding: null },
      { role: "memory_embedding", caller: profile.memoryPluginId, binding: null },
    ]),
  ];
  return (
    (!profile.compactionProviderId || (
      required[2]?.destination === profile.compactionProviderId &&
      required[3]?.destination === required[0]?.destination &&
      required[3]?.dataEgressClass === required[0]?.dataEgressClass
    )) &&
    review.computerSelectionId === profile.computerSelectionId &&
    review.presetId === profile.presetId &&
    review.presetRevision === profile.revision &&
    review.computerAllowance === allowance &&
    review.delegationLifetimeSeconds === lifetime &&
    required[0]?.grant.authorityScopeSchemaId === modelScope &&
    required.length === expected.length &&
    expected.every(
      (item, i) =>
        required[i]?.role === item.role &&
        required[i]?.grant.callerPluginId === item.caller &&
        required[i]?.toolBindingId === item.binding,
    )
  );
}
