import type {
  Disposable,
  FrontendContributionModule,
  FrontendModuleRuntime,
  FrontendViewContext,
  FrontendViewController,
} from "../../composition/contracts";
import type {
  AgenticHostOperations,
  AgenticRuntimeOperations,
  AgenticViewOperations,
  AgentSessionActivity,
  AgentSessionLiveActivity,
  AgentSessionLiveActivityItem,
  AgentSessionSummary,
  AgentSessionTurn,
  AgentSessionView,
  ImportedLocalArtifact,
  ModelOnlyCompositionPreset,
  ModelOnlyCompositionPresetCatalog,
  ModelOnlyRunAuthority,
  ProviderAccountModel,
} from "../../contracts/agentic";
import {
  AGENTIC_SPATIAL_EXTENSION_TARGET,
  type AgenticSpatialSurfaceV1,
  type SpatialSemanticNavigationTarget,
  type SpatialSemanticNeighborhood,
  type SpatialSemanticNeighborhoodFreshness,
} from "../../contracts/spatial";
import {
  AGENTIC_FRONTEND_MODULE_ID,
  AGENTIC_WORKSPACE_CONTRIBUTION_ID,
} from "./descriptor";
import {
  buildWorkspace,
  clearNode,
  clearSelect,
  option,
  type WorkspaceElements,
} from "./view";
import {
  createAttachmentPreviewUrl,
  renderAttachments,
  revokeAttachmentPreviewUrl,
} from "./attachments";
import {
  appendTechnicalFact,
  agentSessionExecutionProfile,
  authorityIsActiveForExecutionProfile,
  authoritySelection,
  collectSpatialItems,
  commandError,
  mutationAcceptanceWasConfirmed,
  mutationOutcomeMayBeUnknown,
  queryError,
  renderAuthority,
  renderAuthorityError,
  renderAuthorityPending,
  renderAgentSession,
  renderModelCatalog,
  renderModelFallback,
  renderModelPending,
  renderNotice,
  renderProfileUnavailable,
  renderProviderAccountCatalog,
} from "./rendering";
import "./agentic.css";
import "./attachments.css";

const QUERY_DEADLINE_MS = 8_000;
const MODEL_CATALOG_DEADLINE_MS = 12_000;
const ARTIFACT_IMPORT_DEADLINE_MS = 60_000;
const SESSION_COMMAND_DEADLINE_MS = 15_000;
const SESSION_ACTIVE_POLL_MS = 750;
const MAX_SESSION_PAGES = 20;
const MAX_COMPOSED_ARTIFACTS = 8;
const MAX_ARTIFACT_BYTES = 16 * 1024 * 1024;
const MAX_SPATIAL_NEIGHBORS = 12;

export interface AgenticModuleBindings {
  readonly runtime: AgenticRuntimeOperations;
  readonly commands: AgenticHostOperations | undefined;
  readonly subscribeAgentSessionSummary?: (
    sessionId: string,
    listener: (summary: AgentSessionSummary | undefined) => void,
  ) => Disposable;
  readonly subscribeCoreConfigurationInvalidation?: (
    listener: (preferredPresetId?: string) => void,
  ) => Disposable;
  readonly subscribeSpatialCandidateCorpusInvalidation?: (
    listener: (
      observation: "changed" | "unavailable" | "recovered",
    ) => void,
  ) => Disposable;
  readonly subscribeSemanticNavigationTargets?: (
    viewId: string,
    listener: (target: SpatialSemanticNavigationTarget) => void | Promise<void>,
  ) => Disposable;
  readonly onSessionSnapshot?: (
    viewId: string,
    summary: AgentSessionSummary,
  ) => void;
  readonly onForkResponse?: (request: {
    readonly sourceViewId: string;
    readonly sourceSessionId: string;
    readonly sourceTurnId: string;
    readonly responseText: string;
  }) => Promise<void>;
  readonly onNavigateSemanticTarget?: (
    target: SpatialSemanticNavigationTarget,
  ) => Promise<boolean>;
}

export function createAgenticModule(
  bindings: AgenticModuleBindings,
): FrontendContributionModule {
  return {
    apiVersion: 1,
    activate(): FrontendModuleRuntime {
      let disposed = false;
      const spatialCandidateGeneration = new SpatialCandidateGeneration();
      const spatialNeighborhoodQueryLane = new SpatialNeighborhoodQueryLane();
      const corpusSubscription =
        bindings.subscribeSpatialCandidateCorpusInvalidation?.((observation) =>
          spatialCandidateGeneration.observeCorpus(observation),
        );
      return {
        createView(contributionId, context) {
          if (
            disposed ||
            contributionId !== AGENTIC_WORKSPACE_CONTRIBUTION_ID
          ) {
            throw new Error("Agentic workspace contribution is unavailable.");
          }
          return new AgenticWorkspaceController(
            bindings,
            context,
            spatialCandidateGeneration,
            spatialNeighborhoodQueryLane,
          );
        },
        dispose() {
          disposed = true;
          corpusSubscription?.dispose();
          spatialCandidateGeneration.dispose();
        },
      };
    },
  };
}

/**
 * The backend semantic-provider lane is deliberately single-flight. Keep the
 * Shell's read-only projections in the same order so a tab activation cannot
 * race the previous tab's bounded query.
 */
class SpatialNeighborhoodQueryLane {
  #tail: Promise<void> = Promise.resolve();

  invoke<T>(
    operation: () => Promise<T>,
    isEligible: () => boolean,
  ): Promise<T> {
    const invocation = this.#tail.then(() => {
      if (!isEligible()) throw inactiveSpatialQueryError();
      return operation();
    });
    this.#tail = invocation.then(
      () => undefined,
      () => undefined,
    );
    return invocation;
  }
}

function inactiveSpatialQueryError(): DOMException {
  return new DOMException(
    "Spatial semantic query is no longer owned by the active view.",
    "AbortError",
  );
}

/**
 * Ephemeral invalidation only. Core remains the source of candidate truth and
 * every listener re-reads the existing bounded neighborhood projection.
 */
class SpatialCandidateGeneration {
  readonly #summaries = new Map<string, AgentSessionSummary>();
  readonly #listeners = new Set<(available: boolean) => void>();
  #available = true;

  observe(summary: AgentSessionSummary): void {
    const previous = this.#summaries.get(summary.sessionId);
    this.#summaries.set(summary.sessionId, summary);
    if (!spatialCandidateSetChanged(previous, summary)) return;
    if (this.#available) this.#notify(true);
  }

  subscribe(listener: (available: boolean) => void): Disposable {
    this.#listeners.add(listener);
    if (!this.#available) listener(false);
    return {
      dispose: () => {
        this.#listeners.delete(listener);
      },
    };
  }

  observeCorpus(
    observation: "changed" | "unavailable" | "recovered",
  ): void {
    if (observation === "unavailable") {
      if (!this.#available) return;
      this.#available = false;
      this.#notify(false);
      return;
    }
    if (observation === "changed" && !this.#available) return;
    this.#available = true;
    this.#notify(true);
  }

  isAvailable(): boolean {
    return this.#available;
  }

  dispose(): void {
    this.#listeners.clear();
    this.#summaries.clear();
    this.#available = false;
  }

  #notify(available: boolean): void {
    for (const listener of [...this.#listeners]) listener(available);
  }
}

function spatialCandidateSetChanged(
  previous: AgentSessionSummary | undefined,
  next: AgentSessionSummary,
): boolean {
  if (previous === undefined) {
    return !next.archived && next.latestTurnState === "completed";
  }
  if (previous.archived !== next.archived) {
    // A session can have older completed turns even when its latest turn did
    // not complete. Conservatively invalidate when a non-empty session enters
    // or leaves the bounded candidate population.
    return previous.turnCount > 0 || next.turnCount > 0;
  }
  if (next.archived || next.latestTurnState !== "completed") {
    return false;
  }
  return (
    previous.latestTurnState !== "completed" ||
    previous.latestTurnId !== next.latestTurnId ||
    previous.turnCount !== next.turnCount
  );
}

interface BoundedRequest {
  readonly signal: AbortSignal;
  abort(): void;
  finish(): void;
}

class AgenticWorkspaceController implements FrontendViewController {
  readonly kind = "dom" as const;
  readonly #lifecycle = new AbortController();
  readonly #requests = new Set<AbortController>();
  readonly #operations: AgenticViewOperations | undefined;
  readonly #sessionId: string;
  readonly #initialDraftText: string;
  readonly #onSessionSnapshot:
    | ((viewId: string, summary: AgentSessionSummary) => void)
    | undefined;
  readonly #onForkResponse:
    | ((request: {
        readonly sourceViewId: string;
        readonly sourceSessionId: string;
        readonly sourceTurnId: string;
        readonly responseText: string;
      }) => Promise<void>)
    | undefined;
  readonly #onNavigateSemanticTarget:
    | ((target: SpatialSemanticNavigationTarget) => Promise<boolean>)
    | undefined;
  readonly #spatialCandidateGeneration: SpatialCandidateGeneration;
  readonly #spatialNeighborhoodQueryLane: SpatialNeighborhoodQueryLane;
  readonly #spatialListeners = new Set<() => void>();
  readonly #sessionSummarySubscription: Disposable | undefined;
  readonly #coreConfigurationSubscription: Disposable | undefined;
  #spatialCandidateSubscription: Disposable | undefined;
  #semanticNavigationSubscription: Disposable | undefined;
  #semanticNavigationRequest: BoundedRequest | undefined;
  #semanticNavigationSequence = 0;
  readonly #pendingSemanticTurns = new Map<string, AgentSessionTurn>();
  #spatialNeighborhood: SpatialSemanticNeighborhood | null = null;
  #spatialNeighborhoodFreshness: SpatialSemanticNeighborhoodFreshness =
    "unavailable";
  #spatialNeighborhoodQueryKey: string | undefined;
  #spatialNeighborhoodSequence = 0;
  #spatialNeighborhoodRequest: BoundedRequest | undefined;
  #elements: WorkspaceElements | undefined;
  #catalog: ModelOnlyCompositionPresetCatalog | undefined;
  #selectedPreset: ModelOnlyCompositionPreset | undefined;
  #selectedModelId: string | undefined;
  #authority: ModelOnlyRunAuthority | undefined;
  #disposed = false;
  #presetSequence = 0;
  #modelSequence = 0;
  #authoritySequence = 0;
  #running = false;
  #authorityChanging = false;
  #importingArtifacts = false;
  #cancelling = false;
  #uncertainLock = false;
  #uncertainTurnCount: number | undefined;
  #submissionAcceptanceConfirmed = false;
  #attachments: ImportedLocalArtifact[] = [];
  readonly #attachmentPreviewUrls = new Map<string, string>();
  #selectedSession: AgentSessionView | undefined;
  #sessionReadSequence = 0;
  #sessionSnapshotSequence = 0;
  #sessionPollTimer: number | undefined;
  #sessionStream: AbortController | undefined;
  readonly #liveActivityByTurn = new Map<string, AgentSessionLiveActivity>();
  readonly #activityCursorByTurn = new Map<string, number>();
  #active = false;

  constructor(
    bindings: AgenticModuleBindings,
    readonly context: FrontendViewContext,
    spatialCandidateGeneration: SpatialCandidateGeneration,
    spatialNeighborhoodQueryLane: SpatialNeighborhoodQueryLane,
  ) {
    const viewState = requireAgenticViewState(context.view.state);
    this.#sessionId = viewState.sessionId;
    this.#initialDraftText = viewState.draftText;
    this.#onSessionSnapshot = bindings.onSessionSnapshot;
    this.#onForkResponse = bindings.onForkResponse;
    this.#onNavigateSemanticTarget = bindings.onNavigateSemanticTarget;
    this.#spatialCandidateGeneration = spatialCandidateGeneration;
    this.#spatialNeighborhoodQueryLane = spatialNeighborhoodQueryLane;
    this.#operations = bindings.commands?.bindAgenticView({
      moduleId: AGENTIC_FRONTEND_MODULE_ID,
      viewId: context.view.id,
    });
    this.#sessionSummarySubscription = bindings.subscribeAgentSessionSummary?.(
      this.#sessionId,
      (summary) => this.observeCatalogSessionSummary(summary),
    );
    this.#coreConfigurationSubscription =
      bindings.subscribeCoreConfigurationInvalidation?.((preferredPresetId) => {
        if (this.#elements !== undefined && !this.#disposed) {
          void this.refreshPresets(preferredPresetId);
        }
      });
    this.#spatialCandidateSubscription = spatialCandidateGeneration.subscribe(
      (available) => {
        if (available) {
          this.invalidateSpatialNeighborhood();
        } else {
          this.degradeSpatialNeighborhood();
        }
      },
    );
    this.#semanticNavigationSubscription =
      bindings.subscribeSemanticNavigationTargets?.(
        context.view.id,
        (target) => this.revealSemanticTarget(target),
      );
  }

  mount(container: HTMLElement): Disposable {
    if (this.#disposed || this.context.abortSignal.aborted) {
      throw new Error("Agentic workspace was closed before mount.");
    }
    const elements = buildWorkspace(this.context.view.id);
    this.#elements = elements;
    elements.goal.value = this.#initialDraftText;
    container.append(elements.root);
    this.context.extensions.createOutlet<AgenticSpatialSurfaceV1>({
      target: AGENTIC_SPATIAL_EXTENSION_TARGET,
      instanceId: "agentic-spatial-surface",
      container: elements.spatialOutlet,
      cardinality: "one",
      getSnapshot: () => this.spatialSurface(elements),
    });
    this.context.abortSignal.addEventListener("abort", () => this.abortRequests(), {
      once: true,
      signal: this.#lifecycle.signal,
    });
    elements.profile.addEventListener(
      "change",
      () => void this.selectProfile(elements.profile.value),
      { signal: this.#lifecycle.signal },
    );
    elements.model.addEventListener(
      "change",
      () => void this.selectModel(elements.model.value),
      { signal: this.#lifecycle.signal },
    );
    elements.authorize.addEventListener(
      "click",
      () => void this.changeAuthority("grant"),
      { signal: this.#lifecycle.signal },
    );
    elements.revoke.addEventListener(
      "click",
      () => void this.changeAuthority("revoke"),
      { signal: this.#lifecycle.signal },
    );
    elements.goal.addEventListener("input", () => this.updateCommandAvailability(), {
      signal: this.#lifecycle.signal,
    });
    elements.attachments.addEventListener(
      "change",
      () => {
        const files = Array.from(elements.attachments.files ?? []);
        elements.attachments.value = "";
        void this.importFiles(files);
      },
      { signal: this.#lifecycle.signal },
    );
    elements.attachmentList.addEventListener(
      "click",
      (event) => {
        const target = event.target;
        if (!(target instanceof HTMLButtonElement)) {
          return;
        }
        const artifactId = target.dataset.artifactId;
        if (artifactId !== undefined) {
          this.removeAttachment(artifactId);
        }
      },
      { signal: this.#lifecycle.signal },
    );
    elements.attachmentConsentInput.addEventListener(
      "change",
      () => this.updateCommandAvailability(),
      { signal: this.#lifecycle.signal },
    );
    elements.form.addEventListener(
      "submit",
      (event) => {
        event.preventDefault();
        void this.submit();
      },
      { signal: this.#lifecycle.signal },
    );
    elements.refreshHistory.addEventListener(
      "click",
      () => void this.refreshSelectedSession(),
      { signal: this.#lifecycle.signal },
    );
    elements.cancelTurn.addEventListener(
      "click",
      () => void this.cancelActiveTurn(),
      { signal: this.#lifecycle.signal },
    );
    elements.history.addEventListener(
      "click",
      (event) => {
        const target = event.target;
        const button =
          target instanceof Element
            ? target.closest<HTMLButtonElement>("button[data-message-action]")
            : null;
        if (button === null || !elements.history.contains(button)) return;
        void this.handleMessageAction(button);
      },
      { signal: this.#lifecycle.signal },
    );
    this.updateCommandAvailability();
    void this.refreshPresets();
    return { dispose: () => this.unmount() };
  }

  activate(): void {
    const wasActive = this.#active;
    this.#active = true;
    this.#elements?.root.removeAttribute("aria-hidden");
    if (!wasActive) {
      this.#spatialNeighborhoodQueryKey = undefined;
      this.#spatialNeighborhoodFreshness =
        this.#spatialNeighborhood === null ? "unavailable" : "refreshing";
      this.notifySpatialChange();
      void this.refreshSelectedSession();
    }
  }

  deactivate(): void {
    this.#active = false;
    this.stopSessionStream();
    this.clearSessionPoll();
    this.releaseSpatialNeighborhood();
    this.#elements?.root.setAttribute("aria-hidden", "true");
  }

  dispose(): void {
    if (this.#disposed) {
      return;
    }
    this.#disposed = true;
    this.unmount();
  }

  private unmount(): void {
    this.stopSessionStream();
    this.clearSessionPoll();
    this.abortRequests();
    this.#lifecycle.abort();
    this.#spatialCandidateSubscription?.dispose();
    this.#spatialCandidateSubscription = undefined;
    this.#sessionSummarySubscription?.dispose();
    this.#coreConfigurationSubscription?.dispose();
    this.#semanticNavigationSubscription?.dispose();
    this.#semanticNavigationSubscription = undefined;
    this.#semanticNavigationRequest?.abort();
    this.#semanticNavigationRequest = undefined;
    this.#semanticNavigationSequence += 1;
    this.#pendingSemanticTurns.clear();
    this.#spatialListeners.clear();
    this.#spatialNeighborhoodSequence += 1;
    this.#spatialNeighborhoodRequest = undefined;
    for (const previewUrl of this.#attachmentPreviewUrls.values()) {
      revokeAttachmentPreviewUrl(previewUrl);
    }
    this.#attachmentPreviewUrls.clear();
    this.#elements?.root.remove();
    this.#elements = undefined;
  }

  private abortRequests(): void {
    for (const request of this.#requests) {
      request.abort();
    }
    this.#requests.clear();
  }

  private request(deadlineMs: number): BoundedRequest {
    const controller = new AbortController();
    this.#requests.add(controller);
    const timeout = window.setTimeout(() => controller.abort(), deadlineMs);
    const parentAbort = () => controller.abort();
    this.context.abortSignal.addEventListener("abort", parentAbort, { once: true });
    return {
      signal: controller.signal,
      abort: () => controller.abort(),
      finish: () => {
        window.clearTimeout(timeout);
        this.context.abortSignal.removeEventListener("abort", parentAbort);
        this.#requests.delete(controller);
      },
    };
  }

  private async refreshSelectedSession(): Promise<void> {
    const elements = this.#elements;
    const operations = durableSessionOperations(this.#operations);
    const sessionId = this.#sessionId;
    if (
      elements === undefined ||
      operations === undefined ||
      this.#disposed
    ) {
      return;
    }
    this.stopSessionStream();
    this.clearSessionPoll();
    const sequence = ++this.#sessionReadSequence;
    const snapshotSequence = this.#sessionSnapshotSequence;
    const request = this.request(QUERY_DEADLINE_MS);
    elements.refreshHistory.disabled = true;
    elements.sessionStatus.setAttribute("aria-busy", "true");
    if (this.#selectedSession === undefined) {
      elements.sessionStatus.textContent = "Loading…";
    }
    try {
      const view = await readCompleteSession(operations, sessionId, request.signal);
      if (
        sequence !== this.#sessionReadSequence ||
        snapshotSequence !== this.#sessionSnapshotSequence ||
        this.#disposed
      ) {
        return;
      }
      this.applySessionView(view);
      if (this.#sessionStream === undefined) this.startSessionStream();
    } catch (error) {
      if (
        sequence === this.#sessionReadSequence &&
        snapshotSequence === this.#sessionSnapshotSequence &&
        !this.#disposed
      ) {
        elements.sessionStatus.textContent = "Reconnecting…";
        elements.sessionStatus.title = queryError(error);
        if (this.#selectedSession?.summary.activeTurnState !== null) {
          this.scheduleSessionPoll(SESSION_ACTIVE_POLL_MS);
        }
        if (this.#active && this.#spatialNeighborhoodFreshness === "refreshing") {
          this.#spatialNeighborhoodFreshness =
            this.#spatialNeighborhood === null ? "unavailable" : "degraded";
          this.notifySpatialChange();
        }
      }
    } finally {
      request.finish();
      if (sequence === this.#sessionReadSequence && this.#elements !== undefined) {
        elements.sessionStatus.removeAttribute("aria-busy");
        this.#elements.refreshHistory.disabled = false;
        this.updateCommandAvailability();
      }
    }
  }

  private scheduleSessionPoll(delayMs: number): void {
    this.clearSessionPoll();
    if (!this.#active || this.#disposed) {
      return;
    }
    this.#sessionPollTimer = window.setTimeout(() => {
      this.#sessionPollTimer = undefined;
      void this.refreshSelectedSession();
    }, delayMs);
  }

  private clearSessionPoll(): void {
    if (this.#sessionPollTimer !== undefined) {
      window.clearTimeout(this.#sessionPollTimer);
      this.#sessionPollTimer = undefined;
    }
  }

  private observeCatalogSessionSummary(
    summary: AgentSessionSummary | undefined,
  ): void {
    const selected = this.#selectedSession?.summary;
    if (!this.#active || this.#disposed || selected === undefined) return;
    if (
      summary === undefined ||
      (summary.sessionId === selected.sessionId &&
        summary.revision > selected.revision)
    ) {
      void this.refreshSelectedSession();
    }
  }

  private applySessionView(view: AgentSessionView): void {
    const elements = this.#elements;
    if (
      elements === undefined ||
      this.#disposed ||
      view.summary.sessionId !== this.#sessionId
    ) {
      return;
    }
    this.#sessionSnapshotSequence += 1;
    this.clearSessionPoll();
    let selected = mergeSessionViews(this.#selectedSession, view);
    for (const turn of this.#pendingSemanticTurns.values()) {
      selected = mergeSessionViews(selected, sessionViewForExactTurn(selected, turn));
    }
    this.#pendingSemanticTurns.clear();
    this.#selectedSession = selected;
    const retainedTurnIds = new Set(selected.turns.map((turn) => turn.turnId));
    for (const turnId of this.#activityCursorByTurn.keys()) {
      if (!retainedTurnIds.has(turnId)) this.#activityCursorByTurn.delete(turnId);
    }
    for (const turn of selected.turns) {
      if (!isTerminalSessionTurn(turn)) continue;
      const activity = this.#liveActivityByTurn.get(turn.turnId);
      if (activity !== undefined && activity.outputText.length > 0) {
        // Deltas are provisional. Once Core settles a turn, only its durable
        // output may remain visible. Safe status/reasoning/tool summaries can
        // stay in this browser projection for context until it is refreshed.
        this.#liveActivityByTurn.set(turn.turnId, {
          outputText: "",
          items: activity.items,
        });
      }
    }
    if (
      this.#uncertainTurnCount !== undefined &&
      selected.summary.turnCount > this.#uncertainTurnCount
    ) {
      this.#uncertainLock = false;
      this.#uncertainTurnCount = undefined;
      this.#submissionAcceptanceConfirmed = false;
      this.clearComposedAttachments();
      elements.goal.value = "";
    }
    this.context.setTitle(selected.summary.title);
    this.#spatialCandidateGeneration.observe(selected.summary);
    this.#onSessionSnapshot?.(this.context.view.id, selected.summary);
    renderAgentSession(elements, selected, this.#liveActivityByTurn);
    if (this.#uncertainLock) {
      renderNotice(
        elements.result,
        this.#submissionAcceptanceConfirmed
          ? "Core accepted the message. Reconnecting to its durable conversation…"
          : "The acceptance response was uncertain and no new turn is yet visible. Branespace will not resubmit automatically.",
        "working",
      );
    }
    elements.sessionStatus.textContent = sessionStatusText(selected.summary);
    elements.sessionStatus.removeAttribute("title");
    elements.sessionStatus.removeAttribute("aria-busy");
    elements.status.textContent =
      selected.summary.activeTurnState === null ? "Ready" : "Working";
    this.refreshSpatialNeighborhood(selected);
    this.notifySpatialChange();
    this.updateCommandAvailability();
  }

  private async revealSemanticTarget(
    target: SpatialSemanticNavigationTarget,
  ): Promise<void> {
    const readTurn = this.#operations?.getAgentSessionTurn;
    if (
      typeof readTurn !== "function" ||
      this.#disposed ||
      target.sessionId !== this.#sessionId
    ) {
      return;
    }
    const sequence = ++this.#semanticNavigationSequence;
    this.#semanticNavigationRequest?.abort();
    const request = this.request(QUERY_DEADLINE_MS);
    this.#semanticNavigationRequest = request;
    try {
      const turn = await readTurn({
        sessionId: target.sessionId,
        turnId: target.turnId,
        signal: request.signal,
      });
      if (
        sequence !== this.#semanticNavigationSequence ||
        this.#disposed ||
        turn.sessionId !== this.#sessionId ||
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

  private invalidateSpatialNeighborhood(): void {
    this.#spatialNeighborhoodQueryKey = undefined;
    if (!this.#active || this.#disposed) return;
    if (this.#spatialNeighborhood !== null) {
      // The retained projection is no longer known to describe Core's bounded
      // candidate corpus. It remains visible only as non-current context while
      // the active view performs the bounded reread.
      this.#spatialNeighborhoodFreshness = "refreshing";
      this.notifySpatialChange();
    }
    if (this.#selectedSession === undefined) return;
    this.refreshSpatialNeighborhood(this.#selectedSession);
  }

  private degradeSpatialNeighborhood(): void {
    this.#spatialNeighborhoodQueryKey = undefined;
    this.#spatialNeighborhoodSequence += 1;
    // Do not abort a provider invocation merely because its projection became
    // ineligible. The backend lane may still be settling it; the shared Shell
    // lane waits for that read-only request to settle before another view runs.
    this.#spatialNeighborhoodRequest = undefined;
    if (!this.#active) {
      this.#spatialNeighborhood = null;
      this.#spatialNeighborhoodFreshness = "unavailable";
      return;
    }
    this.#spatialNeighborhoodFreshness =
      this.#spatialNeighborhood === null ? "unavailable" : "degraded";
    this.notifySpatialChange();
  }

  private releaseSpatialNeighborhood(): void {
    this.#spatialNeighborhoodQueryKey = undefined;
    this.#spatialNeighborhoodSequence += 1;
    // Detach without aborting for the same single-flight reason documented in
    // degradeSpatialNeighborhood(). A late result is rejected by the sequence
    // and active-view checks below.
    this.#spatialNeighborhoodRequest = undefined;
    this.#spatialNeighborhoodFreshness =
      this.#spatialNeighborhood === null ? "unavailable" : "degraded";
    this.notifySpatialChange();
  }

  private refreshSpatialNeighborhood(view: AgentSessionView): void {
    const query = this.#operations?.querySpatialSemanticNeighborhood;
    if (
      typeof query !== "function" ||
      this.#disposed ||
      !this.#active ||
      !this.#spatialCandidateGeneration.isAvailable()
    ) {
      if (!this.#spatialCandidateGeneration.isAvailable()) {
        this.degradeSpatialNeighborhood();
        return;
      }
      this.#spatialNeighborhood = null;
      this.#spatialNeighborhoodFreshness = "unavailable";
      this.notifySpatialChange();
      return;
    }
    const focusTurn = [...view.turns]
      .reverse()
      .find((turn) => turn.state === "completed");
    if (focusTurn === undefined) {
      this.#spatialNeighborhood = null;
      this.#spatialNeighborhoodFreshness = "unavailable";
      this.#spatialNeighborhoodQueryKey = undefined;
      this.notifySpatialChange();
      return;
    }
    const queryKey = [
      view.summary.sessionId,
      focusTurn.turnId,
      focusTurn.latestEventSequence,
    ].join(":");
    if (queryKey === this.#spatialNeighborhoodQueryKey) {
      return;
    }
    this.#spatialNeighborhoodQueryKey = queryKey;
    this.#spatialNeighborhoodFreshness = "refreshing";
    this.notifySpatialChange();
    const sequence = ++this.#spatialNeighborhoodSequence;
    const request = this.request(QUERY_DEADLINE_MS);
    this.#spatialNeighborhoodRequest = request;
    const isEligible = () =>
      sequence === this.#spatialNeighborhoodSequence &&
      this.#active &&
      !this.#disposed &&
      !request.signal.aborted &&
      this.#spatialCandidateGeneration.isAvailable();
    // ADR-140 permits one bounded ranking attempt. HTTP 503 is a sanitized,
    // shared unavailable status, not proof that repeating the provider call is
    // safe, so the Shell must never turn it into an automatic retry.
    void this.#spatialNeighborhoodQueryLane
      .invoke(
        () =>
          query({
            focusSessionId: view.summary.sessionId,
            focusTurnId: focusTurn.turnId,
            maxNeighbors: MAX_SPATIAL_NEIGHBORS,
            signal: request.signal,
          }),
        isEligible,
      )
      .then((projection) => {
        if (
          !isEligible() ||
          projection.focusSessionId !== this.#sessionId
        ) {
          return;
        }
        this.#spatialNeighborhood = projection;
        this.#spatialNeighborhoodFreshness = "current";
        this.notifySpatialChange();
      })
      .catch(() => {
        if (isEligible()) {
          // Keep the last validated result only as visibly stale,
          // non-navigable context. A later independently triggered durable
          // read may make one fresh attempt without degrading the authoritative
          // linear conversation.
          this.#spatialNeighborhoodQueryKey = undefined;
          this.#spatialNeighborhoodFreshness =
            this.#spatialNeighborhood === null ? "unavailable" : "degraded";
          this.notifySpatialChange();
        }
      })
      .finally(() => {
        request.finish();
        if (this.#spatialNeighborhoodRequest === request) {
          this.#spatialNeighborhoodRequest = undefined;
        }
      });
  }

  private async reconcileSubmittedTurn(): Promise<void> {
    const elements = this.#elements;
    const operations = durableSessionOperations(this.#operations);
    if (elements === undefined || operations === undefined || this.#disposed) return;

    const sequence = ++this.#sessionReadSequence;
    const snapshotSequence = this.#sessionSnapshotSequence;
    const request = this.request(QUERY_DEADLINE_MS);
    elements.sessionStatus.setAttribute("aria-busy", "true");
    try {
      const view = await readCompleteSession(operations, this.#sessionId, request.signal);
      if (
        sequence !== this.#sessionReadSequence ||
        snapshotSequence !== this.#sessionSnapshotSequence ||
        this.#disposed
      ) {
        return;
      }
      this.applySessionView(view);
      if (this.#sessionStream === undefined) this.startSessionStream();
    } catch (error) {
      if (
        sequence === this.#sessionReadSequence &&
        snapshotSequence === this.#sessionSnapshotSequence &&
        !this.#disposed
      ) {
        elements.sessionStatus.textContent = "Reconnecting…";
        elements.sessionStatus.title = queryError(error);
        // The current stream may be half-open or otherwise unable to deliver a
        // newer snapshot. A bounded read-only poll is safe and will replace it;
        // any intervening stream snapshot cancels this timer in applySessionView.
        this.scheduleSessionPoll(SESSION_ACTIVE_POLL_MS);
      }
    } finally {
      request.finish();
      if (sequence === this.#sessionReadSequence && this.#elements !== undefined) {
        elements.sessionStatus.removeAttribute("aria-busy");
        this.updateCommandAvailability();
      }
    }
  }

  private async handleMessageAction(button: HTMLButtonElement): Promise<void> {
    if (button.disabled || this.#disposed) return;
    const action = button.dataset.messageAction;
    const turnId = button.dataset.turnId;
    const role = button.dataset.messageRole;
    const turn = this.#selectedSession?.turns.find((item) => item.turnId === turnId);
    if (
      turn === undefined ||
      (role !== "user" && role !== "assistant") ||
      (action !== "copy" && action !== "fork")
    ) {
      setMessageActionState(button, "error");
      return;
    }
    const blocks = role === "user" ? turn.submittedTextBlocks : turn.outputTextBlocks;
    const text = blocks.join("\n\n");
    if (text.length === 0) {
      setMessageActionState(button, "error");
      return;
    }

    button.disabled = true;
    button.dataset.state = "working";
    try {
      if (action === "copy") {
        await writeClipboardText(text);
      } else {
        if (role !== "assistant" || this.#onForkResponse === undefined) {
          throw new TypeError("Starting a new conversation is unavailable.");
        }
        await this.#onForkResponse({
          sourceViewId: this.context.view.id,
          sourceSessionId: this.#sessionId,
          sourceTurnId: turn.turnId,
          responseText: text,
        });
      }
      setMessageActionState(button, "done");
    } catch {
      setMessageActionState(button, "error");
    } finally {
      button.disabled = false;
    }
  }

  private startSessionStream(forceForReconciliation = false): void {
    const operations = durableSessionOperations(this.#operations);
    if (!this.#active || this.#disposed || operations === undefined) return;
    if (
      !forceForReconciliation &&
      this.#selectedSession?.summary.activeTurnState === null
    ) {
      return;
    }
    const stream = operations.streamAgentSession;
    if (typeof stream !== "function") {
      if (this.#selectedSession?.summary.activeTurnState !== null) {
        this.scheduleSessionPoll(SESSION_ACTIVE_POLL_MS);
      }
      return;
    }
    this.stopSessionStream();
    const controller = new AbortController();
    this.#sessionStream = controller;
    void stream({
      sessionId: this.#sessionId,
      activityAfterByTurn: Object.fromEntries(this.#activityCursorByTurn),
      signal: controller.signal,
      onSnapshot: (snapshot) => {
        if (controller.signal.aborted || this.#disposed) return;
        this.applySessionView(snapshot);
      },
      onActivity: (activity) => {
        if (controller.signal.aborted || this.#disposed) return;
        this.applySessionActivity(activity);
      },
    })
      .catch(() => undefined)
      .finally(() => {
        if (this.#sessionStream !== controller) return;
        this.#sessionStream = undefined;
        if (
          !controller.signal.aborted &&
          !this.#disposed &&
          this.#active &&
          this.#selectedSession?.summary.activeTurnState !== null
        ) {
          this.scheduleSessionPoll(SESSION_ACTIVE_POLL_MS);
        }
      });
  }

  private applySessionActivity(activity: AgentSessionActivity): void {
    const elements = this.#elements;
    const selected = this.#selectedSession;
    const turn = selected?.turns.find((candidate) => candidate.turnId === activity.turnId);
    if (
      elements === undefined ||
      selected === undefined ||
      activity.sessionId !== this.#sessionId ||
      turn === undefined ||
      activity.sequence <= (this.#activityCursorByTurn.get(activity.turnId) ?? 0)
    ) {
      return;
    }
    this.#activityCursorByTurn.set(activity.turnId, activity.sequence);
    if (activity.kind === "output_text_delta" && isTerminalSessionTurn(turn)) {
      return;
    }
    const current = this.#liveActivityByTurn.get(activity.turnId) ?? {
      outputText: "",
      items: [],
    };
    let outputText = current.outputText;
    let items = current.items;
    if (activity.kind === "output_text_delta") {
      const delta = activity.payload.text;
      if (typeof delta === "string") outputText += delta;
    } else {
      const item = liveActivityItem(activity);
      const previous = items.at(-1);
      if (item !== undefined && !sameLiveActivityItem(previous, item)) {
        items =
          item.kind === "tool_progress" &&
          previous?.kind === "tool_progress" &&
          previous.toolName === item.toolName
            ? [...items.slice(0, -1), item]
            : [...items.slice(-11), item];
      }
    }
    this.#liveActivityByTurn.set(activity.turnId, { outputText, items });
    renderAgentSession(elements, selected, this.#liveActivityByTurn);
    elements.sessionStatus.textContent = items.at(-1)?.text ?? "Working…";
  }

  private stopSessionStream(): void {
    this.#sessionStream?.abort();
    this.#sessionStream = undefined;
  }

  private async cancelActiveTurn(): Promise<void> {
    const elements = this.#elements;
    const operations = durableSessionOperations(this.#operations);
    const turnId = this.#selectedSession?.summary.activeTurnId;
    const cancel = operations?.cancelAgentSessionTurn;
    if (
      elements === undefined ||
      typeof cancel !== "function" ||
      turnId === null ||
      turnId === undefined ||
      this.#cancelling ||
      this.#disposed
    ) {
      return;
    }
    this.#cancelling = true;
    this.updateCommandAvailability();
    elements.cancelTurn.textContent = "Requesting stop…";
    const request = this.request(SESSION_COMMAND_DEADLINE_MS);
    try {
      const outcome = await cancel({
        sessionId: this.#sessionId,
        turnId,
        signal: request.signal,
      });
      if (this.#disposed) return;
      const current = this.#selectedSession;
      if (current !== undefined) {
        this.applySessionView(sessionViewWithAcceptedTurn(current, outcome.turn));
      }
      this.startSessionStream();
    } catch (error) {
      if (!this.#disposed) {
        elements.sessionStatus.textContent = mutationOutcomeMayBeUnknown(error)
          ? "The cancellation response was uncertain. Branespace is reconciling the durable turn from Core and will not retry automatically."
          : commandError(error);
        await this.refreshSelectedSession();
      }
    } finally {
      request.finish();
      this.#cancelling = false;
      this.updateCommandAvailability();
    }
  }

  private async refreshPresets(preferredPresetId?: string): Promise<void> {
    const elements = this.#elements;
    const operations = this.#operations;
    if (elements === undefined || this.#disposed) {
      return;
    }
    if (operations === undefined) {
      elements.status.textContent = "Session unavailable";
      clearSelect(elements.profile, "Trusted Shell session unavailable");
      renderSelectedProfile(elements, undefined);
      elements.profileMessage.textContent =
        "This page could not reattach its trusted Shell session. Relaunch the Shell from the current Core process.";
      this.updateCommandAvailability();
      return;
    }
    const sequence = ++this.#presetSequence;
    const request = this.request(QUERY_DEADLINE_MS);
    elements.status.textContent = "Connecting";
    elements.profileMessage.textContent = "Loading profiles…";
    try {
      const catalog = await operations.listModelOnlyCompositionPresets({
        signal: request.signal,
      });
      if (sequence !== this.#presetSequence || this.#disposed) {
        return;
      }
      this.#catalog = catalog;
      const previousId = this.#selectedPreset?.presetId;
      const selectedId =
        preferredPresetId !== undefined &&
        catalog.presets.some((preset) => preset.presetId === preferredPresetId)
          ? preferredPresetId
          : previousId !== undefined &&
              catalog.presets.some((preset) => preset.presetId === previousId)
            ? previousId
            : catalog.defaultPresetId;
      renderPresetCatalog(elements, catalog, selectedId);
      elements.status.textContent = "Ready";
      await this.selectProfile(selectedId ?? "");
    } catch (error) {
      if (sequence === this.#presetSequence && !this.#disposed) {
        this.#catalog = undefined;
        this.#selectedPreset = undefined;
        this.#selectedModelId = undefined;
        this.#authority = undefined;
        elements.status.textContent = "Unavailable";
        clearSelect(elements.profile, "Run profiles unavailable");
        renderSelectedProfile(elements, undefined);
        elements.profileMessage.textContent = queryError(error);
        this.updateCommandAvailability();
      }
    } finally {
      request.finish();
    }
  }

  private async selectProfile(presetId: string): Promise<void> {
    const elements = this.#elements;
    if (elements === undefined || this.#disposed) {
      return;
    }
    this.#authoritySequence += 1;
    this.#modelSequence += 1;
    this.#authority = undefined;
    elements.attachmentConsentInput.checked = false;
    this.#selectedPreset = this.#catalog?.presets.find(
      (preset) => preset.presetId === presetId,
    );
    this.#selectedModelId = this.#selectedPreset?.modelId;
    renderSelectedProfile(elements, this.#selectedPreset, this.#selectedModelId);
    if (this.#selectedPreset?.availability === "available") {
      renderAuthorityPending(
        elements,
        "Loading this profile’s exact model and authorization state…",
      );
    }
    this.updateCommandAvailability();
    if (this.#selectedPreset !== undefined) {
      await this.refreshModels();
    }
  }

  private async refreshModels(): Promise<void> {
    const elements = this.#elements;
    const operations = this.#operations;
    const preset = this.#selectedPreset;
    if (
      elements === undefined ||
      operations === undefined ||
      preset === undefined ||
      this.#disposed
    ) {
      return;
    }
    const sequence = ++this.#modelSequence;
    const request = this.request(MODEL_CATALOG_DEADLINE_MS);
    renderModelPending(elements, preset.modelId);
    this.updateCommandAvailability();
    try {
      let accountModels: readonly ProviderAccountModel[] | undefined;
      try {
        const accountCatalog = await operations.listProviderAccountModels(
          preset.modelProviderId,
          { signal: request.signal },
        );
        if (accountCatalog.state === "ready" && accountCatalog.models.length > 0) {
          accountModels = accountCatalog.models;
        }
      } catch {
        accountModels = undefined;
      }
      if (
        sequence !== this.#modelSequence ||
        this.#selectedPreset?.presetId !== preset.presetId ||
        this.#disposed
      ) {
        return;
      }
      if (accountModels !== undefined) {
        this.#selectedModelId = renderProviderAccountCatalog(
          elements,
          accountModels,
          preset.modelId,
        );
      } else {
        const catalog = await operations.listModelOptions(preset.modelProviderId, {
          signal: request.signal,
        });
        if (
          sequence !== this.#modelSequence ||
          this.#selectedPreset?.presetId !== preset.presetId ||
          this.#disposed
        ) {
          return;
        }
        renderModelCatalog(elements, catalog.options, preset.modelId);
        this.#selectedModelId = elements.model.value || preset.modelId;
      }
      renderSelectedProfile(elements, preset, this.#selectedModelId);
    } catch {
      if (
        sequence === this.#modelSequence &&
        this.#selectedPreset?.presetId === preset.presetId &&
        !this.#disposed
      ) {
        renderModelFallback(elements, preset.modelId);
        this.#selectedModelId = preset.modelId;
        renderSelectedProfile(elements, preset, this.#selectedModelId);
      }
    } finally {
      request.finish();
      if (
        sequence === this.#modelSequence &&
        this.#selectedPreset?.presetId === preset.presetId &&
        !this.#disposed
      ) {
        if (
          this.#selectedModelId !== undefined &&
          (preset.availability === "available" ||
            this.#selectedModelId !== preset.modelId)
        ) {
          await this.refreshAuthority();
        } else {
          this.updateCommandAvailability();
        }
      }
    }
  }

  private async selectModel(modelId: string): Promise<void> {
    const elements = this.#elements;
    const preset = this.#selectedPreset;
    if (
      elements === undefined ||
      preset === undefined ||
      !modelId ||
      this.#disposed
    ) {
      return;
    }
    this.#authoritySequence += 1;
    this.#authority = undefined;
    elements.attachmentConsentInput.checked = false;
    this.#selectedModelId = modelId;
    renderSelectedProfile(elements, preset, modelId);
    renderAuthorityPending(elements, "Checking this model’s exact authorization…");
    this.updateCommandAvailability();
    await this.refreshAuthority();
  }

  private async refreshAuthority(): Promise<void> {
    const elements = this.#elements;
    const operations = this.#operations;
    const preset = this.#selectedPreset;
    const modelId = this.#selectedModelId;
    if (
      elements === undefined ||
      operations === undefined ||
      preset === undefined ||
      modelId === undefined ||
      this.#disposed
    ) {
      return;
    }
    const executionProfile = agentSessionExecutionProfile(
      this.#attachments.length,
    );
    const sequence = ++this.#authoritySequence;
    const request = this.request(QUERY_DEADLINE_MS);
    renderAuthorityPending(elements, "Checking this profile’s exact model authorization…");
    this.updateCommandAvailability();
    try {
      const authority = await operations.inspectModelOnlyRunAuthority({
        selection: authoritySelection(preset, modelId, executionProfile),
        signal: request.signal,
      });
      if (
        sequence !== this.#authoritySequence ||
        this.#selectedPreset?.presetId !== preset.presetId ||
        this.#selectedModelId !== modelId ||
        agentSessionExecutionProfile(this.#attachments.length) !==
          executionProfile ||
        this.#disposed
      ) {
        return;
      }
      this.#authority = authority;
      renderAuthority(elements, preset, authority);
    } catch (error) {
      if (sequence === this.#authoritySequence && !this.#disposed) {
        this.#authority = undefined;
        renderAuthorityError(elements, queryError(error));
      }
    } finally {
      request.finish();
      this.updateCommandAvailability();
    }
  }

  private async changeAuthority(operation: "grant" | "revoke"): Promise<void> {
    const elements = this.#elements;
    const operations = this.#operations;
    const preset = this.#selectedPreset;
    const modelId = this.#selectedModelId;
    if (
      elements === undefined ||
      operations === undefined ||
      preset === undefined ||
      modelId === undefined ||
      preset.availability !== "available" ||
      this.#authorityChanging ||
      this.#running ||
      this.#uncertainLock
    ) {
      return;
    }
    this.#authorityChanging = true;
    const executionProfile = agentSessionExecutionProfile(
      this.#attachments.length,
    );
    renderAuthorityPending(
      elements,
      operation === "grant"
        ? "Authorizing this profile…"
        : "Revoking authorization…",
    );
    this.updateCommandAvailability();
    const request = this.request(QUERY_DEADLINE_MS);
    try {
      const authority = await (operation === "grant"
        ? operations.grantModelOnlyRunAuthority({
            selection: authoritySelection(preset, modelId, executionProfile),
            signal: request.signal,
          })
        : operations.revokeModelOnlyRunAuthority({
            selection: authoritySelection(preset, modelId, executionProfile),
            signal: request.signal,
          }));
      if (
        this.#selectedPreset?.presetId !== preset.presetId ||
        this.#selectedModelId !== modelId ||
        agentSessionExecutionProfile(this.#attachments.length) !==
          executionProfile ||
        this.#disposed
      ) {
        return;
      }
      this.#authority = authority;
      renderAuthority(elements, preset, authority);
    } catch (error) {
      if (!this.#disposed && this.#selectedPreset?.presetId === preset.presetId) {
        if (mutationOutcomeMayBeUnknown(error)) {
          renderAuthorityPending(
            elements,
            "The command response was uncertain. Reconciling current state from Core…",
          );
          await this.reconcileAuthorityAfterMutation(
            preset,
            modelId,
            executionProfile,
          );
        } else {
          renderAuthorityError(elements, commandError(error));
        }
      }
    } finally {
      request.finish();
      this.#authorityChanging = false;
      this.updateCommandAvailability();
    }
  }

  private async reconcileAuthorityAfterMutation(
    preset: ModelOnlyCompositionPreset,
    modelId: string,
    executionProfile: ReturnType<typeof agentSessionExecutionProfile>,
  ): Promise<void> {
    const elements = this.#elements;
    const operations = this.#operations;
    if (elements === undefined || operations === undefined) {
      return;
    }
    const request = this.request(QUERY_DEADLINE_MS);
    try {
      const authority = await operations.inspectModelOnlyRunAuthority({
        selection: authoritySelection(preset, modelId, executionProfile),
        signal: request.signal,
      });
      if (
        this.#selectedPreset?.presetId === preset.presetId &&
        this.#selectedModelId === modelId &&
        agentSessionExecutionProfile(this.#attachments.length) ===
          executionProfile &&
        !this.#disposed
      ) {
        this.#authority = authority;
        renderAuthority(elements, preset, authority);
        elements.authorityStatus.prepend(
          "The current state was reconciled after an uncertain response. ",
        );
      }
    } catch (error) {
      if (!this.#disposed) {
        this.#authority = undefined;
        renderAuthorityError(
          elements,
          `The command outcome remains unknown. ${queryError(error)}`,
        );
      }
    } finally {
      request.finish();
    }
  }

  private async submit(): Promise<void> {
    const elements = this.#elements;
    const operations = durableSessionOperations(this.#operations);
    const preset = this.#selectedPreset;
    const modelId = this.#selectedModelId;
    if (
      elements === undefined ||
      operations === undefined ||
      preset === undefined ||
      modelId === undefined ||
      preset.availability !== "available" ||
      !this.currentAuthorityIsActive() ||
      this.#running ||
      this.#authorityChanging ||
      this.#importingArtifacts ||
      (this.#attachments.length > 0 &&
        !elements.attachmentConsentInput.checked) ||
      this.#uncertainLock
    ) {
      return;
    }
    const goal = elements.goal.value;
    if (goal.trim().length === 0) {
      renderNotice(elements.result, "Enter a message for this session.", "error");
      return;
    }
    const session = this.#selectedSession;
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
    this.#running = true;
    this.updateCommandAvailability();
    elements.run.textContent = "Sending…";
    renderNotice(
      elements.result,
      `Sending with ${preset.displayName}…`,
      "working",
    );
    clearNode(elements.resultFacts);
    const previousTurnCount = session.summary.turnCount;
    const request = this.request(SESSION_COMMAND_DEADLINE_MS);
    try {
      const submission = await operations.submitAgentSessionTurn({
        sessionId: session.summary.sessionId,
        presetId: preset.presetId,
        presetRevision: preset.revision,
        modelId,
        goalTextBlocks: [goal],
        attachments: this.#attachments,
        attachmentEgressConfirmed:
          this.#attachments.length > 0 &&
          elements.attachmentConsentInput.checked,
        signal: request.signal,
      });
      if (this.#disposed) {
        return;
      }
      this.#selectedSession = sessionViewWithAcceptedTurn(session, submission.turn);
      elements.goal.value = "";
      this.clearComposedAttachments();
      this.context.view.state = {
        schemaVersion: 1,
        sessionId: this.#sessionId,
      };
      renderAgentSession(
        elements,
        this.#selectedSession,
        this.#liveActivityByTurn,
      );
      elements.sessionStatus.textContent = "Working…";
      this.notifySpatialChange();
      this.startSessionStream();
    } catch (error) {
      if (!this.#disposed) {
        if (
          mutationAcceptanceWasConfirmed(error) ||
          mutationOutcomeMayBeUnknown(error)
        ) {
          this.#uncertainLock = true;
          this.#uncertainTurnCount = previousTurnCount;
          this.#submissionAcceptanceConfirmed =
            mutationAcceptanceWasConfirmed(error);
          renderNotice(
            elements.result,
            this.#submissionAcceptanceConfirmed
              ? "Core accepted the message. Reconnecting to its durable conversation…"
              : "The acceptance response was uncertain. Branespace will reread this session from Core and will not resubmit the message automatically.",
            "working",
          );
          // A lost acceptance response can mean Core has an active turn that
          // this projection has not observed yet. Open one bounded stream for
          // reconciliation even though the last known snapshot was idle.
          this.startSessionStream(true);
          await this.reconcileSubmittedTurn();
        } else {
          renderNotice(elements.result, commandError(error), "error");
        }
      }
    } finally {
      request.finish();
      this.#running = false;
      if (this.#elements !== undefined) {
        this.#elements.run.textContent = this.#uncertainLock
          ? "Locked pending reconciliation"
          : "Send";
        this.updateCommandAvailability();
      }
    }
  }

  private async importFiles(files: readonly File[]): Promise<void> {
    const elements = this.#elements;
    const operations = this.#operations;
    if (
      elements === undefined ||
      operations === undefined ||
      files.length === 0 ||
      this.#disposed ||
      this.#importingArtifacts ||
      this.#running ||
      this.#authorityChanging ||
      this.#uncertainLock
    ) {
      return;
    }
    if (this.#attachments.length + files.length > MAX_COMPOSED_ARTIFACTS) {
      setAttachmentStatus(
        elements,
        `Choose at most ${MAX_COMPOSED_ARTIFACTS} files for one composition. ` +
          "No files from this selection were imported.",
      );
      return;
    }
    const oversized = files.find((file) => file.size > MAX_ARTIFACT_BYTES);
    if (oversized !== undefined) {
      setAttachmentStatus(
        elements,
        `${oversized.name || "A selected file"} exceeds the 16 MiB local import limit. ` +
          "No files from this selection were imported.",
      );
      return;
    }

    const previousAttachmentCount = this.#attachments.length;
    this.#importingArtifacts = true;
    this.updateCommandAvailability();
    let imported = 0;
    try {
      for (const file of files) {
        if (this.#disposed) {
          return;
        }
        setAttachmentStatus(
          elements,
          `Importing ${file.name || "unnamed file"} into local artifact storage…`,
        );
        const request = this.request(ARTIFACT_IMPORT_DEADLINE_MS);
        try {
          const outcome = await operations.importLocalArtifact({
            input: {
              content: file,
              displayName: file.name,
              mediaType: file.type || "application/octet-stream",
            },
            signal: request.signal,
          });
          if (outcome.resultState !== "completed" || outcome.artifact === null) {
            setAttachmentStatus(
              elements,
              `Core did not complete the local import: ${outcome.resultReason}`,
            );
            return;
          }
          const artifact = outcome.artifact;
          if (!this.#attachments.some((item) => item.artifactId === artifact.artifactId)) {
            this.#attachments.push(artifact);
            elements.attachmentConsentInput.checked = false;
            const previewUrl = createAttachmentPreviewUrl(file);
            if (previewUrl !== undefined) {
              this.#attachmentPreviewUrls.set(artifact.artifactId, previewUrl);
            }
          }
          imported += 1;
          renderAttachments(
            elements,
            this.#attachments,
            this.#attachmentPreviewUrls,
          );
        } catch (error) {
          setAttachmentStatus(
            elements,
            mutationOutcomeMayBeUnknown(error)
              ? "The local import response is uncertain. Branespace will not retry it automatically; inspect local artifacts before trying again."
              : commandError(error),
          );
          return;
        } finally {
          request.finish();
        }
      }
      setAttachmentStatus(
        elements,
        `${imported} ${imported === 1 ? "file was" : "files were"} stored locally. ` +
          "Confirm the exact destination below before sending this turn.",
      );
    } finally {
      this.#importingArtifacts = false;
      this.invalidateAuthorityForAttachmentProfileTransition(
        previousAttachmentCount,
      );
      this.updateCommandAvailability();
    }
  }

  private removeAttachment(artifactId: string): void {
    const elements = this.#elements;
    if (elements === undefined || this.#importingArtifacts || this.#running) {
      return;
    }
    const previousAttachmentCount = this.#attachments.length;
    const retained = this.#attachments.filter(
      (artifact) => artifact.artifactId !== artifactId,
    );
    if (retained.length === this.#attachments.length) {
      return;
    }
    const previewUrl = this.#attachmentPreviewUrls.get(artifactId);
    if (previewUrl !== undefined) {
      revokeAttachmentPreviewUrl(previewUrl);
      this.#attachmentPreviewUrls.delete(artifactId);
    }
    this.#attachments = retained;
    elements.attachmentConsentInput.checked = false;
    renderAttachments(elements, retained, this.#attachmentPreviewUrls);
    setAttachmentStatus(
      elements,
      retained.length === 0
        ? "Removed from this run. The imported artifact remains in local Branespace storage."
        : "Removed from this run. Confirm the remaining files before sending.",
    );
    this.invalidateAuthorityForAttachmentProfileTransition(
      previousAttachmentCount,
    );
    this.updateCommandAvailability();
  }

  private clearComposedAttachments(): void {
    const elements = this.#elements;
    const previousAttachmentCount = this.#attachments.length;
    for (const previewUrl of this.#attachmentPreviewUrls.values()) {
      revokeAttachmentPreviewUrl(previewUrl);
    }
    this.#attachmentPreviewUrls.clear();
    this.#attachments = [];
    if (elements !== undefined) {
      elements.attachmentConsentInput.checked = false;
      renderAttachments(elements, [], this.#attachmentPreviewUrls);
      elements.attachmentStatus.dataset.visible = "false";
    }
    this.invalidateAuthorityForAttachmentProfileTransition(
      previousAttachmentCount,
    );
  }

  private invalidateAuthorityForAttachmentProfileTransition(
    previousAttachmentCount: number,
  ): void {
    const previousProfile = agentSessionExecutionProfile(
      previousAttachmentCount,
    );
    const currentProfile = agentSessionExecutionProfile(
      this.#attachments.length,
    );
    if (previousProfile === currentProfile) {
      return;
    }
    this.#authoritySequence += 1;
    this.#authority = undefined;
    const elements = this.#elements;
    if (elements !== undefined) {
      elements.attachmentConsentInput.checked = false;
      renderAuthorityPending(
        elements,
        "Checking this composition’s exact authorization…",
      );
    }
    this.updateCommandAvailability();
    if (
      !this.#disposed &&
      this.#selectedPreset !== undefined &&
      this.#selectedModelId !== undefined
    ) {
      void this.refreshAuthority();
    }
  }

  private currentAuthorityIsActive(): boolean {
    return authorityIsActiveForExecutionProfile(
      this.#authority,
      agentSessionExecutionProfile(this.#attachments.length),
    );
  }

  private updateCommandAvailability(): void {
    const elements = this.#elements;
    if (elements === undefined) {
      return;
    }
    const authorityAvailable = this.#operations !== undefined;
    const sessionsAvailable =
      durableSessionOperations(this.#operations) !== undefined;
    const presetSelected = this.#selectedPreset !== undefined;
    const modelSelected = this.#selectedModelId !== undefined;
    const authorityActive = this.currentAuthorityIsActive();
    const locked =
      this.#running ||
      this.#authorityChanging ||
      this.#importingArtifacts ||
      this.#cancelling ||
      this.#uncertainLock;
    const sessionActive = this.#selectedSession?.summary.activeTurnId != null;
    const attachmentConsentRequired = this.#attachments.length > 0;
    elements.attachmentConsent.hidden = !attachmentConsentRequired;
    elements.attachmentConsentText.textContent = attachmentConsentText(
      this.#selectedPreset,
      this.#authority,
      this.#attachments.length,
    );
    elements.attachmentConsentInput.disabled =
      locked || !presetSelected || !modelSelected || !authorityActive;
    elements.profile.disabled = locked || !authorityAvailable;
    elements.model.disabled =
      locked || !authorityAvailable || !presetSelected || !modelSelected;
    elements.authorize.disabled =
      locked || !authorityAvailable || !presetSelected || !modelSelected || authorityActive;
    elements.revoke.disabled = locked || !authorityAvailable || !authorityActive;
    elements.goal.disabled =
      locked || !authorityAvailable || !sessionsAvailable || !presetSelected || sessionActive;
    elements.attachments.disabled =
      locked ||
      !authorityAvailable ||
      this.#attachments.length >= MAX_COMPOSED_ARTIFACTS;
    for (const remove of elements.attachmentList.querySelectorAll("button")) {
      remove.disabled = locked;
    }
    elements.cancelTurn.disabled =
      this.#cancelling ||
      this.#selectedSession?.summary.activeTurnState === null ||
      this.#selectedSession?.summary.activeTurnState === "cancellation_requested";
    elements.run.disabled =
      locked ||
      !authorityAvailable ||
      !sessionsAvailable ||
      !presetSelected ||
      !modelSelected ||
      !authorityActive ||
      sessionActive ||
      (attachmentConsentRequired &&
        !elements.attachmentConsentInput.checked) ||
      elements.goal.value.trim().length === 0;
  }

  private spatialSurface(elements: WorkspaceElements): AgenticSpatialSurfaceV1 {
    return {
      apiVersion: 1,
      viewId: this.context.view.id,
      readerRoot: elements.reader,
      composerRoot: elements.composer,
      getItems: () => collectSpatialItems(elements),
      getSemanticNeighborhood: () => this.#spatialNeighborhood,
      getSemanticNeighborhoodFreshness: () =>
        this.#spatialNeighborhoodFreshness,
      navigateToTarget: (target) =>
        this.#onNavigateSemanticTarget?.(target) ?? Promise.resolve(false),
      subscribe: (listener) => {
        this.#spatialListeners.add(listener);
        return {
          dispose: () => {
            this.#spatialListeners.delete(listener);
          },
        };
      },
    };
  }

  private notifySpatialChange(): void {
    for (const listener of this.#spatialListeners) {
      try {
        listener();
      } catch {
        // A presentation enhancement cannot break the Agentic reader.
      }
    }
  }
}

function renderPresetCatalog(
  elements: WorkspaceElements,
  catalog: ModelOnlyCompositionPresetCatalog,
  selectedPresetId: string | null,
): void {
  clearNode(elements.profile);
  elements.profile.append(option("", "Choose a saved run profile"));
  for (const preset of catalog.presets) {
    const suffix = [
      preset.presetId === catalog.defaultPresetId ? "Default" : null,
      preset.availability === "available" ? null : "Unavailable",
    ]
      .filter((value): value is string => value !== null)
      .join(" · ");
    elements.profile.append(
      option(preset.presetId, suffix ? `${preset.displayName} · ${suffix}` : preset.displayName),
    );
  }
  elements.profile.value =
    selectedPresetId !== null &&
    catalog.presets.some((preset) => preset.presetId === selectedPresetId)
      ? selectedPresetId
      : "";
}

type DurableAgentSessionOperations = Required<
  Pick<AgenticViewOperations, "getAgentSession" | "submitAgentSessionTurn">
> &
  Pick<
    AgenticViewOperations,
    "cancelAgentSessionTurn" | "streamAgentSession"
  >;

function durableSessionOperations(
  value: AgenticViewOperations | undefined,
): DurableAgentSessionOperations | undefined {
  if (
    value === undefined ||
    typeof value.getAgentSession !== "function" ||
    typeof value.submitAgentSessionTurn !== "function"
  ) {
    return undefined;
  }
  return value as DurableAgentSessionOperations;
}

async function readCompleteSession(
  operations: DurableAgentSessionOperations,
  sessionId: string,
  signal: AbortSignal,
): Promise<AgentSessionView> {
  let cursor: number | undefined;
  let summary: AgentSessionSummary | undefined;
  const turns = [] as AgentSessionView["turns"][number][];
  for (let pageIndex = 0; pageIndex < MAX_SESSION_PAGES; pageIndex += 1) {
    const page = await operations.getAgentSession({
      sessionId,
      limit: 100,
      afterSequence: cursor,
      signal,
    });
    summary = page.summary;
    turns.push(...page.turns);
    if (!page.hasMore) {
      return { summary, turns, hasMore: false, nextCursor: null };
    }
    if (
      page.nextCursor === null ||
      (cursor !== undefined && page.nextCursor <= cursor)
    ) {
      throw new TypeError("Agent session cursor did not advance.");
    }
    cursor = page.nextCursor;
  }
  if (summary === undefined) {
    throw new TypeError("Agent session projection is empty.");
  }
  return { summary, turns, hasMore: true, nextCursor: cursor ?? null };
}

function mergeSessionViews(
  current: AgentSessionView | undefined,
  incoming: AgentSessionView,
): AgentSessionView {
  if (current === undefined || current.summary.sessionId !== incoming.summary.sessionId) {
    return incoming;
  }
  const turns = new Map(current.turns.map((turn) => [turn.turnId, turn]));
  for (const turn of incoming.turns) turns.set(turn.turnId, turn);
  const mergedTurns = [...turns.values()].sort(
    (left, right) =>
      left.acceptedEventSequence - right.acceptedEventSequence ||
      left.turnId.localeCompare(right.turnId),
  );
  const complete = mergedTurns.length >= incoming.summary.turnCount;
  return {
    summary: incoming.summary,
    turns: mergedTurns,
    hasMore: complete ? false : current.hasMore || incoming.hasMore,
    nextCursor: complete
      ? null
      : (incoming.nextCursor ?? current.nextCursor),
  };
}

function sessionViewForExactTurn(
  current: AgentSessionView,
  turn: AgentSessionTurn,
): AgentSessionView {
  if (turn.sessionId !== current.summary.sessionId) {
    throw new TypeError("Exact Agent session turn belongs to another session.");
  }
  return {
    summary: current.summary,
    turns: [turn],
    hasMore: current.hasMore,
    nextCursor: current.nextCursor,
  };
}

function sessionViewWithAcceptedTurn(
  view: AgentSessionView,
  turn: AgentSessionView["turns"][number],
): AgentSessionView {
  const existing = view.turns.some((item) => item.turnId === turn.turnId);
  const turns = existing
    ? view.turns.map((item) => (item.turnId === turn.turnId ? turn : item))
    : [...view.turns, turn];
  const active =
    turn.state === "queued" ||
    turn.state === "running" ||
    turn.state === "cancellation_requested";
  return {
    summary: {
      ...view.summary,
      updatedAt: turn.updatedAt,
      turnCount: view.summary.turnCount + (existing ? 0 : 1),
      latestTurnId: turn.turnId,
      latestTurnState: turn.state,
      activeTurnId: active ? turn.turnId : null,
      activeTurnState: active ? turn.state : null,
    },
    turns,
    hasMore: view.hasMore,
    nextCursor: view.nextCursor,
  };
}

function sessionStatusText(summary: AgentSessionSummary): string {
  if (summary.activeTurnState === "queued") {
    return "Queued";
  }
  if (summary.activeTurnState === "running") {
    return "Working…";
  }
  if (summary.activeTurnState === "cancellation_requested") {
    return "Stopping when safe…";
  }
  // Settled turn counts already live in the durable session information under
  // the workspace tab. Repeating them above the reader creates a second status
  // panel without adding an actionable fact.
  return "";
}

const CANONICAL_SESSION_ID =
  /^[0-9a-f]{8}-[0-9a-f]{4}-[1-5][0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/;
const MAX_AGENTIC_DRAFT_CHARACTERS = 65_536;

function requireAgenticViewState(value: unknown): {
  readonly sessionId: string;
  readonly draftText: string;
} {
  if (typeof value !== "object" || value === null || Array.isArray(value)) {
    throw new TypeError("This view could not be restored.");
  }
  const keys = Object.keys(value).sort();
  if (
    keys.join("|") !== "schemaVersion|sessionId" &&
    keys.join("|") !== "draftText|schemaVersion|sessionId"
  ) {
    throw new TypeError("Agentic view session binding is invalid.");
  }
  const record = value as {
    schemaVersion?: unknown;
    sessionId?: unknown;
    draftText?: unknown;
  };
  if (
    record.schemaVersion !== 1 ||
    typeof record.sessionId !== "string" ||
    !CANONICAL_SESSION_ID.test(record.sessionId) ||
    (record.draftText !== undefined &&
      (typeof record.draftText !== "string" ||
        record.draftText.length > MAX_AGENTIC_DRAFT_CHARACTERS))
  ) {
    throw new TypeError("Agentic view session binding is invalid.");
  }
  return {
    sessionId: record.sessionId,
    draftText: record.draftText ?? "",
  };
}

async function writeClipboardText(value: string): Promise<void> {
  if (navigator.clipboard?.writeText !== undefined) {
    await navigator.clipboard.writeText(value);
    return;
  }
  const field = document.createElement("textarea");
  field.value = value;
  field.readOnly = true;
  field.style.position = "fixed";
  field.style.opacity = "0";
  document.body.append(field);
  field.select();
  try {
    if (!document.execCommand("copy")) {
      throw new TypeError("Clipboard access is unavailable.");
    }
  } finally {
    field.remove();
  }
}

function setMessageActionState(
  button: HTMLButtonElement,
  state: "done" | "error",
): void {
  button.dataset.state = state;
  window.setTimeout(() => {
    if (button.isConnected && button.dataset.state === state) {
      delete button.dataset.state;
    }
  }, 1_800);
}

function liveActivityItem(
  activity: AgentSessionActivity,
): AgentSessionLiveActivityItem | undefined {
  if (activity.kind === "output_text_delta") return undefined;
  const toolName = activity.kind.startsWith("tool_")
    ? normalizedActivityText(activity.payload.tool_name)
    : undefined;
  const candidate =
    activity.payload.message ??
    activity.payload.summary ??
    activity.payload.text;
  const normalized = normalizedActivityText(candidate);
  if (
    normalized === undefined ||
    (activity.kind.startsWith("tool_") && toolName === undefined)
  ) {
    return undefined;
  }
  return {
    kind: activity.kind,
    sourceClass: activity.sourceClass,
    text: truncateActivityMessage(normalized),
    toolName: toolName ?? null,
    timestamp: activity.timestamp,
  };
}

function sameLiveActivityItem(
  left: AgentSessionLiveActivityItem | undefined,
  right: AgentSessionLiveActivityItem,
): boolean {
  return (
    left?.kind === right.kind &&
    left.toolName === right.toolName &&
    left.text === right.text
  );
}

function isTerminalSessionTurn(
  turn: AgentSessionView["turns"][number],
): boolean {
  return (
    turn.outputTextBlocks.length > 0 ||
    turn.state === "cancelled" ||
    turn.state === "completed" ||
    turn.state === "failed" ||
    turn.state === "outcome_unknown"
  );
}

function normalizedActivityText(value: unknown): string | undefined {
  if (typeof value !== "string") return undefined;
  const normalized = value.replace(/\s+/g, " ").trim();
  return normalized.length === 0 ? undefined : normalized;
}

function truncateActivityMessage(value: string): string {
  return value.length <= 280 ? value : `${value.slice(0, 277)}…`;
}

function renderSelectedProfile(
  elements: WorkspaceElements,
  preset: ModelOnlyCompositionPreset | undefined,
  modelId: string | undefined = undefined,
): void {
  clearNode(elements.technicalFacts);
  elements.technicalDetails.open = false;
  elements.runDetails.open = false;
  elements.runDetails.hidden = true;
  elements.runDetailsSummary.textContent = "Authorization required";
  if (preset === undefined) {
    elements.profileMessage.textContent = "Choose a profile.";
    elements.profileName.textContent = "No run profile selected";
    elements.modelSummary.textContent = "Model will come from the saved profile.";
    clearSelect(elements.model, "Choose a run profile first");
    elements.modelMessage.textContent =
      "Choose a run profile to load its model choices.";
    elements.egress.textContent = "Data use: unavailable";
    elements.technicalDetails.hidden = true;
    elements.authorityStatus.textContent =
      "Select an available run profile to review authorization.";
    elements.authorize.hidden = true;
    elements.revoke.hidden = true;
    return;
  }
  const exactModelId = modelId ?? preset.modelId;
  const hasRunOverride = exactModelId !== preset.modelId;
  elements.profileMessage.textContent =
    preset.availability === "available"
      ? "Profile ready."
      : hasRunOverride
        ? `${preset.availabilityReason ?? "The saved model is currently unavailable."} ` +
          "This run's explicit model override is revalidated independently."
        : preset.availabilityReason ?? "This saved profile is currently unavailable.";
  elements.profileName.textContent = preset.displayName;
  elements.modelSummary.textContent =
    exactModelId === preset.modelId
      ? `Model ${exactModelId} · saved default`
      : `Model ${exactModelId} · this run only`;
  elements.egress.textContent =
    preset.availability === "available" ? "Data use: checking" : "Data use: unavailable";
  elements.technicalDetails.hidden = false;
  appendTechnicalFact(elements.technicalFacts, "Agent provider", preset.agentProviderId);
  appendTechnicalFact(elements.technicalFacts, "Agent plugin", preset.agentProviderPluginId);
  appendTechnicalFact(elements.technicalFacts, "Model provider", preset.modelProviderId);
  appendTechnicalFact(elements.technicalFacts, "Model plugin", preset.modelProviderPluginId);
  appendTechnicalFact(elements.technicalFacts, "Selected model", exactModelId);
  appendTechnicalFact(elements.technicalFacts, "Preset", preset.presetId);
  if (preset.availability !== "available") {
    renderProfileUnavailable(
      elements,
      preset.availabilityReason ?? "This saved profile is currently unavailable.",
    );
  }
}

function setAttachmentStatus(
  elements: WorkspaceElements,
  message: string,
): void {
  elements.attachmentStatus.textContent = message;
  elements.attachmentStatus.dataset.visible = "true";
}

function attachmentConsentText(
  preset: ModelOnlyCompositionPreset | undefined,
  authority: ModelOnlyRunAuthority | undefined,
  count: number,
): string {
  const noun = count === 1 ? "selected file" : `${count} selected files`;
  const destination = attachmentDestination(preset);
  if (
    authority?.dataEgressClass === "external_provider" ||
    authority?.dataEgressClass === "cloud_api"
  ) {
    return `Send the ${noun} to ${destination} for this turn.`;
  }
  return `Use the ${noun} with ${destination} for this turn.`;
}

function attachmentDestination(
  preset: ModelOnlyCompositionPreset | undefined,
): string {
  const identity = `${preset?.modelProviderPluginId ?? ""} ${preset?.modelProviderId ?? ""}`;
  if (identity.includes("provider.openai")) {
    return "OpenAI";
  }
  if (identity.includes("provider.ollama")) {
    return "the local Ollama provider";
  }
  return preset?.displayName ?? "the selected model provider";
}
