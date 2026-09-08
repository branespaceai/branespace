import type {
  AgentRunAuthorityGrantKind,
  AgentSessionExecutionProfile,
  AgentSessionLiveActivity,
  AgentSessionLiveActivityItem,
  AgentSessionOutputArtifact,
  AgentSessionTurn,
  AgentSessionView,
  DurableModelOnlyAgentRunCatalog,
  ModelOnlyAgentRunSubmission,
  ModelOnlyCompositionPreset,
  ModelOnlyRunAuthority,
  ModelOnlyRunAuthorityInput,
  ModelOption,
  ProviderAccountModel,
  ProviderFailureCode,
  ImportedLocalArtifact,
} from "../../contracts/agentic";
import type {
  SequentialCompositionPreset,
  SequentialCompositionPresetV2,
  SequentialCompositionPresetV3,
  SequentialCompositionPresetV4,
  SequentialCompositionPresetV5,
} from "../../contracts/onboarding";
import type {
  SpatialSemanticItem,
  SpatialSemanticNavigationTarget,
} from "../../contracts/spatial";
import { ApiClientError } from "../../bridge/apiClient";
import { SequentialPresetCompatibilityError } from "../../bridge/onboardingClient";
import { setUiTooltip } from "../../host/tooltipOverlay";
import {
  clearNode,
  element,
  option,
  type WorkspaceElements,
} from "./view";
import { renderRichMarkdown } from "./markdown";
import {
  artifactPreviewKind,
  attachmentTypeLabel,
  humanFileSize,
  supportsSafeRasterPreview,
} from "./attachments";

const PROVIDER_FAILURE_MESSAGES: Readonly<Record<ProviderFailureCode, string>> = {
  authentication_failed:
    "The model provider rejected this request's credential. Review System → Settings → Provider Settings.",
  access_denied:
    "The model provider denied access for this request.",
  request_rejected:
    "The model provider rejected this request. Review the selected model and profile settings.",
  resource_unavailable:
    "The requested model or resource was unavailable for this attempt.",
  rate_or_quota_limited:
    "The model provider reported a rate or quota limit for this request.",
  provider_unavailable:
    "The model provider was unavailable for this request.",
  timeout:
    "The model provider did not finish before the request deadline.",
  transport_failed:
    "Branespace could not reach the model provider.",
  provider_failed:
    "The selected model provider failed while processing this request.",
};
const COMPUTER_OPERATION_APPROVAL_EXPIRED_MESSAGE =
  "The approval request expired before this computer operation started, so that operation did not run. Review the turn activity before deciding whether to submit a new request.";
const MEMORY_ACTIVE_GENERATION_VECTOR_SPACE_MISMATCH_MESSAGE =
  "Run preparation stopped because this profile's Memory index no longer matches its current embedding provider. Core did not invoke the model or tools, and stored memories were unchanged. The old Memory scope remains preserved. In System → Settings → Profiles, select a profile with Memory Off or create one with a new Memory scope, then retry.";
const MAX_SPATIAL_HISTORY_ITEMS = 50;
const MAX_SPATIAL_PROJECTION_ITEMS = 64;

export interface AgentSessionActivityDisclosureState {
  readonly open: boolean;
}

export function renderModelPending(
  elements: WorkspaceElements,
  savedModelId: string,
): void {
  clearNode(elements.model);
  elements.model.append(option(savedModelId, `${savedModelId} · saved default`));
  elements.model.value = savedModelId;
  elements.modelMessage.textContent = "Loading available models…";
}

export function renderModelCatalog(
  elements: WorkspaceElements,
  options: readonly ModelOption[],
  savedModelId: string,
): void {
  const available = options.filter((item) => item.availability === "available");
  const modelIds = [
    savedModelId,
    ...available.map((item) => item.modelId).filter((item) => item !== savedModelId),
  ];
  clearNode(elements.model);
  for (const modelId of new Set(modelIds)) {
    elements.model.append(
      option(
        modelId,
        modelId === savedModelId ? `${modelId} · saved default` : modelId,
      ),
    );
  }
  elements.model.value = savedModelId;
  elements.modelMessage.textContent =
    modelIds.length > 1
      ? "Changing the model applies to this run only; the saved profile is unchanged."
      : "Only the saved model is currently advertised by this provider.";
}

export function renderProviderAccountCatalog(
  elements: WorkspaceElements,
  models: readonly ProviderAccountModel[],
  savedModelId: string,
): string | undefined {
  clearNode(elements.model);
  const savedModel = models.find((model) => model.modelId === savedModelId);
  const compatibleModels = models.filter(
    (model) => model.classification !== "account_available",
  );
  const selectedModel =
    savedModel !== undefined && savedModel.classification !== "account_available"
      ? savedModel
      : compatibleModels[0];
  const unavailableSavedModel =
    savedModel === undefined
      ? {
          modelId: savedModelId,
          classification: "account_available" as const,
          ownedBy: null,
          createdAt: null,
        }
      : undefined;
  const ordered = [
    ...(unavailableSavedModel === undefined ? [] : [unavailableSavedModel]),
    ...models,
  ];
  for (const model of ordered) {
    const suffix =
      model.modelId === savedModelId && model.classification === "account_available"
        ? "saved default · unavailable to this account"
        : model.modelId === savedModelId
        ? "saved default"
        : model.classification === "recommended"
          ? "recommended"
          : model.classification === "adapter_supported"
            ? "supported by this adapter"
            : "account-visible · compatibility unconfirmed";
    const item = option(model.modelId, `${model.modelId} · ${suffix}`);
    item.disabled = model.classification === "account_available";
    elements.model.append(item);
  }
  elements.model.value = selectedModel?.modelId ?? "";
  elements.modelMessage.textContent =
    selectedModel === undefined
      ? "The configured account exposes no inference model supported by this adapter. " +
        "Choose another provider or model in System → Settings → Provider Settings."
      : savedModel === undefined || savedModel.classification === "account_available"
        ? `The saved model is unavailable to this account. ${selectedModel.modelId} was selected ` +
          "for this run; authorize that exact model before sending."
        : "Fetched from the configured provider account. Changing the model applies to this run " +
          "only; account-visible models with unconfirmed adapter compatibility are shown but disabled.";
  return selectedModel?.modelId;
}

export function renderModelFallback(
  elements: WorkspaceElements,
  savedModelId: string,
): void {
  clearNode(elements.model);
  elements.model.append(option(savedModelId, `${savedModelId} · saved default`));
  elements.model.value = savedModelId;
  elements.modelMessage.textContent =
    "Model choices could not be refreshed. The saved model remains available.";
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
    ? `Authorization required for ${preset.displayName}. Granting authorizes the complete exact set required by the selected autonomous profile: ${grantSeparation(authority)} Each grant persists independently until revoked. Authorizing does not start a run.`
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
    ? "Authorizing permits bounded prior conversation text and selected files to be sent to the exact selected provider."
    : "Authorizing permits this exact profile to use bounded prior conversation text and selected files.";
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
  if (typeof elements.authorityDialog.showModal === "function") {
    elements.authorityDialog.showModal();
  } else {
    elements.authorityDialog.setAttribute("open", "");
  }
}

export function closeAuthorityManagement(elements: WorkspaceElements): void {
  if (!elements.authorityDialog.open) return;
  if (typeof elements.authorityDialog.close === "function") {
    elements.authorityDialog.close();
  } else {
    elements.authorityDialog.removeAttribute("open");
  }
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
        "agentic-secondary-action agentic-authority-grant-row__revoke";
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

function authorityGrantLabel(kind: AgentRunAuthorityGrantKind): string {
  if (kind === "leaf_model") return "Leaf model";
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

export function appendTechnicalFact(
  target: HTMLElement,
  label: string,
  value: string,
): void {
  const row = element("div", "agentic-technical-fact");
  row.append(element("dt", "", label), element("dd", "", value));
  target.append(row);
}

export function renderSubmission(
  elements: WorkspaceElements,
  submission: ModelOnlyAgentRunSubmission,
): void {
  elements.resultSection.classList.remove("agentic-result-card--notice");
  elements.resultSection.hidden = false;
  clearNode(elements.result);
  clearNode(elements.resultFacts);
  elements.result.dataset.spatialReady = "true";
  if (submission.state === "outcome_unknown") {
    const warning = element(
      "div",
      "agentic-outcome agentic-outcome--unknown",
      "Command outcome is unknown. This view will not retry or submit another effect. Refresh durable runs and inspect Core before deciding what to do next.",
    );
    warning.setAttribute("role", "alert");
    elements.result.append(warning);
    if (submission.result !== null) {
      elements.result.append(element("p", "agentic-reason", submission.result.resultReason));
      renderResultFacts(elements.resultFacts, submission.result);
    }
    elements.result.focus();
    return;
  }
  const result = submission.result;
  const outcome = element(
    "div",
    `agentic-outcome agentic-outcome--${outcomeClass(result.resultState)}`,
  );
  outcome.append(
    element("strong", "", result.resultState),
    element("span", "", result.resultReason),
  );
  elements.result.append(outcome);
  if (result.output !== null && result.output.length > 0) {
    const output = element("div", "agentic-output");
    for (const block of result.output) {
      output.append(element("p", "", block));
    }
    elements.result.append(output);
  } else {
    elements.result.append(
      element("p", "agentic-reason", "No readable response was returned."),
    );
  }
  renderResultFacts(elements.resultFacts, result);
  elements.result.focus();
}

function renderResultFacts(
  target: HTMLElement,
  result: NonNullable<ModelOnlyAgentRunSubmission["result"]>,
): void {
  const facts: readonly [string, string | number | null][] = [
    ["Agent invocation", result.agentRunInvocationId],
    ["Job", result.jobId],
    ["Run", result.runId],
    ["Move", result.moveId],
    ["Child model invocation", result.childModelInvocationId],
    ["Outer trace event", result.traceEventId],
    ["Trace sequence", result.traceEventSequence],
  ];
  for (const [label, value] of facts) {
    if (value === null) continue;
    const row = element("div", "agentic-fact");
    row.append(element("dt", "", label), element("dd", "", String(value)));
    target.append(row);
  }
}

export function renderHistory(
  elements: WorkspaceElements,
  catalog: DurableModelOnlyAgentRunCatalog,
): void {
  clearNode(elements.history);
  elements.historyStatus.textContent = catalog.historyTruncated
    ? `Showing a bounded history window through event ${catalog.scannedThroughSequence}; the event scan was truncated.`
    : `Lifecycle evidence restored through event ${catalog.scannedThroughSequence}. Request and output content were not retained.`;
  if (catalog.runs.length === 0) {
    elements.history.append(
      element("p", "agentic-empty", "No durable model-only Agent Runs found."),
    );
    return;
  }
  for (const run of catalog.runs) {
    const card = element("article", "agentic-history-item");
    card.dataset.spatialId = run.jobId;
    card.dataset.spatialTitle = `Agent Run · ${run.inspectionState}`;
    card.dataset.spatialSummary = boundedSpatialText(run.inspectionReason);
    card.dataset.spatialType = "agent.run.lifecycle";
    card.dataset.spatialRole = "neutral";
    card.dataset.spatialCreatedAt = run.createdAt;
    const header = element("header", "agentic-history-item__header");
    const state = element(
      "span",
      `agentic-history-state agentic-history-state--${outcomeClass(run.inspectionState)}`,
      run.inspectionState,
    );
    const time = document.createElement("time");
    time.dateTime = run.createdAt;
    time.textContent = run.createdAt;
    header.append(state, time);
    card.append(
      header,
      element("code", "agentic-history-id", run.jobId),
      element("p", "agentic-history-reason", run.inspectionReason),
      element(
        "p",
        "agentic-history-lifecycle",
        `Job ${run.jobState ?? "unknown"} · Run ${run.runState ?? "unknown"} · Move ${run.moveState ?? "unknown"}`,
      ),
    );
    elements.history.append(card);
  }
}

export function renderNoAgentSession(
  elements: WorkspaceElements,
  message = "Start a conversation.",
): void {
  elements.resultSection.classList.remove("agentic-result-card--notice");
  elements.resultSection.hidden = true;
  clearNode(elements.result);
  clearNode(elements.resultFacts);
  clearNode(elements.history);
  delete elements.result.dataset.spatialReady;
  elements.cancelTurn.hidden = true;
  elements.result.append(element("p", "agentic-empty", message));
  elements.historyStatus.textContent =
    "No messages yet.";
}

export function renderAgentSession(
  elements: WorkspaceElements,
  view: AgentSessionView,
  liveActivityByTurn: ReadonlyMap<string, AgentSessionLiveActivity> = new Map(),
  includedArtifactVersionIds: ReadonlySet<string> = new Set(),
  excludedArtifactVersionIds: ReadonlySet<string> = new Set(),
  eligibleArtifactVersionIds: ReadonlySet<string> = new Set(),
  activityDisclosureByTurn: ReadonlyMap<
    string,
    AgentSessionActivityDisclosureState
  > = new Map(),
  onActivityDisclosureToggle?: (turnId: string, open: boolean) => void,
  toolReceiptsForTurn?: (turn: AgentSessionTurn) => HTMLElement | undefined,
): void {
  const focusedActivityTurnId = focusedActivitySummaryTurnId(elements.history);
  const focusedToolControl =
    document.activeElement instanceof HTMLElement &&
    elements.history.contains(document.activeElement) &&
    document.activeElement.closest(".agentic-tool-receipts")
      ? document.activeElement
      : undefined;
  elements.resultSection.classList.remove("agentic-result-card--notice");
  elements.resultSection.hidden = true;
  clearNode(elements.result);
  clearNode(elements.resultFacts);
  clearNode(elements.history);
  const latest = view.turns.at(-1);
  const activeState = view.summary.activeTurnState;
  elements.cancelTurn.hidden = activeState === null;
  elements.cancelTurn.disabled = activeState === "cancellation_requested";
  elements.cancelTurn.textContent =
    activeState === "cancellation_requested" ? "Stopping when safe…" : "Stop";
  if (latest === undefined) {
    delete elements.result.dataset.spatialReady;
    elements.result.append(
      element(
        "p",
        "agentic-empty",
        "Start a conversation.",
      ),
    );
  } else {
    elements.result.dataset.spatialReady = "true";
    const active =
      latest.state === "queued" ||
      latest.state === "running" ||
      latest.state === "cancellation_requested";
    const outcome = element(
      "div",
      `agentic-outcome agentic-outcome--${outcomeClass(latest.state)}`,
    );
    outcome.append(
      element("strong", "", latest.state),
      element(
        "span",
        "",
        active
          ? latest.state === "queued"
            ? "Queued"
            : latest.state === "cancellation_requested"
              ? "Stopping when safe…"
              : "Working…"
          : latest.reason,
      ),
    );
    elements.result.append(outcome);
    for (const [label, value] of sessionRunFacts(latest)) {
      if (value === null) continue;
      const row = element("div", "agentic-fact");
      row.append(element("dt", "", label), element("dd", "", value));
      elements.resultFacts.append(row);
    }
  }

  const historyStatus = view.hasMore
    ? `Showing ${view.turns.length} exchanges; more history is available.`
    : `${view.turns.length} ${view.turns.length === 1 ? "exchange" : "exchanges"}`;
  if (elements.historyStatus.textContent !== historyStatus) {
    elements.historyStatus.textContent = historyStatus;
  }
  if (view.turns.length === 0) {
    elements.history.append(
      element("p", "agentic-empty", "No messages in this session yet."),
    );
    return;
  }
  const earlierTurnArtifactVersionIds = new Set<string>();
  for (const turn of view.turns) {
    const presentationTurn = turnAtFirstTurnArtifactVersionAppearances(
      turn,
      earlierTurnArtifactVersionIds,
    );
    elements.history.append(
      renderSessionMessage(
        presentationTurn,
        "user",
        undefined,
        includedArtifactVersionIds,
        excludedArtifactVersionIds,
        eligibleArtifactVersionIds,
      ),
    );
    elements.history.append(
      renderSessionMessage(
        presentationTurn,
        "assistant",
        liveActivityByTurn.get(turn.turnId),
        includedArtifactVersionIds,
        excludedArtifactVersionIds,
        eligibleArtifactVersionIds,
        activityDisclosureByTurn.get(turn.turnId),
        onActivityDisclosureToggle,
        toolReceiptsForTurn?.(turn),
      ),
    );
  }
  restoreActivitySummaryFocus(elements.history, focusedActivityTurnId);
  if (focusedToolControl?.isConnected) {
    focusedToolControl.focus({ preventScroll: true });
  }
}

function turnAtFirstTurnArtifactVersionAppearances(
  turn: AgentSessionTurn,
  earlierTurnVersionIds: Set<string>,
): AgentSessionTurn {
  // Accepted turns retain inherited context selectors, but their projection does
  // not distinguish those from newly selected files. Keep that durable context
  // untouched and suppress an exact immutable version only on later turns. An
  // input and output in its originating turn remain distinct provenance roles.
  const attachments = versionsAbsentFromEarlierTurns(
    turn.attachments,
    earlierTurnVersionIds,
  );
  const outputArtifacts = versionsAbsentFromEarlierTurns(
    turn.outputArtifacts,
    earlierTurnVersionIds,
  );
  for (const artifact of [...turn.attachments, ...turn.outputArtifacts]) {
    earlierTurnVersionIds.add(artifact.versionId);
  }
  return {
    ...turn,
    attachments,
    outputArtifacts,
  };
}

function versionsAbsentFromEarlierTurns<T extends ImportedLocalArtifact>(
  artifacts: readonly T[],
  earlierTurnVersionIds: ReadonlySet<string>,
): readonly T[] {
  const sourceVersionIds = new Set<string>();
  return artifacts.filter((artifact) => {
    if (
      earlierTurnVersionIds.has(artifact.versionId) ||
      sourceVersionIds.has(artifact.versionId)
    ) {
      return false;
    }
    sourceVersionIds.add(artifact.versionId);
    return true;
  });
}

function focusedActivitySummaryTurnId(history: HTMLElement): string | undefined {
  const focused = history.ownerDocument.activeElement;
  if (
    !(focused instanceof HTMLElement) ||
    !history.contains(focused) ||
    !focused.matches("summary.agentic-live-activity__summary")
  ) {
    return undefined;
  }
  return focused.closest<HTMLDetailsElement>("details.agentic-live-activity")
    ?.dataset.turnId;
}

function restoreActivitySummaryFocus(
  history: HTMLElement,
  turnId: string | undefined,
): void {
  if (turnId === undefined) return;
  for (const region of history.querySelectorAll<HTMLDetailsElement>(
    "details.agentic-live-activity[data-turn-id]",
  )) {
    if (region.dataset.turnId !== turnId) continue;
    region
      .querySelector<HTMLElement>("summary.agentic-live-activity__summary")
      ?.focus({ preventScroll: true });
    return;
  }
}

function renderSessionMessage(
  turn: AgentSessionTurn,
  role: "user" | "assistant",
  liveActivity?: AgentSessionLiveActivity,
  includedArtifactVersionIds: ReadonlySet<string> = new Set(),
  excludedArtifactVersionIds: ReadonlySet<string> = new Set(),
  eligibleArtifactVersionIds: ReadonlySet<string> = new Set(),
  activityDisclosure?: AgentSessionActivityDisclosureState,
  onActivityDisclosureToggle?: (turnId: string, open: boolean) => void,
  toolReceipts?: HTMLElement,
): HTMLElement {
  const isUser = role === "user";
  const card = element(
    "article",
    `agentic-session-message agentic-session-message--${role}`,
  );
  const blocks = isUser ? turn.submittedTextBlocks : turn.outputTextBlocks;
  const turnActive =
    turn.state === "queued" ||
    turn.state === "running" ||
    turn.state === "cancellation_requested";
  const liveOutput =
    !isUser && blocks.length === 0 ? liveActivity?.outputText ?? "" : "";
  const fallback = isUser
    ? turn.submittedContentError ?? "Submitted content is unavailable."
    : assistantFallback(turn);
  const hasDurableAssistantContent = blocks.some(
    (block) => block.trim().length > 0,
  );
  const hasDurableAssistantArtifact = turn.outputArtifacts.length > 0;
  const durableMessageId = isUser
    ? turn.submittedMessageId
    : turn.outputMessageId !== null &&
        (hasDurableAssistantContent || hasDurableAssistantArtifact)
      ? turn.outputMessageId
      : undefined;
  if (durableMessageId !== undefined) {
    card.dataset.spatialId = durableMessageId;
    card.dataset.spatialTurnId = turn.turnId;
    card.dataset.spatialTitle = isUser ? "You" : "Assistant";
    card.dataset.spatialType = "conversation.message";
    card.dataset.spatialRole = role;
    card.dataset.spatialCreatedAt = isUser ? turn.createdAt : turn.updatedAt;
    card.dataset.spatialSourceRevision = String(turn.revision);
    card.dataset.spatialSummary = spatialMessageSummary(
      blocks,
      isUser ? turn.attachments : turn.outputArtifacts,
      isUser ? "Attached" : "Created",
      fallback,
    );
  }
  card.tabIndex = -1;
  card.setAttribute("aria-label", isUser ? "You" : "Assistant");
  const content = element("div", "agentic-session-message__content");
  let turnState: HTMLElement | undefined;
  if (!isUser) {
    turnState = element(
      "span",
      `agentic-session-turn-state agentic-session-turn-state--${turn.state}`,
    );
    turnState.dataset.state = turn.state;
    turnState.setAttribute("aria-label", `Turn state: ${turn.state}`);
    turnState.append(
      element("span", "agentic-session-turn-state__label", "State"),
      element("strong", "agentic-session-turn-state__value", turn.state),
    );
  }
  if (!isUser && liveActivity !== undefined && liveActivity.items.length > 0) {
    content.append(
      renderLiveActivity(
        turn.turnId,
        turnState!,
        liveActivity.items,
        turnActive,
        activityDisclosure?.open ?? turnActive,
        onActivityDisclosureToggle,
      ),
    );
  } else if (turnState !== undefined) {
    content.append(turnState);
  }
  if (!isUser && toolReceipts !== undefined) content.append(toolReceipts);
  if (blocks.length > 0) {
    if (isUser) {
      for (const block of blocks) {
        content.append(element("p", "", block));
      }
    } else {
      content.append(renderRichMarkdown(blocks.join("\n\n")));
    }
  } else if (liveOutput.length > 0) {
    const output = element("div", "agentic-session-live-output", liveOutput);
    content.append(output);
  } else if (!isUser && turnActive && (liveActivity?.items.length ?? 0) > 0) {
    // The safe activity timeline already communicates progress; avoid a
    // second generic "Working" row beneath it.
  } else if (
    !isUser &&
    (turn.state === "failed" || turn.state === "outcome_unknown")
  ) {
    content.append(feedbackNotice(fallback, "error", "historical"));
  } else {
    const status = element(
      "p",
      `agentic-session-turn-status agentic-session-turn-status--${outcomeClass(turn.state)}`,
      fallback,
    );
    content.append(status);
  }
  if (isUser && turn.attachments.length > 0) {
    content.append(
      renderTurnAttachments(
        turn,
        includedArtifactVersionIds,
        excludedArtifactVersionIds,
        eligibleArtifactVersionIds,
      ),
    );
  }
  if (!isUser && turn.outputArtifacts.length > 0) {
    content.append(
      renderOutputArtifacts(
        turn.outputArtifacts,
        includedArtifactVersionIds,
        excludedArtifactVersionIds,
        eligibleArtifactVersionIds,
      ),
    );
  }
  if (!isUser && turn.outputArtifactsError !== null) {
    content.append(
      feedbackNotice(turn.outputArtifactsError, "error", "historical"),
    );
  }
  card.append(content);
  const footer = element("footer", "agentic-session-message__footer");
  const time = document.createElement("time");
  time.dateTime = isUser ? turn.createdAt : turn.updatedAt;
  time.textContent = formatMessageTime(time.dateTime);
  const actions = element("div", "agentic-session-message__actions");
  if (!isUser && blocks.length > 0) {
    actions.append(
      messageActionButton(
        "fork",
        turn.turnId,
        role,
        "Start a new conversation from this response",
      ),
    );
  }
  if (blocks.length > 0) {
    actions.append(
      messageActionButton(
        "copy",
        turn.turnId,
        role,
        isUser ? "Copy your message" : "Copy response",
      ),
    );
  }
  footer.append(time, actions);
  card.append(footer);
  return card;
}

function renderLiveActivity(
  turnId: string,
  turnState: HTMLElement,
  items: readonly AgentSessionLiveActivityItem[],
  active: boolean,
  open: boolean,
  onToggle?: (turnId: string, open: boolean) => void,
): HTMLDetailsElement {
  const region = element(
    "details",
    `agentic-live-activity${active ? "" : " agentic-live-activity--settled"}`,
  );
  region.open = open;
  region.dataset.turnId = turnId;
  region.setAttribute("aria-label", "Agent progress");
  const summary = element("summary", "agentic-live-activity__summary");
  const heading = element("span", "agentic-live-activity__heading");
  const pulse = element("span", "agentic-live-activity__pulse");
  pulse.setAttribute("aria-hidden", "true");
  turnState.classList.add("agentic-session-turn-state--summary");
  const itemCount = element(
    "span",
    "agentic-live-activity__count",
    `${items.length} ${items.length === 1 ? "update" : "updates"}`,
  );
  heading.append(pulse, turnState, itemCount);
  summary.append(heading);
  const list = element("ol", "agentic-session-activity");
  for (const item of items) {
    const row = element(
      "li",
      `agentic-session-activity__item agentic-session-activity__item--${item.kind}`,
    );
    row.dataset.activityKind = item.kind;
    const icon = element("span", "agentic-session-activity__icon");
    icon.setAttribute("aria-hidden", "true");
    const body = element("span", "agentic-session-activity__body");
    body.append(
      element("span", "agentic-session-activity__label", liveActivityLabel(item)),
      element("span", "agentic-session-activity__text", item.text),
    );
    row.append(icon, body);
    list.append(row);
  }
  region.append(summary, list);
  if (onToggle !== undefined) {
    region.addEventListener("toggle", () => onToggle(turnId, region.open));
  }
  return region;
}

function liveActivityLabel(item: AgentSessionLiveActivityItem): string {
  if (item.kind === "reasoning_summary") return "Reasoning summary";
  if (item.kind === "status") {
    return item.sourceClass === "core"
      ? "Core"
      : item.sourceClass === "model"
        ? "Model"
        : item.sourceClass === "tool"
          ? "Tool"
          : "Agent";
  }
  const state =
    item.kind === "tool_started"
      ? "Started"
      : item.kind === "tool_progress"
        ? "Working"
        : item.kind === "tool_completed"
          ? "Completed"
          : "Failed";
  return `${item.toolName ?? "Tool"} · ${state}`;
}

function renderTurnAttachments(
  turn: AgentSessionTurn,
  includedArtifactVersionIds: ReadonlySet<string>,
  excludedArtifactVersionIds: ReadonlySet<string>,
  eligibleArtifactVersionIds: ReadonlySet<string>,
): HTMLElement {
  const list = element("ul", "agentic-turn-attachments");
  list.setAttribute("aria-label", "Files attached to this message");
  for (const attachment of turn.attachments) {
    const item = element("li", "agentic-turn-attachment");
    item.dataset.previewKind = artifactPreviewKind(attachment);
    item.append(
      artifactPreviewVisual(
        attachment,
        turn.turnId,
        "agentic-turn-attachment__icon",
      ),
      element("span", "agentic-turn-attachment__name", attachment.displayName),
      element(
        "span",
        "agentic-turn-attachment__size",
        humanFileSize(attachment.contentSizeBytes),
      ),
    );
    const action = artifactContextControl(
      attachment,
      turn.turnId,
      includedArtifactVersionIds,
      excludedArtifactVersionIds,
      eligibleArtifactVersionIds,
    );
    if (action !== null) item.append(action);
    list.append(item);
  }
  return list;
}

function renderOutputArtifacts(
  artifacts: readonly AgentSessionOutputArtifact[],
  includedArtifactVersionIds: ReadonlySet<string>,
  excludedArtifactVersionIds: ReadonlySet<string>,
  eligibleArtifactVersionIds: ReadonlySet<string>,
): HTMLElement {
  const region = element("section", "agentic-output-artifacts");
  region.setAttribute("aria-label", "Files created by the agent");
  region.append(element("h4", "agentic-output-artifacts__heading", "Files created"));
  const list = element("ul", "agentic-output-artifacts__list");
  for (const artifact of artifacts) {
    const item = element("li", "agentic-output-artifact");
    item.dataset.previewKind = artifactPreviewKind(artifact);
    const copy = element("div", "agentic-output-artifact__copy");
    copy.append(
      element("strong", "agentic-output-artifact__name", artifact.displayName),
      element(
        "span",
        "agentic-output-artifact__meta",
        `${artifact.mediaType} · ${humanFileSize(artifact.contentSizeBytes)}`,
      ),
    );
    const actions = element("div", "agentic-output-artifact__actions");
    actions.append(outputArtifactActionButton("preview", artifact, "Preview"));
    actions.append(outputArtifactActionButton("download", artifact, "Download"));
    if (artifact.mediaType === "application/pdf") {
      actions.append(outputArtifactActionButton("print", artifact, "Print…"));
    }
    const action = artifactContextControl(
      artifact,
      artifact.turnId,
      includedArtifactVersionIds,
      excludedArtifactVersionIds,
      eligibleArtifactVersionIds,
    );
    if (action !== null) actions.append(action);
    item.append(
      artifactPreviewVisual(
        artifact,
        artifact.turnId,
        "agentic-output-artifact__icon",
      ),
      copy,
      actions,
    );
    list.append(item);
  }
  region.append(list);
  return region;
}

function artifactPreviewVisual(
  artifact: ImportedLocalArtifact,
  turnId: string,
  className: string,
): HTMLElement {
  const label = attachmentTypeLabel(artifact);
  const previewKind = artifactPreviewKind(artifact);
  const visual = document.createElement("button");
  visual.type = "button";
  visual.className =
    `${className} agentic-artifact-preview agentic-artifact-preview--${previewKind === "image" ? "image" : "file"}`;
  visual.dataset.artifactPreviewAction = "open";
  visual.dataset.artifactPreviewKind = previewKind;
  visual.dataset.turnId = turnId;
  visual.dataset.artifactVersionId = artifact.versionId;
  visual.setAttribute("aria-label", `Preview file: ${artifact.displayName}`);
  setUiTooltip(visual, `Preview ${artifact.displayName}`);
  const fallback = element(
    "span",
    "agentic-artifact-preview__file-type",
    label,
  );
  fallback.setAttribute("aria-hidden", "true");
  visual.append(fallback);
  if (previewKind === "image") {
    const image = document.createElement("img");
    image.className = "agentic-artifact-preview__image";
    image.alt = "";
    image.decoding = "async";
    image.draggable = false;
    image.hidden = true;
    image.addEventListener("error", () => {
      image.hidden = true;
      fallback.hidden = false;
      visual.dataset.previewState = "unavailable";
    });
    visual.append(image);
  }
  return visual;
}

function outputArtifactActionButton(
  action: "preview" | "download" | "print",
  artifact: AgentSessionOutputArtifact,
  label: string,
): HTMLButtonElement {
  const button = document.createElement("button");
  button.type = "button";
  button.className = "agentic-output-artifact__action";
  button.textContent = label;
  button.dataset.outputArtifactAction = action;
  button.dataset.turnId = artifact.turnId;
  button.dataset.artifactVersionId = artifact.versionId;
  button.setAttribute("aria-label", `${label}: ${artifact.displayName}`);
  if (action === "print") {
    setUiTooltip(
      button,
      "Open the system print dialog for this exact PDF. Printing occurs only after you confirm it there.",
    );
  } else {
    setUiTooltip(button, `${label} ${artifact.displayName}`);
  }
  return button;
}

function artifactContextActionButton(
  artifact: ImportedLocalArtifact,
  turnId: string,
  included: boolean,
): HTMLButtonElement {
  const label = included ? "Don’t use in next prompt" : "Use in next prompt";
  const button = document.createElement("button");
  button.type = "button";
  button.className =
    "agentic-output-artifact__action agentic-artifact-context-action";
  button.dataset.artifactContextAction = included ? "exclude" : "include";
  button.dataset.turnId = turnId;
  button.dataset.artifactVersionId = artifact.versionId;
  button.setAttribute("aria-pressed", String(included));
  button.setAttribute("aria-label", `${label}: ${artifact.displayName}`);
  setUiTooltip(
    button,
    included
      ? "Don’t use this exact file version in the next prompt. It remains stored in this conversation."
      : "Restore this exact file version to the next prompt.",
  );
  button.append(artifactContextActionIcon(included));
  return button;
}

function artifactContextControl(
  artifact: ImportedLocalArtifact,
  turnId: string,
  includedArtifactVersionIds: ReadonlySet<string>,
  excludedArtifactVersionIds: ReadonlySet<string>,
  eligibleArtifactVersionIds: ReadonlySet<string>,
): HTMLButtonElement | null {
  if (!eligibleArtifactVersionIds.has(artifact.versionId)) return null;
  if (includedArtifactVersionIds.has(artifact.versionId)) {
    return artifactContextActionButton(artifact, turnId, true);
  }
  if (excludedArtifactVersionIds.has(artifact.versionId)) {
    return artifactContextActionButton(artifact, turnId, false);
  }
  return null;
}

function artifactContextActionIcon(included: boolean): SVGSVGElement {
  const namespace = "http://www.w3.org/2000/svg";
  const icon = document.createElementNS(namespace, "svg");
  icon.setAttribute("viewBox", "0 0 24 24");
  icon.setAttribute("aria-hidden", "true");
  icon.setAttribute("focusable", "false");
  icon.setAttribute("fill", "none");
  icon.setAttribute("stroke", "currentColor");
  icon.setAttribute("stroke-linecap", "round");
  icon.setAttribute("stroke-linejoin", "round");
  icon.setAttribute("stroke-width", "1.8");
  const circle = document.createElementNS(namespace, "circle");
  circle.setAttribute("cx", "12");
  circle.setAttribute("cy", "12");
  circle.setAttribute("r", "8.5");
  const horizontal = document.createElementNS(namespace, "path");
  horizontal.setAttribute("d", "M8.5 12h7");
  icon.append(circle, horizontal);
  if (!included) {
    const vertical = document.createElementNS(namespace, "path");
    vertical.setAttribute("d", "M12 8.5v7");
    icon.append(vertical);
  }
  return icon;
}

function messageActionButton(
  action: "copy" | "fork",
  turnId: string,
  role: "user" | "assistant",
  label: string,
): HTMLButtonElement {
  const button = document.createElement("button");
  button.type = "button";
  button.className = "agentic-message-action";
  button.dataset.messageAction = action;
  button.dataset.turnId = turnId;
  button.dataset.messageRole = role;
  button.setAttribute("aria-label", label);
  setUiTooltip(button, label);
  button.append(messageActionIcon(action));
  return button;
}

function messageActionIcon(action: "copy" | "fork"): SVGSVGElement {
  const namespace = "http://www.w3.org/2000/svg";
  const icon = document.createElementNS(namespace, "svg");
  icon.setAttribute("viewBox", "0 0 24 24");
  icon.setAttribute("aria-hidden", "true");
  icon.setAttribute("focusable", "false");
  icon.setAttribute("fill", "none");
  icon.setAttribute("stroke", "currentColor");
  icon.setAttribute("stroke-linecap", "round");
  icon.setAttribute("stroke-linejoin", "round");
  icon.setAttribute("stroke-width", "1.8");
  if (action === "copy") {
    const back = document.createElementNS(namespace, "rect");
    back.setAttribute("x", "8");
    back.setAttribute("y", "8");
    back.setAttribute("width", "11");
    back.setAttribute("height", "11");
    back.setAttribute("rx", "2");
    const front = document.createElementNS(namespace, "path");
    front.setAttribute("d", "M16 8V6a2 2 0 0 0-2-2H6a2 2 0 0 0-2 2v8a2 2 0 0 0 2 2h2");
    icon.append(back, front);
  } else {
    const path = document.createElementNS(namespace, "path");
    path.setAttribute("d", "M6 3v7a4 4 0 0 0 4 4h8M14 10l4 4-4 4");
    icon.append(path);
  }
  return icon;
}

function formatMessageTime(timestamp: string): string {
  const value = new Date(timestamp);
  if (Number.isNaN(value.getTime())) return timestamp;
  return new Intl.DateTimeFormat(undefined, {
    hour: "numeric",
    minute: "2-digit",
  }).format(value);
}

function assistantFallback(turn: AgentSessionTurn): string {
  if (
    turn.state === "failed" &&
    turn.reasonCode === "memory_active_generation_vector_space_mismatch"
  ) {
    // The closed code is sufficient for recovery guidance. Never echo older
    // durable reasons that may be generic or contain internal diagnostics.
    return MEMORY_ACTIVE_GENERATION_VECTOR_SPACE_MISMATCH_MESSAGE;
  }
  if (
    turn.state === "failed" &&
    turn.reasonCode === "computer_operation_approval_expired"
  ) {
    // Older durable turns may contain the former generic safe reason. The
    // exact closed failure code proves only that this operation did not start;
    // earlier operations in the same Run may still have completed.
    return COMPUTER_OPERATION_APPROVAL_EXPIRED_MESSAGE;
  }
  if (turn.state === "failed" && turn.providerFailureCode !== null) {
    return providerFailureMessage(turn);
  }
  if (turn.state === "failed" && turn.reasonCode === "bound_model_failed") {
    // A missing code means the linked provider terminal could not be proved or
    // validated. The durable reason can come from older projections, so never
    // echo it across the Shell boundary as a substitute diagnostic.
    return PROVIDER_FAILURE_MESSAGES.provider_failed;
  }
  if (turn.outputContentError !== null) {
    return turn.outputContentError;
  }
  if (turn.state === "queued") {
    return "Queued";
  }
  if (turn.state === "running") {
    return "Working…";
  }
  if (turn.state === "cancellation_requested") {
    return "Stopping when safe…";
  }
  if (turn.state === "cancelled") {
    return "Cancelled";
  }
  if (turn.state === "completed") {
    return "Completed without a readable response.";
  }
  return turn.reason;
}

function providerFailureMessage(turn: AgentSessionTurn): string {
  const code = turn.providerFailureCode;
  if (code === null) return PROVIDER_FAILURE_MESSAGES.provider_failed;
  if (code !== "request_rejected" || turn.attachments.length === 0) {
    return PROVIDER_FAILURE_MESSAGES[code];
  }
  const fileTypes = [
    ...new Set(turn.attachments.map((attachment) => attachmentTypeLabel(attachment))),
  ];
  const typeLabel = fileTypes.length === 1 ? "type" : "types";
  return (
    `The model provider rejected this request. The selected profile may not support ` +
    `the attached file types, sizes, or combination. Attached ${typeLabel}: ` +
    `${fileTypes.join(", ")}. Remove incompatible ` +
    "attachments or choose another profile."
  );
}

function sessionRunFacts(
  turn: AgentSessionTurn,
): readonly [string, string | null][] {
  return [
    ["Job", turn.jobId],
    ["Run", turn.runId],
    ["Move", turn.moveId],
    ["Agent invocation", turn.agentRunInvocationId],
  ];
}

export function renderNotice(
  target: HTMLElement,
  message: string,
  state: "working" | "warning" | "error",
): void {
  const resultSection = target.closest<HTMLElement>(".agentic-result-card");
  if (resultSection !== null) {
    resultSection.hidden = false;
    resultSection.classList.add("agentic-result-card--notice");
  }
  clearNode(target);
  target.append(feedbackNotice(message, state));
}

function feedbackNotice(
  message: string,
  state: "working" | "warning" | "error",
  announcement: "live" | "historical" = "live",
): HTMLElement {
  const notice = element("div", `agentic-notice agentic-notice--${state}`);
  const icon = element(
    "span",
    "agentic-notice__icon",
    state === "error" || state === "warning" ? "!" : "i",
  );
  icon.setAttribute("aria-hidden", "true");
  notice.append(icon, element("span", "agentic-notice__message", message));
  if (announcement === "historical") {
    notice.setAttribute("role", "note");
  } else {
    notice.setAttribute("role", state === "error" ? "alert" : "status");
    notice.setAttribute("aria-live", state === "error" ? "assertive" : "polite");
  }
  return notice;
}

export function queryError(error: unknown): string {
  if (error instanceof ApiClientError && error.status === 401) {
    return "Command authority was invalidated. Relaunch the Shell from Core.";
  }
  if (error instanceof ApiClientError && error.kind === "aborted") {
    return "The bounded Core query was cancelled or timed out.";
  }
  if (
    error instanceof ApiClientError &&
    (error.kind === "network" ||
      error.status === 502 ||
      error.status === 503 ||
      error.status === 504)
  ) {
    return "Branespace is unavailable or restarting. Start or restart Branespace, then open the fresh trusted Shell URL it prints.";
  }
  if (error instanceof SequentialPresetCompatibilityError) {
    return "Core uses a newer run-profile format than this Shell supports. Restart Branespace to load its matching Shell, then open a fresh Shell URL. If this persists, update Branespace.";
  }
  return "The Core projection is unavailable or invalid.";
}

export function commandError(error: unknown): string {
  if (error instanceof ApiClientError && error.status === 401) {
    return "Command authority was invalidated before a usable response. Relaunch from Core.";
  }
  if (error instanceof ApiClientError && error.kind === "invalid_request") {
    return "The message could not be prepared locally, so nothing was sent. Refresh the Shell and try again.";
  }
  if (error instanceof ApiClientError && error.status !== undefined) {
    return `Core rejected the command before a usable result (HTTP ${error.status}).`;
  }
  return "Core rejected the command before dispatch.";
}

export function mutationOutcomeMayBeUnknown(error: unknown): boolean {
  if (error instanceof ApiClientError && error.kind === "invalid_request") {
    return false;
  }
  return !(
    error instanceof ApiClientError &&
    error.kind === "http" &&
    error.status !== undefined &&
    error.status < 500
  );
}

export function mutationAcceptanceWasConfirmed(error: unknown): boolean {
  return (
    error instanceof ApiClientError &&
    error.status !== undefined &&
    error.status >= 200 &&
    error.status < 300
  );
}

function outcomeClass(state: string): string {
  if (
    state === "completed" ||
    state === "cancelled" ||
    state === "duplicate_completed"
  ) {
    return "completed";
  }
  if (state === "outcome_unknown" || state === "interrupted") return "unknown";
  if (
    state === "queued" ||
    state === "running" ||
    state === "cancellation_requested" ||
    state === "duplicate_in_progress"
  ) {
    return "running";
  }
  return "failed";
}

export function collectSpatialItems(
  elements: WorkspaceElements,
  sessionId: string,
  requiredSourceBraneIds: readonly string[] = [],
): readonly SpatialSemanticItem[] {
  const items: SpatialSemanticItem[] = [];
  if (
    !elements.resultSection.hidden &&
    elements.result.dataset.spatialReady === "true"
  ) {
    items.push({
      id: "current-agent-run-result",
      type: "agent.run.result",
      role: "assistant",
      title: "Current Agent Run",
      summary: boundedSpatialText(
        elements.result.textContent ?? "Current Agent Run result",
      ),
      element: elements.resultSection,
    });
  }
  const remaining = Math.max(0, MAX_SPATIAL_PROJECTION_ITEMS - items.length);
  const requiredBraneIds = [
    ...new Set(requiredSourceBraneIds.filter((braneId) => braneId.length > 0)),
  ].slice(0, MAX_SPATIAL_PROJECTION_ITEMS);
  const required = new Set(requiredBraneIds);
  const exactByBraneId = new Map<
    string,
    { readonly item: SpatialSemanticItem; readonly domIndex: number }
  >();
  const recent: Array<{
    readonly item: SpatialSemanticItem;
    readonly domIndex: number;
  }> = [];
  for (const [domIndex, child] of Array.from(elements.history.children).entries()) {
    if (!(child instanceof HTMLElement)) continue;
    const item = spatialItemFromHistoryElement(child, sessionId);
    if (item === undefined) continue;
    const retained = { item, domIndex };
    if (
      item.braneId !== undefined &&
      required.has(item.braneId) &&
      !exactByBraneId.has(item.braneId)
    ) {
      exactByBraneId.set(item.braneId, retained);
    }
    recent.push(retained);
    if (recent.length > MAX_SPATIAL_HISTORY_ITEMS) recent.shift();
  }
  const selected = new Map<
    string,
    { readonly item: SpatialSemanticItem; readonly domIndex: number }
  >();
  for (const braneId of requiredBraneIds) {
    if (selected.size >= remaining) break;
    const retained = exactByBraneId.get(braneId);
    if (retained !== undefined) selected.set(retained.item.id, retained);
  }
  for (const retained of [...recent].reverse()) {
    if (selected.size >= remaining) break;
    selected.set(retained.item.id, retained);
  }
  items.push(
    ...[...selected.values()]
      .sort((left, right) => left.domIndex - right.domIndex)
      .map((retained) => retained.item),
  );
  return items;
}

function spatialItemFromHistoryElement(
  child: HTMLElement,
  sessionId: string,
): SpatialSemanticItem | undefined {
  const id = child.dataset.spatialId;
  const title = child.dataset.spatialTitle;
  const summary = child.dataset.spatialSummary;
  const type = child.dataset.spatialType;
  const role = child.dataset.spatialRole;
  if (
    id === undefined ||
    title === undefined ||
    summary === undefined ||
    type === undefined ||
    (role !== "user" && role !== "assistant" && role !== "neutral")
  ) {
    return undefined;
  }
  return {
    id: `spatial:${type}:${id}`,
    braneId: id,
    type,
    role,
    title,
    summary,
    createdAt: child.dataset.spatialCreatedAt,
    sourceRevision: spatialSourceRevision(child),
    target: spatialNavigationTarget(sessionId, child, id),
    element: child,
  };
}

function spatialSourceRevision(child: HTMLElement): number | undefined {
  const revision = Number(child.dataset.spatialSourceRevision);
  return Number.isSafeInteger(revision) && revision > 0 ? revision : undefined;
}

function spatialNavigationTarget(
  sessionId: string,
  child: HTMLElement,
  messageBraneId: string,
): SpatialSemanticNavigationTarget | undefined {
  const turnId = child.dataset.spatialTurnId;
  if (turnId === undefined) return undefined;
  return { sessionId, turnId, messageBraneId };
}

function spatialMessageSummary(
  blocks: readonly string[],
  artifacts: readonly ImportedLocalArtifact[],
  verb: "Attached" | "Created",
  fallback: string,
): string {
  const text = blocks.join("\n");
  if (text.trim().length > 0) return boundedSpatialText(text);
  const images = artifacts.filter((artifact) =>
    supportsSafeRasterPreview(artifact.mediaType),
  );
  if (images.length > 0) {
    const names = images.map((artifact) => artifact.displayName).join(", ");
    return boundedSpatialText(
      `${verb} ${images.length === 1 ? "image" : `${images.length} images`}: ${names}`,
    );
  }
  if (artifacts.length > 0) {
    const names = artifacts.map((artifact) => artifact.displayName).join(", ");
    return boundedSpatialText(
      `${verb} ${artifacts.length === 1 ? "file" : `${artifacts.length} files`}: ${names}`,
    );
  }
  return boundedSpatialText(fallback);
}

function boundedSpatialText(value: string): string {
  const normalized = value.replace(/\s+/g, " ").trim();
  return normalized.length <= 280
    ? normalized
    : `${normalized.slice(0, 277)}…`;
}
