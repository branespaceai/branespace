import type { AgentRunAuthorityGrantKind, AgentSessionExecutionProfile, ModelOnlyCompositionPreset, ModelOnlyRunAuthority, ModelOnlyRunAuthorityInput, ModelOption, ProviderAccountModel } from "../../../contracts/agents/agentic";
import type { SequentialCompositionPreset, SequentialCompositionPresetV2, SequentialCompositionPresetV3, SequentialCompositionPresetV4, SequentialCompositionPresetV5 } from "../../../contracts/onboarding/onboarding";
import { ApiClientError } from "../../../bridge/transport/apiClient";
import { setUiTooltip } from "../../../host/ui/tooltipOverlay";
import { clearNode, element } from "../workspace/view";
import type { WorkspaceElements } from "../workspace/view";


export function renderModelPending(
  elements: WorkspaceElements,
  _savedModelId: string,
): void {
  delete elements.modelMessage.dataset.visible;
  elements.modelMessage.textContent = "Checking saved model…";
  elements.modelMessage.hidden = true;
}

export function renderModelCatalog(
  elements: WorkspaceElements,
  _options: readonly ModelOption[],
  _savedModelId: string,
): void {
  delete elements.modelMessage.dataset.visible;
  elements.modelMessage.textContent = "";
  elements.modelMessage.hidden = true;
}

export function renderProviderAccountCatalog(
  elements: WorkspaceElements,
  models: readonly ProviderAccountModel[],
  savedModelId: string,
): string | undefined {
  const savedModel = models.find((model) => model.modelId === savedModelId);
  if (savedModel === undefined || savedModel.classification === "account_available") {
    elements.modelMessage.textContent =
      "This profile’s saved model is unavailable for this account. " +
      "Choose another profile or edit it in Settings → Profiles.";
    elements.modelMessage.dataset.visible = "true";
    elements.modelMessage.hidden = false;
    return undefined;
  }
  delete elements.modelMessage.dataset.visible;
  elements.modelMessage.textContent = "";
  elements.modelMessage.hidden = true;
  return savedModelId;
}

export function renderModelFallback(
  elements: WorkspaceElements,
  _savedModelId: string,
): void {
  delete elements.modelMessage.dataset.visible;
  elements.modelMessage.textContent = "";
  elements.modelMessage.hidden = true;
}

export function renderAuthorityPending(
  elements: WorkspaceElements,
  message: string,
): void {
  renderAuthorizationCopy(elements);
  elements.runDetailsSummary.textContent = "Authorization pending";
  renderAuthorityDormant(elements);
  elements.authorityStatus.textContent = message;
  elements.authorize.hidden = true;
  elements.revoke.hidden = true;
}

export function renderAuthority(
  elements: WorkspaceElements,
  preset: Pick<ModelOnlyCompositionPreset, "displayName">,
  authority: ModelOnlyRunAuthority,
): void {
  const toolAware = isToolExecutionProfile(authority.executionProfile);
  renderAuthorizationCopy(elements, toolAware);
  elements.egress.textContent = toolAware
    ? humanToolAwareEgress(authority)
    : humanEgress(authority.dataEgressClass);
  if (authorityIsActiveForExecutionProfile(authority, authority.executionProfile)) {
    if (toolAware) {
      elements.authorityStatus.textContent =
        "Every grant required by this exact autonomous profile is active. Each non-leaf grant remains independently revocable.";
      elements.authorityGuidance.textContent =
        "These grants apply only to the exact providers and models bound by the selected autonomous profile.";
      elements.runDetailsSummary.textContent = "Profile authorization active";
      renderToolGrantManagement(elements, authority);
      placeToolAuthorityInManagement(elements);
    } else {
      elements.authorityStatus.textContent =
        "Authorized for this exact profile, including bounded conversation text and selected files. " +
        "Revoking conversation-context access leaves the separate leaf-model authorization active.";
      elements.authorityGuidance.textContent =
        "This access applies only to the exact profile and model currently selected in the composer.";
      elements.runDetailsSummary.textContent = "Conversation-context access active";
      placeAuthorityInManagement(elements);
    }
    elements.authorize.hidden = true;
    elements.revoke.hidden = toolAware;
    return;
  }
  if (toolAware) renderToolGrantManagement(elements, authority);
  placeAuthorityInPrompt(
    elements,
    toolAware && authorityHasAnyActiveGrant(authority),
  );
  elements.runDetailsSummary.textContent = "Authorization required";
  elements.runDetails.hidden = false;
  elements.runDetails.open = true;
  elements.authorityStatus.textContent = toolAware
    ? `Authorization required for ${preset.displayName}. Granting authorizes the complete exact set required by the selected autonomous profile: ${grantSeparation(authority)} ${historyDisclosure(authority)} Each grant persists independently until revoked. Authorizing does not start a run.`
    : `Authorization required for ${preset.displayName}. ${historyDisclosure(authority)} ` +
    "Eligible completed conversation files are included by default. The conversation-context grant " +
    `persists until revoked. ${grantSeparation(authority)} ` +
    "Authorizing does not start a run.";
  elements.authorize.hidden = false;
  elements.revoke.hidden = true;
}

function grantSeparation(authority: ModelOnlyRunAuthority): string {
  if (!isToolExecutionProfile(authority.executionProfile)) {
    const leaf = authority.requiredGrants.find(
      (grant) => grant.kind === "leaf_model",
    );
    const history = authority.requiredGrants.find(
      (grant) => grant.kind === "conversation_history",
    );
    return (
      `Leaf-model authorization is ${leaf?.state ?? "missing"}. ` +
      `Conversation-context authorization is ${history?.state ?? "missing"}.`
    );
  }
  return `${authority.requiredGrants
    .map((grant) => `${authorityGrantLabel(grant.kind)} is ${grant.state}`)
    .join("; ")}.`;
}

function historyDisclosure(authority: ModelOnlyRunAuthority): string {
  return ["external_provider", "cloud_api"].includes(authority.dataEgressClass)
    ? "Authorizing permits bounded prior requests (including failed or cancelled turns), completed replies, and selected files to be sent to the exact selected provider."
    : "Authorizing permits this exact profile to use bounded prior requests (including failed or cancelled turns), completed replies, and selected files.";
}

export function renderAuthorityError(
  elements: WorkspaceElements,
  message: string,
): void {
  placeAuthorityInPrompt(elements, false);
  elements.authorityHeading.textContent = "Authorization unavailable";
  elements.authorityGuidance.textContent =
    "Core could not inspect authorization for this exact profile. Refresh Core state or choose another available profile.";
  elements.runDetailsSummary.textContent = "Authorization unavailable";
  elements.runDetails.hidden = false;
  elements.runDetails.open = true;
  elements.authorityStatus.textContent = message;
  elements.authorize.hidden = true;
  elements.revoke.hidden = true;
}

export function authorityInspectionRequiresProfileRepair(
  error: unknown,
): boolean {
  return (
    error instanceof ApiClientError &&
    error.kind === "http" &&
    error.status === 422
  );
}

export function renderAuthorityProfileRepairRequired(
  elements: WorkspaceElements,
): void {
  placeAuthorityInPrompt(elements, false);
  elements.authorityHeading.textContent = "Run profile needs repair";
  elements.authorityStatus.textContent =
    "This exact run profile could not be prepared from its current plugin and runtime bindings.";
  elements.authorityGuidance.textContent =
    "Open System → Profiles, edit this profile, choose the intended current bindings, then save it. Saving does not grant authorization or start a run.";
  elements.runDetailsSummary.textContent = "Run profile repair required";
  elements.runDetails.hidden = false;
  elements.runDetails.open = true;
  elements.authorize.hidden = true;
  elements.revoke.hidden = true;
}

export function renderProfileUnavailable(
  elements: WorkspaceElements,
  message: string,
): void {
  placeAuthorityInPrompt(elements, false);
  elements.runDetailsSummary.textContent = "Profile unavailable";
  elements.runDetails.hidden = false;
  elements.runDetails.open = true;
  elements.authorityHeading.textContent = "Run profile unavailable";
  elements.authorityStatus.textContent = message;
  elements.authorityGuidance.textContent =
    "This is a profile-binding problem, not an authorization decision. Review this profile in System → Profiles or choose another available profile.";
  elements.authorize.hidden = true;
  elements.revoke.hidden = true;
}

function renderAuthorizationCopy(
  elements: WorkspaceElements,
  toolAware = false,
): void {
  elements.authorityHeading.textContent = toolAware
    ? "Autonomous profile authorization"
    : "Model authorization";
  elements.authorityGuidance.textContent =
    "Core requires an explicit decision for this exact profile before the run can start.";
}

export function renderAuthorityDormant(elements: WorkspaceElements): void {
  placeAuthorityInPrompt(elements, false);
  elements.runDetails.hidden = true;
  elements.runDetails.open = false;
}

export function openAuthorityManagement(elements: WorkspaceElements): void {
  if (
    elements.manageAuthority.hidden ||
    elements.manageAuthority.disabled ||
    elements.authorityDialog.open
  ) {
    return;
  }
  elements.authorityDialog.show();
}

export function closeAuthorityManagement(elements: WorkspaceElements): void {
  elements.authorityDialog.close();
}

function placeAuthorityInPrompt(
  elements: WorkspaceElements,
  manageToolGrants: boolean,
): void {
  closeAuthorityManagement(elements);
  elements.runDetails.append(elements.runDetailsBody);
  elements.authorityGrantManagement.hidden = !manageToolGrants;
  elements.manageAuthority.hidden = !manageToolGrants;
}

function placeAuthorityInManagement(elements: WorkspaceElements): void {
  closeAuthorityManagement(elements);
  elements.authorityGrantManagement.hidden = true;
  elements.authorityDialogContent.append(elements.runDetailsBody);
  elements.runDetails.hidden = true;
  elements.runDetails.open = false;
  elements.manageAuthority.hidden = false;
}

function placeToolAuthorityInManagement(elements: WorkspaceElements): void {
  closeAuthorityManagement(elements);
  elements.runDetails.append(elements.runDetailsBody);
  elements.runDetails.hidden = true;
  elements.runDetails.open = false;
  elements.authorityGrantManagement.hidden = false;
  elements.manageAuthority.hidden = false;
}

function renderToolGrantManagement(
  elements: WorkspaceElements,
  authority: ModelOnlyRunAuthority,
): void {
  clearNode(elements.authorityGrantList);
  for (const grant of authority.requiredGrants) {
    const row = element("div", "agentic-authority-grant-row");
    row.setAttribute("role", "listitem");
    const copy = element("div", "agentic-authority-grant-row__copy");
    copy.append(
      element(
        "strong",
        "agentic-authority-grant-row__label",
        authorityGrantLabel(grant.kind),
      ),
      element(
        "span",
        `agentic-authority-grant-row__state agentic-authority-grant-row__state--${grant.state}`,
        grant.state,
      ),
    );
    row.append(copy);
    if (grant.kind !== "leaf_model" && grant.state === "active") {
      const revoke = document.createElement("button");
      revoke.type = "button";
      revoke.className =
        "br-button agentic-secondary-action agentic-authority-grant-row__revoke";
      revoke.dataset.authorityGrantKind = grant.kind;
      revoke.textContent = `Revoke ${authorityGrantLabel(grant.kind)}`;
      setUiTooltip(
        revoke,
        `Revoke ${authorityGrantLabel(grant.kind)} only; other grants remain active`,
      );
      row.append(revoke);
    }
    elements.authorityGrantList.append(row);
  }
}

export function authorityGrantLabel(kind: AgentRunAuthorityGrantKind): string {
  if (kind === "leaf_model") return "Leaf model";
  if (kind === "context_compaction") return "Private context retention";
  if (kind === "compaction_summary") return "Context summary model calls";
  if (kind === "conversation_history") return "Conversation context";
  if (kind === "memory_retention") return "Memory retention";
  if (kind === "memory_embedding") return "Memory embedding";
  if (kind === "image_generation") return "Image generation";
  return "Web search";
}

export function authoritySelection(
  basePreset: ModelOnlyCompositionPreset,
  preset: SequentialCompositionPreset,
  attachmentCount: number,
  modelId: string = preset.modelId,
): ModelOnlyRunAuthorityInput {
  if (preset.family === "agent.run.composition_preset.sequential_trusted_host.v1") {
    return {
      ...(basePreset.compactionProviderId ? { presetId: basePreset.presetId, expectedPresetRevision: basePreset.revision } : {}),
      agentProviderId: basePreset.agentProviderId,
      expectedAgentProviderPluginId: basePreset.agentProviderPluginId,
      modelProviderId: basePreset.modelProviderId,
      expectedModelProviderPluginId: basePreset.modelProviderPluginId,
      modelId,
      executionProfile:
        attachmentCount > 0
          ? "agent.run.single_move.conversation_history.contextual.v1"
          : "agent.run.single_move.conversation_history.model_only.v1",
    };
  }
  if (
    preset.family === "agent.run.composition_preset.sequential_trusted_host.v2" ||
    preset.family === "agent.run.composition_preset.sequential_trusted_host.v3" ||
    preset.family === "agent.run.composition_preset.sequential_trusted_host.v4"
  ) {
    throw new TypeError(
      "Retained sequential composition presets cannot authorize a new run.",
    );
  }
  return {
    ...(preset.compactionProviderId ? { presetId: preset.presetId, expectedPresetRevision: preset.revision } : {}),
    agentProviderId: preset.agentProviderId,
    expectedAgentProviderPluginId: preset.agentProviderPluginId,
    modelProviderId: preset.modelProviderId,
    expectedModelProviderPluginId: preset.modelProviderPluginId,
    modelId,
    executionProfile:
      attachmentCount > 0
        ? "agent.run.sequential.conversation_contextual_tools_trusted_host.v5"
        : "agent.run.sequential.conversation_tools_trusted_host.v4",
    conversationAuthorityAgentProviderId: basePreset.agentProviderId,
    expectedConversationAuthorityAgentProviderPluginId:
      basePreset.agentProviderPluginId,
    memoryMode: preset.memoryMode,
    memoryPluginId: preset.memoryPluginId,
    memoryRecallProviderId: preset.memoryRecallProviderId,
    memoryObserveProviderId: preset.memoryObserveProviderId,
    memoryScopeId: preset.memoryScopeId,
    imageGenerationProviderId: preset.imageGenerationProviderId,
    imageGenerationProviderPluginId: preset.imageGenerationProviderPluginId,
    imageGenerationModelId: preset.imageGenerationModelId,
    webSearchProviderId: preset.webSearchProviderId,
    webSearchProviderPluginId: preset.webSearchProviderPluginId,
    webSearchModelId: preset.webSearchModelId,
  };
}

export function reviewedAuthoritySelection<T extends ModelOnlyRunAuthorityInput>(selection: T, authority: ModelOnlyRunAuthority): T {
  if (!selection.presetId) return selection;
  const digest = authority.requiredGrants.find(item => item.kind === "context_compaction")?.authorityScopeDigest;
  if (!digest) throw new TypeError("Review the Profile’s context compaction permissions.");
  return { ...selection, expectedCompactionScopeDigest: digest };
}

export function agentSessionExecutionProfile(
  preset: SequentialCompositionPreset,
  attachmentCount: number,
): AgentSessionExecutionProfile {
  if (preset.family === "agent.run.composition_preset.sequential_trusted_host.v2") {
    return toolExecutionProfile(preset, attachmentCount);
  }
  if (preset.family === "agent.run.composition_preset.sequential_trusted_host.v3") {
    return toolExecutionProfile(preset, attachmentCount);
  }
  if (preset.family === "agent.run.composition_preset.sequential_trusted_host.v4") {
    return toolExecutionProfile(preset, attachmentCount);
  }
  if (preset.family === "agent.run.composition_preset.sequential_trusted_host.v5") {
    return toolExecutionProfile(preset, attachmentCount);
  }
  return attachmentCount > 0
    ? "agent.run.single_move.conversation_history.contextual.v1"
    : "agent.run.single_move.conversation_history.model_only.v1";
}

export function authorityIsActiveForExecutionProfile(
  authority: ModelOnlyRunAuthority | undefined,
  executionProfile: AgentSessionExecutionProfile,
): boolean {
  return (
    authority?.state === "active" &&
    authority.conjunctionActive &&
    authority.executionProfile === executionProfile &&
    authority.requiredGrants.length >= 2 &&
    authority.requiredGrants[0]?.kind === "leaf_model" &&
    authority.requiredGrants[0].state === "active" &&
    authority.requiredGrants[1]?.kind === "conversation_history" &&
    authority.requiredGrants.every((grant) => grant.state === "active")
  );
}

export function authorityHasAnyActiveGrant(
  authority: ModelOnlyRunAuthority | undefined,
): boolean {
  return authority?.requiredGrants.some((grant) => grant.state === "active") ?? false;
}

export function isToolExecutionProfile(
  executionProfile: AgentSessionExecutionProfile,
): boolean {
  return (
    executionProfile === "agent.run.sequential.conversation_tools_trusted_host.v2" ||
    executionProfile ===
    "agent.run.sequential.conversation_contextual_tools_trusted_host.v2" ||
    executionProfile === "agent.run.sequential.conversation_tools_trusted_host.v3" ||
    executionProfile ===
    "agent.run.sequential.conversation_contextual_tools_trusted_host.v3" ||
    executionProfile === "agent.run.sequential.conversation_tools_trusted_host.v4" ||
    executionProfile ===
    "agent.run.sequential.conversation_contextual_tools_trusted_host.v4" ||
    executionProfile ===
    "agent.run.sequential.conversation_contextual_tools_trusted_host.v5"
  );
}

function toolExecutionProfile(
  preset:
    | SequentialCompositionPresetV2
    | SequentialCompositionPresetV3
    | SequentialCompositionPresetV4
    | SequentialCompositionPresetV5,
  attachmentCount: number,
): AgentSessionExecutionProfile {
  if (
    preset.executionProfile ===
    "agent.run.sequential.conversation_tools_trusted_host.v4"
  ) {
    return attachmentCount > 0
      ? preset.family === "agent.run.composition_preset.sequential_trusted_host.v4" ||
        preset.family === "agent.run.composition_preset.sequential_trusted_host.v5"
        ? "agent.run.sequential.conversation_contextual_tools_trusted_host.v5"
        : "agent.run.sequential.conversation_contextual_tools_trusted_host.v4"
      : "agent.run.sequential.conversation_tools_trusted_host.v4";
  }
  if (
    preset.executionProfile ===
    "agent.run.sequential.conversation_tools_trusted_host.v3"
  ) {
    return attachmentCount > 0
      ? "agent.run.sequential.conversation_contextual_tools_trusted_host.v3"
      : "agent.run.sequential.conversation_tools_trusted_host.v3";
  }
  return attachmentCount > 0
    ? "agent.run.sequential.conversation_contextual_tools_trusted_host.v2"
    : "agent.run.sequential.conversation_tools_trusted_host.v2";
}

function humanEgress(dataEgressClass: string): string {
  if (["none", "local_only", "local_process"].includes(dataEgressClass)) {
    return "Data use: stays on this device";
  }
  if (["external_provider", "cloud_api"].includes(dataEgressClass)) {
    return "Data use: sends the run goal to the configured provider";
  }
  if (dataEgressClass === "delegated") {
    return "Data use: delegated by the selected provider";
  }
  return "Data use: governed by the selected provider";
}

function humanToolAwareEgress(authority: ModelOnlyRunAuthority): string {
  const grantEgress = authority.requiredGrants.flatMap((grant) =>
    "dataEgressClass" in grant ? [grant.dataEgressClass] : [],
  );
  const staysLocal = [authority.dataEgressClass, ...grantEgress].every((value) =>
    ["none", "local_only", "local_process"].includes(value),
  );
  if (staysLocal) {
    return authority.requiredGrants.some((grant) =>
      grant.kind === "memory_retention" || grant.kind === "memory_embedding"
    )
      ? "Data use: the exact model, bounded Memory processing, and bound native tools stay on this device"
      : "Data use: the exact model and bound native tools stay on this device";
  }
  const crossings = ["bounded model context"];
  if (
    authority.requiredGrants.some(
      (grant) =>
        grant.kind === "memory_retention" || grant.kind === "memory_embedding",
    )
  ) {
    crossings.push("bounded Memory processing");
  }
  if (authority.requiredGrants.some((grant) => grant.kind === "image_generation")) {
    crossings.push("image-generation requests and results");
  }
  if (authority.requiredGrants.some((grant) => grant.kind === "web_search")) {
    crossings.push("Web-search queries and results");
  }
  return `Data use: ${humanList(crossings)} may cross their exact bound provider connections`;
}

function humanList(values: readonly string[]): string {
  if (values.length < 2) return values[0] ?? "bounded inputs";
  if (values.length === 2) return `${values[0]} and ${values[1]}`;
  return `${values.slice(0, -1).join(", ")}, and ${values.at(-1)}`;
}
