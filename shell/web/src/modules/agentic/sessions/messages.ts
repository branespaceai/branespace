import { TEXT_FUNCTION_TOOLS } from "../../../contracts/functionTools/functionTools";
import { createBraneMarkElement } from "@brane-uikit";
import type { AgentSessionLiveActivity, AgentSessionLiveActivityItem, AgentSessionOutputArtifact, AgentSessionTurn, ProviderFailureCode, ImportedLocalArtifact } from "../../../contracts/agents/agentic";
import { setUiTooltip } from "../../../host/ui/tooltipOverlay";
import { feedbackNotice } from "../../../host/ui/feedbackNotice";
import { element } from "../workspace/view";
import { renderRichMarkdown } from "../workspace/markdown";
import { artifactPreviewKind, attachmentTypeLabel, humanFileSize } from "../artifacts/composition/attachments";
import type { AgentSessionActivityDisclosureState } from "./presentation";
import type { FunctionToolActivityElements } from "../functionTools/functionToolReceipts";
import { failedNativeTools, toolNames } from "../profiles/nativeToolRecovery";
import { turnInterruption, canReuseStoppedPrompt, outcomeClass } from "../workspace/feedback";
import { spatialMessageSummary } from "../semantic/projection/items";


const PROVIDER_FAILURE_MESSAGES: Readonly<Record<ProviderFailureCode, string>> = {
  authentication_failed:
    "The model provider rejected this request's credential. Review the provider in System → Modules.",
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
const FUNCTION_TOOL_INITIAL_UNAVAILABLE_MESSAGE =
  "Core couldn’t start the Agent, and the cause has not been established. Review the profile used by this attempt. Opening it does not send your message again.";
const FUNCTION_TOOL_CONTEXT_PERMISSION_REQUIRED_MESSAGE =
  "This earlier attempt did not start because it needed model or conversation-context permission. After allowing access for this profile, send your message again to start a new attempt. This notice remains a record of the earlier failure.";
const FUNCTION_TOOL_CONTEXT_STORAGE_BUSY_MESSAGE =
  "The Agent could not start because local storage was busy. Your message was saved. Send it again when you’re ready.";
const FUNCTION_TOOL_INITIAL_STORAGE_CHECK_FAILED_MESSAGE =
  "Core stopped this attempt because an internal startup storage check failed. No Agent Run was created. Your message remains saved; it was not retried.";
const MEMORY_ACTIVE_GENERATION_VECTOR_SPACE_MISMATCH_MESSAGE =
  "This turn stopped because its Memory index could not be matched to the selected embedding model. Core did not invoke the model or tools. Your conversations and learned memories are preserved. Open System → Settings → Profiles → Memory collections, select this profile's collection, and check whether a rebuild is needed. Retry your message when the collection is ready.";

export function renderSessionMessage(
  turn: AgentSessionTurn,
  role: "user" | "assistant",
  liveActivity?: AgentSessionLiveActivity,
  includedArtifactVersionIds: ReadonlySet<string> = new Set(),
  excludedArtifactVersionIds: ReadonlySet<string> = new Set(),
  eligibleArtifactVersionIds: ReadonlySet<string> = new Set(),
  activityDisclosure?: AgentSessionActivityDisclosureState,
  onActivityDisclosureToggle?: (turnId: string, open: boolean) => void,
  toolActivity?: FunctionToolActivityElements,
  canEditFileInput = false,
): HTMLElement {
  const isUser = role === "user";
  const card = element(
    "article",
    `br-chat-message agentic-session-message agentic-session-message--${role}`,
  );
  const blocks = isUser ? turn.submittedTextBlocks : turn.outputTextBlocks;
  const turnActive =
    turn.state === "queued" ||
    turn.state === "running" ||
    turn.state === "cancellation_requested";
  const liveOutput =
    !isUser && blocks.length === 0 && turnActive && turn.state !== "cancellation_requested"
      ? liveActivity?.outputText ?? "" : "";
  const fallback = isUser
    ? turn.submittedContentError ?? "Submitted content is unavailable."
    : assistantFallback(turn, toolActivity);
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
  card.dataset.role = role;
  card.dataset.turnId = turn.turnId;
  card.tabIndex = -1;
  card.setAttribute("aria-label", isUser ? "You" : "Assistant");
  const content = element("div", "br-chat-message__bubble agentic-session-message__content");
  if (!isUser) {
    const activity = renderLiveActivity(
      turn,
      liveActivity?.items ?? [],
      turnActive,
      activityDisclosure?.open ?? turnActive,
      onActivityDisclosureToggle,
      toolActivity,
    );
    if (canEditFileInput && turn.state === "completed" && turn.executionProfile === TEXT_FUNCTION_TOOLS) {
      const setup = document.createElement("button");
      setup.type = "button";
      setup.className = "br-button agentic-secondary-action";
      setup.textContent = "Set up file inspection";
      setup.dataset.messageAction = "setup-file-input";
      setup.dataset.messageRole = "assistant";
      setup.dataset.turnId = turn.turnId;
      const hint = "Save this profile with Text and files to let the agent inspect a file you choose.";
      setup.setAttribute("aria-description", hint);
      const group = element("div", "agentic-session-activity__file-setup");
      group.append(element("p", "", hint), setup);
      activity.append(group);
    }
    content.append(activity);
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
    const output = element("div", "agentic-session-live-output",
      typeof liveOutput === "string" ? liveOutput : liveOutput.join("\n\n"));
    content.append(output);
    if (typeof liveOutput !== "string") {
      content.append(element("small", "agentic-session-turn-status", "Finishing…"));
    }
  } else if (!isUser && turnActive && (liveActivity?.items.length ?? 0) > 0) {
    // The safe activity timeline already communicates progress; avoid a
    // second generic "Working" row beneath it.
  } else if (
    !isUser &&
    (turn.state === "failed" || turn.state === "outcome_unknown")
  ) {
    const interruption = turn.state === "failed" && turnInterruption(turn.reasonCode);
    const notice = feedbackNotice(fallback, interruption ? "warning" : "error", "historical");
    if (turn.reasonCode === "function_tool_run_failed") {
      notice.querySelector(".agentic-notice__message")?.setAttribute("data-tool-failure-message", "");
    }
    if (turn.state === "failed" && (turn.reasonCode === "function_tool_initial_unavailable" ||
        turn.reasonCode === "function_tool_context_permission_required")) {
      const review = document.createElement("button");
      review.type = "button";
      review.className = "br-button agentic-secondary-action";
      review.textContent = turn.reasonCode === "function_tool_context_permission_required"
        ? "Review permissions" : "Review profile";
      review.dataset.messageAction = "review-profile";
      review.dataset.messageRole = "assistant";
      review.dataset.turnId = turn.turnId;
      setUiTooltip(review, "Open the profile used by this attempt without sending the message again");
      notice.querySelector(".agentic-notice__message")!.append(" ", review);
    }
    content.append(notice);
    if (canReuseStoppedPrompt(turn)) {
      const reuse = document.createElement("button");
      reuse.type = "button";
      reuse.className = "br-button agentic-secondary-action";
      reuse.dataset.messageAction = "reuse-prompt";
      reuse.dataset.messageRole = "assistant";
      reuse.dataset.turnId = turn.turnId;
      reuse.textContent = turn.attachments.length ? "Copy prompt text to composer" : "Use prompt again";
      const status = element("span", "agentic-session-turn-status", "");
      status.setAttribute("role", "status");
      const actions = element("div", "agentic-prompt-recovery");
      actions.append(reuse, status);
      content.append(actions);
    }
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
  if (!isUser && (turn.acquiredArtifacts?.length ?? 0) > 0) {
    content.append(renderOutputArtifacts(
      turn.acquiredArtifacts!, includedArtifactVersionIds,
      new Set([...excludedArtifactVersionIds, ...turn.acquiredArtifacts!.map(item => item.versionId)]),
      eligibleArtifactVersionIds, "acquired",
    ));
  }
  if (!isUser && turn.acquiredArtifactsError) content.append(feedbackNotice(turn.acquiredArtifactsError, "error", "historical"));
  if (!isUser && turn.outputArtifactsError !== null) {
    content.append(
      feedbackNotice(turn.outputArtifactsError, "error", "historical"),
    );
  }
  const body = element("div", "br-chat-message__body");
  if (!isUser) {
    const mark = element("span", "br-chat-message__mark");
    mark.setAttribute("aria-hidden", "true");
    mark.append(createBraneMarkElement());
    card.append(mark);
  }
  body.append(content);
  const footer = element("footer", "agentic-session-message__footer");
  const time = document.createElement("time");
  time.dateTime = isUser ? turn.createdAt : turn.terminalAt ?? turn.updatedAt;
  time.textContent = formatMessageTime(time.dateTime);
  const actions = element("div", "br-chat-message__actions agentic-session-message__actions");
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
  const model = element("span", "agentic-session-message__model", turn.selection.modelId);
  setUiTooltip(model, `Profile: ${turn.selection.presetDisplayName}\nModel: ${turn.selection.modelId}`);
  setUiTooltip(time, new Date(time.dateTime).toLocaleString());
  footer.append(model, time, actions);
  body.append(footer);
  card.append(body);
  return card;
}

function renderLiveActivity(
  turn: AgentSessionTurn,
  items: readonly AgentSessionLiveActivityItem[],
  active: boolean,
  open: boolean,
  onToggle?: (turnId: string, open: boolean) => void,
  toolActivity?: FunctionToolActivityElements,
): HTMLDetailsElement {
  const region = element(
    "details",
    `agentic-live-activity${active ? "" : " agentic-live-activity--settled"}`,
  );
  region.open = open;
  region.dataset.turnId = turn.turnId;
  region.setAttribute("aria-label", "Agent activity");
  const summary = element("summary", "agentic-live-activity__summary");
  const heading = element("span", "agentic-live-activity__heading");
  const pulse = element("span", "agentic-live-activity__pulse");
  pulse.setAttribute("aria-hidden", "true");
  const turnState = element("span", `agentic-session-turn-state agentic-session-turn-state--${turn.state} agentic-session-turn-state--summary`);
  turnState.dataset.state = turn.state;
  const duration = turnDuration(turn);
  const stateLabels = {
    queued: "Queued", running: "Working…", cancellation_requested: "Stopping…",
    cancelled: "Stopped", failed: turnInterruption(turn.reasonCode)?.label ?? "Failed", outcome_unknown: "Outcome unknown",
    completed: duration === undefined ? "View activity" : `Worked for ${duration}`,
  };
  turnState.append(element("span", "agentic-session-turn-state__value", stateLabels[turn.state]));
  const itemCount = element(
    "span",
    "agentic-live-activity__count",
    `${items.length} ${items.length === 1 ? "update" : "updates"}`,
  );
  if (active) heading.append(pulse);
  heading.append(turnState);
  const usage = turn.tokenUsage;
  let usageDetail: string | undefined;
  if (usage !== undefined && (usage !== null || !active)) {
    const number = (value: number) => value.toLocaleString();
    const count = (value: number | null) => value === null ? "unreported" : number(value);
    const partial = usage !== null && usage.unreportedCalls > 0;
    usageDetail = usage === null ? "Token usage could not be read."
      : `Input: ${count(usage.inputTokens)}. Output: ${count(usage.outputTokens)}. ` +
        `${number(usage.modelCalls)} model ${usage.modelCalls === 1 ? "call" : "calls"} in this job. ` +
        (partial ? `${number(usage.unreportedCalls)} ${usage.unreportedCalls === 1 ? "call has" : "calls have"} missing counts; the total includes only reported tokens.`
          : usage.modelCalls === 0 ? "No model usage was reported." : "All model calls reported input and output tokens.");
    if (usage?.totalTokens != null) {
      const label = `${number(usage.totalTokens)}${partial ? "+" : ""} tokens${active ? " so far" : ""}`;
      const tokens = element("span", "agentic-live-activity__tokens", label);
      setUiTooltip(tokens, usageDetail);
      heading.append(tokens);
    }
  }
  if (active && items.length > 0) heading.append(itemCount);
  if (toolActivity !== undefined) {
    heading.append(toolActivity.summary);
    if (turn.state === "outcome_unknown" && turn.reasonCode === "function_tool_run_outcome_unknown") {
      heading.append(element("span", "agentic-live-activity__review", "Review tool activity"));
    }
  }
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
    const timestamp = element("time", "agentic-session-activity__time", formatMessageTime(item.timestamp));
    timestamp.dateTime = item.timestamp;
    setUiTooltip(timestamp, new Date(item.timestamp).toLocaleString());
    body.append(
      timestamp,
      element("span", "agentic-session-activity__label", liveActivityLabel(item)),
      element("span", "agentic-session-activity__text", item.text),
    );
    row.append(icon, body);
    list.append(row);
  }
  region.append(summary);
  if (usageDetail !== undefined) {
    region.append(element("p", "agentic-session-activity__usage", usageDetail));
  }
  if (toolActivity !== undefined) region.append(toolActivity.root);
  if (items.length === 0 && toolActivity === undefined) {
    region.append(element("p", "agentic-session-activity__empty", active
      ? "Waiting for activity…" : "No detailed activity is available for this turn."));
  } else if (items.length > 0) {
    if (toolActivity !== undefined) region.append(element("h4", "agentic-session-activity__heading", "Activity timeline"));
    region.append(list);
  }
  if (!active) {
    const timing = element("p", "agentic-session-activity__timing");
    for (const [label, value] of [["Started", turn.startedAt], ["Finished", turn.terminalAt]] as const) {
      if (value === null || !Number.isFinite(Date.parse(value))) continue;
      const time = element("time", "", `${label} ${new Date(value).toLocaleString()}`);
      time.dateTime = value;
      timing.append(time);
    }
    if (timing.childElementCount > 0) region.append(timing);
  }
  if (onToggle !== undefined) {
    region.addEventListener("toggle", () => onToggle(turn.turnId, region.open));
  }
  return region;
}

function liveActivityLabel(item: AgentSessionLiveActivityItem): string {
  if (item.kind === "context_compaction") return "Context compaction";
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
  provenance: "created" | "acquired" = "created",
): HTMLElement {
  const region = element("section", "agentic-output-artifacts");
  if (provenance === "acquired") region.classList.add("agentic-acquired-artifacts");
  region.setAttribute("aria-label", provenance === "acquired" ? "Files acquired during this run" : "Files created by the agent");
  region.append(element("h4", "agentic-output-artifacts__heading", provenance === "acquired" ? "Files acquired during this run" : "Files created"));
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
    `br-button ${className} agentic-artifact-preview agentic-artifact-preview--${previewKind === "image" ? "image" : "file"}`;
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
  button.className = "br-button agentic-output-artifact__action";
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
    "br-button agentic-output-artifact__action agentic-artifact-context-action";
  button.dataset.artifactContextAction = included ? "exclude" : "include";
  button.dataset.turnId = turnId;
  button.dataset.artifactVersionId = artifact.versionId;
  button.setAttribute("aria-pressed", String(included));
  button.setAttribute("aria-label", `${label}: ${artifact.displayName}`);
  setUiTooltip(
    button,
    included
      ? "Don’t use this exact file version in the next prompt. It remains stored in this conversation."
      : "Use this exact file version in the next prompt.",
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
  button.className = "br-chat-action agentic-message-action";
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

/** Execution time excludes queueing; missing or invalid timestamps are not estimates. */
function turnDuration(turn: AgentSessionTurn): string | undefined {
  if (!turn.startedAt || !turn.terminalAt) return undefined;
  const milliseconds = Date.parse(turn.terminalAt) - Date.parse(turn.startedAt);
  if (!Number.isFinite(milliseconds) || milliseconds < 0) return undefined;
  if (milliseconds < 1000) return "<1s";
  const seconds = Math.floor(milliseconds / 1000);
  const hours = Math.floor(seconds / 3600);
  const minutes = Math.floor((seconds % 3600) / 60);
  return [hours > 0 ? `${hours}h` : "", minutes > 0 ? `${minutes}m` : "",
    seconds % 60 > 0 ? `${seconds % 60}s` : ""].filter(Boolean).join(" ");
}

function formatMessageTime(timestamp: string): string {
  const value = new Date(timestamp);
  if (Number.isNaN(value.getTime())) return timestamp;
  return new Intl.DateTimeFormat(undefined, {
    hour: "numeric",
    minute: "2-digit",
  }).format(value);
}

export function updateToolFailureMessage(turn: AgentSessionTurn, activity: FunctionToolActivityElements): void {
  const card = activity.root.closest<HTMLElement>(".agentic-session-message--assistant");
  if (card?.dataset.turnId !== turn.turnId) return;
  const message = card.querySelector("[data-tool-failure-message]");
  if (message) message.textContent = assistantFallback(turn, activity);
}

function assistantFallback(turn: AgentSessionTurn, activity?: FunctionToolActivityElements): string {
  if (turn.state === "outcome_unknown") {
    if (turn.reasonCode === "function_tool_turn_publication_unknown") {
      return "Branespace couldn’t confirm that the final answer was saved. Check the conversation before sending the request again.";
    }
    if (turn.reasonCode === "function_tool_run_outcome_unknown" &&
        turn.reason === "The function-tool turn outcome could not be proven.") {
      return "Branespace couldn’t confirm how this request ended. Review tool activity before sending it again.";
    }
  }
  const failedTools = failedNativeTools(turn, activity?.failedNativeTools);
  const interruption = turn.state === "failed" && turnInterruption(turn.reasonCode);
  if (interruption) return interruption.explanation;
  if (turn.state === "failed" && turn.reasonCode === "function_tool_run_failed" && turn.providerFailureCode !== null) {
    const history = activity?.approvalExpiry ? ` ${activity.approvalExpiry}` : "";
    return `${providerFailureMessage(turn)}${history} Check tool activity before repeating any steps.`;
  }
  if (failedTools.length) {
    return `“${turn.selection.presetDisplayName}” couldn’t complete ${toolNames(failedTools)} on this attempt.`;
  }
  if (turn.state === "failed" && turn.reasonCode === "conversation_context_unavailable") {
    return "This attempt stopped before the agent ran because its conversation context could not be prepared. " +
      "Check the profile’s permissions and local context availability before submitting again. " +
      "This notice records the earlier attempt; granting permission does not rerun it.";
  }
  if (turn.state === "failed" && turn.reasonCode === "function_tool_initial_unavailable") {
    return FUNCTION_TOOL_INITIAL_UNAVAILABLE_MESSAGE;
  }
  if (turn.state === "failed" && turn.reasonCode === "function_tool_context_permission_required") {
    return FUNCTION_TOOL_CONTEXT_PERMISSION_REQUIRED_MESSAGE;
  }
  if (turn.state === "failed" && turn.reasonCode === "function_tool_context_storage_busy") {
    return FUNCTION_TOOL_CONTEXT_STORAGE_BUSY_MESSAGE;
  }
  if (turn.state === "failed" && turn.reasonCode === "function_tool_initial_storage_check_failed") {
    return FUNCTION_TOOL_INITIAL_STORAGE_CHECK_FAILED_MESSAGE;
  }
  if (
    turn.state === "failed" &&
    turn.reasonCode === "memory_active_generation_vector_space_mismatch"
  ) {
    // The closed code is sufficient for recovery guidance. Never echo older
    // durable reasons that may be generic or contain internal diagnostics.
    return MEMORY_ACTIVE_GENERATION_VECTOR_SPACE_MISMATCH_MESSAGE;
  }
  const progress = turn.contextCompaction?.progress;
  const contextLimit = progress?.phase === "failed" && progress.reason === "protected_context_exceeds_budget"
    ? "The next model request exceeded this profile’s context limit. Check the activity for completed steps. " +
      "Use a larger context window if memory allows, or choose a lighter profile."
    : undefined;
  if (turn.state === "failed" && turn.reasonCode === "function_tool_run_failed" &&
      turn.reason === "The function-tool Run failed.") {
    // Receipts describe individual attempts, not the cause of the terminal failure.
    if (activity?.approvalExpiry && progress?.phase !== "failed") {
      return `This request stopped before it finished. ${activity.approvalExpiry} Review tool activity before asking for any unfinished work.`;
    }
    return contextLimit ?? "This request stopped before it finished. Check the activity for completed steps before trying again.";
  }
  if (turn.state === "failed" && turn.providerFailureCode !== null) {
    return providerFailureMessage(turn);
  }
  if (turn.state === "failed" && turn.reasonCode === "worker_failed") {
    return "The Agent stopped before it could finish. Review any available run steps for completed actions. " +
      "If the model couldn’t produce a valid next action, try a different model.";
  }
  if (turn.state === "failed" && turn.reasonCode === "model_inference_failed") {
    return contextLimit ?? "The model request failed. Review any available run steps and check that the selected model is available before trying again.";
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

export function sessionRunFacts(
  turn: AgentSessionTurn,
): readonly [string, string | null][] {
  return [
    ["Job", turn.jobId],
    ["Run", turn.runId],
    ["Move", turn.moveId],
    ["Agent invocation", turn.agentRunInvocationId],
  ];
}
