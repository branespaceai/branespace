import { PromptQueueController } from "../queue/controller";
import { captureQueuedPrompt } from "../queue/capture";
import { RoutingTurnController } from "../routing/submission";
import { RoutingProvenance } from "../routing/provenance";
import type { OpenRoutingProfileDetails } from "../../../contracts/routing/profileNavigation";
import type { WindowsShellProfile } from "../../../contracts/onboarding/onboarding";
import type { IndexingNoticeSource } from "../../../contracts/relevance/recovery";
import { ConversationRecoveryNotice } from "../../../host/indexing/conversationRecovery";
import { isSendShortcut } from "@brane-uikit";
import type { RunRequestControlsSource } from "../../../contracts/agents/runRequestControls";
import type { OpenFunctionToolProfileDetails } from "../../../contracts/functionTools/profileNavigation";
import type { Disposable, FrontendContributionModule, FrontendModuleRuntime, FrontendViewContext, FrontendViewController } from "../../../composition/contracts";
import type {
  AgentSessionSummary,
  AgentSessionView,
  AgenticHostOperations,
  AgenticRuntimeOperations,
  AgenticViewOperations,
  ModelOnlyRunAuthority,
} from "../../../contracts/agents/agentic";
import { CONTEXTUAL_FUNCTION_TOOLS, TEXT_FUNCTION_TOOLS, FUNCTION_TOOL_FAMILY } from "../../../contracts/functionTools/functionTools";
import { AGENTIC_SPATIAL_EXTENSION_TARGET, type AgenticSpatialSurfaceV3, type SpatialSemanticNavigationTarget } from "../../../contracts/relevance/spatial";
import { bindUiTooltips, setUiTooltip, type UiTooltipBinding } from "../../../host/ui/tooltipOverlay";
import { AGENTIC_FRONTEND_MODULE_ID, AGENTIC_WORKSPACE_CONTRIBUTION_ID } from "./descriptor";
import { buildWorkspace, clearNode, setCancelActionLabel, type WorkspaceElements } from "./view";
import { bindComposerSizing } from "./composerSizing";
import { authorityHasAnyActiveGrant, openAuthorityManagement } from "../profiles/presentation";
import { collectSpatialItems } from "../semantic/projection/items";
import { bindSkillMentions } from "../skills/skillMentions";
import { ArtifactPresentationController } from "../artifacts/presentation/presentation";
import { ArtifactCompositionController, MAX_COMPOSED_ARTIFACTS } from "../artifacts/composition/composition";
import { OutputArtifactActions } from "../artifacts/content/outputActions";
import { FunctionToolRunControls } from "../functionTools/functionToolControls";
import { FunctionToolReceiptControls } from "../functionTools/functionToolReceipts";
import { ProfileSelectionController, type FunctionToolProfileReadiness } from "../profiles/selection";
import { authorityGrantKind } from "../profiles/catalog";
import { RequestScope } from "../lifecycle/requests";
import { SessionController, SESSION_ACTIVE_POLL_MS } from "../sessions/session";
import { SessionActivityProjection } from "../sessions/activity";
import { ComputerApprovalController } from "../sessions/computerApproval";
import { ResponseConstructionController } from "../sessions/responseConstruction";
import { MessageActions } from "../sessions/messageActions";
import { updateToolFailureMessage } from "../sessions/messages";
import { durableSessionOperations, sessionStatusText } from "../sessions/snapshot";
import { TurnSubmissionController, setRunActionLabel } from "../turns/submission";
import { SpatialCandidateGeneration, SpatialNeighborhoodQueryLane } from "../semantic/projection/candidates";
import { SpatialNeighborhoodController } from "../semantic/neighborhood/neighborhood";
import { SpatialMessagePresentationReader } from "../semantic/media/media";
import { SpatialSurfacePublisher } from "../semantic/surface/surface";
import { spatialProviderBodies, spatialTurnFacts } from "../semantic/projection/facts";
import "./agentic.css";
import "../artifacts/composition/attachments.css";
import "../functionTools/functionTools.css";
import "../skills/skills.css";


export interface AgenticModuleBindings {
  readonly runtime: AgenticRuntimeOperations;
  readonly indexingNotice?: IndexingNoticeSource;
  readonly commands: AgenticHostOperations | undefined;
  readonly runControls?: RunRequestControlsSource;
  readonly onOpenFunctionToolProfileDetails?: OpenFunctionToolProfileDetails;
  readonly onOpenProfiles?: (origin: HTMLAnchorElement) => void;
  readonly onOpenRoutingProfileDetails?: OpenRoutingProfileDetails;
  readonly onOpenRunControls?: () => void;
  readonly onReviewWindowsShell?: (profile: WindowsShellProfile) => void;
  readonly subscribeAgentSessionSummary?: (
    sessionId: string,
    listener: (summary: AgentSessionSummary | undefined) => void,
  ) => Disposable;
  readonly subscribeCoreConfigurationInvalidation?: (
    listener: (preferredPresetId?: string) => void,
  ) => Disposable;
  readonly subscribeSpatialCandidateCorpusInvalidation?: (
    listener: (
      observation: "changed" | "feedback_changed" | "unavailable" | "recovered",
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
  readonly onPromptActivityChange?: (viewId: string, label: string | undefined) => void;
  readonly onComputerOperationApprovalAttentionChange?: (
    viewId: string,
    pending: boolean,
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
      const spatialCandidateGeneration = new SpatialCandidateGeneration({
        corpusMonitored: typeof bindings.subscribeSpatialCandidateCorpusInvalidation === "function",
      });
      const spatialNeighborhoodQueryLane = new SpatialNeighborhoodQueryLane();
      const authorityListeners = new Set<() => void>();
      // Another window can change permissions without notifying this runtime.
      const attention = new AbortController();
      let away = document.visibilityState === "hidden" || !document.hasFocus();
      const returned = (focused: boolean) => {
        if (!away || document.visibilityState === "hidden") return;
        // A visible background window can still need another check on focus.
        away = !focused;
        for (const refresh of authorityListeners) refresh();
      };
      window.addEventListener("blur", () => { away = true; }, { signal: attention.signal });
      window.addEventListener("focus", () => returned(true), { signal: attention.signal });
      document.addEventListener("visibilitychange", () => {
        if (document.visibilityState === "hidden") away = true;
        else returned(document.hasFocus());
      }, { signal: attention.signal });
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
            authorityListeners,
          );
        },
        dispose() {
          disposed = true;
          attention.abort();
          authorityListeners.clear();
          corpusSubscription?.dispose();
          spatialCandidateGeneration.dispose();
        },
      };
    },
  };
}
/** Composition and DOM event wiring for one Agentic workspace view. */
class AgenticWorkspaceController implements FrontendViewController {
  readonly kind = "dom" as const;
  readonly #lifecycle = new AbortController();
  readonly #requests: RequestScope;
  readonly #operations: AgenticViewOperations | undefined;
  readonly #sessionId: string;
  readonly #appDocument?: AbortSignal;
  readonly #initialDraftText: string;
  #resizeComposer: (() => void) | undefined;
  readonly #profiles: ProfileSelectionController;
  readonly #artifacts: ArtifactCompositionController;
  readonly #session: SessionController;
  readonly #approval: ComputerApprovalController;
  readonly #outputActions: OutputArtifactActions;
  readonly #messageActions: MessageActions;
  readonly #neighborhood: SpatialNeighborhoodController;
  readonly #spatialSurface: SpatialSurfacePublisher;
  #turns: TurnSubmissionController | undefined;
  #routingTurn: RoutingTurnController | undefined;
  #routingProvenance: RoutingProvenance | undefined;
  #projection: SessionActivityProjection | undefined;
  #renderedSession: AgentSessionView | undefined;
  #artifactPresentation: ArtifactPresentationController | undefined;
  #functionToolRun: FunctionToolRunControls | undefined;
  #functionToolReceipts: FunctionToolReceiptControls | undefined;
  #functionToolAttention = false;
  #computerAttention = false;
  #constructionAttention = false;
  #publishedAuthority: ModelOnlyRunAuthority | undefined;
  #publishedToolProfile: FunctionToolProfileReadiness["profile"];
  #publishedGrantReview: FunctionToolProfileReadiness["grantReview"];
  #responseConstruction: ResponseConstructionController | undefined;
  #elements: WorkspaceElements | undefined;
  #recoveryNotice: ConversationRecoveryNotice | undefined;
  #tooltipBindings: UiTooltipBinding[] = [];
  #queue: PromptQueueController | undefined;
  #runControlsSubscription: Disposable | undefined;
  #sessionSummarySubscription: Disposable | undefined;
  #workObservationSubscription: Disposable | undefined;
  #coreConfigurationSubscription: Disposable | undefined;
  #semanticNavigationSubscription: Disposable | undefined;
  #disposed = false;
  #active = false;

  constructor(
    private readonly bindings: AgenticModuleBindings,
    readonly context: FrontendViewContext,
    private readonly spatialCandidateGeneration: SpatialCandidateGeneration,
    spatialNeighborhoodQueryLane: SpatialNeighborhoodQueryLane,
    authorityListeners: Set<() => void>,
  ) {
    const viewState = requireAgenticViewState(context.view.state);
    this.#sessionId = viewState.sessionId;
    this.#initialDraftText = viewState.draftText;
    this.#requests = new RequestScope(context.abortSignal);
    this.#operations = bindings.commands?.bindAgenticView({ moduleId: AGENTIC_FRONTEND_MODULE_ID, viewId: context.view.id });
    this.#appDocument = bindings.commands?.workspaceDocumentLifetime?.(this.#sessionId);
    const getElements = () => this.#elements;
    const getSession = () => this.#session?.selected;
    const isDisposed = () => this.#disposed;
    const isActive = () => this.#active;
    const request = (deadlineMs: number) => this.#requests.request(deadlineMs);
    const onChange = () => this.updateCommandAvailability();
    const refreshAuthority = () => this.#profiles.requestAuthorityRefresh();
    this.#profiles = new ProfileSelectionController({
      appDocument: this.#appDocument,
      onAuthorityChanged: () => {
        // Share only the invalidation. Each composer checks its own exact selection.
        for (const refresh of authorityListeners) {
          if (refresh !== refreshAuthority) refresh();
        }
      },
      operations: this.#operations, request, isActive,
      isRunning: () => this.#turns?.running === true || this.#routingTurn?.running === true,
      isUncertain: () => this.#turns?.uncertain === true || this.#routingTurn?.pending === true,
      hasActiveTurn: () => getSession()?.summary.activeTurnId != null,
      canQueuePrompt: () => this.#queue?.available === true,
      attachmentCount: () => this.#artifacts?.submissionAttachmentCount() ?? 0,
      abortControlsCheck: () => { this.#turns?.abortControlsCheck(); this.#routingTurn?.abortControlsCheck(); }, onChange,
      onLoaded: () => { const selected = getSession(); if (selected) this.#neighborhood.refresh(selected); },
      ...(bindings.runControls ? { getRunControls: () => bindings.runControls?.getSnapshot()?.controls } : {}),
      onOpenProfileDetails: bindings.onOpenFunctionToolProfileDetails,
      onOpenRoutingProfileDetails: bindings.onOpenRoutingProfileDetails,
      onOpenRunControls: bindings.onOpenRunControls,
      onReviewWindowsShell: bindings.onReviewWindowsShell,
    });
    this.#artifacts = new ArtifactCompositionController({
      operations: this.#operations, getElements, getSession,
      getSelectedProfile: () => this.#profiles.routing.selected ? undefined : this.#profiles.selectedProfile,
      isRunning: () => this.#turns?.running === true || this.#routingTurn?.running === true,
      isAuthorityChanging: () => this.#profiles.authorityChanging,
      isUncertain: () => this.#turns?.uncertain === true ||
        (this.#routingTurn?.pending === true && !this.#queue?.available),
      isDisposed, request,
      onAttachmentCountChanged: (previous) => this.#profiles.invalidateAuthorityForAttachmentProfileTransition(previous),
      onProjectionChanged: (view) => this.renderProjection(view), onChange,
    });
    this.#session = new SessionController({
      operations: this.#operations, sessionId: this.#sessionId, getElements, isDisposed, isActive,
      isUncertain: () => this.#turns?.uncertain === true || this.#routingTurn?.checkingReceipt === true, request,
      recoveryPollDelay: () => this.#routingTurn?.checkingReceipt ? 1_500 : this.#turns?.reconciliationDelayMs ?? SESSION_ACTIVE_POLL_MS,
      onSelected: (view) => this.applySessionProjection(view),
      onActivity: (activity) => {
        this.#projection?.applySessionActivity(activity);
        // Tool observations are rare and change the spatial run projection;
        // text deltas stream far too often to republish the scene for each.
        if (activity.kind.startsWith("tool_")) {
          this.#spatialSurface.notify();
          this.#functionToolReceipts?.refresh(activity.turnId);
        }
      },
      activityCursors: () => this.#projection?.activityCursors ?? new Map(),
      recoverSubmission: async () => { await Promise.all([this.#turns?.recoverSubmission(), this.#routingTurn?.recover()]); },
      onReadFailed: () => this.#neighborhood.sessionReadFailed(), onChange,
    });
    this.#approval = new ComputerApprovalController({
      operations: this.#operations, sessionId: this.#sessionId, getElements, getSession,
      isDisposed, isActive, request,
      onAttentionChange: (pending) => { this.#computerAttention = pending; this.notifyApprovalAttention(); },
    });
    this.#outputActions = new OutputArtifactActions({
      operations: this.#operations, sessionId: this.#sessionId, getElements, getSession,
      isDisposed, request, openPreview: (button) => this.#artifactPresentation?.openPreview(button),
    });
    this.#messageActions = new MessageActions({
      viewId: context.view.id, sessionId: this.#sessionId,
      getSession, isDisposed, onForkResponse: bindings.onForkResponse,
      getComposer: () => getElements()?.goal, isQueuePaused: () => this.#queue?.paused === true,
      getRunControls: () => bindings.runControls?.getSnapshot()?.controls,
      onOpenProfileDetails: bindings.onOpenFunctionToolProfileDetails,
    });
    this.#neighborhood = new SpatialNeighborhoodController({
      sessionId: this.#sessionId, query: this.#operations?.querySpatialSemanticNeighborhood,
      candidateGeneration: spatialCandidateGeneration, queryLane: spatialNeighborhoodQueryLane,
      abortSignal: context.abortSignal, isActive, isDisposed,
      getSession, request,
      onChange: () => {
        this.#recoveryNotice?.relatedReads.update("conversations",
          this.#neighborhood.problem === "unavailable" || this.#neighborhood.continuationDiscarded ? {
            message: this.#neighborhood.continuationDiscarded
              ? "This list is stale. Refresh to see the latest related conversations."
              : "Related conversations could not be checked.",
            refreshing: this.#neighborhood.freshness === "refreshing",
            retry: () => this.#neighborhood.invalidate(),
          } : undefined);
        this.#spatialSurface?.notify();
      },
    });
    const media = new SpatialMessagePresentationReader({
      sessionId: this.#sessionId, readTurn: this.#operations?.getAgentSessionTurn,
      readContent: this.#operations?.getAgentSessionArtifactContent, getSession,
      getNeighborhood: () => this.#neighborhood.projection,
      getFreshness: () => this.#neighborhood.freshness, request,
      presentArtifact: (item) => this.#artifactPresentation?.presentArtifact(item) ?? Promise.resolve(),
    });
    this.#spatialSurface = new SpatialSurfacePublisher({
      viewId: context.view.id, isActive, getSession, neighborhood: this.#neighborhood,
      resolveMessagePresentation: (query) => media.resolve(query), navigateToTarget: bindings.onNavigateSemanticTarget,
      previewArtifact: (query) => media.preview(query),
      previewAcquiredFile: (query) => media.previewAcquiredFile(query),
      getTurnFacts: () => spatialTurnFacts(
        getSession(), (turnId) => this.#projection?.liveActivity(turnId), this.awaitingApproval(),
      ),
      getProviderBodies: () => spatialProviderBodies(
        this.#profiles.authority,
        this.#profiles.toolProfiles?.profile,
        this.#profiles.toolProfiles?.grantReview,
      ),
    });
    this.#runControlsSubscription = bindings.runControls?.subscribe(() => this.#profiles.runControlsChanged());
    this.#sessionSummarySubscription = bindings.subscribeAgentSessionSummary?.(this.#sessionId, (summary) => this.#session.observeCatalogSessionSummary(summary));
    this.#coreConfigurationSubscription = bindings.subscribeCoreConfigurationInvalidation?.((preferred) => this.#profiles.requestRefresh(preferred));
    this.#semanticNavigationSubscription = bindings.subscribeSemanticNavigationTargets?.(context.view.id, (target) => this.#session.revealSemanticTarget(target));
    authorityListeners.add(refreshAuthority);
    this.#lifecycle.signal.addEventListener("abort", () => authorityListeners.delete(refreshAuthority), { once: true });
  }


  mount(container: HTMLElement): Disposable {
    if (this.#disposed || this.context.abortSignal.aborted) {
      throw new Error("Agentic workspace was closed before mount.");
    }
    const elements = buildWorkspace(this.context.view.id,
      (value) => void this.#profiles.chooseProfile(value), () => this.#profiles.retryProfiles(),
      this.bindings.onOpenProfiles);
    this.#elements = elements;
    this.#appDocument?.addEventListener("abort", () => {
      this.#profiles.requestRefresh();
      this.#queue?.invalidate();
    }, { once: true, signal: this.#lifecycle.signal });
    this.#artifactPresentation = new ArtifactPresentationController({
      elements,
      sessionId: this.#sessionId,
      getSession: () => this.#session.selected,
      readContent: this.#operations?.getAgentSessionArtifactContent,
      signal: this.context.abortSignal,
    });
    if (this.#operations?.skills) {
      bindSkillMentions(elements.goal, this.#operations.skills, this.#lifecycle.signal);
    }
    if (this.#operations?.functionTools) {
      this.#functionToolReceipts = new FunctionToolReceiptControls(
        this.#operations.functionTools, (turn, activity) => {
          updateToolFailureMessage(turn, activity);
          if (this.#session.selected?.summary.latestTurnId === turn.turnId) this.updateCommandAvailability();
        },
      );
      this.#functionToolRun = new FunctionToolRunControls(
        this.#operations.functionTools, this.#sessionId, elements, (pending) => {
          this.#functionToolAttention = pending;
          this.notifyApprovalAttention();
        },
      );
    }
    if (this.#operations?.responseConstruction) {
      this.#responseConstruction = new ResponseConstructionController(this.#operations.responseConstruction,
        this.#sessionId, elements, (milliseconds) => this.#requests.request(milliseconds), () => this.#active, (pending) => {
          this.#constructionAttention = pending; this.notifyApprovalAttention();
        });
    }
    this.#profiles.mount(elements);
    this.#projection = new SessionActivityProjection({
      sessionId: this.#sessionId, getElements: () => this.#elements,
      getSession: () => this.#session.selected, isDisposed: () => this.#disposed,
      hasPendingApproval: () => this.awaitingApproval(), artifacts: this.#artifacts,
      functionToolRun: this.#functionToolRun, functionToolReceipts: this.#functionToolReceipts,
      canEditFileInput: () => Boolean(this.bindings.onOpenFunctionToolProfileDetails && this.bindings.runControls?.getSnapshot()?.controls),
      onThumbnailsChanged: () => this.#artifactPresentation?.refreshThumbnails(),
    });
    this.#turns = new TurnSubmissionController({
      operations: this.#operations, sessionId: this.#sessionId,
      getElements: () => this.#elements, isDisposed: () => this.#disposed,
      signal: this.#lifecycle.signal, request: (deadline) => this.#requests.request(deadline),
      profiles: this.#profiles, artifacts: this.#artifacts, session: this.#session,
      functionToolRun: this.#functionToolRun, runControls: this.bindings.runControls,
      onOpenRunControls: this.bindings.onOpenRunControls,
      onChange: () => this.updateCommandAvailability(), onFollow: () => this.#projection?.follow(),
      onProjectionChanged: (view) => {
        this.renderProjection(view);
        this.bindings.onSessionSnapshot?.(this.context.view.id, view.summary);
      },
      onSpatialChanged: () => this.#spatialSurface.notify(),
      onDraftAccepted: () => {
        this.context.view.state = { schemaVersion: 1, sessionId: this.#sessionId };
        this.#resizeComposer?.();
      },
    });
    this.#routingTurn = new RoutingTurnController({
      operations: this.#operations?.routing, profiles: this.#profiles.routing,
      runControls: this.bindings.runControls, onOpenRunControls: this.bindings.onOpenRunControls, sessionId: this.#sessionId,
      session: this.#session, artifacts: this.#artifacts, functionToolRun: this.#functionToolRun,
      getElements: () => this.#elements, request: (deadline) => this.#requests.request(deadline),
      onChange: () => this.updateCommandAvailability(), onFollow: () => this.#projection?.follow(),
      onDraftAccepted: () => {
        this.context.view.state = { schemaVersion: 1, sessionId: this.#sessionId };
        this.#resizeComposer?.();
      },
    });
    if (this.#operations?.pendingInputs) this.#queue = new PromptQueueController({
      operations: this.#operations.pendingInputs, sessionId: this.#sessionId, elements,
      appDocument: this.#appDocument,
      active: this.#active,
      monitorAvailable: this.bindings.subscribeSpatialCandidateCorpusInvalidation !== undefined,
      capture: (text, signal) => captureQueuedPrompt({ profiles: this.#profiles, artifacts: this.#artifacts,
        runControls: this.bindings.runControls, text, signal }),
      prepareTextOnlyDraft: () => this.#artifacts.pendingCount === 0 && this.#artifacts.excludeFilesFromNextPrompt(),
      onChange: () => this.updateCommandAvailability(),
      onProgress: () => { void this.#session.refreshSelectedSession(true); },
      onAccepted: (text, steering) => {
        if (elements.goal.value === text) {
          elements.goal.value = "";
          if (!steering) this.#artifacts.clearComposedAttachments();
          this.context.view.state = { schemaVersion: 1, sessionId: this.#sessionId };
          this.#resizeComposer?.();
        }
      },
    });
    this.#workObservationSubscription = this.bindings.subscribeSpatialCandidateCorpusInvalidation?.(observation => {
      if (observation === "feedback_changed") return;
      this.#queue?.invalidate();
      this.#functionToolReceipts?.refresh();
    });
    this.#routingProvenance = new RoutingProvenance({ operations: this.#operations?.routing, viewId: this.context.view.id,
      sessionId: this.#sessionId, request: (deadline) => this.#requests.request(deadline),
      openDetails: this.bindings.onOpenRoutingProfileDetails });
    elements.goal.value = this.#initialDraftText;
    container.append(elements.root);
    this.#recoveryNotice = new ConversationRecoveryNotice(this.bindings.indexingNotice);
    this.#recoveryNotice.element.classList.add("spatial-status--composer");
    elements.composer.before(this.#recoveryNotice.element);
    this.#resizeComposer = bindComposerSizing(elements.goal, this.#lifecycle.signal);
    this.#tooltipBindings = [elements.root, elements.artifactDialog.body,
      elements.artifactDialogHeaderActions, elements.authorityDialog.body]
      .map(root => bindUiTooltips(root));
    this.context.extensions.createOutlet<AgenticSpatialSurfaceV3>({
      target: AGENTIC_SPATIAL_EXTENSION_TARGET,
      instanceId: "agentic-spatial-surface",
      container: elements.spatialOutlet,
      cardinality: "one",
      getSnapshot: () => this.#spatialSurface.snapshot({
        readerRoot: elements.reader, composerRoot: elements.composer,
        recoveryNotice: this.#recoveryNotice,
        getItems: (requiredSourceBraneIds) => collectSpatialItems(elements, this.#sessionId, requiredSourceBraneIds),
      }),
    });
    this.context.abortSignal.addEventListener("abort", () => this.#requests.abortAll(), {
      once: true,
      signal: this.#lifecycle.signal,
    });
    elements.authorize.addEventListener(
      "click",
      () => void this.#profiles.changeAuthority("grant"),
      { signal: this.#lifecycle.signal },
    );
    elements.revoke.addEventListener(
      "click",
      () => void this.#profiles.changeAuthority("revoke"),
      { signal: this.#lifecycle.signal },
    );
    elements.authorityGrantList.addEventListener(
      "click",
      (event) => {
        const target = event.target;
        if (!(target instanceof Element)) return;
        const action = target.closest<HTMLButtonElement>(
          "button[data-authority-grant-kind]",
        );
        const grantKind = authorityGrantKind(action?.dataset.authorityGrantKind);
        if (grantKind !== undefined) {
          void this.#profiles.changeAuthority("revoke", grantKind);
        }
      },
      { signal: this.#lifecycle.signal },
    );
    elements.manageAuthority.addEventListener(
      "click",
      () => openAuthorityManagement(elements),
      { signal: this.#lifecycle.signal },
    );
    elements.goal.addEventListener("input", () => this.updateCommandAvailability(), {
      signal: this.#lifecycle.signal,
    });
    elements.goal.addEventListener(
      "paste",
      (event) => {
        if (event.defaultPrevented || elements.goal.disabled) return;
        // Snapshot while clipboard data is readable. File payloads take
        // precedence over accompanying names/URLs; plain text stays native.
        const files = Array.from(event.clipboardData?.files ?? []);
        if (files.length === 0) return;
        event.preventDefault();
        if (this.#profiles.loading) return;
        void this.#artifacts.importFiles(files);
      },
      { signal: this.#lifecycle.signal },
    );
    elements.goal.addEventListener(
      "keydown",
      (event) => {
        const coarse = window.matchMedia?.("(pointer: coarse)").matches ?? false;
        const plainEnter = !event.ctrlKey && !event.metaKey && isSendShortcut(event, coarse);
        if (!plainEnter) return;
        event.preventDefault();
        if (!elements.run.hidden && !elements.run.disabled) {
          elements.form.requestSubmit(elements.run);
        }
      },
      { signal: this.#lifecycle.signal },
    );
    elements.attachments.addEventListener(
      "change",
      () => {
        const files = Array.from(elements.attachments.files ?? []);
        elements.attachments.value = "";
        void this.#artifacts.importFiles(files);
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
          this.#artifacts.removeAttachment(artifactId);
        }
      },
      { signal: this.#lifecycle.signal },
    );
    elements.excludePromptFiles.addEventListener("click", () => this.#artifacts.excludeFilesFromNextPrompt(), {
      signal: this.#lifecycle.signal,
    });
    elements.form.addEventListener(
      "submit",
      (event) => {
        event.preventDefault();
        // A routed prompt waits for classification before it becomes a turn.
        // Retain it in Core's input ledger so acknowledgement can free the
        // composer immediately and the pending prompt remains inspectable.
        if (this.#queue?.available && (this.#profiles.routing.selected || this.#session.selected?.summary.activeTurnId != null || this.#routingTurn?.pending || this.#queue.hasWork || this.#queue.uncertain)) void this.#queue.enqueue();
        else if (this.#profiles.routing.selected) void this.#routingTurn?.submit();
        else void this.#turns?.submit();
      },
      { signal: this.#lifecycle.signal },
    );
    elements.cancelTurn.addEventListener(
      "click",
      () => {
        if (this.#routingTurn?.pending || this.#routingTurn?.checkingControls) void this.#routingTurn.cancel();
        else void this.#turns?.cancelActiveTurn();
      },
      { signal: this.#lifecycle.signal },
    );
    elements.approveOperation.addEventListener(
      "click",
      () => void this.#approval.decideComputerOperation("approve"),
      { signal: this.#lifecycle.signal },
    );
    elements.allowOperationForRequest.addEventListener(
      "click",
      () => void this.#approval.decideComputerOperation("approve", true),
      { signal: this.#lifecycle.signal },
    );
    elements.denyOperation.addEventListener(
      "click",
      () => void this.#approval.decideComputerOperation("deny"),
      { signal: this.#lifecycle.signal },
    );
    elements.history.addEventListener(
      "click",
      (event) => {
        const target = event.target;
        const button =
          target instanceof Element
            ? target.closest<HTMLButtonElement>(
              "button[data-message-action], button[data-output-artifact-action], button[data-artifact-context-action], button[data-artifact-preview-action]",
            )
            : null;
        if (button === null || !elements.history.contains(button)) return;
        if (button.dataset.artifactPreviewAction !== undefined) {
          void this.#artifactPresentation?.openPreview(button);
        } else if (button.dataset.artifactContextAction !== undefined) {
          this.#artifacts.handleArtifactContextAction(button);
        } else if (button.dataset.outputArtifactAction !== undefined) {
          void this.#outputActions.handleOutputArtifactAction(button);
        } else {
          void this.#messageActions.handleMessageAction(button);
        }
      },
      { signal: this.#lifecycle.signal },
    );
    elements.reader.addEventListener(
      "scroll",
      () => this.#projection?.onScroll(),
      { passive: true, signal: this.#lifecycle.signal },
    );
    this.updateCommandAvailability();
    return { dispose: () => this.unmount() };
  }
  activate(): void {
    const wasActive = this.#active;
    this.#active = true;
    this.#elements?.root.removeAttribute("aria-hidden");
    this.#resizeComposer?.();
    this.#functionToolRun?.setActive(true);
    this.#functionToolReceipts?.setActive(true);
    this.#projection?.setActive(true);
    this.#queue?.setActive(true);
    if (this.#elements?.operationApproval.dataset.approvalId !== undefined) {
      queueMicrotask(() => {
        if (this.#active && !this.#disposed && this.#elements?.operationApproval.hidden === false) this.#elements.operationApproval.focus({ preventScroll: true });
      });
    }
    if (!wasActive) {
      this.#profiles.startRequestedRefresh();
      this.#neighborhood.prepareActivation();
      void this.#session.refreshSelectedSession(true);
    }
  }
  deactivate(): void {
    this.#active = false;
    this.#profiles.reviewNativeTools(false);
    this.#recoveryNotice?.relatedReads.dismiss();
    this.#elements?.profile.close();
    this.#functionToolRun?.setActive(false);
    this.#functionToolReceipts?.setActive(false);
    this.#projection?.setActive(false);
    this.#queue?.setActive(false);
    this.#session.deactivate();
    this.#neighborhood.release();
    this.#elements?.root.setAttribute("aria-hidden", "true");
  }
  dispose(): void {
    if (this.#disposed) return;
    this.#disposed = true;
    this.unmount();
  }
  private unmount(): void {
    this.#runControlsSubscription?.dispose();
    this.#profiles.dispose();
    this.#functionToolRun?.dispose();
    this.#functionToolReceipts?.dispose();
    this.#functionToolReceipts = undefined;
    this.#functionToolRun = undefined;
    this.#queue?.dispose();
    this.#turns?.dispose();
    this.#routingTurn?.dispose();
    this.#routingProvenance?.dispose();
    this.#projection?.dispose();
    this.#artifactPresentation?.dispose();
    this.#artifactPresentation = undefined;
    this.#approval.dispose();
    this.#responseConstruction?.dispose();
    this.#responseConstruction = undefined;
    this.#session.dispose();
    this.#requests.abortAll();
    this.#lifecycle.abort();
    this.#resizeComposer = undefined;
    this.#tooltipBindings.splice(0).forEach(binding => binding.dispose());
    this.#neighborhood.dispose();
    this.#sessionSummarySubscription?.dispose();
    this.#workObservationSubscription?.dispose();
    this.#coreConfigurationSubscription?.dispose();
    this.#semanticNavigationSubscription?.dispose();
    this.#semanticNavigationSubscription = undefined;
    this.#spatialSurface.dispose();
    this.#recoveryNotice?.dispose();
    this.#artifacts.dispose();
    this.#elements?.profile.dispose();
    this.#elements?.profileLoadNotice.dispose();
    this.#elements?.disposeOperationApproval();
    this.#elements?.disposeAttachmentCompatibility();
    this.#elements?.authorityDialog.dispose();
    this.#elements?.artifactDialog.dispose();
    this.#elements?.root.remove();
    this.#elements = undefined;
    this.bindings.onPromptActivityChange?.(this.context.view.id, undefined);
  }
  private renderProjection(view: AgentSessionView): void {
    const elements = this.#elements;
    if (elements) {
      this.#renderedSession = view;
      this.#projection?.renderSessionProjection(elements, view);
      this.#routingProvenance?.decorate(elements.history);
    }
  }
  private applySessionProjection(selected: AgentSessionView): void {
    const elements = this.#elements;
    if (!elements) return;
    if (this.#renderedSession?.summary.revision !== selected.summary.revision) this.#queue?.invalidate();
    this.#projection?.acceptSnapshot(selected);
    this.#turns?.reconcileSnapshot(selected);
    this.#artifacts.syncDefaultArtifactContext(selected);
    this.#profiles.refreshDeferredAuthorityWhenIdle();
    this.context.setTitle(selected.summary.title);
    this.spatialCandidateGeneration.observe(selected.summary);
    this.bindings.onSessionSnapshot?.(this.context.view.id, selected.summary);
    // Readback does not alter an unchanged canonical transcript. Keep its DOM
    // and reading position during warm activation and background recovery.
    // Compare the complete projection: content-read recovery need not advance
    // the durable turn revision.
    if (JSON.stringify(this.#renderedSession) !== JSON.stringify(selected)) {
      this.renderProjection(selected);
    }
    this.#artifactPresentation?.refreshSession();
    this.#approval.syncComputerOperationApproval(selected);
    this.#responseConstruction?.sync(selected);
    if (this.#turns?.uncertain) {
      this.#session.scheduleSessionPoll(this.#turns.reconciliationDelayMs);
      clearNode(elements.resultFacts);
      this.#turns.renderSubmissionReconciliationNotice();
    }
    if (this.#routingTurn?.pending) {
      this.#routingTurn.renderNotice();
      if (this.#routingTurn.checkingReceipt) this.#session.scheduleSessionPoll(1_500);
    }
    const pendingApproval = this.awaitingApproval();
    elements.sessionStatus.textContent = pendingApproval ? "Waiting for approval." : sessionStatusText(selected.summary);
    elements.sessionStatus.hidden = true;
    elements.sessionStatus.removeAttribute("title");
    elements.sessionStatus.removeAttribute("aria-busy");
    elements.status.textContent = this.#routingTurn?.terminalUnknown ? "Routing outcome unconfirmed" : (this.#turns?.uncertain || this.#routingTurn?.pending) ? "Waiting for confirmation" : pendingApproval ? "Waiting for approval" : selected.summary.activeTurnState === null ? "Ready" : "Working";
    this.#neighborhood.refresh(selected);
    this.#spatialSurface.notify();
    this.updateCommandAvailability();
  }
  private notifyApprovalAttention(): void {
    this.#projection?.syncApprovalLabel();
    try { this.bindings.onComputerOperationApprovalAttentionChange?.(this.context.view.id, this.#computerAttention || this.#functionToolAttention || this.#constructionAttention); }
    catch { /* Attention cannot affect approval custody or the exact decision path. */ }
    this.#spatialSurface.notify();
  }

  /** Whether any local approval currently blocks this view's active work. */
  private awaitingApproval(): boolean {
    return this.#functionToolRun?.pending === true ||
      this.#approval.pending || this.#responseConstruction?.pending === true;
  }

  private promptActivityLabel(): string | undefined {
    if (this.#turns?.uncertain) return "Checking delivery";
    if (this.#turns?.checkingControls || this.#turns?.running || this.#routingTurn?.running) return "Sending prompt";
    if (this.#routingTurn?.checkingReceipt) return "Waiting for routing";
    return this.#queue?.activityLabel;
  }

  private updateCommandAvailability(): void {
    // Authority inspection and the Tool Profile grant review carry the
    // provider egress facts the spatial scene presents; republish only when
    // one of those Core results changed.
    const toolProfile = this.#profiles.toolProfiles?.profile;
    const grantReview = this.#profiles.toolProfiles?.grantReview;
    if (
      this.#profiles.authority !== this.#publishedAuthority ||
      toolProfile !== this.#publishedToolProfile ||
      grantReview !== this.#publishedGrantReview
    ) {
      this.#publishedAuthority = this.#profiles.authority;
      this.#publishedToolProfile = toolProfile;
      this.#publishedGrantReview = grantReview;
      this.#spatialSurface.notify();
    }
    const elements = this.#elements;
    if (elements === undefined) {
      return;
    }
    this.bindings.onPromptActivityChange?.(this.context.view.id, this.promptActivityLabel());
    const authorityAvailable = this.#operations !== undefined;
    const sessionsAvailable =
      durableSessionOperations(this.#operations) !== undefined;
    const routingProfile = this.#profiles.routing.selected;
    const routing = routingProfile !== undefined;
    const presetSelected = routing || this.#profiles.selectedProfile !== undefined;
    const modelSelected = routing || this.#profiles.selectedModelId !== undefined;
    const authorityActive = routing ? this.#profiles.routing.canSubmit : this.#profiles.currentAuthorityIsActive();
    const canPrepareTools = this.#profiles.toolProfiles?.canPrepareForRun === true;
    const authorityHasActiveGrant = authorityHasAnyActiveGrant(this.#profiles.authority);
    const functionProfile = this.#profiles.selectedProfile?.preset.family === FUNCTION_TOOL_FAMILY;
    if (functionProfile) elements.runDetails.hidden = !this.#profiles.toolProfiles?.requiresAttention;
    const profileReady = routing || this.#profiles.selectedConversationPreset() !== undefined || (functionProfile && this.#operations?.functionTools !== undefined);
    const draftLocked =
      this.#queue?.busy || this.#routingTurn?.running || (this.#routingTurn?.pending && !this.#queue?.available) ||
      this.#turns?.checkingControls ||
      this.#turns?.running ||
      this.#profiles.selectingProfile ||
      this.#profiles.authorityChanging ||
      this.#artifacts.importing ||
      this.#turns?.cancelling ||
      (this.#turns?.uncertain ?? false);
    const locked = draftLocked || this.#profiles.loading;
    const sessionActive = this.#session.selected?.summary.activeTurnId != null;
    const queueing = this.#queue?.available && (sessionActive || this.#routingTurn?.pending || this.#queue.hasWork || this.#queue.uncertain);
    const textProfileHasFiles = functionProfile &&
      this.#profiles.selectedProfile?.preset.executionProfile === TEXT_FUNCTION_TOOLS &&
      this.#artifacts.submissionAttachmentCount() > 0;
    elements.attachmentCompatibility.hidden = !textProfileHasFiles;
    elements.excludePromptFiles.disabled = locked || sessionActive;
    elements.profile.setDisabled(locked || !authorityAvailable);
    const session = this.#session.selected;
    const latest = session?.summary.latestTurnState === "failed"
      ? session.turns.find(turn => turn.turnId === session.summary.latestTurnId) : undefined;
    this.#profiles.reviewNativeTools(!!session && !session.summary.archived && !locked && !sessionActive && !queueing && !routing && !this.#routingTurn?.pending,
      latest, latest ? this.#functionToolReceipts?.activityFor(latest)?.failedNativeTools : undefined);
    elements.authorize.disabled =
      locked || !authorityAvailable || !presetSelected || !modelSelected || authorityActive;
    elements.revoke.disabled = locked || !authorityAvailable || !authorityActive;
    elements.manageAuthority.disabled =
      locked || !authorityAvailable || !authorityHasActiveGrant;
    for (const action of elements.authorityGrantList.querySelectorAll(
      "button[data-authority-grant-kind]",
    )) {
      if (action instanceof HTMLButtonElement) action.disabled = locked;
    }
    elements.goal.disabled =
      draftLocked || !authorityAvailable || !sessionsAvailable || !presetSelected || (sessionActive && !queueing);
    elements.attachments.disabled =
      locked ||
      (functionProfile && this.#profiles.selectedProfile?.preset.executionProfile === TEXT_FUNCTION_TOOLS) ||
      !authorityAvailable ||
      this.#artifacts.pendingCount >= MAX_COMPOSED_ARTIFACTS;
    for (const remove of elements.attachmentList.querySelectorAll("button")) {
      remove.disabled = locked;
    }
    const routingCancel = this.#routingTurn?.canCancel;
    const checking = routingCancel || this.#turns?.checkingControls || this.#turns?.checkingTools;
    const stopping = this.#session.selected?.summary.activeTurnState === "cancellation_requested";
    elements.cancelTurn.hidden = !checking && !sessionActive;
    elements.cancelTurn.disabled = !authorityAvailable || (this.#routingTurn?.pending === true && !routingCancel) ||
      (!checking && (!sessionActive || this.#turns?.cancelling || stopping));
    setCancelActionLabel(elements.cancelTurn, this.#routingTurn?.checkingControls ? "Cancel controls check" : routingCancel ? "Stop routing" : this.#turns?.checkingTools ? "Cancel tool check"
      : this.#turns?.checkingControls ? "Cancel controls check"
        : this.#turns?.cancelling ? "Requesting stop…" : stopping ? "Stopping when safe…" : "Stop");
    elements.run.hidden = !elements.cancelTurn.hidden && !queueing;
    if (queueing) setRunActionLabel(elements.run, this.#queue?.uncertain ? "Check queued request" : "Add to queue");
    else if (!locked && elements.cancelTurn.hidden) setRunActionLabel(elements.run, "Send");
    this.#queue?.updateControls(Boolean(locked), this.#artifacts.pendingCount > 0);
    elements.run.disabled =
      locked ||
      (!routing && this.#profiles.shellReviewNeeded) ||
      !authorityAvailable ||
      !sessionsAvailable ||
      !presetSelected ||
      !modelSelected ||
      !profileReady ||
      !(functionProfile ? canPrepareTools : authorityActive) ||
      (functionProfile && (
        (this.#profiles.selectedProfile?.preset.executionProfile === CONTEXTUAL_FUNCTION_TOOLS && this.#artifacts.submissionAttachments().length === 0) ||
        textProfileHasFiles
      )) ||
      (sessionActive && !queueing) ||
      elements.goal.value.trim().length === 0;
    const authorizationHint = this.#profiles.loading && !this.#profiles.selectingProfile
      ? "Checking profile authorization…"
      : this.#profiles.authority === undefined
        ? "Check this profile’s authorization before sending"
        : "Authorize this exact profile before sending";
    setUiTooltip(elements.run, !authorityAvailable || !sessionsAvailable
      ? "Trusted Shell session unavailable"
      : !presetSelected
        ? "Choose a run profile"
        : !routing && this.#profiles.shellReviewNeeded
          ? this.#profiles.commandsOff ? "This Agent requires PowerShell. Commands are off." : "Review this profile’s computer before sending"
        : !modelSelected
          ? "This profile’s saved model is unavailable. Choose another profile or edit it in Settings → Profiles."
          : !profileReady || this.#profiles.selectedProfile?.availability === "unavailable" || this.#profiles.authorityProfileRepairRequired
            ? "Review this run profile in Settings → Profiles"
            : !(functionProfile ? canPrepareTools : authorityActive)
              ? routing ? "Review routing access and destination Profiles" : functionProfile ? "Review this profile’s tool permissions" : authorizationHint
              : functionProfile && this.#profiles.selectedProfile?.preset.executionProfile === CONTEXTUAL_FUNCTION_TOOLS && this.#artifacts.submissionAttachments().length === 0
                ? "This older file Profile needs an attachment. Edit and save it in Settings → Profiles to make files optional."
                : textProfileHasFiles
                  ? "Choose a profile with Text and files, or exclude the selected files"
                  : queueing
                    ? "Queue this prompt for the next turn"
                  : sessionActive
                    ? "This conversation is already working"
                    : elements.goal.value.trim().length === 0
                      ? "Enter a message"
                      : locked
                        ? "The composer is busy"
                        : "Send message");
  }
}
const CANONICAL_SESSION_ID = /^[0-9a-f]{8}-[0-9a-f]{4}-[1-5][0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/;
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
