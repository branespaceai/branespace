import type { AgentRunAuthorityGrantKind, ModelOnlyCompositionPreset, ModelOnlyCompositionPresetCatalog, ModelOptionCatalog } from "../../../contracts/agents/agentic";
import type { SequentialCompositionPreset, SequentialCompositionPresetList } from "../../../contracts/onboarding/onboarding";
import { FUNCTION_TOOL_FAMILY, type FunctionToolProfile } from "../../../contracts/functionTools/functionTools";
import { clearNode, type WorkspaceElements } from "../workspace/view";
import { agentModelCaution } from "../../../host/ui/providerLabels";
import { appendTechnicalFact } from "../workspace/feedback";
import { renderAuthorityDormant } from "./presentation";
import { BASIC_FAMILY, type BasicComposerPreset } from "./basicAuthority";

export interface SelectableSequentialProfile {
  readonly preset: SequentialCompositionPreset | FunctionToolProfile | BasicComposerPreset;
  readonly companion: ModelOnlyCompositionPreset | undefined;
  readonly availability: "available" | "unavailable" | "indeterminate";
  readonly availabilityReason: string | null;
}

export function availableBasicDefault(
  catalog: ModelOnlyCompositionPresetCatalog | null,
): SelectableSequentialProfile | undefined {
  if (!catalog?.defaultPresetId) return undefined;
  const basic = catalog.presets.find(preset => preset.presetId === catalog.defaultPresetId);
  if (basic?.availability !== "available" || !basic.compactionProviderId || !basic.compactionProviderPluginId) return undefined;
  return {
    preset: { ...basic, family: BASIC_FAMILY, executionProfile: "agent.run.single_move.model_only.v1" },
    companion: basic, availability: basic.availability, availabilityReason: basic.availabilityReason,
  };
}

export function profileSupportsConversationRun(
  profile: SelectableSequentialProfile,
): profile is SelectableSequentialProfile & { readonly preset: BasicComposerPreset | SequentialCompositionPreset; readonly companion: ModelOnlyCompositionPreset } {
  return profileSupportsSequentialRun(profile) ||
    (profile.preset.family === BASIC_FAMILY && profile.availability === "available" && profile.companion !== undefined);
}

const RETAINED_SEQUENTIAL_PROFILE_REASON =
  "Edit and save this older profile before using it for a new message.";
const MISSING_CONVERSATION_AUTHORITY_COMPANION_REASON =
  "This autonomous profile has no unambiguous conversation-authority Agent companion in the current quick-profile family.";

export function profileSupportsSequentialRun(
  profile: SelectableSequentialProfile,
): profile is SelectableSequentialProfile & { readonly preset: SequentialCompositionPreset; readonly companion: ModelOnlyCompositionPreset } {
  return (
    profile.preset.family ===
    "agent.run.composition_preset.sequential_trusted_host.v5" &&
    profile.companion !== undefined &&
    profile.availability === "available"
  );
}

export function selectableSequentialProfiles(
  companionCatalog: ModelOnlyCompositionPresetCatalog,
  sequentialCatalog: SequentialCompositionPresetList,
): readonly SelectableSequentialProfile[] {
  return sequentialCatalog.presets.map((preset) => {
    const companion = resolveConversationAuthorityCompanion(
      companionCatalog,
      preset,
    );
    if (
      preset.family !==
      "agent.run.composition_preset.sequential_trusted_host.v5"
    ) {
      return {
        preset,
        companion,
        availability: "unavailable",
        availabilityReason: RETAINED_SEQUENTIAL_PROFILE_REASON,
      };
    }
    if (preset.availability !== "available") {
      return {
        preset,
        companion,
        availability: preset.availability,
        availabilityReason: preset.availabilityReason,
      };
    }
    if (companion === undefined) {
      return {
        preset,
        companion,
        availability: "unavailable",
        availabilityReason: MISSING_CONVERSATION_AUTHORITY_COMPANION_REASON,
      };
    }
    return {
      preset,
      companion,
      availability: "available",
      availabilityReason: null,
    };
  });
}

function sameModel(candidate: ModelOnlyCompositionPreset, agent: SequentialCompositionPreset): boolean {
  return candidate.modelProviderId === agent.modelProviderId &&
    candidate.modelProviderPluginId === agent.modelProviderPluginId && candidate.modelId === agent.modelId;
}

// A conversation authority companion can be a family fallback. Never offer that as the same model.
export function matchesBasicDefault(profile: SelectableSequentialProfile, basic: SelectableSequentialProfile): boolean {
  return profileSupportsSequentialRun(profile) && profile.companion === basic.companion &&
    sameModel(profile.companion, profile.preset);
}

function resolveConversationAuthorityCompanion(
  catalog: ModelOnlyCompositionPresetCatalog,
  sequentialPreset: SequentialCompositionPreset,
): ModelOnlyCompositionPreset | undefined {
  const sameAgentPlugin = catalog.presets.filter(
    (candidate) =>
      candidate.agentProviderPluginId ===
      sequentialPreset.agentProviderPluginId,
  );
  const exactProviderAndModel = sameAgentPlugin.filter(candidate => sameModel(candidate, sequentialPreset));
  const exactDefault = exactProviderAndModel.find(
    (candidate) => candidate.presetId === catalog.defaultPresetId,
  );
  if (exactDefault !== undefined) return exactDefault;
  const exactCompanion = companionWithOneAgentProviderIdentity(
    exactProviderAndModel,
  );
  if (exactCompanion !== undefined) return exactCompanion;

  const familyDefault = sameAgentPlugin.find(
    (candidate) => candidate.presetId === catalog.defaultPresetId,
  );
  if (familyDefault !== undefined) return familyDefault;
  return companionWithOneAgentProviderIdentity(sameAgentPlugin);
}

function companionWithOneAgentProviderIdentity(
  candidates: readonly ModelOnlyCompositionPreset[],
): ModelOnlyCompositionPreset | undefined {
  if (candidates.length === 0) return undefined;
  if (
    new Set(candidates.map((candidate) => candidate.agentProviderId)).size !== 1
  ) {
    return undefined;
  }
  return [...candidates].sort((left, right) => {
    if (left.presetId < right.presetId) return -1;
    if (left.presetId > right.presetId) return 1;
    return 0;
  })[0];
}

function profileHasAvailabilityWarning(profile: SelectableSequentialProfile): boolean {
  return profile.availability !== "available" &&
    !(profile.preset.family === FUNCTION_TOOL_FAMILY && profile.availability === "indeterminate");
}

export function renderPresetCatalog(
  elements: WorkspaceElements,
  profiles: readonly SelectableSequentialProfile[],
  selectedPresetId: string | null,
  routingOptions: readonly { value: string; label: string }[] = [],
  placeholder?: string,
): void {
  const options = profiles.map(({ preset }) => ({ value: preset.presetId, label: preset.displayName }));
  elements.profile.update([...options, ...routingOptions], selectedPresetId ?? "", placeholder);
}

export function renderSelectedProfile(
  elements: WorkspaceElements,
  profile: SelectableSequentialProfile | undefined,
  modelId: string | undefined = undefined,
  catalog?: ModelOptionCatalog,
): void {
  clearNode(elements.technicalFacts);
  elements.technicalDetails.open = false;
  renderAuthorityDormant(elements);
  elements.runDetailsSummary.textContent = "Authorization required";
  if (profile === undefined) {
    elements.profileMessage.textContent = "Choose a profile.";
    elements.profileName.textContent = "No run profile selected";
    elements.modelSummary.textContent = "Model will come from the saved profile.";
    elements.profileLoadNotice.clearProfileIssue();
    elements.egress.textContent = "Data use: unavailable";
    elements.technicalDetails.hidden = true;
    elements.authorityStatus.textContent =
      "Select an available run profile to review authorization.";
    elements.authorize.hidden = true;
    elements.revoke.hidden = true;
    return;
  }
  const preset = profile.preset;
  const exactModelId = modelId ?? preset.modelId;
  const local = profileSupportsSequentialRun(profile) && catalog?.state === "ready" &&
    catalog.requestedProviderId === preset.modelProviderId && catalog.providerId === preset.modelProviderId &&
    catalog.providerPluginId === preset.modelProviderPluginId && catalog.capabilityName === "model.infer" &&
    catalog.providerClass === "local_runtime" && catalog.dataEgressClass === "local_process";
  elements.profileMessage.textContent = local
    ? agentModelCaution(catalog.options.find(item => item.modelId === exactModelId && item.availability === "available")?.modelAdvice)
    : "";
  elements.profileName.textContent = preset.displayName;
  elements.modelSummary.textContent = `Model ${exactModelId} · saved in profile`;
  elements.egress.textContent =
    profile.availability === "available"
      ? "Data use: checking"
      : "Data use: unavailable";
  elements.technicalDetails.hidden = false;
  appendTechnicalFact(elements.technicalFacts, "Agent provider", preset.agentProviderId);
  appendTechnicalFact(elements.technicalFacts, "Agent plugin", preset.agentProviderPluginId);
  appendTechnicalFact(elements.technicalFacts, "Model provider", preset.modelProviderId);
  appendTechnicalFact(elements.technicalFacts, "Model plugin", preset.modelProviderPluginId);
  appendTechnicalFact(elements.technicalFacts, "Selected model", exactModelId);
  appendTechnicalFact(elements.technicalFacts, preset.family === BASIC_FAMILY ? "Basic Inference profile" : "Autonomous profile", preset.presetId);
  if (profile.companion !== undefined) {
    appendTechnicalFact(
      elements.technicalFacts,
      "Conversation authority provider",
      profile.companion.agentProviderId,
    );
  }
  if (profileHasAvailabilityWarning(profile)) {
    elements.profileLoadNotice.showProfileIssue(
      profile.availability === "indeterminate" ? "Couldn’t check this profile" : "Profile unavailable",
      profile.availabilityReason,
    );
    elements.authorize.hidden = true;
    elements.revoke.hidden = true;
  }
}

export function authorityGrantKind(
  value: string | undefined,
): AgentRunAuthorityGrantKind | undefined {
  if (
    value === "leaf_model" ||
    value === "conversation_history" ||
    value === "memory_retention" ||
    value === "memory_embedding" ||
    value === "image_generation" ||
    value === "web_search"
  ) {
    return value;
  }
  return undefined;
}
