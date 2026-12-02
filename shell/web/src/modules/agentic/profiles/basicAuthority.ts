import type { LegacyModelOnlyRunAuthorityInput, ModelOnlyCompositionPreset, ModelOnlyRunAuthority } from "../../../contracts/agents/agentic";

export const BASIC_FAMILY = "agent.run.composition_preset.model_only.v1";
export type BasicComposerPreset = ModelOnlyCompositionPreset & {
  readonly family: typeof BASIC_FAMILY;
  readonly executionProfile: "agent.run.single_move.model_only.v1";
};

export function basicProfileAuthoritySelection(profile: ModelOnlyCompositionPreset, withFiles = false): LegacyModelOnlyRunAuthorityInput {
  return {
    ...(profile.compactionProviderId ? { presetId: profile.presetId, expectedPresetRevision: profile.revision } : {}),
    agentProviderId: profile.agentProviderId, expectedAgentProviderPluginId: profile.agentProviderPluginId,
    modelProviderId: profile.modelProviderId, expectedModelProviderPluginId: profile.modelProviderPluginId,
    modelId: profile.modelId, executionProfile: withFiles
      ? "agent.run.single_move.conversation_history.contextual.v1"
      : "agent.run.single_move.conversation_history.model_only.v1",
  };
}

export function completeBasicAuthority(profile: Pick<ModelOnlyCompositionPreset, "compactionProviderId">, value: ModelOnlyRunAuthority): boolean {
  return ["leaf_model", "conversation_history",
    ...(profile.compactionProviderId ? ["context_compaction", "compaction_summary"] : []),
  ].every(kind => value.requiredGrants.some(item => item.kind === kind));
}
