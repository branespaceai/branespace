import { isSkillReferenceRejection } from "../../../bridge/agents/agentSessionClient";
import { FunctionToolPreparationStorageBusyError } from "../../../contracts/functionTools/functionToolRuns";
import { FunctionToolProfileToolsChangedError } from "../../../contracts/functionTools/functionToolGrants";
import type { RunRequestControls, RunRequestControlsSource } from "../../../contracts/agents/runRequestControls";
import type { AgenticViewOperations, AgentSessionTurn, AgentSessionTurnSubmissionOutcome, AgentSessionView } from "../../../contracts/agents/agentic";
import { CONTEXTUAL_FUNCTION_TOOLS, TEXT_FUNCTION_TOOLS, FUNCTION_TOOL_FAMILY } from "../../../contracts/functionTools/functionTools";
import type { ArtifactCompositionController } from "../artifacts/composition/composition";
import type { ProfileSelectionController } from "../profiles/selection";
import { profileSupportsConversationRun, type SelectableSequentialProfile } from "../profiles/catalog";
import { BASIC_FAMILY } from "../profiles/basicAuthority";
import type { FunctionToolRunControls } from "../functionTools/functionToolControls";
import type { BoundedRequest } from "../lifecycle/requests";
import { clearNode, type WorkspaceElements } from "../workspace/view";
import { commandError, mutationAcceptanceWasConfirmed, mutationOutcomeMayBeUnknown, renderNotice } from "../workspace/feedback";
import { durableSessionOperations, isTerminalSessionTurn, sessionViewForExactTurn, sessionViewWithAcceptedTurn } from "../sessions/snapshot";
import { SESSION_ACTIVE_POLL_MS, type SessionController } from "../sessions/session";
const QUERY_DEADLINE_MS = 8_000;
const SESSION_COMMAND_DEADLINE_MS = 15_000;
const UNAVAILABLE_RECEIPT_POLL_MS = 5_000;
// Catalog preparation (five minutes) plus permission inspection (one).
const TOOL_PREFLIGHT_DEADLINE_MS = 360_000;
interface TurnSubmissionOptions {
  readonly operations: Pick<AgenticViewOperations, "getAgentSession" | "submitAgentSessionTurn" | "cancelAgentSessionTurn" | "streamAgentSession" | "recoverAgentSessionTurnSubmission" | "functionTools"> | undefined;
  readonly sessionId: string;
  readonly getElements: () => WorkspaceElements | undefined;
  readonly isDisposed: () => boolean;
  readonly signal: AbortSignal;
  readonly request: (deadlineMs: number) => BoundedRequest;
  readonly profiles: ProfileSelectionController;
  readonly artifacts: ArtifactCompositionController;
  readonly session: SessionController;
  readonly functionToolRun: FunctionToolRunControls | undefined;
  readonly runControls: RunRequestControlsSource | undefined;
  readonly onOpenRunControls: (() => void) | undefined;
  readonly onChange: () => void;
  readonly onFollow: () => void;
  readonly onProjectionChanged: (view: AgentSessionView) => void;
  readonly onSpatialChanged: () => void;
  readonly onDraftAccepted: () => void;
}
function isSubmissionRefusal(error: unknown) {
  return error instanceof FunctionToolProfileToolsChangedError ||
    error instanceof FunctionToolPreparationStorageBusyError || isSkillReferenceRejection(error);
}

/** Submission owns acceptance uncertainty and cancellation; it never retries an effect. */
export class TurnSubmissionController {
  #controlsCheck: BoundedRequest | undefined;
  #toolPreflight: BoundedRequest | undefined;
  #running = false;
  #cancelling = false;
  #uncertainLock = false;
  #submissionAcceptanceConfirmed = false;
  #pendingSubmission: {
    recover: (signal: AbortSignal) => Promise<AgentSessionTurnSubmissionOutcome | null>;
    functionTools: boolean;
    profile: SelectableSequentialProfile;
    sessionId: string;
    knownPending: boolean;
    recoveryUnavailable?: boolean;
    acceptedTurn?: AgentSessionTurn;
    recovery?: Promise<void>;
  } | undefined;
  constructor(private readonly options: TurnSubmissionOptions) { }
  get running(): boolean { return this.#running; }
  get cancelling(): boolean { return this.#cancelling; }
  get uncertain(): boolean { return this.#uncertainLock; }
  get reconciliationDelayMs(): number {
    return this.#pendingSubmission?.recoveryUnavailable ? UNAVAILABLE_RECEIPT_POLL_MS : SESSION_ACTIVE_POLL_MS;
  }
  get checkingControls(): boolean { return this.#controlsCheck !== undefined; }
  get checkingTools(): boolean { return this.#toolPreflight !== undefined; }
  abortControlsCheck(): void { this.#controlsCheck?.abort(); }
  dispose(): void { this.#pendingSubmission = undefined; }
  reconcileSnapshot(selected: AgentSessionView): void {
    const elements = this.options.getElements();
    if (!elements) return;
    const pendingSubmission = this.#pendingSubmission;
    const acceptedTurn = pendingSubmission?.acceptedTurn;
    const recoveredTurn = acceptedTurn === undefined
      ? undefined
      : selected.turns.find((turn) => turn.turnId === acceptedTurn.turnId);
    if (recoveredTurn !== undefined) {
      this.#pendingSubmission = undefined;
      this.#uncertainLock = false;
      this.#submissionAcceptanceConfirmed = false;
      setRunActionLabel(elements.run, "Send");
      this.options.artifacts.clearComposedAttachments();
      elements.goal.value = "";
      this.options.onDraftAccepted();
      if (pendingSubmission?.functionTools && acceptedTurn !== undefined &&
        !isTerminalSessionTurn(recoveredTurn) && !isTerminalSessionTurn(acceptedTurn)) {
        this.options.functionToolRun?.start(recoveredTurn.turnId);
      }
    }

  }


  async recoverSubmission(): Promise<void> {
    const pending = this.#pendingSubmission;
    if (pending === undefined || pending.acceptedTurn !== undefined) return;
    if (pending.recovery !== undefined) return pending.recovery;
    const request = this.options.request(QUERY_DEADLINE_MS);
    const { signal } = request;
    const current = () => !this.options.isDisposed() && this.options.getElements() !== undefined &&
      this.#pendingSubmission === pending;
    const recovery = (async () => {
      try {
        const receipt = await pending.recover(signal);
        if (!current()) return;
        pending.recoveryUnavailable = signal.aborted;
        pending.knownPending = pending.functionTools && receipt === null && !signal.aborted;
        if (receipt !== null) {
          // A validated receipt remains a durable fact when its read deadline
          // wins the race. Retain it for the next canonical read of this view.
          pending.acceptedTurn = receipt.turn;
          pending.recoveryUnavailable = false;
          this.#submissionAcceptanceConfirmed = true;
          if (!pending.functionTools && this.options.session.selected !== undefined) {
            this.options.session.applySessionView(sessionViewForExactTurn(this.options.session.selected, receipt.turn));
          }
        }
      } catch (error) {
        if (!current()) return;
        if (pending.functionTools && !signal.aborted && isSubmissionRefusal(error)) {
          this.#pendingSubmission = undefined;
          this.#uncertainLock = false;
          this.#submissionAcceptanceConfirmed = false;
          this.options.session.clearSessionPoll();
          setRunActionLabel(this.options.getElements()!.run, "Send");
          this.showSubmissionRefusal(error, pending.profile, pending.sessionId);
          return;
        }
        pending.knownPending = false;
        pending.recoveryUnavailable = true;
      }
      if (current()) {
        this.options.session.scheduleSessionPoll(this.reconciliationDelayMs);
        if (!signal.aborted) this.renderSubmissionReconciliationNotice();
      }
    })();
    pending.recovery = recovery;
    try {
      await recovery;
    } finally {
      request.finish();
      if (pending.recovery === recovery) pending.recovery = undefined;
    }
  }

  renderSubmissionReconciliationNotice(): void {
    const elements = this.options.getElements();
    if (elements === undefined || !this.#uncertainLock) return;
    const pending = this.#pendingSubmission;
    renderNotice(elements.result,
      this.#submissionAcceptanceConfirmed
        ? "Your message was received. Loading it in this chat…"
        : pending?.knownPending
          ? "Waiting for Branespace to confirm it received your message."
          : pending?.recoveryUnavailable
            ? "Branespace can’t confirm delivery yet. Your request may already be running. This chat will check again."
            : "Checking whether your message was received. Your request may already be running. You don’t need to send it again.",
      this.#submissionAcceptanceConfirmed || pending?.knownPending ? "working" : "warning",
    );
  }

  async cancelActiveTurn(): Promise<void> {
    if (this.#controlsCheck) {
      this.#controlsCheck.abort();
      return;
    }
    if (this.#toolPreflight) {
      this.#toolPreflight.abort();
      return;
    }
    const elements = this.options.getElements();
    const operations = durableSessionOperations(this.options.operations);
    const turnId = this.options.session.selected?.summary.activeTurnId;
    const cancel = operations?.cancelAgentSessionTurn;
    if (
      elements === undefined ||
      typeof cancel !== "function" ||
      turnId === null ||
      turnId === undefined ||
      this.#cancelling ||
      this.options.isDisposed()
    ) {
      return;
    }
    this.#cancelling = true;
    this.options.onChange();
    const request = this.options.request(SESSION_COMMAND_DEADLINE_MS);
    try {
      const outcome = await cancel({
        sessionId: this.options.sessionId,
        turnId,
        signal: request.signal,
      });
      if (this.options.isDisposed()) return;
      const current = this.options.session.selected;
      if (current !== undefined) {
        this.options.session.applySessionView(sessionViewWithAcceptedTurn(current, outcome.turn));
      }
      this.options.session.startSessionStream();
    } catch (error) {
      if (!this.options.isDisposed()) {
        elements.sessionStatus.textContent = mutationOutcomeMayBeUnknown(error)
          ? "The cancellation response was uncertain. Branespace is reconciling the durable turn from Core and will not retry automatically."
          : commandError(error);
        await this.options.session.refreshSelectedSession();
      }
    } finally {
      request.finish();
      this.#cancelling = false;
      this.options.onChange();
    }
  }

  async submit(): Promise<void> {
    if (this.#controlsCheck) return;
    const elements = this.options.getElements();
    const profile = this.options.profiles.selectedProfile;
    if (!elements || !profile || this.#running || this.options.profiles.authorityChanging ||
      this.options.artifacts.importing || this.#uncertainLock || this.options.profiles.loading ||
      this.options.session.selected?.summary.activeTurnId != null || !elements.goal.value.trim()) return;
    if (profile.preset.family === BASIC_FAMILY) return this.submitWithControls();
    if (!this.options.runControls) {
      this.renderRunControlsNotice("Run controls are unavailable. Your message has not been sent. Open Run controls to check the policy and response selection.");
      return;
    }
    const checking = (this.#controlsCheck = this.options.request(SESSION_COMMAND_DEADLINE_MS));
    this.options.onChange();
    setRunActionLabel(elements.run, "Checking run controls…");
    try {
      if (!await this.options.profiles.confirmShellForSend(profile, checking.signal)) return;
      const snapshot = await waitForRunControls(this.options.runControls, checking.signal);
      if (this.options.isDisposed()) return;
      if (checking.signal.aborted || !this.options.profiles.selectedProfileMatches(profile) ||
          JSON.stringify(this.options.runControls.getSnapshot()) !== JSON.stringify(snapshot)) {
        renderNotice(elements.result, "Run controls check stopped. Your message has not been sent.", "warning");
        return;
      }
      const controls: RunRequestControls = {
        ...snapshot.controls,
        responseOperators: snapshot.controls.responseOperators === null ? null : [...snapshot.controls.responseOperators],
      };
      // Selection is captured only after the authoritative controls read. Once
      // accepted, the turn keeps this snapshot regardless of later controls edits.
      checking.finish();
      this.#controlsCheck = undefined;
      await this.submitWithControls(controls);
    } catch {
      if (!this.options.isDisposed()) this.renderRunControlsNotice(
        checking.signal.aborted ? "Run controls check stopped. Your message has not been sent."
          : "Run controls could not be checked. Your message has not been sent. Open Run controls and reload them, then send again.");
    } finally {
      checking.finish();
      if (this.#controlsCheck === checking) this.#controlsCheck = undefined;
      if (this.options.getElements()) {
        setRunActionLabel(this.options.getElements()!.run, this.#uncertainLock ? "Checking delivery" : "Send");
        this.options.onChange();
      }
    }
  }

  private renderRunControlsNotice(message: string): void {
    const elements = this.options.getElements();
    if (!elements) return;
    renderNotice(elements.result, message, "warning");
    if (!this.options.onOpenRunControls) return;
    const open = document.createElement("button");
    open.type = "button";
    open.className = "br-button agentic-secondary-action";
    open.textContent = "Open Run controls";
    open.addEventListener("click", this.options.onOpenRunControls, { signal: this.options.signal });
    elements.result.append(open);
  }

  private showSubmissionRefusal(error: unknown,
    profile: SelectableSequentialProfile, sessionId: string): void {
    const elements = this.options.getElements();
    if (!elements) return;
    if (isSkillReferenceRejection(error)) {
      renderNotice(elements.result, "Message not sent. Check the skill name. Pick an enabled skill from the suggestions or remove the reference. You can select up to 16 skills.", "warning");
      this.options.onChange();
      return;
    }
    if (error instanceof FunctionToolPreparationStorageBusyError) {
      renderNotice(elements.result, "The profile timed out waiting for database access. Your draft is ready to send again.", "warning");
      this.options.onChange();
      return;
    }
    if (this.options.profiles.selectedProfileMatches(profile) && this.options.sessionId === sessionId &&
      this.options.session.selected?.summary.sessionId === sessionId)
      this.options.profiles.toolProfiles?.profileToolsChanged();
    renderNotice(this.options.getElements()!.result, "Your message has not been sent.", "warning");
    this.options.onChange();
  }

  private async submitWithControls(runControls?: RunRequestControls): Promise<void> {
    const elements = this.options.getElements();
    const operations = durableSessionOperations(this.options.operations);
    const profile = this.options.profiles.selectedProfile;
    const companion = profile?.companion;
    const toolProfile = profile?.preset.family === FUNCTION_TOOL_FAMILY ? profile.preset : undefined;
    const toolOperations = this.options.operations?.functionTools;
    let toolSelection = this.options.profiles.toolProfiles?.selection;
    const modelId = this.options.profiles.selectedModelId;
    if (
      elements === undefined ||
      operations === undefined ||
      profile === undefined ||
      (toolProfile === undefined && companion === undefined) ||
      modelId === undefined ||
      (profile.preset.family !== BASIC_FAMILY && !runControls) ||
      (toolProfile === undefined && !profileSupportsConversationRun(profile)) ||
      (toolProfile !== undefined && (toolOperations === undefined || toolSelection === undefined)) ||
      !(toolProfile ? this.options.profiles.toolProfiles?.canPrepareForRun : this.options.profiles.currentAuthorityIsActive()) ||
      this.#running ||
      this.options.profiles.authorityChanging ||
      this.options.artifacts.importing ||
      this.#uncertainLock
    ) {
      return;
    }
    const sequentialPreset = profile.preset;
    if (toolProfile && (
      (toolProfile.executionProfile === CONTEXTUAL_FUNCTION_TOOLS && this.options.artifacts.submissionAttachments().length === 0) ||
      (toolProfile.executionProfile === TEXT_FUNCTION_TOOLS && this.options.artifacts.submissionAttachments().length > 0)
    )) {
      renderNotice(elements.result, toolProfile.executionProfile === CONTEXTUAL_FUNCTION_TOOLS
        ? "This older file Profile requires an attachment. Edit and save it in Settings → Profiles to make files optional."
        : "Choose a contextual tool Profile to include attached files.", "warning");
      return;
    }
    const goal = elements.goal.value;
    if (goal.trim().length === 0) {
      renderNotice(elements.result, "Enter a message for this session.", "error");
      return;
    }
    const session = this.options.session.selected;
    if (session === undefined) {
      renderNotice(
        elements.result,
        "This conversation has not finished loading. Refresh it before sending.",
        "error",
      );
      return;
    }
    if (session.summary.activeTurnId !== null) {
      renderNotice(
        elements.result,
        "This conversation is already working. Open another view to work in parallel.",
        "working",
      );
      return;
    }
    this.options.onFollow();
    this.#running = true;
    this.options.onChange();
    setRunActionLabel(elements.run, toolProfile ? "Checking tools…" : "Sending…");
    renderNotice(
      elements.result,
      toolProfile ? `Checking tools for ${sequentialPreset.displayName}…` : `Sending with ${sequentialPreset.displayName}…`,
      "working",
    );
    clearNode(elements.resultFacts);
    const submittedAttachments = this.options.artifacts.submissionAttachments();
    let request: BoundedRequest | undefined;
    try {
      if (toolProfile) {
        // Catalog preparation and permission inspection precede the existing
        // acceptance deadline; neither phase creates a conversation turn.
        const checking = (this.#toolPreflight = this.options.request(TOOL_PREFLIGHT_DEADLINE_MS));
        this.options.onChange();
        try {
          const prepared = await this.options.profiles.toolProfiles?.prepareForRun(checking.signal);
          if (this.options.isDisposed()) return;
          if (!prepared || checking.signal.aborted || !this.options.profiles.selectedProfileMatches(profile) ||
            JSON.stringify(prepared) !== JSON.stringify(toolSelection) ||
            this.options.session.selected?.summary.sessionId !== session.summary.sessionId ||
            this.options.session.selected.summary.activeTurnId !== null) {
            const reason = checking.signal.aborted ? "The tool check was cancelled or interrupted."
              : !this.options.profiles.selectedProfileMatches(profile) ? "The selected profile changed during the tool check. Check the profile before sending again."
              : this.options.session.selected?.summary.activeTurnId != null ? "This conversation is already working. Wait for its current turn to finish."
              : this.options.profiles.toolProfiles?.requiresAttention ? "Review the tool access details before continuing."
              : "The tool check did not complete for the selected profile. Check the profile before sending again.";
            renderNotice(elements.result, `Your message has not been sent. ${reason}`, "warning");
            return;
          }
          toolSelection = prepared;
        } finally {
          checking.finish();
          if (this.#toolPreflight === checking) this.#toolPreflight = undefined;
          this.options.onChange();
        }
        setRunActionLabel(elements.run, "Sending…");
        renderNotice(elements.result, `Sending with ${sequentialPreset.displayName}…`, "working");
      }
      request = this.options.request(toolProfile ? 45_000 : SESSION_COMMAND_DEADLINE_MS);
      let submission: AgentSessionTurnSubmissionOutcome;
      if (toolProfile && toolOperations && toolSelection) {
        submission = await toolOperations.submit({ ...toolSelection, sessionId: session.summary.sessionId, goalTextBlocks: [goal], attachments: submittedAttachments, attachmentEgressConfirmed: submittedAttachments.length > 0, signal: request.signal });
      } else {
        if (companion === undefined) throw new Error("Conversation Profile is unavailable.");
        submission = await operations.submitAgentSessionTurn({
          sessionId: session.summary.sessionId,
          presetId: companion.presetId,
          presetRevision: companion.revision,
          ...(sequentialPreset.family === BASIC_FAMILY ? {} : {
            sequentialPresetId: sequentialPreset.presetId,
            sequentialPresetRevision: sequentialPreset.revision,
            runControls,
          }),
          modelId,
          goalTextBlocks: [goal],
          attachments: submittedAttachments,
          attachmentEgressConfirmed: submittedAttachments.length > 0,
          signal: request.signal,
        });
      }
      if (this.options.isDisposed()) {
        return;
      }
      this.options.session.acceptTurn(session, submission.turn);
      if (toolProfile) this.options.functionToolRun?.start(submission.turn.turnId);
      elements.goal.value = "";
      this.options.artifacts.clearComposedAttachments();
      this.options.onDraftAccepted();
      this.options.artifacts.syncDefaultArtifactContext(this.options.session.selected!);
      this.options.onProjectionChanged(this.options.session.selected!);
      if (elements.sessionStatus.hidden) elements.sessionStatus.textContent = "Working…";
      this.options.onSpatialChanged();
      this.options.session.startSessionStream();
    } catch (error) {
      if (!this.options.isDisposed()) {
        if (isSubmissionRefusal(error)) {
          this.showSubmissionRefusal(error, profile, session.summary.sessionId);
        } else if (
          request !== undefined && (mutationAcceptanceWasConfirmed(error) ||
            mutationOutcomeMayBeUnknown(error))
        ) {
          this.#uncertainLock = true;
          if (toolProfile !== undefined && toolOperations !== undefined) {
            this.#pendingSubmission = {
              recover: (signal) => toolOperations.recoverSubmission({ sessionId: session.summary.sessionId, signal }),
              functionTools: true, profile, sessionId: session.summary.sessionId, knownPending: false,
            };
          } else {
            this.#pendingSubmission = {
              recover: (signal) => this.options.operations?.recoverAgentSessionTurnSubmission?.({
                sessionId: session.summary.sessionId, agentProviderId: sequentialPreset.agentProviderId, signal,
              }) ?? Promise.resolve(null),
              functionTools: false, profile, sessionId: session.summary.sessionId, knownPending: false,
            };
          }
          this.#submissionAcceptanceConfirmed =
            mutationAcceptanceWasConfirmed(error);
          this.renderSubmissionReconciliationNotice();
          // A lost acceptance response can mean Core has an active turn that
          // this projection has not observed yet. Open one bounded stream for
          // reconciliation even though the last known snapshot was idle.
          this.options.session.startSessionStream(true);
          await this.options.session.reconcileSubmittedTurn();
        } else {
          renderNotice(elements.result, commandError(error), "error");
        }
      }
    } finally {
      request?.finish();
      this.#running = false;
      if (this.options.getElements() !== undefined) {
        setRunActionLabel(
          this.options.getElements()!.run,
          this.#uncertainLock ? "Checking delivery" : "Send",
        );
        this.options.onChange();
      }
    }
  }
}


export function setRunActionLabel(button: HTMLButtonElement, label: string): void {
  const text = button.querySelector<HTMLElement>(".agentic-run-action__label");
  if (text !== null) text.textContent = label;
  button.setAttribute("aria-label", label === "Send" ? "Send message" : label);
}


export function waitForRunControls(source: RunRequestControlsSource, signal: AbortSignal) {
  return new Promise<Awaited<ReturnType<RunRequestControlsSource["refresh"]>>>((resolve, reject) => {
    const abort = () => reject(new DOMException("Run controls check stopped.", "AbortError"));
    if (signal.aborted) { abort(); return; }
    signal.addEventListener("abort", abort, { once: true });
    Promise.resolve().then(() => source.refresh({ signal })).then(resolve, reject)
      .finally(() => signal.removeEventListener("abort", abort));
  });
}
