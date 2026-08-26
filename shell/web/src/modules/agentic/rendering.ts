import type {
  AgentSessionExecutionProfile,
  AgentSessionLiveActivity,
  AgentSessionLiveActivityItem,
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
} from "../../contracts/agentic";
import type { SpatialSemanticItem } from "../../contracts/spatial";
import { ApiClientError } from "../../bridge/apiClient";
import {
  clearNode,
  element,
  option,
  type WorkspaceElements,
} from "./view";
import { renderRichMarkdown } from "./markdown";

const PROVIDER_FAILURE_MESSAGES: Readonly<Record<ProviderFailureCode, string>> = {
  authentication_failed:
    "The model provider rejected this request's credential. Review Provider Settings.",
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
const MAX_SPATIAL_HISTORY_ITEMS = 50;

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
        "Choose another provider or model in System Settings."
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
  elements.runDetails.hidden = true;
  elements.runDetails.open = false;
  elements.authorityStatus.textContent = message;
  elements.authorize.hidden = true;
  elements.revoke.hidden = true;
}

export function renderAuthority(
  elements: WorkspaceElements,
  preset: ModelOnlyCompositionPreset,
  authority: ModelOnlyRunAuthority,
): void {
  renderAuthorizationCopy(elements);
  elements.egress.textContent = humanEgress(authority.dataEgressClass);
  if (authorityIsActiveForExecutionProfile(authority, authority.executionProfile)) {
    elements.authorityStatus.textContent =
      "Authorized for this exact profile, including bounded conversation-history text. " +
      "Revoking conversation-history access leaves the separate leaf-model authorization active.";
    elements.runDetailsSummary.textContent = "Conversation-history access active";
    elements.runDetails.hidden = false;
    elements.runDetails.open = true;
    elements.authorize.hidden = true;
    elements.revoke.hidden = false;
    return;
  }
  elements.runDetailsSummary.textContent = "Authorization required";
  elements.runDetails.hidden = false;
  elements.runDetails.open = true;
  elements.authorityStatus.textContent =
    `Authorization required for ${preset.displayName}. ${historyDisclosure(authority)} ` +
    "Prior attachments are excluded from that history. The conversation-history grant " +
    `persists until revoked. ${grantSeparation(authority)} ` +
    "Authorizing does not start a run.";
  elements.authorize.hidden = false;
  elements.revoke.hidden = true;
}

function grantSeparation(authority: ModelOnlyRunAuthority): string {
  const leaf = authority.requiredGrants.find((grant) => grant.kind === "leaf_model");
  const history = authority.requiredGrants.find(
    (grant) => grant.kind === "conversation_history",
  );
  return (
    `Leaf-model authorization: ${leaf?.state ?? "missing"}. ` +
    `Conversation-history authorization: ${history?.state ?? "missing"}.`
  );
}

function historyDisclosure(authority: ModelOnlyRunAuthority): string {
  return ["external_provider", "cloud_api"].includes(authority.dataEgressClass)
    ? "Authorizing permits a bounded selection of prior completed-turn text to be sent to the exact selected provider."
    : "Authorizing permits this exact profile to use a bounded selection of prior completed-turn text.";
}

export function renderAuthorityError(
  elements: WorkspaceElements,
  message: string,
): void {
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

export function renderProfileUnavailable(
  elements: WorkspaceElements,
  message: string,
): void {
  elements.runDetailsSummary.textContent = "Profile unavailable";
  elements.runDetails.hidden = false;
  elements.runDetails.open = true;
  elements.authorityHeading.textContent = "Run profile unavailable";
  elements.authorityStatus.textContent = message;
  elements.authorityGuidance.textContent =
    "This is a runtime-binding problem, not an authorization decision. Refresh Core state after setup or choose another available profile.";
  elements.authorize.hidden = true;
  elements.revoke.hidden = true;
}

function renderAuthorizationCopy(elements: WorkspaceElements): void {
  elements.authorityHeading.textContent = "Model authorization";
  elements.authorityGuidance.textContent =
    "Core requires an explicit decision for this exact profile before the run can start.";
}

export function authoritySelection(
  preset: ModelOnlyCompositionPreset,
  modelId: string,
  executionProfile: AgentSessionExecutionProfile,
): ModelOnlyRunAuthorityInput {
  return {
    agentProviderId: preset.agentProviderId,
    expectedAgentProviderPluginId: preset.agentProviderPluginId,
    modelProviderId: preset.modelProviderId,
    expectedModelProviderPluginId: preset.modelProviderPluginId,
    modelId,
    executionProfile,
  };
}

export function agentSessionExecutionProfile(
  attachmentCount: number,
): AgentSessionExecutionProfile {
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
    authority.requiredGrants.length === 2 &&
    authority.requiredGrants[0]?.kind === "leaf_model" &&
    authority.requiredGrants[0].state === "active" &&
    authority.requiredGrants[1]?.kind === "conversation_history" &&
    authority.requiredGrants[1].state === "active"
  );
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
): void {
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

  elements.historyStatus.textContent = view.hasMore
    ? `Showing ${view.turns.length} exchanges; more history is available.`
    : `${view.turns.length} ${view.turns.length === 1 ? "exchange" : "exchanges"}`;
  if (view.turns.length === 0) {
    elements.history.append(
      element("p", "agentic-empty", "No messages in this session yet."),
    );
    return;
  }
  for (const turn of view.turns) {
    elements.history.append(renderSessionMessage(turn, "user"));
    elements.history.append(
      renderSessionMessage(
        turn,
        "assistant",
        liveActivityByTurn.get(turn.turnId),
      ),
    );
  }
}

function renderSessionMessage(
  turn: AgentSessionTurn,
  role: "user" | "assistant",
  liveActivity?: AgentSessionLiveActivity,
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
  const durableMessageId = isUser
    ? turn.submittedMessageId
    : turn.outputMessageId !== null && hasDurableAssistantContent
      ? turn.outputMessageId
      : undefined;
  if (durableMessageId !== undefined) {
    card.dataset.spatialId = durableMessageId;
    card.dataset.spatialTurnId = turn.turnId;
    card.dataset.spatialTitle = isUser ? "You" : "Assistant";
    card.dataset.spatialType = "conversation.message";
    card.dataset.spatialRole = role;
    card.dataset.spatialCreatedAt = isUser ? turn.createdAt : turn.updatedAt;
    card.dataset.spatialSummary = boundedSpatialText(
      blocks.join("\n") || fallback,
    );
  }
  card.tabIndex = -1;
  card.setAttribute("aria-label", isUser ? "You" : "Assistant");
  const content = element("div", "agentic-session-message__content");
  if (!isUser) {
    const state = element(
      "p",
      `agentic-session-turn-state agentic-session-turn-state--${turn.state}`,
    );
    state.dataset.state = turn.state;
    state.setAttribute("aria-label", `Turn state: ${turn.state}`);
    state.append(
      element("span", "agentic-session-turn-state__label", "State"),
      element("strong", "agentic-session-turn-state__value", turn.state),
    );
    content.append(state);
  }
  if (!isUser && liveActivity !== undefined && liveActivity.items.length > 0) {
    content.append(
      renderLiveActivity(
        liveActivity.items,
        turnActive,
      ),
    );
  }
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
    output.setAttribute("aria-live", "polite");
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
    content.append(renderTurnAttachments(turn));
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
  items: readonly AgentSessionLiveActivityItem[],
  active: boolean,
): HTMLElement {
  const region = element(
    "section",
    `agentic-live-activity${active ? "" : " agentic-live-activity--settled"}`,
  );
  region.setAttribute("aria-label", "Agent activity");
  region.setAttribute("aria-live", "polite");
  const heading = element("div", "agentic-live-activity__heading");
  const pulse = element("span", "agentic-live-activity__pulse");
  pulse.setAttribute("aria-hidden", "true");
  heading.append(pulse, element("span", "", "Activity"));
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
  region.append(heading, list);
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

function renderTurnAttachments(turn: AgentSessionTurn): HTMLElement {
  const list = element("ul", "agentic-turn-attachments");
  list.setAttribute("aria-label", "Files attached to this message");
  for (const attachment of turn.attachments) {
    const item = element("li", "agentic-turn-attachment");
    item.title = `${attachment.displayName} · ${attachment.mediaType} · ${humanFileSize(attachment.contentSizeBytes)}`;
    item.append(
      element("span", "agentic-turn-attachment__icon", "FILE"),
      element("span", "agentic-turn-attachment__name", attachment.displayName),
      element(
        "span",
        "agentic-turn-attachment__size",
        humanFileSize(attachment.contentSizeBytes),
      ),
    );
    list.append(item);
  }
  return list;
}

function humanFileSize(size: number): string {
  if (size < 1_024) return `${size} ${size === 1 ? "byte" : "bytes"}`;
  if (size < 1_024 * 1_024) return `${(size / 1_024).toFixed(1)} KiB`;
  return `${(size / (1_024 * 1_024)).toFixed(1)} MiB`;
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
  button.title = label;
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
  if (turn.state === "failed" && turn.providerFailureCode !== null) {
    return PROVIDER_FAILURE_MESSAGES[turn.providerFailureCode];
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
  state: "working" | "error",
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
  state: "working" | "error",
  announcement: "live" | "historical" = "live",
): HTMLElement {
  const notice = element("div", `agentic-notice agentic-notice--${state}`);
  const icon = element(
    "span",
    "agentic-notice__icon",
    state === "error" ? "!" : "i",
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
  return "The Core projection is unavailable or invalid.";
}

export function commandError(error: unknown): string {
  if (error instanceof ApiClientError && error.status === 401) {
    return "Command authority was invalidated before a usable response. Relaunch from Core.";
  }
  if (error instanceof ApiClientError && error.status !== undefined) {
    return `Core rejected the command before a usable result (HTTP ${error.status}).`;
  }
  return "Core rejected the command before dispatch.";
}

export function mutationOutcomeMayBeUnknown(error: unknown): boolean {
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
  const recentDurableMessages = Array.from(elements.history.children)
    .flatMap((child) => {
      if (!(child instanceof HTMLElement)) return [];
      const item = spatialItemFromHistoryElement(child);
      return item === undefined ? [] : [item];
    })
    .slice(-MAX_SPATIAL_HISTORY_ITEMS);
  items.push(...recentDurableMessages);
  return items;
}

function spatialItemFromHistoryElement(
  child: HTMLElement,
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
    element: child,
  };
}

function boundedSpatialText(value: string): string {
  const normalized = value.replace(/\s+/g, " ").trim();
  return normalized.length <= 280
    ? normalized
    : `${normalized.slice(0, 277)}…`;
}
