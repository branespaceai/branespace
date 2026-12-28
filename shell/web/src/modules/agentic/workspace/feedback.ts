import { ApiClientError } from "../../../bridge/transport/apiClient";
import { SequentialPresetCompatibilityError } from "../../../bridge/onboarding/onboardingClient";
import type { AgentSessionTurn } from "../../../contracts/agents/agentic";
import { feedbackNotice } from "../../../host/ui/feedbackNotice";
import { clearNode, element } from "./view";

export function turnInterruption(reason: string | null) {
  switch (reason) {
    case "function_tool_initial_catalog_expired":
      return { label: "Check tool list", explanation: "Core couldn’t verify that the tool list was up to date before the Agent could start. Check the connection’s tools before sending again." };
    case "function_tool_initial_authority_unconfirmed":
      return { label: "Access check failed", explanation: "The Agent did not start because Core could no longer verify the approved profile or its access. Review the profile’s tools and permissions before sending again." };
    case "function_tool_initial_storage_busy":
      return { label: "Storage busy", explanation: "Your prompt was saved. Local storage was busy before the Agent could start. You can submit the prompt again." };
    case "function_tool_initial_approval_expired":
      return { label: "Approval expired", explanation: "The approval expired before the request started. Send it again when you’re ready to approve." };
    case "computer_operation_approval_expired":
      return { label: "Approval expired", explanation: "The approval expired before this computer action started. That action did not run. Check the activity for earlier steps before trying again." };
    case "computer_operation_approval_denied":
      return { label: "Approval declined", explanation: "You declined this computer action. The action did not run. Earlier steps are in the activity." };
    case "computer_resource_unavailable":
      return { label: "Computer unavailable", explanation: "The selected computer was unavailable for the next action. That action did not start. Review the activity for earlier steps before trying again." };
    case "computer_shell_review_required":
      return { label: "Review Windows PowerShell", explanation: "The Agent’s computer needs a current PowerShell selection. Open System → Settings → Onboarding Wizard to review it." };
  }
}

export function approvalDeadline(expiresAt: string): string {
  const deadline = new Date(expiresAt);
  return Number.isNaN(deadline.getTime()) ? "" : ` Respond by ${deadline.toLocaleTimeString([], { hour: "numeric", minute: "2-digit", second: "2-digit" })}.`;
}

export function canReuseStoppedPrompt(turn: AgentSessionTurn): boolean {
  return turn.state === "failed" && !turn.submittedContentError && turn.submittedTextBlocks.some(text => text.trim()) &&
    (turnInterruption(turn.reasonCode) !== undefined ||
      turn.reasonCode === "function_tool_run_failed" || turn.reasonCode === "function_tool_initial_unavailable");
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

export function renderNotice(
  target: HTMLElement,
  message: string,
  state: "working" | "warning" | "error",
): void {
  const resultSection = target.closest<HTMLElement>(".agentic-result-card");
  if (resultSection !== null) {
    resultSection.hidden = false;
    resultSection.classList.add("agentic-result-card--notice");
    // A notice replaces this surface's result, including facts from an earlier
    // turn. Those identities do not describe the current notice or attempt.
    resultSection.querySelector(":scope > .agentic-facts")?.replaceChildren();
  }
  const existing = target.firstElementChild;
  if (target.children.length === 1 && existing?.classList.contains(`agentic-notice--${state}`) &&
    existing.querySelector(".agentic-notice__message")?.textContent === message) return;
  clearNode(target);
  target.append(feedbackNotice(message, state));
}

export function queryError(error: unknown): string {
  if (error instanceof ApiClientError && error.status === 401) {
    return "This browser needs to reconnect to Branespace. Reconnect, then try again.";
  }
  if ((error instanceof ApiClientError && error.kind === "aborted") ||
      (error instanceof DOMException && (error.name === "AbortError" || error.name === "TimeoutError"))) {
    return "The request took too long or was interrupted. Try again.";
  }
  if (
    error instanceof ApiClientError &&
    (error.kind === "network" ||
      error.status === 502 ||
      error.status === 503 ||
      error.status === 504)
  ) {
    return "Branespace is unavailable or restarting. Once it is running, try again.";
  }
  if (error instanceof SequentialPresetCompatibilityError) {
    return "This browser does not support the current run-profile format. Refresh the page; if this continues, update Branespace.";
  }
  return "This information could not be loaded. Try again.";
}

export function commandError(error: unknown): string {
  if (error instanceof ApiClientError && error.status === 401) {
    return "Command authority was invalidated before a usable response. Relaunch from Core.";
  }
  if (error instanceof ApiClientError && error.kind === "invalid_request") {
    if (error.detailCode === "workspace_review_cancelled") return "Sharing was cancelled. Your message is still a draft.";
    if (error.detailCode === "workspace_profile_unavailable") return "Choose a profile with tool support for this app, then send the draft again.";
    if (error.detailCode === "workspace_review_storage_unavailable") {
      return "Core could not confirm that your sharing decision was saved. Your message is still a draft. Send again to review sharing.";
    }
    if (error.detailCode === "workspace_review_unavailable") {
      return "The sharing review did not finish. Your message is still a draft. Send again to review sharing.";
    }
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

export function outcomeClass(state: string): string {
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
