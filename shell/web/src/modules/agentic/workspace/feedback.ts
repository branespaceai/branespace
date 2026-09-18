import { ApiClientError } from "../../../bridge/transport/apiClient";
import { SequentialPresetCompatibilityError } from "../../../bridge/onboarding/onboardingClient";
import { feedbackNotice } from "../../../host/ui/feedbackNotice";
import { clearNode, element } from "./view";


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
  }
  clearNode(target);
  target.append(feedbackNotice(message, state));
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
