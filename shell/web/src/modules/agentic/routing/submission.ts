import type { RoutingConversationOperations, RoutingSubmission } from "../../../contracts/routing/routingRuns";
import type { RunRequestControlsSource } from "../../../contracts/agents/runRequestControls";
import { FUNCTION_TOOL_FAMILY } from "../../../contracts/functionTools/functionTools";
import type { ArtifactCompositionController } from "../artifacts/composition/composition";
import type { FunctionToolRunControls } from "../functionTools/functionToolControls";
import type { BoundedRequest } from "../lifecycle/requests";
import type { SessionController } from "../sessions/session";
import { isTerminalSessionTurn } from "../sessions/snapshot";
import type { WorkspaceElements } from "../workspace/view";
import { commandError, mutationOutcomeMayBeUnknown, mutationAcceptanceWasConfirmed, renderNotice } from "../workspace/feedback";
import { setRunActionLabel, waitForRunControls } from "../turns/submission";
import { routerFailureFeedback } from "./failureFeedback";
import type { RoutingProfileSelection } from "./profiles";

const MAX_FAILED_RECEIPT_CHECKS = 3;

/** A route is submitted once. Polls only inspect the retained original receipt. */
export class RoutingTurnController {
  #sending = false;
  #pending = false;
  #submissionUnconfirmed = false;
  #terminalUnknown = false;
  #failedReceiptChecks = 0;
  #checking: BoundedRequest | undefined;
  #receipt: RoutingSubmission | undefined;
  #recovering: Promise<void> | undefined;
  #cancelStarted = false;
  #disposed = false;
  #submittedDraft: { text: string; attachments: string } | undefined;
  constructor(private readonly options: {
    operations: RoutingConversationOperations | undefined;
    profiles: RoutingProfileSelection;
    runControls: RunRequestControlsSource | undefined;
    onOpenRunControls: (() => void) | undefined;
    sessionId: string;
    session: SessionController;
    artifacts: ArtifactCompositionController;
    functionToolRun: FunctionToolRunControls | undefined;
    getElements: () => WorkspaceElements | undefined;
    request: (milliseconds: number) => BoundedRequest;
    onChange: () => void;
    onFollow: () => void;
    onDraftAccepted: () => void;
  }) {}
  get running(): boolean { return this.#sending; }
  get pending(): boolean { return this.#pending; }
  get checkingReceipt(): boolean {
    return this.#pending && !this.#terminalUnknown && this.#failedReceiptChecks < MAX_FAILED_RECEIPT_CHECKS;
  }
  get terminalUnknown(): boolean { return this.#pending && this.#terminalUnknown; }
  get canCancel(): boolean {
    return this.#checking !== undefined || (!this.#cancelStarted && this.#receipt !== undefined &&
      ["reserved", "classifying", "selected", "dispatching"].includes(this.#receipt.state));
  }
  get checkingControls(): boolean { return this.#checking !== undefined; }
  abortControlsCheck(): void { this.#checking?.abort(); }
  dispose(): void { this.#disposed = true; this.#checking?.abort(); }

  async submit(): Promise<void> {
    const { operations, profiles, runControls, session, artifacts } = this.options;
    const profile = profiles.selected;
    const elements = this.options.getElements();
    if (!operations || !profile || !profiles.canSubmit || !elements || this.#disposed || this.#sending || this.#pending ||
      artifacts.importing || !session.selected || session.selected.summary.activeTurnId !== null) return;
    if (!runControls) {
      renderNotice(elements.result, "Run controls are unavailable. Open Run controls and reload them before sending.", "warning");
      if (this.options.onOpenRunControls) {
        const open = document.createElement("button"); open.type = "button";
        open.className = "br-button agentic-secondary-action"; open.textContent = "Open Run controls";
        open.addEventListener("click", this.options.onOpenRunControls); elements.result.append(open);
      }
      return;
    }
    const goal = elements.goal.value;
    const attachments = artifacts.submissionAttachments();
    if (!goal.trim()) return;
    this.#sending = true;
    this.#receipt = undefined;
    this.#failedReceiptChecks = 0;
    this.#submissionUnconfirmed = false;
    this.#terminalUnknown = false;
    this.#cancelStarted = false;
    const checking = this.#checking = this.options.request(8_000);
    this.options.onChange();
    setRunActionLabel(elements.run, "Checking controls…");
    let request: BoundedRequest | undefined;
    try {
      const snapshot = await waitForRunControls(runControls, checking.signal);
      if (this.#disposed || checking.signal.aborted || profiles.selected !== profile || !profiles.canSubmit ||
        session.selected?.summary.activeTurnId !== null || JSON.stringify(runControls.getSnapshot()) !== JSON.stringify(snapshot)) return;
      checking.finish(); this.#checking = undefined;
      request = this.options.request(15_000);
      this.#submittedDraft = { text: goal, attachments: JSON.stringify(attachments) };
      this.#pending = true;
      this.options.onFollow();
      this.renderNotice();
      const receipt = await operations.submit({ sessionId: this.options.sessionId,
        routerProfileId: profile.profileId, expectedRevision: profile.revision,
        goalTextBlocks: [goal], attachments,
        attachmentEgressConfirmed: attachments.length > 0,
        computerAllowance: snapshot.controls.computerAllowance,
        delegationLifetimeSeconds: snapshot.controls.delegationLifetimeSeconds,
        ...(snapshot.controls.responseOperators !== null ? { responseOperators: snapshot.controls.responseOperators } : {}),
        signal: request.signal });
      if (!this.#disposed) this.accept(receipt);
    } catch (error) {
      if (this.#disposed) return;
      if (!request || !(mutationOutcomeMayBeUnknown(error) || mutationAcceptanceWasConfirmed(error))) {
        this.#pending = false;
        renderNotice(elements.result, checking.signal.aborted && !request
          ? "Controls check stopped. Your message has not been sent." : commandError(error), "warning");
      } else {
        this.#submissionUnconfirmed = true;
        this.renderNotice();
      }
    } finally {
      checking.finish(); request?.finish(); this.#checking = undefined; this.#sending = false;
      if (!this.#disposed) {
        setRunActionLabel(elements.run, this.#pending ? "Waiting for routing confirmation" : "Send");
        this.options.onChange();
        if (this.checkingReceipt) session.scheduleSessionPoll(1_500);
      }
    }
  }

  async recover(manual = false): Promise<void> {
    if (!this.#pending || this.#terminalUnknown || (!manual && !this.checkingReceipt) ||
      this.#sending || this.#disposed || !this.options.operations) return;
    if (this.#recovering) return this.#recovering;
    const request = this.options.request(8_000);
    this.#recovering = (async () => {
      try {
        const receipt = await this.options.operations!.recover({ sessionId: this.options.sessionId, signal: request.signal });
        if (this.#disposed) return;
        if (receipt) this.accept(receipt);
        else this.#failedReceiptChecks++;
      } catch {
        this.#failedReceiptChecks++;
      } finally {
        request.finish(); this.#recovering = undefined;
        if (!this.#disposed) {
          this.renderNotice();
          if (this.checkingReceipt) this.options.session.scheduleSessionPoll(3_000);
          this.options.onChange();
        }
      }
    })();
    return this.#recovering;
  }

  async cancel(): Promise<void> {
    if (this.#checking) { this.#checking.abort(); return; }
    const receipt = this.#receipt;
    if (!receipt || !this.canCancel || !this.options.operations || this.#disposed) return;
    this.#cancelStarted = true;
    this.options.onChange();
    const request = this.options.request(15_000);
    try {
      const result = await this.options.operations.cancel({ sessionId: this.options.sessionId, attemptId: receipt.attemptId, signal: request.signal });
      if (!this.#disposed) this.accept(result);
    } catch { if (!this.#disposed) this.renderNotice(); }
    finally { request.finish(); if (!this.#disposed) { this.options.onChange(); if (this.checkingReceipt) this.options.session.scheduleSessionPoll(1_500); } }
  }

  renderNotice(): void {
    const elements = this.options.getElements();
    if (!elements || !this.#pending || this.#disposed) return;
    if (this.#terminalUnknown) {
      if (elements.result.dataset.routingUnknownAttempt !== this.#receipt!.attemptId || !elements.result.querySelector("[data-routing-unknown-ack]")) {
        renderNotice(elements.result, this.#receipt!.reasonCode === "routing_catalog_outcome_unknown"
          ? "The tool refresh could not be confirmed. Your message has not been sent to the selected profile. Review the connection’s Tools setup before sending again. The refresh will not be repeated automatically."
          : "The routing outcome could not be confirmed. A turn may have started. Check this conversation before sending again. The original request will not be repeated.", "warning");
        elements.result.dataset.routingUnknownAttempt = this.#receipt!.attemptId;
        const acknowledge = document.createElement("button"); acknowledge.type = "button";
        acknowledge.className = "br-button agentic-secondary-action";
        acknowledge.textContent = "Keep draft and stop checking";
        acknowledge.dataset.routingUnknownAck = "";
        const receipt = this.#receipt!;
        acknowledge.addEventListener("click", async () => {
          if (this.#disposed || !this.#terminalUnknown || this.#receipt !== receipt) return;
          acknowledge.disabled = true;
          try { await this.options.operations!.acknowledgeUnknown({ sessionId: this.options.sessionId, attemptId: receipt.attemptId }); }
          catch { if (!this.#disposed) acknowledge.disabled = false; return; }
          if (this.#disposed || this.#receipt !== receipt) return;
          // This dismisses only the local wait. Canonical uncertainty remains,
          // and a later explicit Send is a new command with a new identity.
          this.#pending = false;
          acknowledge.disabled = true; acknowledge.textContent = "Stopped checking";
          setRunActionLabel(elements.run, "Send"); this.options.onChange();
        });
        elements.result.append(this.profileReviewButton(), acknowledge);
      }
      return;
    }
    delete elements.result.dataset.routingUnknownAttempt;
    if (!this.checkingReceipt) {
      if (!elements.result.querySelector("[data-routing-recheck]")) {
        renderNotice(elements.result, "Branespace couldn’t confirm whether this message started a turn. Your draft is still here. Check again, or open a new conversation to continue.", "warning");
        const check = document.createElement("button");
        check.type = "button";
        check.className = "br-button agentic-secondary-action";
        check.textContent = "Check again";
        check.dataset.routingRecheck = "";
        check.addEventListener("click", async () => {
          check.disabled = true;
          try { await this.recover(true); }
          finally { check.disabled = false; }
        });
        elements.result.append(check);
      }
      return;
    }
    const uncertain = this.#submissionUnconfirmed;
    renderNotice(elements.result, uncertain
      ? "Routing outcome is not confirmed. Checking the original request; your message will not be sent again."
      : this.#cancelStarted ? "Stop requested. Checking the original routing attempt."
        : this.contextStatus(), uncertain ? "warning" : "working");
  }

  private contextStatus(): string {
    switch (this.#receipt?.contextCompaction?.progress.phase) {
      case "measuring": return "Measuring context for the routing model…";
      case "compacting": return "Compacting context for the routing model…";
      case "selecting": return "Selecting recent context for the routing model…";
      default: return "Choosing a destination Profile…";
    }
  }

  private accept(receipt: RoutingSubmission): void {
    this.#receipt = receipt;
    this.#failedReceiptChecks = 0;
    this.#submissionUnconfirmed = false;
    this.#terminalUnknown = receipt.state === "outcome_unknown";
    if (receipt.state === "submitted" && receipt.submission && this.options.session.selected) {
      this.#pending = false;
      const turn = receipt.submission.turn;
      const view = this.options.session.acceptTurn(this.options.session.selected, turn);
      if (receipt.selectedTarget?.family === FUNCTION_TOOL_FAMILY && !isTerminalSessionTurn(turn))
        this.options.functionToolRun?.start(turn.turnId);
      const elements = this.options.getElements();
      // Queue-enabled composers can already contain a follow-up when this
      // original receipt arrives. Only retire the draft actually submitted.
      if (elements) {
        if (elements.goal.value === this.#submittedDraft?.text &&
          JSON.stringify(this.options.artifacts.submissionAttachments()) === this.#submittedDraft.attachments) {
          elements.goal.value = "";
          this.options.artifacts.clearComposedAttachments();
          this.options.onDraftAccepted();
        }
        elements.result.replaceChildren(); setRunActionLabel(elements.run, "Send");
      }
      this.#submittedDraft = undefined;
      this.options.artifacts.syncDefaultArtifactContext(view);
      this.options.session.applySessionView(view);
      this.options.session.startSessionStream();
    } else if (receipt.state === "failed" || receipt.state === "cancelled") {
      this.#pending = false;
      const elements = this.options.getElements();
      const preparationFailure = destinationPreparationFailure(receipt);
      const routingFailure = receipt.state === "failed" ? routerFailureFeedback(receipt.reasonCode) : undefined;
      if (elements) {
        setRunActionLabel(elements.run, "Send");
        const message = preparationFailure ?? (routingFailure ? `${routingFailure.explanation} Your draft is preserved.`
          : receipt.state === "cancelled" ? "Routing stopped. Your draft is preserved."
          : receipt.reasonCode === "routing_classifier_max_output_tokens"
            ? "The routing model reached its output limit before choosing a destination. Your draft is preserved."
          : "Routing did not start a turn. Review the routing Profile and its destinations before sending again.");
        renderNotice(elements.result, message, "warning");
        if (preparationFailure) {
          if (receipt.reasonCode === "routing_target_files_unsupported" && this.options.artifacts.submissionAttachmentCount() > 0) {
            const exclude = document.createElement("button");
            exclude.type = "button"; exclude.className = "br-button agentic-secondary-action";
            exclude.textContent = "Exclude files from next prompt";
            exclude.addEventListener("click", () => {
              if (!this.#disposed && this.options.artifacts.excludeFilesFromNextPrompt()) exclude.remove();
            });
            elements.result.append(exclude);
          }
          elements.result.append(this.profileReviewButton());
        }
      }
    } else { this.#pending = true; this.renderNotice(); }
    this.options.onChange();
  }

  private profileReviewButton(): HTMLButtonElement {
    const review = document.createElement("button"); review.type = "button";
    review.className = "br-button agentic-secondary-action"; review.textContent = "Review routing Profile";
    review.addEventListener("click", () => { if (!this.#disposed) void this.options.profiles.openDetails(); });
    return review;
  }
}

/** These closed reasons prove ordinary destination submission was not entered. */
function destinationPreparationFailure(receipt: RoutingSubmission): string | undefined {
  if (receipt.state === "cancelled" && receipt.reasonCode === "routing_catalog_cancelled")
    return "Tool preparation stopped. Your message has not been sent to the selected profile. Your draft is preserved.";
  if (receipt.state !== "failed") return undefined;
  switch (receipt.reasonCode) {
    case "routing_target_files_unsupported":
      return "This prompt includes files and the selected profile accepts text only. Exclude the files or choose a profile that accepts them. Your draft is preserved.";
    case "routing_target_file_required":
      return "The selected profile requires a file. Attach one or choose a profile that accepts text alone. Your draft is preserved.";
    case "routing_target_authorization_required":
      return "The selected profile needs permission for this message’s model, conversation context or tools. Your message has not been sent to the selected profile. Your draft is preserved. Open the routing profile and review that destination’s permissions before sending again.";
    case "routing_target_authorization_unavailable":
      return "The selected profile’s permissions could not be checked. Your message has not been sent to the selected profile. Your draft is preserved. Refresh the destination’s permission review before sending again.";
    case "routing_catalog_authorization_required":
      return "The selected profile needs permission to refresh its tools. Your message has not been sent to the selected profile. Review the connection’s Tools setup before continuing.";
    case "routing_catalog_tools_changed":
      return "The selected profile’s tools changed. Your message has not been sent to the selected profile. Review and save that destination profile, then review its permissions.";
    case "routing_catalog_unavailable":
      return "The selected profile’s tools could not be prepared. Your message has not been sent to the selected profile. Review the connection’s Tools setup before trying again.";
    case "routing_catalog_preparation_expired":
      return "The tool check did not finish within its time limit. Your message has not been sent to the selected profile. Review the connection’s Tools setup before trying again.";
    default:
      return undefined;
  }
}
