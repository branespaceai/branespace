import type { AgentRunAuthorityGrantKind, ModelOnlyCompositionPreset, ModelOnlyCompositionPresetCatalog } from "../../../contracts/agents/agentic";
import type { SequentialCompositionPreset, SequentialCompositionPresetList } from "../../../contracts/onboarding/onboarding";
import { FUNCTION_TOOL_FAMILY, type FunctionToolProfile } from "../../../contracts/functionTools/functionTools";
import { clearNode, option, type WorkspaceElements } from "../workspace/view";
import { appendTechnicalFact } from "../workspace/feedback";
import { renderAuthorityDormant, renderProfileUnavailable } from "./presentation";

export interface SelectableSequentialProfile {
  readonly preset: SequentialCompositionPreset | FunctionToolProfile;
  readonly companion: ModelOnlyCompositionPreset | undefined;
  readonly availability: "available" | "unavailable" | "indeterminate";
  readonly availabilityReason: string | null;
}

const RETAINED_SEQUENTIAL_PROFILE_REASON =
  "This historical autonomous profile can be inspected, but it must be edited and saved in System → Profiles before it can start a new conversation turn.";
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
        availabilityReason:
          preset.availabilityReason ??
          "This saved autonomous profile is currently unavailable.",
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

function resolveConversationAuthorityCompanion(
  catalog: ModelOnlyCompositionPresetCatalog,
  sequentialPreset: SequentialCompositionPreset,
): ModelOnlyCompositionPreset | undefined {
  const sameAgentPlugin = catalog.presets.filter(
    (candidate) =>
      candidate.agentProviderPluginId ===
      sequentialPreset.agentProviderPluginId,
  );
  const exactProviderAndModel = sameAgentPlugin.filter(
    (candidate) =>
      candidate.modelProviderId === sequentialPreset.modelProviderId &&
      candidate.modelProviderPluginId ===
      sequentialPreset.modelProviderPluginId &&
      candidate.modelId === sequentialPreset.modelId,
  );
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

export function renderPresetCatalog(
  elements: WorkspaceElements,
  profiles: readonly SelectableSequentialProfile[],
  defaultPresetId: string | null,
  selectedPresetId: string | null,
): void {
  clearNode(elements.profile);
  elements.profile.append(option("", "Choose a saved run profile"));
  for (const profile of profiles) {
    const preset = profile.preset;
    const suffix = [
      preset.presetId === defaultPresetId ? "Default" : null,
      profile.availability === "available"
        ? null
        : preset.family === FUNCTION_TOOL_FAMILY && profile.availability === "indeterminate"
          ? null
          : "Unavailable",
    ]
      .filter((value): value is string => value !== null)
      .join(" · ");
    const label = `${preset.displayName} · ${preset.modelId}`;
    elements.profile.append(
      option(preset.presetId, suffix ? `${label} · ${suffix}` : label),
    );
  }
  elements.profile.value =
    selectedPresetId !== null &&
      profiles.some((profile) => profile.preset.presetId === selectedPresetId)
      ? selectedPresetId
      : "";
}

export function renderSelectedProfile(
  elements: WorkspaceElements,
  profile: SelectableSequentialProfile | undefined,
  modelId: string | undefined = undefined,
): void {
  clearNode(elements.technicalFacts);
  elements.technicalDetails.open = false;
  renderAuthorityDormant(elements);
  elements.runDetailsSummary.textContent = "Authorization required";
  if (profile === undefined) {
    elements.profileMessage.textContent = "Choose a profile.";
    elements.profileName.textContent = "No run profile selected";
    elements.modelSummary.textContent = "Model will come from the saved profile.";
    elements.modelMessage.textContent = "";
    delete elements.modelMessage.dataset.visible;
    elements.modelMessage.hidden = true;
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
  elements.profileMessage.textContent =
    profile.availability === "available"
      ? "Profile ready."
      : profile.availabilityReason ??
      "This saved autonomous profile is currently unavailable.";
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
  appendTechnicalFact(elements.technicalFacts, "Autonomous profile", preset.presetId);
  if (profile.companion !== undefined) {
    appendTechnicalFact(
      elements.technicalFacts,
      "Conversation authority provider",
      profile.companion.agentProviderId,
    );
  }
  if (
    profile.availability !== "available" &&
    !(preset.family === FUNCTION_TOOL_FAMILY && profile.availability === "indeterminate")
  ) {
    renderProfileUnavailable(
      elements,
      profile.availabilityReason ??
      "This saved autonomous profile is currently unavailable.",
    );
  }
}

export function renderUnavailableProfileGuidance(elements: WorkspaceElements): void {
  elements.modelMessage.textContent =
    "This profile is unavailable. Choose another profile or review it in Settings → Profiles.";
  elements.modelMessage.dataset.visible = "true";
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

