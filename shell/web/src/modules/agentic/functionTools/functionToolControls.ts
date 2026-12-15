import type { AgentSessionView } from "../../../contracts/agents/agentic";
import { TEXT_FUNCTION_TOOLS, CONTEXTUAL_FUNCTION_TOOLS, OPTIONAL_CONTEXT_FUNCTION_TOOLS,
  INSTRUCTION_CONTEXT_FUNCTION_TOOLS, UNIFIED_FUNCTION_TOOLS } from "../../../contracts/functionTools/functionTools";
import type {
  FunctionToolConsentReview,
  FunctionToolConversationOperations,
  FunctionToolDecisionState,
  FunctionToolRetirementState,
} from "../../../contracts/functionTools/functionToolRuns";
import { ApprovalObservation, approvalDecisionSignal } from "./approvalObservation";
import { ApiClientError } from "../../../bridge/transport/apiClient";
import { approvalDeadline } from "../workspace/feedback";
import { ComputerArtifactApprovalControls } from "./computerArtifactApproval";
import { createComponent } from "solid-js";
import { render } from "solid-js/web";
import { UiApprovalDetails, UiApprovalPanel } from "../../../host/ui/UiPrimitives";
import { queryError } from "../workspace/feedback";
import type { WorkspaceElements } from "../workspace/view";

/** Disposable rendering and observation; only Core can settle a turn or effect. */
export class FunctionToolRunControls {
  readonly root = document.createElement("section");
  readonly #title = document.createElement("h3");
  readonly #copy = document.createElement("p");
  readonly #fingerprint = document.createElement("p");
  readonly #details = document.createElement("div");
  readonly #rememberCopy = document.createElement("p");
  readonly #disposePanel: () => void;
  readonly #disposeDetails: () => void;
  readonly #request = document.createElement("pre");
  readonly #status = document.createElement("p");
  readonly #approve = document.createElement("button");
  readonly #forRequest = document.createElement("button");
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
  #runBound = false;
  #retryInitialOnRunBinding = false;
  #initialRecoveryUsed = false;
  #operationRevision = 0;
  #reviewReading = false;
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
    this.root.className = "agentic-operation-approval agentic-tool-consent";
    this.root.hidden = true;
    this.root.tabIndex = -1;
    this.root.setAttribute("role", "region");
    this.root.setAttribute("aria-label", "Review Agent tool access");
    this.#request.tabIndex = 0;
    this.#title.className = "ui-alert__title";
    this.#copy.className = this.#fingerprint.className = "agentic-operation-approval__copy";
    this.#request.className = "agentic-operation-approval__command";
    this.#status.className = "agentic-operation-approval__status";
    this.#request.setAttribute("aria-label", "Complete request from Core");
    this.#status.setAttribute("role", "status");
    const actions = document.createElement("div");
    actions.className = "agentic-tool-consent__actions";
    const additionalActions = document.createElement("div");
    additionalActions.className = "agentic-tool-consent__actions";
    for (const [button, text] of [
      [this.#approve, "Approve"],
      [this.#forRequest, "Allow for this request"],
      [this.#conversation, "Always allow for this conversation"],
      [this.#profile, "Remember for this Profile"],
      [this.#deny, "Deny"],
      [this.#refresh, "Refresh status"],
      [this.#stopApproving, "Stop approving tools"],
      [this.#close, "Return to conversation"],
    ] as const) {
      button.type = "button";
      button.className = "br-button agentic-secondary-action";
      button.dataset.variant = button === this.#approve ? "primary" : "secondary";
      button.dataset.size = "small";
      button.textContent = text;
      ([this.#conversation, this.#profile, this.#stopApproving].includes(button) ? additionalActions : actions).append(button);
    }
    this.#approve.addEventListener("click", () => void this.decide("approve"));
    this.#forRequest.hidden = this.#conversation.hidden = this.#profile.hidden = true;
    this.#forRequest.addEventListener("click", () => void this.decide("approve",
      this.#review?.value.rememberScopes?.includes("request_connection") ? "request_connection" : "request"));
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
    this.#details.hidden = true;
    this.#disposeDetails = render(() => createComponent(UiApprovalDetails, {
      children: [this.#fingerprint, this.#rememberCopy, additionalActions],
    }), this.#details);
    this.#disposePanel = render(() => createComponent(UiApprovalPanel, {
      heading: this.#title, description: this.#copy, actions,
      children: [this.#request, this.#details, this.#status],
    }), this.root);
    elements.operationApprovalDock.append(this.root);
  }

  owns(turnId: string | null | undefined): boolean {
    return turnId !== undefined && turnId !== null && turnId === this.#turnId;
  }

  get pending(): boolean {
    return this.#artifactAttention || (this.#toolAttention && this.#review !== undefined);
  }

  setActive(active: boolean): void {
    // Switching views cancels the read and can discard its signing material.
    // Ask for the current review before enabling another click.
    if (active !== this.#active && this.#reviewReading && this.#review && !this.#deciding) {
      if (this.#review.stage === "initial") this.#initialRevision = 0;
      else this.#operationRevision = 0;
      this.clearReview();
      this.hide();
    }
    this.#active = active;
    this.#observations.setActive(active);
    this.#artifact.setActive(active);
    if (active && !this.root.hidden) this.focus();
  }

  start(turnId: string, recoverQueued = false): void {
    if (this.#disposed) return;
    // The session stream can announce a turn while its original receipt is in flight.
    // Once the bridge adopts that receipt, the view can stop looking for a queued input.
    const receivedSubmission = this.#recoverQueued && !recoverQueued;
    if (this.#turnId === turnId && (this.#stopped || (!this.#issue && !receivedSubmission))) return;
    this.#abort.abort();
    this.#abort = new AbortController();
    this.#resuming = false;
    this.#artifact.stop();
    this.#turnId = turnId;
    this.#recoverQueued = recoverQueued;
    this.#initialRevision = this.#operationRevision = 0;
    this.#initialRunning = false;
    this.#runBound = this.#retryInitialOnRunBinding = this.#initialRecoveryUsed = false;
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
    if (turn?.jobId && turn.runId && active?.turnId === this.#turnId) {
      // A canonical Run binding is new evidence that setup has progressed.
      // It can restart one interrupted read, never authorize or replay consent.
      this.#runBound = true;
      this.recoverInitialReadAfterRunBinding();
    }
    if (!this.#turnId && this.operations.recoverQueuedTurn && active && ["queued", "running", "cancellation_requested"].includes(active.state) &&
      [TEXT_FUNCTION_TOOLS, CONTEXTUAL_FUNCTION_TOOLS, OPTIONAL_CONTEXT_FUNCTION_TOOLS,
        INSTRUCTION_CONTEXT_FUNCTION_TOOLS, UNIFIED_FUNCTION_TOOLS].some(profile => profile === active.executionProfile)) {
      // Core may start a queued turn without a local submission callback.
      // The bridge must verify its original receipt before exposing decisions.
      this.start(active.turnId, true);
    }
  }

  private recoverInitialReadAfterRunBinding(): void {
    if (!this.#runBound || !this.#retryInitialOnRunBinding || this.#initialRecoveryUsed ||
      this.#operationStarted || this.#disposed || this.#stopped || this.#deciding || this.#resuming || !this.#turnId) return;
    this.#initialRecoveryUsed = true;
    void this.resume();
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
    const handedOff = this.#initialRunning && this.#operationStarted;
    const previous = this.#abort;
    previous.abort();
    await Promise.allSettled([this.#initialTask, this.#operationTask, this.#artifact.stop()]);
    if (this.#abort !== previous) return;
    this.#resuming = false;
    if (this.#disposed || this.#turnId !== turnId) return;
    this.#abort = new AbortController();
    this.#operationStarted = handedOff;
    this.#initialRevision = this.#operationRevision = 0;
    this.#issue = false;
    this.#retryInitialOnRunBinding = false;
    this.clearReview();
    this.hide();
    if (handedOff) {
      this.#operationTask = this.observeOperation(this.#abort.signal);
      this.#artifact.start(turnId);
    } else this.#initialTask = this.observeInitial(this.#abort.signal);
  }

  private async observeInitial(signal: AbortSignal): Promise<void> {
    let retryingRead = false;
    while (!signal.aborted && this.#turnId) {
      try {
        if (this.#recoverQueued) {
          const awaitingRunBinding = !this.#runBound;
          const recovered = await this.#observations.read(signal, requestSignal => this.operations.recoverQueuedTurn!({
            ...this.coordinates(), signal: requestSignal,
          }));
          if (signal.aborted) return;
          retryingRead = false;
          if (recovered === "pending") { await this.#observations.pause(signal, 500); continue; }
          if (recovered === "unattached") {
            this.unavailable(
              "Use the original tab if it still has the review. Reloading starts a new approval session. " +
              "To start again here, choose Stop and wait for the turn to end. Check the activity and any queued prompts. " +
              "If the queue is paused, choose Resume queue, then send a new request.",
              "This tab couldn’t restore tool reviews",
            );
            // Promotion may race this read. A new Run binding permits one fresh lookup.
            this.#retryInitialOnRunBinding = awaitingRunBinding;
            this.recoverInitialReadAfterRunBinding();
            return;
          }
          this.#recoverQueued = false;
        }
        this.#reviewReading = true;
        const observed = await this.#observations.read(signal, (requestSignal, waitMilliseconds) => this.operations.observeInitial({
          ...this.coordinates(),
          afterRevision: this.#initialRevision,
          waitMilliseconds: retryingRead ? 0 : waitMilliseconds,
          signal: boundedSignal(requestSignal, 30_000),
        }));
        if (signal.aborted) return;
        this.#reviewReading = false;
        this.#retryInitialOnRunBinding = false;
        retryingRead = false;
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
          // This phase has handed off to independently validated tool/file
          // observers. Session reconciliation owns terminal Run state. Keeping
          // the setup long-poll alive lets an obsolete read replace a valid
          // operation review with an unrelated warning.
          if (this.#operationStarted) return;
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
      } catch (error) {
        if (signal.aborted || this.#issue) return;
        this.#reviewReading = false;
        if (isTransientReadFailure(error)) {
          if (!retryingRead && !this.#review && !this.#deciding) {
            retryingRead = true;
            await this.#observations.pause(signal, 250);
            continue;
          }
          this.unavailable("Use Refresh status to check this turn for a pending review.", "Couldn’t refresh approval status");
          return;
        }
        this.unavailable("The latest approval status could not be read. " + queryError(error));
        this.#retryInitialOnRunBinding = true;
        this.recoverInitialReadAfterRunBinding();
        return;
      }
    }
  }

  private async observeOperation(signal: AbortSignal): Promise<void> {
    let retryingRead = false;
    while (!signal.aborted && this.#turnId) {
      try {
        this.#reviewReading = true;
        const observed = await this.#observations.read(signal, (requestSignal, waitMilliseconds) => this.operations.observeOperation({
          ...this.coordinates(),
          afterRevision: retryingRead ? 0 : this.#operationRevision,
          waitMilliseconds,
          signal: boundedSignal(requestSignal, 30_000),
        }));
        if (signal.aborted) return;
        this.#reviewReading = false;
        retryingRead = false;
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
          // Expiry settles only this request. The same Run may present another.
          if (["closed", "unavailable", "invalidated"].includes(observed.state)) return;
        }
        await this.#observations.pause(signal);
      } catch (error) {
        if (!signal.aborted) this.#reviewReading = false;
        // A dropped long poll discards the bridge's decision material. Get a
        // fresh snapshot once, with no stale buttons or decision resubmission.
        if (!signal.aborted && !retryingRead && !this.#deciding && !this.#issue && isTransientReadFailure(error)) {
          retryingRead = true;
          this.clearReview();
          this.hide();
          await this.#observations.pause(signal, 250);
          continue;
        }
        if (!signal.aborted)
          this.unavailable(
            "Tool approval status could not be confirmed. " + queryError(error),
            "Tool approval check interrupted",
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
        : value.rememberScopes?.includes("request_connection")
          ? "Allow once for this call, or allow the listed tools on this connection until this prompt finishes. Review which tools may make changes below."
        : value.rememberScopes?.includes("request")
          ? "Allow once for these arguments, or allow this tool to use other arguments until this prompt finishes. This includes changes the tool can make."
          : "Review the complete request and destination. Allow once applies only to these exact arguments.";
    this.#copy.append(approvalDeadline(value.expiresAt));
    this.#rememberCopy.hidden = stage !== "operation" || !value.rememberScopes?.length;
    this.#rememberCopy.textContent =
      stage === "operation" && value.rememberScopes?.length
          ? "Remembered approval permits future arguments to this exact tool and source, including changes or deletions the tool supports. " +
            (value.rememberScopes.includes("conversation") ? "Conversation approval applies only here with this Profile. " : "") +
            (value.rememberScopes.includes("profile") ? "Profile approval also applies in other conversations using this Profile. " : "") +
            "Revoke remembered approval in this Profile’s Permissions."
          : "";
    this.#fingerprint.textContent = `Fingerprint ${value.fingerprint} · Expires ${value.expiresAt}`;
    this.#request.textContent = value.rendering;
    this.#request.hidden = false;
    this.#fingerprint.hidden = false;
    this.#details.hidden = false;
    this.#status.textContent = "";
    this.#approve.hidden = this.#deny.hidden = false;
    this.#approve.disabled = this.#deny.disabled = false;
    this.#approve.textContent = stage === "operation" ? "Allow once" : "Approve";
    const connection = value.rememberScopes?.includes("request_connection");
    this.#forRequest.textContent = connection ? "Allow all for this request" : "Allow for this request";
    this.#forRequest.hidden = stage !== "operation" || (!connection && !value.rememberScopes?.includes("request"));
    this.#conversation.hidden = stage !== "operation" || !value.rememberScopes?.includes("conversation");
    this.#profile.hidden = stage !== "operation" || !value.rememberScopes?.includes("profile");
    this.#forRequest.disabled = this.#conversation.disabled = this.#profile.disabled = false;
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

  private async decide(decision: "approve" | "deny", rememberScope?: "request" | "request_connection" | "conversation" | "profile"): Promise<void> {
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
    this.#forRequest.disabled = this.#conversation.disabled = this.#profile.disabled = true;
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
        signal: approvalDecisionSignal(signal),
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
    if (review.stage === "operation" && outcome === "rejected") {
      // Re-read the current challenge. Never repeat the user's decision.
      await this.resume();
      return;
    }
    if (review.stage === "initial" && (outcome === "pending" || outcome === "initialized")) {
      this.recoverInitialReadAfterRunBinding();
    }
    // A failed observer has stopped. Keep its recovery action instead of
    // replacing it with a waiting display that no longer has a reader.
    if (this.#issue &&
      (outcome === "pending" || outcome === "initialized")) return;
    if (this.#issue && review.stage === "operation" &&
      (outcome === "approved" || outcome === "denied")) {
      // An acknowledged decision is a new reason to resume the stopped reader.
      // Observe the next revision once through the ordinary bounded loop; never
      // resend the decision. Another read failure still offers manual recovery.
      this.#issue = false;
      this.clearReview();
      this.hide();
      this.#operationTask = this.observeOperation(signal);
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

  private unavailable(message: string, title = "Approval status unavailable"): void {
    this.#retryInitialOnRunBinding = false;
    if (this.#stopped) return;
    this.#issue = true;
    this.clearReview();
    this.#title.textContent = title;
    this.#copy.textContent = message;
    this.#status.textContent = "";
    this.#request.hidden = this.#fingerprint.hidden = true;
    this.#approve.hidden = this.#deny.hidden = true;
    this.#refresh.hidden = false;
    this.#refresh.disabled = false;
    this.#stopApproving.hidden = !this.#operationStarted;
    this.#stopApproving.disabled = false;
    this.#close.hidden = true;
    this.#details.hidden = !this.#operationStarted;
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
    this.#details.hidden = true;
    this.#rememberCopy.hidden = true;
    this.#approve.disabled = this.#deny.disabled = true;
    this.#forRequest.hidden = this.#conversation.hidden = this.#profile.hidden = true;
    this.#forRequest.disabled = this.#conversation.disabled = this.#profile.disabled = true;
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
    this.#disposeDetails();
    this.#disposePanel();
    this.operations.clear();
    this.root.remove();
  }
}

function boundedSignal(parent: AbortSignal, milliseconds: number): AbortSignal {
  return AbortSignal.any([parent, AbortSignal.timeout(milliseconds)]);
}

function isTransientReadFailure(error: unknown): boolean {
  if (error instanceof ApiClientError) {
    return error.kind === "aborted" || error.kind === "network" ||
      (error.kind === "http" && (error.status === 502 || error.status === 503 || error.status === 504));
  }
  return error instanceof DOMException && error.name === "TimeoutError";
}
