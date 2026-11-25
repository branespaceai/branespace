import { ApprovalObservation, approvalDecisionSignal } from "./approvalObservation";
import { createComponent } from "solid-js";
import { render } from "solid-js/web";
import type { ComputerArtifactConsentReview, FunctionToolConversationOperations } from "../../../contracts/functionTools/functionToolRuns";
import { UiApprovalDetails, UiApprovalPanel } from "../../../host/ui/UiPrimitives";
import type { WorkspaceElements } from "../workspace/view";
import { approvalDeadline } from "../workspace/feedback";

/** Read consent and model disclosure are separate exact, one-use reviews. */
export class ComputerArtifactApprovalControls {
  readonly root = document.createElement("section");
  readonly #title = document.createElement("h3");
  readonly #copy = document.createElement("p");
  readonly #request = document.createElement("pre");
  readonly #fingerprint = document.createElement("p");
  readonly #details = document.createElement("div");
  readonly #disposeDetails: () => void;
  readonly #status = document.createElement("p");
  readonly #approve = document.createElement("button");
  readonly #deny = document.createElement("button");
  readonly #refresh = document.createElement("button");
  readonly #disposeAlert: () => void;
  #abort = new AbortController();
  readonly #observations = new ApprovalObservation();
  #turnId: string | undefined;
  #revision = 0;
  #review: ComputerArtifactConsentReview | undefined;
  #decidingId: string | undefined;
  #active = false;
  #disposed = false;
  #expiry: ReturnType<typeof setTimeout> | undefined;
  #task: Promise<void> | undefined;
  #resuming = false;
  #observationStopped = false;

  constructor(
    readonly operations: FunctionToolConversationOperations,
    readonly sessionId: string,
    readonly elements: WorkspaceElements,
    readonly attention: (pending: boolean) => void,
  ) {
    this.root.className = "agentic-operation-approval agentic-artifact-approval";
    this.root.hidden = true;
    this.root.tabIndex = -1;
    this.root.setAttribute("role", "region");
    this.root.setAttribute("aria-label", "Review file access");
    this.#title.className = "ui-alert__title";
    this.#copy.className = this.#fingerprint.className = "agentic-operation-approval__copy";
    this.#request.className = "agentic-operation-approval__command";
    this.#request.tabIndex = 0;
    this.#request.setAttribute("aria-label", "Complete file request from Core");
    this.#status.className = "agentic-operation-approval__status";
    this.#status.setAttribute("role", "status");
    const actions = document.createElement("div");
    actions.className = "agentic-operation-approval__actions";
    for (const [button, label] of [[this.#approve, "Allow once"], [this.#deny, "Deny"], [this.#refresh, "Refresh status"]] as const) {
      button.type = "button";
      button.textContent = label;
      button.className = "br-button ui-action";
      button.dataset.variant = "secondary";
      button.dataset.size = "small";
      actions.append(button);
    }
    this.#approve.classList.add("ui-action--primary");
    this.#approve.dataset.variant = "primary";
    this.#approve.addEventListener("click", () => void this.decide("approve"));
    this.#deny.addEventListener("click", () => void this.decide("deny"));
    this.#refresh.addEventListener("click", () => void this.refresh());
    this.#details.hidden = true;
    this.#disposeDetails = render(() => createComponent(UiApprovalDetails, { children: this.#fingerprint }), this.#details);
    this.#disposeAlert = render(() => createComponent(UiApprovalPanel, {
      heading: this.#title, description: this.#copy, actions,
      children: [this.#request, this.#details, this.#status],
    }), this.root);
    elements.operationApprovalDock.append(this.root);
  }

  setActive(active: boolean): void { this.#active = active; this.#observations.setActive(active); }

  start(turnId: string): void {
    if (this.#disposed || this.#turnId === turnId || !this.operations.observeComputerArtifact || !this.operations.decideComputerArtifact) return;
    this.stop();
    this.#turnId = turnId;
    this.#revision = 0;
    this.#abort = new AbortController();
    this.#observationStopped = false;
    this.#task = this.observe(this.#abort.signal);
  }

  stop(): Promise<void> | undefined {
    this.#abort.abort();
    this.#turnId = undefined;
    this.#decidingId = undefined;
    this.clearReview();
    this.hide();
    return this.#task;
  }

  private async refresh(): Promise<void> {
    const turnId = this.#turnId;
    if (!turnId || this.#disposed || this.#decidingId || this.#resuming || !this.#active) return;
    this.#resuming = true;
    this.#refresh.disabled = true;
    this.#abort.abort();
    await this.#task;
    this.#resuming = false;
    if (this.#disposed || this.#turnId !== turnId) return;
    this.#abort = new AbortController();
    this.#observationStopped = false;
    this.#task = this.observe(this.#abort.signal, true);
  }

  private async observe(signal: AbortSignal, readImmediately = false): Promise<void> {
    let failedSince: number | undefined;
    while (!signal.aborted && this.#turnId) {
      const turnId = this.#turnId;
      try {
        const observed = await this.#observations.read(signal, (requestSignal, waitMilliseconds) => this.operations.observeComputerArtifact!({
          sessionId: this.sessionId, turnId, afterRevision: this.#revision,
          waitMilliseconds: readImmediately ? 0 : waitMilliseconds,
          signal: AbortSignal.any([requestSignal, AbortSignal.timeout(30_000)]),
        }));
        readImmediately = false;
        if (signal.aborted) return;
        failedSince = undefined;
        this.#revision = observed.revision;
        if (observed.review) this.show(observed.review);
        else if (observed.state === "outcome_unknown") {
          this.#observationStopped = true;
          if (!this.#decidingId) this.issue("The decision could not be confirmed. It will not be sent again. Refresh status to inspect this request.");
          return;
        } else if (["closed", "unavailable", "invalidated", "expired"].includes(observed.state)) {
          this.#observationStopped = true;
          if (!this.#decidingId) { this.clearReview(); this.hide(); }
          return;
        } else if (observed.state === "approved" || observed.state === "denied" ||
            (observed.state === "idle" && !this.#decidingId)) {
          this.#decidingId = undefined;
          this.clearReview();
          this.hide();
        }
        // A Run with no acquisition owner proves absence immediately. Pace
        // those content-free reads while allowing a later owner to appear.
        await this.#observations.pause(signal, observed.state === "idle" && observed.revision === 0 ? 1_000 : 0);
      } catch {
        if (signal.aborted) return;
        failedSince ??= Date.now();
        // An absent review is not evidence that approval is needed. Confirm
        // background read failures briefly; never retry a decision here.
        if (this.root.hidden && !this.#review && !this.#decidingId && Date.now() - failedSince < 5_000) {
          await this.#observations.pause(signal, 1_000);
          continue;
        }
        if (!signal.aborted) this.#observationStopped = true;
        if (!signal.aborted) this.issue("File approval status could not be confirmed. No new decision was submitted. Refresh status to inspect this request.");
        return;
      }
    }
  }

  private show(review: ComputerArtifactConsentReview): void {
    if (this.#disposed || this.#review?.reviewId === review.reviewId) return;
    // A new exact stage is authoritative even if the previous POST is late.
    this.#decidingId = undefined;
    this.clearReview();
    this.#review = review;
    const reading = review.stage === "read";
    this.#title.textContent = reading ? "Read this file?" : "Send this file to the model?";
    this.#copy.textContent = reading
      ? "Review the exact path and computer. This reads the file into Branespace. Sending it to the model requires a separate review."
      : "Review the exact stored file and model destination. This approval applies once to this file and destination.";
    this.#copy.append(approvalDeadline(review.expiresAt));
    this.#request.textContent = review.rendering;
    this.#fingerprint.textContent = `Fingerprint ${review.fingerprint} · Expires ${review.expiresAt}`;
    this.#request.hidden = this.#fingerprint.hidden = false;
    this.#details.hidden = false;
    this.#approve.textContent = reading ? "Read file once" : "Send file once";
    this.#approve.hidden = this.#deny.hidden = false;
    this.#approve.disabled = this.#deny.disabled = false;
    this.#refresh.hidden = true;
    this.#status.textContent = "";
    this.root.hidden = false;
    this.attention(true);
    if (this.#active) this.root.focus({ preventScroll: true });
    this.#expiry = setTimeout(() => this.issue("This approval expired. Refresh status to inspect the request."), Math.max(0, Date.parse(review.expiresAt) - Date.now()));
  }

  private async decide(decision: "approve" | "deny"): Promise<void> {
    const review = this.#review, turnId = this.#turnId, signal = this.#abort.signal;
    if (!review || !turnId || this.#decidingId || this.#disposed || !this.#active || Date.parse(review.expiresAt) <= Date.now()) return;
    this.#decidingId = review.reviewId;
    this.attention(false);
    clearTimeout(this.#expiry);
    this.#approve.disabled = this.#deny.disabled = true;
    this.#status.textContent = "Submitting your decision…";
    let outcome;
    try {
      outcome = await this.operations.decideComputerArtifact!({ sessionId: this.sessionId, turnId,
        reviewId: review.reviewId, decision, signal: approvalDecisionSignal(signal) });
    } catch { outcome = "outcome_unknown"; }
    if (signal.aborted || this.#disposed || this.#turnId !== turnId || this.#decidingId !== review.reviewId) return;
    this.#decidingId = undefined;
    this.clearReview();
    if (outcome === "pending" && !this.#observationStopped) {
      this.#title.textContent = "Applying decision";
      this.#copy.textContent = "Your decision was received. Waiting for confirmation…";
      this.#status.textContent = "";
      this.#details.hidden = this.#request.hidden = this.#approve.hidden = this.#deny.hidden = true;
      return;
    }
    if ((outcome === "approved" || outcome === "denied") && this.#observationStopped) {
      this.issue("Your decision was received, but the next approval status could not be checked. Refresh status to continue reviewing this request.");
    } else if (outcome === "approved" || outcome === "denied") this.hide();
    else if (outcome === "pending") this.issue("Your decision was received. Refresh status to check its outcome.");
    else this.issue(outcome === "outcome_unknown"
      ? "The decision could not be confirmed. It will not be sent again. Refresh status to inspect this request."
      : "This approval is no longer available. Refresh status to inspect this request.");
  }

  private issue(message: string): void {
    this.clearReview();
    this.#title.textContent = "File approval status unavailable";
    this.#copy.textContent = message;
    this.#status.textContent = "";
    this.#request.hidden = this.#fingerprint.hidden = this.#approve.hidden = this.#deny.hidden = true;
    this.#refresh.hidden = false;
    this.#refresh.disabled = !!this.#decidingId;
    this.root.hidden = false;
    // Only a current exact review can report that approval is waiting.
    this.attention(false);
  }

  private clearReview(): void {
    clearTimeout(this.#expiry);
    this.#review = undefined;
    this.#request.textContent = this.#fingerprint.textContent = "";
    this.#details.hidden = true;
    this.#approve.disabled = this.#deny.disabled = true;
  }
  private hide(): void {
    const ownsFocus = this.root.contains(document.activeElement);
    this.root.hidden = true;
    this.attention(false);
    if (ownsFocus && this.#active && !this.elements.reader.hidden && !this.elements.reader.inert) this.elements.history.focus({ preventScroll: true });
  }
  dispose(): void {
    this.#disposed = true;
    this.stop();
    this.#disposeDetails();
    this.#disposeAlert();
    this.root.remove();
  }
}
