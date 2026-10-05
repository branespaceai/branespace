import type { AgentSessionView } from "../../../contracts/agents/agentic";
import { TEXT_FUNCTION_TOOLS, CONTEXTUAL_FUNCTION_TOOLS, OPTIONAL_CONTEXT_FUNCTION_TOOLS,
  INSTRUCTION_CONTEXT_FUNCTION_TOOLS, UNIFIED_FUNCTION_TOOLS } from "../../../contracts/functionTools/functionTools";
import type {
  FunctionToolConsentReview,
  FunctionToolConversationOperations,
  FunctionToolDecisionState,
  FunctionToolRetirementState,
} from "../../../contracts/functionTools/functionToolRuns";
import { ApprovalObservation } from "./approvalObservation";
import { ComputerArtifactApprovalControls } from "./computerArtifactApproval";
import type { WorkspaceElements } from "../workspace/view";

/** Disposable rendering and observation; only Core can settle a turn or effect. */
export class FunctionToolRunControls {
  readonly root = document.createElement("section");
  readonly #title = document.createElement("h3");
  readonly #copy = document.createElement("p");
  readonly #fingerprint = document.createElement("p");
  readonly #request = document.createElement("pre");
  readonly #status = document.createElement("p");
  readonly #approve = document.createElement("button");
  readonly #conversation = document.createElement("button");
  readonly #profile = document.createElement("button");
  readonly #deny = document.createElement("button");
  readonly #refresh = document.createElement("button");
  readonly #stopApproving = document.createElement("button");
  readonly #close = document.createElement("button");
  #turnId: string | undefined;
  #abort = new AbortController();
  readonly #observations = new ApprovalObservation();
  #initialRevision = 0;
  #initialRunning = false;
  #operationRevision = 0;
  #operationStarted = false;
  #initialTask: Promise<void> | undefined;
  #operationTask: Promise<void> | undefined;
  #issue = false;
  #review:
    | { stage: "initial" | "operation"; value: FunctionToolConsentReview }
    | undefined;
  #deciding = false;
  #decisionReviewId: string | undefined;
  #resuming = false;
  #active = false;
  #expiry: ReturnType<typeof setTimeout> | undefined;
  #disposed = false;
  #stopped = false;
  #recoverQueued = false;
  readonly #artifact: ComputerArtifactApprovalControls;
  #artifactAttention = false;
  #toolAttention = false;

  constructor(
    readonly operations: FunctionToolConversationOperations,
    readonly sessionId: string,
    readonly elements: WorkspaceElements,
    readonly attention: (pending: boolean) => void,
  ) {
    this.#artifact = new ComputerArtifactApprovalControls(operations, sessionId, elements, pending => {
      this.#artifactAttention = pending;
      this.attention(this.#toolAttention || this.#artifactAttention);
    });
    this.root.className = "agentic-card agentic-tool-consent";
    this.root.hidden = true;
    this.root.tabIndex = -1;
    this.root.setAttribute("role", "dialog");
    this.root.setAttribute("aria-label", "Review Agent tool access");
    this.#request.tabIndex = 0;
    this.#request.setAttribute("aria-label", "Complete request from Core");
    this.#status.setAttribute("role", "status");
    const actions = document.createElement("div");
    actions.className = "agentic-tool-consent__actions";
    for (const [button, text] of [
      [this.#approve, "Approve"],
      [this.#conversation, "Always allow for this conversation"],
      [this.#profile, "Remember for this Profile"],
      [this.#deny, "Deny"],
      [this.#refresh, "Refresh status"],
      [this.#stopApproving, "Stop approving tools"],
      [this.#close, "Return to conversation"],
    ] as const) {
      button.type = "button";
      button.className = "br-button agentic-secondary-action";
      button.textContent = text;
      actions.append(button);
    }
    this.#approve.addEventListener("click", () => void this.decide("approve"));
    this.#conversation.hidden = this.#profile.hidden = true;
    this.#conversation.addEventListener("click", () => void this.decide("approve", "conversation"));
    this.#profile.addEventListener("click", () => void this.decide("approve", "profile"));
    this.#deny.addEventListener("click", () => void this.decide("deny"));
    this.#refresh.addEventListener("click", () => this.resume());
    this.#stopApproving.hidden = this.#close.hidden = true;
    this.#stopApproving.title =
      "Stop future tool approvals. This does not undo effects or stop other Run work.";
    this.#stopApproving.addEventListener(
      "click",
      () => void this.stopApproving(),
    );
    this.#close.addEventListener("click", () => {
      if (this.#active && this.#stopped && !this.#deciding) {
        this.setToolAttention(false);
        this.hide();
      }
    });
    this.root.append(
      this.#title,
      this.#copy,
      this.#fingerprint,
      this.#request,
      this.#status,
      actions,
    );
    elements.operationApprovalDock.append(this.root);
  }

  owns(turnId: string | null | undefined): boolean {
    return turnId !== undefined && turnId !== null && turnId === this.#turnId;
  }

  setActive(active: boolean): void {
    this.#active = active;
    this.#observations.setActive(active);
    this.#artifact.setActive(active);
    if (active && !this.root.hidden) this.focus();
  }

  start(turnId: string, recoverQueued = false): void {
    if (this.#disposed) return;
    if (this.#turnId === turnId && (this.#stopped || !this.#issue)) return;
    this.#abort.abort();
    this.#abort = new AbortController();
    this.#artifact.stop();
    this.#turnId = turnId;
    this.#recoverQueued = recoverQueued;
    this.#initialRevision = this.#operationRevision = 0;
    this.#initialRunning = false;
    this.#operationStarted = false;
    this.#stopped = false;
    this.#stopApproving.hidden = this.#close.hidden = true;
    this.#deciding = false;
    this.#issue = false;
    this.clearReview();
    this.hide();
    this.#initialTask = this.observeInitial(this.#abort.signal);
  }

  reconcile(view: AgentSessionView): void {
    const retainedTurnId = this.#turnId;
    const turn = view.turns.find((item) => item.turnId === this.#turnId);
    if (
      retainedTurnId && ((turn && !["queued", "running", "cancellation_requested"].includes(turn.state)) ||
        (!turn && view.summary.activeTurnId !== retainedTurnId))
    ) {
      this.#abort.abort();
      this.#artifact.stop();
      this.clearReview();
      this.hide();
      try {
        // The stable facade returns a rejected promise if authority was retired.
        void Promise.resolve(this.operations.forgetTurn({
          sessionId: this.sessionId,
          turnId: retainedTurnId,
        })).catch(() => undefined);
      } catch {
        /* Parent may already be retired. */
      }
      this.#turnId = undefined;
    }
    const active = view.turns.find(item => item.turnId === view.summary.activeTurnId);
    if (!this.#turnId && this.operations.recoverQueuedTurn && active && ["queued", "running", "cancellation_requested"].includes(active.state) &&
      [TEXT_FUNCTION_TOOLS, CONTEXTUAL_FUNCTION_TOOLS, OPTIONAL_CONTEXT_FUNCTION_TOOLS,
        INSTRUCTION_CONTEXT_FUNCTION_TOOLS, UNIFIED_FUNCTION_TOOLS].some(profile => profile === active.executionProfile)) {
      // Core may start a queued turn without a local submission callback.
      // The bridge must verify its original receipt before exposing decisions.
      this.start(active.turnId, true);
    }
  }

  private async resume(): Promise<void> {
    if (
      !this.#turnId ||
      this.#disposed ||
      this.#deciding ||
      this.#resuming ||
      this.#stopped
    )
      return;
    this.#resuming = true;
    this.#refresh.disabled = true;
    const turnId = this.#turnId;
    this.#abort.abort();
    await Promise.allSettled([this.#initialTask, this.#operationTask, this.#artifact.stop()]);
    this.#resuming = false;
    if (this.#disposed || this.#turnId !== turnId) return;
    this.#abort = new AbortController();
    this.#operationStarted = false;
    this.#initialRevision = this.#operationRevision = 0;
    this.#issue = false;
    this.clearReview();
    this.hide();
    this.#initialTask = this.observeInitial(this.#abort.signal);
  }

  private async observeInitial(signal: AbortSignal): Promise<void> {
    while (!signal.aborted && this.#turnId) {
      try {
        if (this.#recoverQueued) {
          const recovered = await this.#observations.read(signal, requestSignal => this.operations.recoverQueuedTurn!({
            ...this.coordinates(), signal: boundedSignal(requestSignal, 8_000),
          }));
          if (signal.aborted) return;
          if (recovered === "pending") { await this.#observations.pause(signal, 500); continue; }
          this.#recoverQueued = false;
        }
        const observed = await this.#observations.read(signal, (requestSignal, waitMilliseconds) => this.operations.observeInitial({
          ...this.coordinates(),
          afterRevision: this.#initialRevision,
          waitMilliseconds,
          signal: boundedSignal(requestSignal, 30_000),
        }));
        if (signal.aborted) return;
        this.#initialRevision = observed.revision;
        if (observed.review) this.showReview("initial", observed.review);
        else if (observed.state === "running") {
          this.#initialRunning = true;
          if (this.#review?.stage === "initial") {
            // The exact running observation proves initial consumption even
            // when its POST receipt is late. New tool reviews can now proceed.
            this.#deciding = false;
            this.clearReview();
          }
          if (!this.#review && !this.#deciding && !this.#issue) this.hide();
          if (observed.toolPresenterReady && !this.#operationStarted) {
            this.#operationStarted = true;
            this.#operationTask = this.observeOperation(signal);
            this.#artifact.start(this.#turnId!);
          }
        } else if (observed.state === "outcome_unknown") {
          if (!this.#deciding) {
            this.unavailable(
              "The decision could not be confirmed. It will not be sent again. Inspect this turn for its outcome.",
            );
            return;
          }
        } else if (["finished", "unavailable"].includes(observed.state)) {
          this.#abort.abort();
          this.#artifact.stop();
          this.clearReview();
          this.hide();
          // The canonical session stream supplies the final outcome.
          return;
        }
        await this.#observations.pause(signal, observed.state === "preparing" ? 500 : 0);
      } catch {
        if (!signal.aborted)
          this.unavailable(
            "Initial approval status could not be confirmed. Refresh status or inspect the conversation.",
          );
        return;
      }
    }
  }

  private async observeOperation(signal: AbortSignal): Promise<void> {
    while (!signal.aborted && this.#turnId) {
      try {
        const observed = await this.#observations.read(signal, (requestSignal, waitMilliseconds) => this.operations.observeOperation({
          ...this.coordinates(),
          afterRevision: this.#operationRevision,
          waitMilliseconds,
          signal: boundedSignal(requestSignal, 30_000),
        }));
        if (signal.aborted) return;
        this.#operationRevision = observed.revision;
        if (observed.review) this.showReview("operation", observed.review);
        else if (observed.state === "outcome_unknown" && !this.#deciding) {
          this.unavailable(
            "The decision could not be confirmed. It will not be sent again. Inspect this turn for its outcome.",
          );
          return;
        } else if (observed.state !== "pending" && !this.#deciding) {
          this.clearReview();
          this.hide();
          if (
            ["closed", "unavailable", "invalidated", "expired"].includes(
              observed.state,
            )
          )
            return;
        }
        await this.#observations.pause(signal);
      } catch {
        if (!signal.aborted)
          this.unavailable(
            "Tool approval status could not be confirmed. Refresh status or inspect the conversation.",
          );
        return;
      }
    }
  }

  private showReview(
    stage: "initial" | "operation",
    value: FunctionToolConsentReview,
  ): void {
    if (this.#disposed || this.#stopped) return;
    if (this.#review?.value.reviewId === value.reviewId) return;
    if (this.#deciding && stage !== "operation") return;
    // A new exact tool review supersedes an older decision's delivery, not
    // its effect receipt. Its controls cannot wait for that older HTTP reply.
    this.#deciding = false;
    this.#decisionReviewId = undefined;
    this.clearReview();
    this.#issue = false;
    this.#review = { stage, value };
    this.#title.textContent =
      stage === "initial" ? "Allow this Run?" : "Allow this tool request?";
    this.#copy.textContent =
      stage === "initial"
        ? "Review the selected model, tools, destinations and limits. Tools use the approval choices shown in the plan."
        : value.rememberScopes?.length
          ? "Review the complete request. Allow once approves only this request. Remembered approval permits future arguments to this exact tool and source, including changes or deletions the tool supports. " +
            (value.rememberScopes.includes("conversation") ? "Conversation approval applies only here with this Profile. " : "") +
            (value.rememberScopes.includes("profile") ? "Profile approval also applies in other conversations using this Profile. " : "") +
            "Revoke remembered approval in this Profile’s Permissions."
          : "Review the complete request and destination. Approval applies once to these exact arguments.";
    this.#fingerprint.textContent = `Fingerprint ${value.fingerprint} · Expires ${value.expiresAt}`;
    this.#request.textContent = value.rendering;
    this.#request.hidden = false;
    this.#fingerprint.hidden = false;
    this.#status.textContent = "";
    this.#approve.hidden = this.#deny.hidden = false;
    this.#approve.disabled = this.#deny.disabled = false;
    this.#approve.textContent = stage === "operation" ? "Allow once" : "Approve";
    this.#conversation.hidden = stage !== "operation" || !value.rememberScopes?.includes("conversation");
    this.#profile.hidden = stage !== "operation" || !value.rememberScopes?.includes("profile");
    this.#conversation.disabled = this.#profile.disabled = false;
    this.#refresh.hidden = true;
    this.#refresh.disabled = false;
    this.#stopApproving.hidden = stage !== "operation";
    this.#stopApproving.disabled = false;
    this.#close.hidden = true;
    this.root.hidden = false;
    this.setToolAttention(true);
    this.focus();
    this.#expiry = setTimeout(
      () => {
        this.clearReview();
        this.unavailable(
          "This approval expired. Refresh status to inspect the turn.",
        );
      },
      Math.max(0, Date.parse(value.expiresAt) - Date.now()),
    );
  }

  private async decide(decision: "approve" | "deny", rememberScope?: "conversation" | "profile"): Promise<void> {
    const review = this.#review;
    if (
      !review ||
      (rememberScope !== undefined && (review.stage !== "operation" || !review.value.rememberScopes?.includes(rememberScope))) ||
      this.#deciding ||
      !this.#active ||
      this.#disposed ||
      this.#stopped ||
      Date.parse(review.value.expiresAt) <= Date.now()
    )
      return;
    const signal = this.#abort.signal,
      turnId = this.#turnId;
    this.#deciding = true;
    this.setToolAttention(false);
    this.#decisionReviewId = review.value.reviewId;
    this.#approve.disabled = this.#deny.disabled = true;
    this.#conversation.disabled = this.#profile.disabled = true;
    this.#stopApproving.disabled = true;
    this.#status.textContent = "Submitting your decision…";
    clearTimeout(this.#expiry);
    let outcome: FunctionToolDecisionState;
    try {
      const command =
        review.stage === "initial"
          ? this.operations.decideInitial.bind(this.operations)
          : this.operations.decideOperation.bind(this.operations);
      outcome = await command({
        ...this.coordinates(),
        reviewId: review.value.reviewId,
        decision,
        ...(rememberScope === undefined ? {} : { rememberScope }),
        signal: boundedSignal(signal, 40_000),
      });
    } catch {
      outcome = "outcome_unknown";
    }
    if (this.#disposed || signal.aborted || this.#turnId !== turnId) return;
    // A later canonical phase owns the UI; the old initial response must not
    // hide a tool review or release another decision's busy state.
    if (review.stage === "initial" && this.#initialRunning) return;
    if (this.#decisionReviewId !== review.value.reviewId) return;
    this.#decisionReviewId = undefined;
    this.#deciding = false;
    // A failed observer has stopped. Keep its recovery action instead of
    // replacing it with a waiting display that no longer has a reader.
    if (this.#issue &&
      (outcome === "pending" || outcome === "initialized")) return;
    if (this.#issue && review.stage === "operation" &&
      (outcome === "approved" || outcome === "denied")) {
      this.unavailable("Your decision was received, but tool approval status could not be checked. Refresh status to continue reviewing this turn.");
      return;
    }
    this.clearReview();
    if (["initialized", "approved", "denied"].includes(outcome)) {
      this.#issue = false;
      this.hide();
    } else if (outcome === "pending") {
      this.#issue = false;
      this.#title.textContent = review.stage === "initial" && decision === "approve" ? "Starting Run" : "Applying decision";
      this.#copy.textContent = "Your decision was received. Waiting for confirmation…";
      this.#status.textContent = "";
      this.#request.hidden = this.#fingerprint.hidden = true;
      this.#approve.hidden = this.#deny.hidden = true;
      this.#refresh.hidden = this.#stopApproving.hidden = this.#close.hidden = true;
      this.root.hidden = false;
    } else {
      this.unavailable(
        outcome === "outcome_unknown"
          ? "The decision could not be confirmed. It will not be sent again. Inspect this turn for its outcome."
          : "This approval is no longer available. Refresh status to inspect the turn.",
      );
    }
  }

  private async stopApproving(): Promise<void> {
    if (
      !this.#turnId ||
      !this.#operationStarted ||
      !this.#active ||
      this.#disposed ||
      this.#deciding ||
      this.#stopped
    )
      return;
    const turnId = this.#turnId;
    this.#stopped = this.#deciding = true;
    this.#artifact.stop();
    this.#abort.abort();
    this.clearReview();
    this.#approve.hidden =
      this.#deny.hidden =
      this.#refresh.hidden =
      this.#stopApproving.hidden =
        true;
    this.#request.hidden = this.#fingerprint.hidden = true;
    this.#title.textContent = "Stopping tool approvals";
    this.#copy.textContent =
      "No further tool approvals will be sent from this view. Waiting for Core to retire this Run’s approval session…";
    this.#status.textContent = "";
    let state: FunctionToolRetirementState;
    try {
      state = await this.operations.retireToolPresenter({
        sessionId: this.sessionId,
        turnId,
        signal: AbortSignal.timeout(15_000),
      });
    } catch {
      state = "outcome_unknown";
    }
    if (this.#disposed || this.#turnId !== turnId) return;
    this.#deciding = false;
    this.#title.textContent =
      state === "retired"
        ? "Tool approvals stopped"
        : "Tool approval retirement unconfirmed";
    this.#copy.textContent =
      state === "retired"
        ? "Core retired this Run’s tool approval session. Already dispatched effects may still finish, and other Run work can continue. Review the conversation’s tool activity for outcomes."
        : "No further tool approvals will be sent from this view. Core’s retirement could not be confirmed, and the request will not be sent again. Inspect the Run for its current outcome.";
    this.#close.hidden = false;
    this.setToolAttention(state !== "retired");
  }

  private unavailable(message: string): void {
    if (this.#stopped) return;
    this.#issue = true;
    this.clearReview();
    this.#title.textContent = "Approval status unavailable";
    this.#copy.textContent = message;
    this.#status.textContent = "";
    this.#request.hidden = this.#fingerprint.hidden = true;
    this.#approve.hidden = this.#deny.hidden = true;
    this.#refresh.hidden = false;
    this.#refresh.disabled = false;
    this.#stopApproving.hidden = !this.#operationStarted;
    this.#stopApproving.disabled = false;
    this.#close.hidden = true;
    this.root.hidden = false;
    // A lost observation is not a current request for a decision. Keep its
    // recovery visible without announcing that the Run is waiting for consent.
    this.setToolAttention(false);
    this.focus();
  }

  private focus(): void {
    if (this.#active && !this.#disposed && !this.root.hidden)
      this.root.focus({ preventScroll: true });
  }

  private hide(): void {
    const ownedFocus = this.root.contains(document.activeElement);
    this.root.hidden = true;
    if (
      ownedFocus &&
      this.#active &&
      !this.elements.reader.hidden &&
      !this.elements.reader.inert
    )
      this.elements.history.focus({ preventScroll: true });
  }

  private clearReview(): void {
    clearTimeout(this.#expiry);
    this.#review = undefined;
    this.#request.textContent = "";
    this.#fingerprint.textContent = "";
    this.#approve.disabled = this.#deny.disabled = true;
    this.#conversation.hidden = this.#profile.hidden = true;
    this.#conversation.disabled = this.#profile.disabled = true;
    this.setToolAttention(false);
  }
  private setToolAttention(pending: boolean): void {
    this.#toolAttention = pending;
    this.attention(this.#toolAttention || this.#artifactAttention);
  }
  private coordinates() {
    if (!this.#turnId) throw new Error("Tool turn is unavailable.");
    return { sessionId: this.sessionId, turnId: this.#turnId };
  }
  dispose(): void {
    this.#disposed = true;
    this.#abort.abort();
    this.clearReview();
    this.#artifact.dispose();
    this.operations.clear();
    this.root.remove();
  }
}

function boundedSignal(parent: AbortSignal, milliseconds: number): AbortSignal {
  return AbortSignal.any([parent, AbortSignal.timeout(milliseconds)]);
}
