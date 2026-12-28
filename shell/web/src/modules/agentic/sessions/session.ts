import type { AgenticViewOperations, AgentSessionActivity, AgentSessionSummary, AgentSessionTurn, AgentSessionView } from "../../../contracts/agents/agentic";
import type { SpatialSemanticNavigationTarget } from "../../../contracts/relevance/spatial";
import type { BoundedRequest } from "../lifecycle/requests";
import { setLoadingIndicator, type WorkspaceElements } from "../workspace/view";
import { queryError } from "../workspace/feedback";
import { durableSessionOperations, mergeSessionViews, readCompleteSession, sessionViewForExactTurn, sessionViewWithAcceptedTurn } from "./snapshot";
const QUERY_DEADLINE_MS = 8_000;
export const SESSION_ACTIVE_POLL_MS = 750;
const SESSION_INACTIVE_APPROVAL_FENCE_MS = 5_000;
interface SessionOptions {
  readonly operations: Pick<AgenticViewOperations, "getAgentSession" | "submitAgentSessionTurn" | "cancelAgentSessionTurn" | "streamAgentSession" | "getAgentSessionTurn"> | undefined;
  readonly sessionId: string;
  readonly getElements: () => WorkspaceElements | undefined;
  readonly isDisposed: () => boolean;
  readonly isActive: () => boolean;
  readonly isUncertain: () => boolean;
  readonly recoveryPollDelay?: () => number;
  readonly request: (deadlineMs: number) => BoundedRequest;
  readonly onSelected: (view: AgentSessionView) => void;
  readonly onActivity: (activity: AgentSessionActivity) => void;
  readonly activityCursors: () => ReadonlyMap<string, number>;
  readonly recoverSubmission: () => Promise<void>;
  readonly onReadFailed: () => void;
  readonly onChange: () => void;
}
/** Canonical reads, exact-turn materialization and reconnects for one durable session. */
export class SessionController {
  #selectedSession: AgentSessionView | undefined;
  #catalogSummary: AgentSessionSummary | undefined;
  #sessionReadSequence = 0;
  #sessionRead: BoundedRequest | undefined;
  #catalogChangedWhileReading = false;
  #waitingForReadRetry = false;
  #sessionSnapshotSequence = 0;
  #sessionPollTimer: number | undefined;
  #sessionStream: AbortController | undefined;
  #semanticNavigationSequence = 0;
  #semanticNavigationRequest: BoundedRequest | undefined;
  readonly #pendingSemanticTurns = new Map<string, AgentSessionTurn>();
  readonly #visibilityChanged = () => {
    if (this.options.isDisposed()) return;
    if (document.visibilityState === "hidden") this.deactivate();
    else if (!this.#sessionRead && (this.options.isActive() || this.hasPendingWork())) void this.refreshSelectedSession(true);
  };
  constructor(private readonly options: SessionOptions) {
    document.addEventListener("visibilitychange", this.#visibilityChanged);
  }
  get selected(): AgentSessionView | undefined { return this.#selectedSession; }
  acceptTurn(session: AgentSessionView, turn: AgentSessionTurn): AgentSessionView {
    // The stream can report this turn finishing before its Send receipt arrives.
    const current = this.#selectedSession;
    if (current?.turns.some(item => item.turnId === turn.turnId)) {
      return this.#selectedSession = mergeSessionViews(current, sessionViewForExactTurn(current, turn));
    }
    return this.#selectedSession = sessionViewWithAcceptedTurn(current ?? session, turn);
  }
  applySessionView(view: AgentSessionView): void {
    if (!this.options.getElements() || this.options.isDisposed() || view.summary.sessionId !== this.options.sessionId) return;
    this.#sessionSnapshotSequence += 1;
    this.#waitingForReadRetry = false;
    this.clearSessionPoll();
    let selected = mergeSessionViews(this.#selectedSession, view);
    for (const turn of this.#pendingSemanticTurns.values()) {
      selected = mergeSessionViews(selected, sessionViewForExactTurn(selected, turn));
    }
    this.#pendingSemanticTurns.clear();
    this.#selectedSession = selected;
    this.options.onSelected(selected);
  }
  deactivate(): void {
    this.clearSessionPoll();
    // A background transcript must not occupy a long-lived HTTP connection.
    // Core still owns its Run; bounded snapshots retain approval/terminal truth
    // and activation resumes transient activity from the existing cursor.
    this.stopSessionStream();
    if (this.hasPendingWork()) {
      this.scheduleSessionPoll(SESSION_INACTIVE_APPROVAL_FENCE_MS, true);
    }
  }
  dispose(): void {
    document.removeEventListener("visibilitychange", this.#visibilityChanged);
    this.stopSessionStream();
    this.clearSessionPoll();
    this.#sessionRead?.abort();
    this.#semanticNavigationRequest?.abort();
    this.#semanticNavigationRequest = undefined;
    this.#semanticNavigationSequence += 1;
    this.#pendingSemanticTurns.clear();
  }


  private showSessionLoading(label: string): void {
    const elements = this.options.getElements();
    if (elements === undefined) return;
    setLoadingIndicator(elements.sessionLoading, label, true);
    elements.sessionStatus.hidden = true;
    elements.reader.setAttribute("aria-busy", "true");
  }

  private hideSessionLoading(sequence: number): void {
    const elements = this.options.getElements();
    if (elements === undefined || sequence !== this.#sessionReadSequence) return;
    setLoadingIndicator(elements.sessionLoading, "Loading conversation…", false);
    elements.reader.removeAttribute("aria-busy");
  }

  private startSessionRead(): BoundedRequest {
    // Explicit reactivation and command reconciliation supersede an older read.
    this.#sessionRead?.abort();
    this.#catalogChangedWhileReading = false;
    this.#waitingForReadRetry = false;
    return this.#sessionRead = this.options.request(QUERY_DEADLINE_MS);
  }

  private supersededByCatalog(view: AgentSessionView): boolean {
    return this.#catalogChangedWhileReading && this.#selectedSession !== undefined &&
      (this.#catalogSummary === undefined ||
        this.#catalogSummary.revision > Math.max(view.summary.revision, this.#selectedSession.summary.revision));
  }

  private finishSessionRead(request: BoundedRequest): void {
    request.finish();
    if (this.#sessionRead !== request) return;
    this.#sessionRead = undefined;
    // The returned transcript may already cover every intervening revision.
    if (this.#catalogChangedWhileReading) this.observeCatalogSessionSummary(this.#catalogSummary);
  }

  async refreshSelectedSession(background = false): Promise<void> {
    const elements = this.options.getElements();
    const operations = durableSessionOperations(this.options.operations);
    const sessionId = this.options.sessionId;
    if (elements === undefined || this.options.isDisposed()) {
      return;
    }
    // An idle transcript can wait until the browser tab returns. A cold tab
    // with no catalog evidence still reads once to discover pending approvals.
    const knownSession = this.#selectedSession !== undefined || this.#catalogSummary !== undefined;
    if (background && document.visibilityState === "hidden" && knownSession && !this.hasPendingWork()) return;
    this.stopSessionStream();
    this.clearSessionPoll();
    const sequence = ++this.#sessionReadSequence;
    if (!background || this.#selectedSession === undefined) {
      this.showSessionLoading(
        this.#selectedSession === undefined ? "Loading conversation…" : "Refreshing conversation…",
      );
    }
    if (operations === undefined) {
      elements.sessionStatus.textContent = "Conversation unavailable.";
      elements.sessionStatus.hidden = false;
      elements.sessionStatus.title =
        "This page could not reattach its trusted Shell session.";
      this.hideSessionLoading(sequence);
      return;
    }
    const snapshotSequence = this.#sessionSnapshotSequence;
    const request = this.startSessionRead();
    elements.sessionStatus.setAttribute("aria-busy", "true");
    try {
      void this.options.recoverSubmission();
      const view = await readCompleteSession(operations, sessionId, request.signal);
      if (
        sequence !== this.#sessionReadSequence ||
        snapshotSequence !== this.#sessionSnapshotSequence ||
        this.supersededByCatalog(view) ||
        this.options.isDisposed()
      ) {
        return;
      }
      this.applySessionView(view);
      if (this.#sessionStream === undefined) this.startSessionStream(true);
    } catch (error) {
      if (
        sequence === this.#sessionReadSequence &&
        snapshotSequence === this.#sessionSnapshotSequence &&
        !this.options.isDisposed()
      ) {
        elements.sessionStatus.textContent = "Reconnecting…";
        elements.sessionStatus.hidden = false;
        elements.sessionStatus.title = queryError(error);
        const activeTurnState =
          this.#selectedSession?.summary.activeTurnState;
        if (
          background ||
          this.#catalogChangedWhileReading ||
          (activeTurnState !== null && activeTurnState !== undefined) ||
          this.options.isUncertain()
        ) {
          this.#waitingForReadRetry = true;
          this.scheduleSessionPoll(
            this.isVisible()
              ? this.activePollDelay()
              : SESSION_INACTIVE_APPROVAL_FENCE_MS,
            !this.isVisible(),
          );
        }
        this.options.onReadFailed();
      }
    } finally {
      this.finishSessionRead(request);
      if (sequence === this.#sessionReadSequence && this.options.getElements() !== undefined) {
        elements.sessionStatus.removeAttribute("aria-busy");
        this.hideSessionLoading(sequence);
        this.options.onChange();
      }
    }
  }

  scheduleSessionPoll(
    delayMs: number,
    allowInactiveApprovalFence = false,
  ): void {
    this.clearSessionPoll();
    if (
      (!this.options.isActive() && !allowInactiveApprovalFence && !this.hasPendingWork()) ||
      this.options.isDisposed()
    ) {
      return;
    }
    this.#sessionPollTimer = window.setTimeout(() => {
      this.#sessionPollTimer = undefined;
      // A receipt check may come due before the transcript request completes.
      if (!this.#sessionRead) void this.refreshSelectedSession(true);
      else {
        this.scheduleSessionPoll(delayMs, allowInactiveApprovalFence);
        if (this.options.isUncertain()) void this.options.recoverSubmission();
      }
    }, this.isVisible() ? delayMs : Math.max(delayMs, SESSION_INACTIVE_APPROVAL_FENCE_MS));
  }

  clearSessionPoll(): void {
    if (this.#sessionPollTimer !== undefined) {
      window.clearTimeout(this.#sessionPollTimer);
      this.#sessionPollTimer = undefined;
    }
  }

  observeCatalogSessionSummary(
    summary: AgentSessionSummary | undefined,
  ): void {
    if (this.options.isDisposed() || (summary !== undefined && summary.sessionId !== this.options.sessionId)) {
      return;
    }
    this.#catalogSummary = summary;
    // Keep the latest revision, but let the failed read's retry timer fire.
    if (this.#waitingForReadRetry && this.#sessionPollTimer !== undefined) return;
    if (this.#sessionRead) {
      this.#catalogChangedWhileReading = true;
      return;
    }
    const selected = this.#selectedSession?.summary;
    if (selected === undefined &&
      (this.options.getElements() === undefined || this.isVisible() || !this.hasPendingWork())) {
      return;
    }
    if (selected === undefined || summary === undefined || summary.revision > selected.revision) {
      if (this.isVisible()) void this.refreshSelectedSession(true);
      // Coalesce catalog changes without postponing an existing background
      // read. New turns and generated titles also arrive while a view is idle.
      else if (this.#sessionPollTimer === undefined) {
        this.scheduleSessionPoll(SESSION_INACTIVE_APPROVAL_FENCE_MS, true);
      }
    }
  }

  async revealSemanticTarget(
    target: SpatialSemanticNavigationTarget,
  ): Promise<void> {
    const readTurn = this.options.operations?.getAgentSessionTurn;
    if (
      typeof readTurn !== "function" ||
      this.options.isDisposed() ||
      target.sessionId !== this.options.sessionId
    ) {
      return;
    }
    const sequence = ++this.#semanticNavigationSequence;
    this.#semanticNavigationRequest?.abort();
    const request = this.options.request(QUERY_DEADLINE_MS);
    this.#semanticNavigationRequest = request;
    try {
      const turn = await readTurn({
        sessionId: target.sessionId,
        turnId: target.turnId,
        signal: request.signal,
      });
      if (
        sequence !== this.#semanticNavigationSequence ||
        this.options.isDisposed() ||
        turn.sessionId !== this.options.sessionId ||
        turn.turnId !== target.turnId ||
        (turn.submittedMessageId !== target.messageBraneId &&
          turn.outputMessageId !== target.messageBraneId)
      ) {
        return;
      }
      const selected = this.#selectedSession;
      if (selected === undefined) {
        this.#pendingSemanticTurns.set(turn.turnId, turn);
        return;
      }
      this.applySessionView(sessionViewForExactTurn(selected, turn));
    } catch {
      // The host's exact DOM observer is the navigation acknowledgement. A
      // failed or mismatched bounded Core reread therefore remains false.
    } finally {
      request.finish();
      if (this.#semanticNavigationRequest === request) {
        this.#semanticNavigationRequest = undefined;
      }
    }
  }

  async reconcileSubmittedTurn(): Promise<void> {
    const elements = this.options.getElements();
    const operations = durableSessionOperations(this.options.operations);
    if (elements === undefined || operations === undefined || this.options.isDisposed()) return;

    const sequence = ++this.#sessionReadSequence;
    const snapshotSequence = this.#sessionSnapshotSequence;
    const request = this.startSessionRead();
    if (this.#selectedSession === undefined) this.showSessionLoading("Refreshing conversation…");
    elements.sessionStatus.setAttribute("aria-busy", "true");
    try {
      void this.options.recoverSubmission();
      const view = await readCompleteSession(operations, this.options.sessionId, request.signal);
      if (
        sequence !== this.#sessionReadSequence ||
        snapshotSequence !== this.#sessionSnapshotSequence ||
        this.supersededByCatalog(view) ||
        this.options.isDisposed()
      ) {
        return;
      }
      this.applySessionView(view);
      if (this.#sessionStream === undefined) this.startSessionStream();
    } catch (error) {
      if (
        sequence === this.#sessionReadSequence &&
        snapshotSequence === this.#sessionSnapshotSequence &&
        !this.options.isDisposed()
      ) {
        elements.sessionStatus.textContent = "Reconnecting…";
        elements.sessionStatus.hidden = false;
        elements.sessionStatus.title = queryError(error);
        // The current stream may be half-open or otherwise unable to deliver a
        // newer snapshot. A bounded read-only poll is safe and will replace it;
        // any intervening stream snapshot cancels this timer in applySessionView.
        this.#waitingForReadRetry = true;
        this.scheduleSessionPoll(this.activePollDelay());
      }
    } finally {
      this.finishSessionRead(request);
      if (sequence === this.#sessionReadSequence && this.options.getElements() !== undefined) {
        elements.sessionStatus.removeAttribute("aria-busy");
        this.hideSessionLoading(sequence);
        this.options.onChange();
      }
    }
  }

  startSessionStream(allowTerminalReplay = false): void {
    const operations = durableSessionOperations(this.options.operations);
    if (this.options.isDisposed() || operations === undefined) return;
    if (
      !allowTerminalReplay &&
      this.#selectedSession?.summary.activeTurnState === null &&
      !this.options.isUncertain()
    ) {
      return;
    }
    const stream = operations.streamAgentSession;
    if (!this.isVisible()) {
      if (this.hasPendingWork()) {
        this.scheduleSessionPoll(SESSION_INACTIVE_APPROVAL_FENCE_MS, true);
      }
      return;
    }
    if (typeof stream !== "function") {
      if (
        this.#selectedSession?.summary.activeTurnState !== null ||
        this.options.isUncertain()
      ) {
        this.scheduleSessionPoll(this.activePollDelay());
      }
      return;
    }
    this.stopSessionStream();
    const controller = new AbortController();
    this.#sessionStream = controller;
    void stream({
      sessionId: this.options.sessionId,
      activityAfterByTurn: Object.fromEntries(this.options.activityCursors()),
      signal: controller.signal,
      onSnapshot: (snapshot) => {
        if (controller.signal.aborted || this.options.isDisposed()) return;
        this.applySessionView(snapshot);
      },
      onActivity: (activity) => {
        if (controller.signal.aborted || this.options.isDisposed()) return;
        this.options.onActivity(activity);
      },
    })
      .catch(() => undefined)
      .finally(() => {
        if (this.#sessionStream !== controller) return;
        this.#sessionStream = undefined;
        if (
          !controller.signal.aborted &&
          !this.options.isDisposed() &&
          (this.#selectedSession?.summary.activeTurnState !== null ||
            this.options.isUncertain())
        ) {
          this.scheduleSessionPoll(
            this.isVisible()
              ? this.activePollDelay()
              : SESSION_INACTIVE_APPROVAL_FENCE_MS,
            !this.isVisible(),
          );
        }
      });
  }

  private stopSessionStream(): void {
    this.#sessionStream?.abort();
    this.#sessionStream = undefined;
  }

  private isVisible(): boolean {
    return this.options.isActive() && document.visibilityState !== "hidden";
  }

  private hasPendingWork(): boolean {
    const selected = this.#selectedSession?.summary;
    const catalog = this.#catalogSummary;
    return selected?.activeTurnId != null || this.options.isUncertain() ||
      (catalog?.activeTurnId != null && (selected === undefined || catalog.revision > selected.revision));
  }

  private activePollDelay(): number {
    return this.options.isUncertain() ? this.options.recoveryPollDelay?.() ?? SESSION_ACTIVE_POLL_MS : SESSION_ACTIVE_POLL_MS;
  }
}
