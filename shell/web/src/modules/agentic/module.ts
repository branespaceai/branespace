import { FunctionToolProfileToolsChangedError } from "../../contracts/functionToolGrants";
import {
  SpatialRelevanceIndexingPending,
  SpatialRelevanceQueryError,
} from "../../contracts/spatial";
import { ApiClientError } from "../../bridge/apiClient";
import type { AgenticRunDefaults, AgenticRunDefaultsSource } from "../../contracts/agenticRunDefaults";
import type { OpenFunctionToolProfileDetails } from "../../contracts/profileNavigation";
import type {
  Disposable,
  FrontendContributionModule,
  FrontendModuleRuntime,
  FrontendViewContext,
  FrontendViewController,
} from "../../composition/contracts";
import type {
  AgentRunAuthorityGrantKind,
  AgenticHostOperations,
  AgenticRuntimeOperations,
  AgenticViewOperations,
  AgentSessionComputerOperationApproval,
  AgentSessionActivity,
  AgentSessionLiveActivity,
  AgentSessionLiveActivityItem,
  AgentSessionSummary,
  AgentSessionTurn,
  AgentSessionTurnSubmissionOutcome,
  AgentSessionView,
  ImportedLocalArtifact,
  ModelOnlyCompositionPreset,
  ModelOnlyCompositionPresetCatalog,
  ModelOnlyRunAuthority,
  ProviderAccountModel,
} from "../../contracts/agentic";
import type {
  SequentialCompositionPreset,
  SequentialCompositionPresetList,
} from "../../contracts/onboarding";
import { CONTEXTUAL_FUNCTION_TOOLS, TEXT_FUNCTION_TOOLS, FUNCTION_TOOL_FAMILY, type FunctionToolProfile } from "../../contracts/functionTools";
import { FunctionToolProfileControls, listConversationFunctionToolProfiles } from "./functionToolProfiles";
import { FunctionToolRunControls } from "./functionToolControls";
import {
  AGENTIC_SPATIAL_EXTENSION_TARGET,
  MAX_SPATIAL_MESSAGE_FILE_ITEMS,
  MAX_SPATIAL_MESSAGE_MEDIA_BYTES,
  MAX_SPATIAL_MESSAGE_MEDIA_ITEM_BYTES,
  MAX_SPATIAL_MESSAGE_MEDIA_ITEMS,
  SPATIAL_SEMANTIC_NEIGHBORHOOD_V2_SCHEMA_ID,
  type AgenticSpatialSurfaceV3,
  type SpatialSemanticFilePreview,
  type SpatialSemanticMedia,
  type SpatialSemanticMediaQuery,
  type SpatialSemanticMessagePresentation,
  type SpatialSemanticNavigationTarget,
  type SpatialSemanticNeighborhood,
  type SpatialSemanticNeighborhoodV2,
  type SpatialSemanticNeighborhoodNode,
  type SpatialSemanticNeighborhoodFreshness,
} from "../../contracts/spatial";
import {
  bindUiTooltips,
  setUiTooltip,
  type UiTooltipBinding,
} from "../../host/tooltipOverlay";
import {
  AGENTIC_FRONTEND_MODULE_ID,
  AGENTIC_WORKSPACE_CONTRIBUTION_ID,
} from "./descriptor";
import {
  buildWorkspace,
  clearNode,
  clearSelect,
  option,
  setLoadingIndicator,
  type WorkspaceElements,
} from "./view";
import {
  artifactPreviewKind,
  attachmentTypeLabel,
  createAttachmentPreviewUrl,
  hasRecognizablePdfHeader,
  humanFileSize,
  readTextArtifactPreview,
  renderAttachments,
  revokeAttachmentPreviewUrl,
  supportsSafeRasterPreview,
} from "./attachments";
import {
  appendTechnicalFact,
  agentSessionExecutionProfile,
  authorityHasAnyActiveGrant,
  authorityInspectionRequiresProfileRepair,
  authorityIsActiveForExecutionProfile,
  authoritySelection,
  collectSpatialItems,
  commandError,
  mutationAcceptanceWasConfirmed,
  mutationOutcomeMayBeUnknown,
  closeAuthorityManagement,
  openAuthorityManagement,
  queryError,
  renderAuthority,
  renderAuthorityDormant,
  renderAuthorityError,
  renderAuthorityPending,
  renderAuthorityProfileRepairRequired,
  renderAgentSession,
  renderModelCatalog,
  renderModelFallback,
  renderModelPending,
  renderNotice,
  renderProfileUnavailable,
  renderProviderAccountCatalog,
  isToolExecutionProfile,
} from "./rendering";
import {
  openLocalPdfPreview,
  type LocalPdfPreviewDocument,
} from "./pdfPreview";
import {
  conversationArtifactPreviewSequence,
  renderArtifactTextSource,
  resetArtifactTextSource,
  type ConversationArtifactPreviewItem,
} from "./artifactPreview";
import "./agentic.css";
import "./attachments.css";
import "./functionTools.css";
import "./skills.css";
import { bindSkillMentions } from "./skillMentions";
import { FunctionToolReceiptControls } from "./functionToolReceipts";

const QUERY_DEADLINE_MS = 8_000;
const MODEL_CATALOG_DEADLINE_MS = 12_000;
const ARTIFACT_IMPORT_DEADLINE_MS = 60_000;
const ARTIFACT_CONTENT_DEADLINE_MS = 60_000;
const SESSION_COMMAND_DEADLINE_MS = 15_000;
// Bounded catalog preparation (five minutes) plus permission inspection (one).
const TOOL_PREFLIGHT_DEADLINE_MS = 360_000;
const SESSION_ACTIVE_POLL_MS = 750;
const SESSION_INACTIVE_APPROVAL_FENCE_MS = 5_000;
const COMPUTER_OPERATION_POLL_MS = 500;
const COMPUTER_OPERATION_APPROVAL_TITLE = "Allow this computer operation?";
const COMPUTER_OPERATION_APPROVAL_COPY =
  "The agent is paused. This command can change files, install software, use network devices, or cause a physical-world effect. Review it carefully; approval applies once to this operation only.";
const MAX_SESSION_PAGES = 20;
const MAX_COMPOSED_ARTIFACTS = 8;
const MAX_ARTIFACT_BYTES = 16 * 1024 * 1024;
const MAX_COMPOSED_ARTIFACT_BYTES = 16 * 1024 * 1024;
const MAX_SPATIAL_NEIGHBORS = 24;
const MAX_LIVE_ACTIVITY_ITEMS = 512;
const CONVERSATION_FOLLOW_THRESHOLD_PX = 96;
const CONVERSATION_FOLLOW_POSITION_EPSILON_PX = 1;
const MAX_ARTIFACT_PREVIEW_CACHE_ITEMS = 24;
const MAX_ARTIFACT_PREVIEW_CACHE_BYTES = 48 * 1024 * 1024;
const SPATIAL_SAFE_RASTER_MEDIA_TYPES = new Set([
  "image/avif",
  "image/bmp",
  "image/gif",
  "image/jpeg",
  "image/png",
  "image/webp",
]);

function setRunActionLabel(button: HTMLButtonElement, label: string): void {
  const text = button.querySelector<HTMLElement>(".agentic-run-action__label");
  if (text !== null) text.textContent = label;
  button.setAttribute("aria-label", label === "Send" ? "Send message" : label);
}

interface ActivityDisclosureState {
  readonly open: boolean;
  readonly active: boolean;
}

type ComputerOperationApprovalIssue =
  | "unavailable"
  | "outcome_unknown"
  | "query_error";

interface CachedArtifactContent {
  readonly artifact: ImportedLocalArtifact;
  readonly content: Blob;
  readonly url: string;
}

export interface AgenticModuleBindings {
  readonly runtime: AgenticRuntimeOperations;
  readonly commands: AgenticHostOperations | undefined;
  readonly runDefaults?: AgenticRunDefaultsSource;
  readonly onOpenFunctionToolProfileDetails?: OpenFunctionToolProfileDetails;
  readonly onOpenAgenticSettings?: () => void;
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

function waitForRunDefaults(source: AgenticRunDefaultsSource, signal: AbortSignal) {
  return new Promise<Awaited<ReturnType<AgenticRunDefaultsSource["refresh"]>>>((resolve, reject) => {
    const abort = () => reject(new DOMException("Settings check stopped.", "AbortError"));
    if (signal.aborted) { abort(); return; }
    signal.addEventListener("abort", abort, { once: true });
    Promise.resolve().then(() => source.refresh({ signal })).then(resolve, reject)
      .finally(() => signal.removeEventListener("abort", abort));
  });
}

interface SelectableSequentialProfile {
  readonly preset: SequentialCompositionPreset | FunctionToolProfile;
  readonly companion: ModelOnlyCompositionPreset | undefined;
  readonly availability: "available" | "unavailable" | "indeterminate";
  readonly availabilityReason: string | null;
}

class AgenticWorkspaceController implements FrontendViewController {
  readonly kind = "dom" as const;
  readonly #lifecycle = new AbortController();
  readonly #requests = new Set<AbortController>();
  readonly #operations: AgenticViewOperations | undefined;
  readonly #runDefaults: AgenticRunDefaultsSource | undefined;
  readonly #runDefaultsSubscription: Disposable | undefined;
  readonly #onOpenFunctionToolProfileDetails: AgenticModuleBindings["onOpenFunctionToolProfileDetails"];
  readonly #onOpenAgenticSettings: AgenticModuleBindings["onOpenAgenticSettings"];
  #defaultsCheck: BoundedRequest | undefined;
  readonly #sessionId: string;
  readonly #initialDraftText: string;
  readonly #onSessionSnapshot:
    | ((viewId: string, summary: AgentSessionSummary) => void)
    | undefined;
  readonly #onComputerOperationApprovalAttentionChange:
    | ((viewId: string, pending: boolean) => void)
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
  #spatialNeighborhoodProblem:
    | "unavailable"
    | "permission_needed"
    | "indexing_needs_attention"
    | undefined;
  #spatialNeighborhoodSequence = 0;
  #spatialNeighborhoodRequest: BoundedRequest | undefined;
  #elements: WorkspaceElements | undefined;
  #tooltipBinding: UiTooltipBinding | undefined;
  #profileChoices: readonly SelectableSequentialProfile[] = [];
  #selectedProfile: SelectableSequentialProfile | undefined;
  #functionToolProfiles: FunctionToolProfileControls | undefined;
  #toolPreflight: BoundedRequest | undefined;
  #functionToolRun: FunctionToolRunControls | undefined;
  #functionToolAttention = false;
  #functionToolReceipts: FunctionToolReceiptControls | undefined;
  #selectedModelId: string | undefined;
  #authority: ModelOnlyRunAuthority | undefined;
  #authorityProfileRepairRequired = false;
  #disposed = false;
  #presetSequence = 0;
  #modelSequence = 0;
  #authoritySequence = 0;
  #authorityRefreshDeferred = false;
  #profileLoadingSequence = 0;
  #profileLoading = true;
  #profileRefreshRequested = true;
  #requestedPreferredPresetId: string | undefined;
  #running = false;
  #authorityChanging = false;
  #importingArtifacts = false;
  #cancelling = false;
  #uncertainLock = false;
  #uncertainTurnCount: number | undefined;
  #submissionAcceptanceConfirmed = false;
  #pendingFunctionToolSubmission: {
    readonly operations: NonNullable<AgenticViewOperations["functionTools"]>;
    readonly profile: SelectableSequentialProfile;
    readonly sessionId: string;
    knownPending: boolean;
    acceptedTurn?: AgentSessionTurn;
    recovery?: Promise<void>;
  } | undefined;
  #attachments: ImportedLocalArtifact[] = [];
  #conversationContextAttachments: ImportedLocalArtifact[] = [];
  readonly #excludedContextArtifactVersionIds = new Set<string>();
  readonly #attachmentPreviewUrls = new Map<string, string>();
  readonly #artifactContentCache = new Map<string, CachedArtifactContent>();
  readonly #artifactContentRequests = new Map<
    string,
    Promise<CachedArtifactContent>
  >();
  readonly #artifactPreviewFailures = new Set<string>();
  #artifactPreviewObserver: IntersectionObserver | undefined;
  #artifactDialogSequence = 0;
  #artifactDialogTrigger: HTMLButtonElement | undefined;
  #artifactDialogTriggerIdentity:
    | {
        readonly turnId: string;
        readonly versionId: string;
        readonly accessibleLabel: string | null;
        readonly occurrence:
          | "input_thumbnail"
          | "output_thumbnail"
          | "output_preview_action";
      }
    | undefined;
  #artifactDialogContent: CachedArtifactContent | undefined;
  #artifactDialogCurrentIdentity:
    | {
        readonly turnId: string;
        readonly versionId: string;
      }
    | undefined;
  #artifactDialogTextPreview:
    | {
        readonly text: string;
        readonly truncated: boolean;
      }
    | undefined;
  #artifactPdfPreview: LocalPdfPreviewDocument | undefined;
  #artifactPdfAbort: AbortController | undefined;
  #artifactPdfPage = 1;
  #artifactPdfRenderSequence = 0;
  #defaultContextWarningVisible = false;
  #selectedSession: AgentSessionView | undefined;
  #sessionReadSequence = 0;
  #sessionSnapshotSequence = 0;
  #sessionPollTimer: number | undefined;
  #sessionStream: AbortController | undefined;
  #computerOperationPollTimer: number | undefined;
  #computerOperationRequest: BoundedRequest | undefined;
  #pendingComputerOperation: AgentSessionComputerOperationApproval | undefined;
  #computerOperationApprovalIssue: ComputerOperationApprovalIssue | undefined;
  #computerOperationApprovalAttentionPending = false;
  #computerOperationDecisionInFlight = false;
  readonly #liveActivityByTurn = new Map<string, AgentSessionLiveActivity>();
  readonly #activityCursorByTurn = new Map<string, number>();
  readonly #activityDisclosureByTurn = new Map<
    string,
    ActivityDisclosureState
  >();
  #autoFollowConversation = true;
  #conversationFollowFrame: number | undefined;
  #conversationFollowScrollTop: number | undefined;
  #active = false;

  constructor(
    bindings: AgenticModuleBindings,
    readonly context: FrontendViewContext,
    spatialCandidateGeneration: SpatialCandidateGeneration,
    spatialNeighborhoodQueryLane: SpatialNeighborhoodQueryLane,
  ) {
    const viewState = requireAgenticViewState(context.view.state);
    this.#runDefaults = bindings.runDefaults;
    this.#onOpenFunctionToolProfileDetails = bindings.onOpenFunctionToolProfileDetails;
    this.#onOpenAgenticSettings = bindings.onOpenAgenticSettings;
    this.#runDefaultsSubscription = bindings.runDefaults?.subscribe(() => {
      void this.#functionToolProfiles?.runDefaultsChanged();
      this.updateCommandAvailability();
    });
    this.#sessionId = viewState.sessionId;
    this.#initialDraftText = viewState.draftText;
    this.#onSessionSnapshot = bindings.onSessionSnapshot;
    this.#onComputerOperationApprovalAttentionChange =
      bindings.onComputerOperationApprovalAttentionChange;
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
        this.#profileRefreshRequested = true;
        this.#requestedPreferredPresetId = preferredPresetId;
        this.startRequestedProfileRefresh();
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
    if (this.#operations?.skills) {
      bindSkillMentions(elements.goal, this.#operations.skills, this.#lifecycle.signal);
    }
    if (this.#operations?.functionTools) {
      this.#functionToolReceipts = new FunctionToolReceiptControls(
        this.#operations.functionTools,
      );
      this.#functionToolProfiles = new FunctionToolProfileControls(
        this.#operations.functionTools, elements, () => this.updateCommandAvailability(),
        {
          ...(this.#runDefaults ? { getRunDefaults: () => this.#runDefaults?.getSnapshot()?.defaults } : {}),
          onOpenProfileDetails: this.#onOpenFunctionToolProfileDetails,
          onOpenSettings: this.#onOpenAgenticSettings,
        },
      );
      this.#functionToolRun = new FunctionToolRunControls(
        this.#operations.functionTools, this.#sessionId, elements, (pending) => {
          this.#functionToolAttention = pending;
          this.notifyApprovalAttention();
        },
      );
    }
    elements.goal.value = this.#initialDraftText;
    container.append(elements.root);
    this.#tooltipBinding = bindUiTooltips(elements.root);
    this.context.extensions.createOutlet<AgenticSpatialSurfaceV3>({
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
          void this.changeAuthority("revoke", grantKind);
        }
      },
      { signal: this.#lifecycle.signal },
    );
    elements.manageAuthority.addEventListener(
      "click",
      () => openAuthorityManagement(elements),
      { signal: this.#lifecycle.signal },
    );
    elements.closeAuthorityDialog.addEventListener(
      "click",
      () => closeAuthorityManagement(elements),
      { signal: this.#lifecycle.signal },
    );
    elements.authorityDialog.addEventListener(
      "click",
      (event) => {
        if (event.target === elements.authorityDialog) {
          closeAuthorityManagement(elements);
        }
      },
      { signal: this.#lifecycle.signal },
    );
    elements.goal.addEventListener("input", () => this.updateCommandAvailability(), {
      signal: this.#lifecycle.signal,
    });
    elements.goal.addEventListener(
      "keydown",
      (event) => {
        const plainEnter =
          event.key === "Enter" &&
          !event.shiftKey &&
          !event.ctrlKey &&
          !event.altKey &&
          !event.metaKey &&
          !event.isComposing &&
          event.keyCode !== 229;
        if (!plainEnter) return;
        event.preventDefault();
        if (!elements.run.disabled) {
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
    elements.approveOperation.addEventListener(
      "click",
      () => void this.decideComputerOperation("approve"),
      { signal: this.#lifecycle.signal },
    );
    elements.denyOperation.addEventListener(
      "click",
      () => void this.decideComputerOperation("deny"),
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
          void this.openArtifactPreview(button);
        } else if (button.dataset.artifactContextAction !== undefined) {
          this.handleArtifactContextAction(button);
        } else if (button.dataset.outputArtifactAction !== undefined) {
          void this.handleOutputArtifactAction(button);
        } else {
          void this.handleMessageAction(button);
        }
      },
      { signal: this.#lifecycle.signal },
    );
    elements.closeArtifactDialog.addEventListener(
      "click",
      () => this.closeArtifactDialog(),
      { signal: this.#lifecycle.signal },
    );
    elements.artifactDialog.addEventListener(
      "click",
      (event) => {
        if (event.target === elements.artifactDialog) this.closeArtifactDialog();
      },
      { signal: this.#lifecycle.signal },
    );
    elements.artifactDialog.addEventListener(
      "close",
      () => {
        this.#artifactDialogSequence += 1;
        this.#artifactDialogContent = undefined;
        this.#artifactDialogCurrentIdentity = undefined;
        this.resetArtifactDialogRenderers();
        this.restoreArtifactDialogFocus();
      },
      { signal: this.#lifecycle.signal },
    );
    elements.artifactDialogDownload.addEventListener(
      "click",
      () => {
        const cached = this.#artifactDialogContent;
        if (cached !== undefined) {
          downloadArtifactContent(cached.content, cached.artifact.displayName);
        }
      },
      { signal: this.#lifecycle.signal },
    );
    elements.artifactDialogCopy.addEventListener(
      "click",
      () => void this.copyArtifactDialogText(),
      { signal: this.#lifecycle.signal },
    );
    elements.artifactDialogFilePrevious.addEventListener(
      "click",
      () => void this.navigateArtifactPreview(-1),
      { signal: this.#lifecycle.signal },
    );
    elements.artifactDialogFileNext.addEventListener(
      "click",
      () => void this.navigateArtifactPreview(1),
      { signal: this.#lifecycle.signal },
    );
    elements.artifactDialogPdfPrevious.addEventListener(
      "click",
      () => void this.changeArtifactPdfPage(-1),
      { signal: this.#lifecycle.signal },
    );
    elements.artifactDialogPdfNext.addEventListener(
      "click",
      () => void this.changeArtifactPdfPage(1),
      { signal: this.#lifecycle.signal },
    );
    elements.reader.addEventListener(
      "scroll",
      () => {
        if (readerIsNearBottom(elements.reader)) {
          this.#autoFollowConversation = true;
          this.#conversationFollowScrollTop = undefined;
          return;
        }
        if (
          this.#conversationFollowScrollTop !== undefined &&
          Math.abs(
            elements.reader.scrollTop - this.#conversationFollowScrollTop,
          ) <= CONVERSATION_FOLLOW_POSITION_EPSILON_PX
        ) {
          // Chrome dispatches the scroll event caused by assigning scrollTop
          // asynchronously. If another live update grows the reader first,
          // that event is no longer at the new bottom. It still represents our
          // exact prior follow position, not a user scroll, so continue to the
          // latest tail instead of disabling follow mode.
          this.scheduleConversationFollow(elements);
          return;
        }
        this.#conversationFollowScrollTop = undefined;
        this.#autoFollowConversation = false;
        this.cancelConversationFollow();
      },
      { passive: true, signal: this.#lifecycle.signal },
    );
    this.updateCommandAvailability();
    return { dispose: () => this.unmount() };
  }

  activate(): void {
    const wasActive = this.#active;
    this.#active = true;
    this.#elements?.root.removeAttribute("aria-hidden");
    this.#functionToolRun?.setActive(true);
    this.#functionToolReceipts?.setActive(true);
    if (this.#elements?.operationApproval.hidden === false) {
      queueMicrotask(() => {
        if (
          this.#active &&
          !this.#disposed &&
          this.#elements?.operationApproval.hidden === false
        ) {
          this.#elements.operationApproval.focus({ preventScroll: true });
        }
      });
    }
    if (!wasActive) {
      this.startRequestedProfileRefresh();
      this.#spatialNeighborhoodQueryKey = undefined;
      this.#spatialNeighborhoodFreshness =
        this.#spatialNeighborhood === null ? "unavailable" : "refreshing";
      this.notifySpatialChange();
      void this.refreshSelectedSession();
    }
  }

  deactivate(): void {
    this.#active = false;
    this.#functionToolRun?.setActive(false);
    this.#functionToolReceipts?.setActive(false);
    this.cancelConversationFollow();
    this.#conversationFollowScrollTop = undefined;
    this.clearSessionPoll();
    const activeTurnId = this.#selectedSession?.summary.activeTurnId;
    if (activeTurnId === null || activeTurnId === undefined) {
      this.stopSessionStream();
    } else if (this.#sessionStream === undefined) {
      this.scheduleSessionPoll(SESSION_INACTIVE_APPROVAL_FENCE_MS, true);
    }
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
    this.#runDefaultsSubscription?.dispose();
    this.#functionToolProfiles?.dispose();
    this.#functionToolRun?.dispose();
    this.#functionToolReceipts?.dispose();
    this.#functionToolReceipts = undefined;
    this.#functionToolProfiles = undefined;
    this.#functionToolRun = undefined;
    this.#pendingFunctionToolSubmission = undefined;
    this.cancelConversationFollow();
    this.#conversationFollowScrollTop = undefined;
    this.#artifactPreviewObserver?.disconnect();
    this.#artifactPreviewObserver = undefined;
    this.#artifactDialogSequence += 1;
    this.releaseArtifactPdfPreview();
    this.setComputerOperationApprovalAttention(false);
    this.stopSessionStream();
    this.clearSessionPoll();
    this.clearComputerOperationPoll();
    this.#computerOperationRequest?.abort();
    this.#computerOperationRequest = undefined;
    this.abortRequests();
    this.#lifecycle.abort();
    this.#tooltipBinding?.dispose();
    this.#tooltipBinding = undefined;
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
    for (const cached of this.#artifactContentCache.values()) {
      revokeAttachmentPreviewUrl(cached.url);
    }
    this.#artifactContentCache.clear();
    this.#artifactContentRequests.clear();
    this.#artifactPreviewFailures.clear();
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

  private showSessionLoading(label: string): void {
    const elements = this.#elements;
    if (elements === undefined) return;
    setLoadingIndicator(elements.sessionLoading, label, true);
    elements.sessionStatus.hidden = true;
    elements.reader.setAttribute("aria-busy", "true");
  }

  private hideSessionLoading(sequence: number): void {
    const elements = this.#elements;
    if (elements === undefined || sequence !== this.#sessionReadSequence) return;
    setLoadingIndicator(elements.sessionLoading, "Loading conversation…", false);
    elements.sessionStatus.hidden = false;
    elements.reader.removeAttribute("aria-busy");
  }

  private beginProfileLoading(label: string): number {
    const sequence = ++this.#profileLoadingSequence;
    this.#profileLoading = true;
    this.updateProfileLoading(sequence, label);
    this.updateCommandAvailability();
    return sequence;
  }

  private startRequestedProfileRefresh(): void {
    if (
      !this.#profileRefreshRequested ||
      !this.#active ||
      this.#elements === undefined ||
      this.#disposed
    ) {
      return;
    }
    const preferredPresetId = this.#requestedPreferredPresetId;
    this.#profileRefreshRequested = false;
    this.#requestedPreferredPresetId = undefined;
    void this.refreshPresets(preferredPresetId);
  }

  private updateProfileLoading(sequence: number, label: string): void {
    const elements = this.#elements;
    if (elements === undefined || sequence !== this.#profileLoadingSequence) {
      return;
    }
    setLoadingIndicator(elements.profileLoading, label, true);
    elements.profileMessage.hidden = true;
    elements.modelMessage.hidden = true;
    elements.form.setAttribute("aria-busy", "true");
  }

  private finishProfileLoading(sequence: number): void {
    const elements = this.#elements;
    if (elements === undefined || sequence !== this.#profileLoadingSequence) {
      return;
    }
    this.#profileLoading = false;
    setLoadingIndicator(elements.profileLoading, "Loading profiles…", false);
    elements.profileMessage.hidden = false;
    elements.modelMessage.hidden = elements.modelMessage.dataset.visible !== "true";
    elements.form.removeAttribute("aria-busy");
    this.updateCommandAvailability();
    if (this.#selectedSession !== undefined) {
      this.refreshSpatialNeighborhood(this.#selectedSession);
    }
  }

  private async refreshSelectedSession(): Promise<void> {
    const elements = this.#elements;
    const operations = durableSessionOperations(this.#operations);
    const sessionId = this.#sessionId;
    if (elements === undefined || this.#disposed) {
      return;
    }
    this.stopSessionStream();
    this.clearSessionPoll();
    const sequence = ++this.#sessionReadSequence;
    this.showSessionLoading(
      this.#selectedSession === undefined
        ? "Loading conversation…"
        : "Refreshing conversation…",
    );
    if (operations === undefined) {
      elements.sessionStatus.textContent = "Conversation unavailable.";
      elements.sessionStatus.title =
        "This page could not reattach its trusted Shell session.";
      this.hideSessionLoading(sequence);
      return;
    }
    const snapshotSequence = this.#sessionSnapshotSequence;
    const request = this.request(QUERY_DEADLINE_MS);
    elements.refreshHistory.disabled = true;
    elements.sessionStatus.setAttribute("aria-busy", "true");
    try {
      void this.recoverFunctionToolSubmission();
      const view = await readCompleteSession(operations, sessionId, request.signal);
      if (
        sequence !== this.#sessionReadSequence ||
        snapshotSequence !== this.#sessionSnapshotSequence ||
        this.#disposed
      ) {
        return;
      }
      this.applySessionView(view);
      if (this.#sessionStream === undefined) this.startSessionStream(true);
    } catch (error) {
      if (
        sequence === this.#sessionReadSequence &&
        snapshotSequence === this.#sessionSnapshotSequence &&
        !this.#disposed
      ) {
        elements.sessionStatus.textContent = "Reconnecting…";
        elements.sessionStatus.title = queryError(error);
        const activeTurnState =
          this.#selectedSession?.summary.activeTurnState;
        if (
          (activeTurnState !== null && activeTurnState !== undefined) ||
          (this.#uncertainLock && this.#active)
        ) {
          this.scheduleSessionPoll(
            this.#active
              ? SESSION_ACTIVE_POLL_MS
              : SESSION_INACTIVE_APPROVAL_FENCE_MS,
            !this.#active,
          );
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
        this.hideSessionLoading(sequence);
        this.#elements.refreshHistory.disabled = false;
        this.updateCommandAvailability();
      }
    }
  }

  private scheduleSessionPoll(
    delayMs: number,
    allowInactiveApprovalFence = false,
  ): void {
    this.clearSessionPoll();
    if (
      (!this.#active && !allowInactiveApprovalFence) ||
      this.#disposed
    ) {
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
    if (elements.outputAnnouncer.dataset.turnId !== selected.summary.activeTurnId ||
        selected.summary.activeTurnState === "cancellation_requested") {
      elements.outputAnnouncer.textContent = "";
      delete elements.outputAnnouncer.dataset.turnId;
    }
    const retainedTurnIds = new Set(selected.turns.map((turn) => turn.turnId));
    for (const turnId of this.#activityCursorByTurn.keys()) {
      if (!retainedTurnIds.has(turnId)) this.#activityCursorByTurn.delete(turnId);
    }
    for (const turn of selected.turns) {
      if (!isTerminalSessionTurn(turn) && turn.state !== "cancellation_requested") {
        continue;
      }
      const activity = this.#liveActivityByTurn.get(turn.turnId);
      if (activity !== undefined && activity.outputText.length > 0) {
        // Live output is provisional. Once Core stops a turn, only its durable
        // output may remain visible. Safe status/reasoning/tool summaries can
        // stay in this browser projection for context until it is refreshed.
        this.#liveActivityByTurn.set(turn.turnId, {
          outputText: "",
          items: activity.items,
        });
      }
    }
    const pendingSubmission = this.#pendingFunctionToolSubmission;
    const acceptedTurn = pendingSubmission?.acceptedTurn;
    const recoveredTurn = acceptedTurn === undefined
      ? undefined
      : selected.turns.find((turn) => turn.turnId === acceptedTurn.turnId);
    if (recoveredTurn !== undefined || (
      pendingSubmission === undefined && this.#uncertainTurnCount !== undefined &&
      selected.summary.turnCount > this.#uncertainTurnCount
    )) {
      this.#pendingFunctionToolSubmission = undefined;
      this.#uncertainLock = false;
      this.#uncertainTurnCount = undefined;
      this.#submissionAcceptanceConfirmed = false;
      setRunActionLabel(elements.run, "Send");
      this.clearComposedAttachments();
      elements.goal.value = "";
      if (recoveredTurn !== undefined && acceptedTurn !== undefined &&
        !isTerminalSessionTurn(recoveredTurn) && !isTerminalSessionTurn(acceptedTurn)) {
        this.#functionToolRun?.start(recoveredTurn.turnId);
      }
    }
    this.syncDefaultArtifactContext(selected);
    if (this.#authorityRefreshDeferred && selected.summary.activeTurnId === null) {
      this.#authorityRefreshDeferred = false;
      void this.refreshAuthority();
    }
    this.context.setTitle(selected.summary.title);
    this.#spatialCandidateGeneration.observe(selected.summary);
    this.#onSessionSnapshot?.(this.context.view.id, selected.summary);
    this.renderSessionProjection(elements, selected);
    if (elements.artifactDialog.open) {
      this.updateArtifactDialogFileNavigation();
    }
    this.syncComputerOperationApproval(selected);
    if (this.#uncertainLock) {
      // An idle snapshot can precede delayed acceptance and ends Core's stream.
      // Keep checking durable state until this submission can be reconciled.
      this.scheduleSessionPoll(SESSION_ACTIVE_POLL_MS);
      // The latest durable turn predates this unconfirmed submission. Do not
      // present its lifecycle identifiers as though they belong to the pending
      // message while acceptance is being reconciled.
      clearNode(elements.resultFacts);
      this.renderSubmissionReconciliationNotice();
    }
    elements.sessionStatus.textContent = this.#pendingComputerOperation
      ? "Waiting for approval." : sessionStatusText(selected.summary);
    elements.sessionStatus.removeAttribute("title");
    elements.sessionStatus.removeAttribute("aria-busy");
    elements.status.textContent =
      this.#uncertainLock ? "Waiting for confirmation" :
        this.#pendingComputerOperation ? "Waiting for approval" :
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
    this.#spatialNeighborhoodProblem = undefined;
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
    this.#spatialNeighborhoodProblem = undefined;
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
    this.#spatialNeighborhood = discardSpatialContinuation(
      this.#spatialNeighborhood,
    );
    this.#spatialNeighborhoodFreshness =
      this.#spatialNeighborhood === null ? "unavailable" : "degraded";
    this.notifySpatialChange();
  }

  private releaseSpatialNeighborhood(): void {
    this.#spatialNeighborhoodQueryKey = undefined;
    this.#spatialNeighborhoodProblem = undefined;
    this.#spatialNeighborhoodSequence += 1;
    // Detach without aborting for the same single-flight reason documented in
    // degradeSpatialNeighborhood(). A late result is rejected by the sequence
    // and active-view checks below.
    this.#spatialNeighborhoodRequest = undefined;
    this.#spatialNeighborhood = discardSpatialContinuation(
      this.#spatialNeighborhood,
    );
    this.#spatialNeighborhoodFreshness =
      this.#spatialNeighborhood === null ? "unavailable" : "degraded";
    this.notifySpatialChange();
  }

  private refreshSpatialNeighborhood(view: AgentSessionView): void {
    const query = this.#operations?.querySpatialSemanticNeighborhood;
    // Required run-profile initialization and its Core catalog reads own the
    // startup path. Defer this optional projection until they settle so the
    // one ADR-140 provider attempt is not spent contending with cold startup
    // work. finishProfileLoading() starts the still-current exact query.
    if (this.#profileLoading) {
      if (
        typeof query === "function" && this.#active && !this.#disposed &&
        view.turns.length > 0
      ) {
        this.#spatialNeighborhoodProblem = undefined;
        this.#spatialNeighborhoodFreshness = "refreshing";
        this.notifySpatialChange();
      }
      return;
    }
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
      this.#spatialNeighborhoodProblem = undefined;
      this.notifySpatialChange();
      return;
    }
    const latestTurn = view.turns.at(-1);
    if (latestTurn === undefined) {
      this.#spatialNeighborhood = null;
      this.#spatialNeighborhoodFreshness = "unavailable";
      this.#spatialNeighborhoodProblem = undefined;
      this.#spatialNeighborhoodQueryKey = undefined;
      this.notifySpatialChange();
      return;
    }
    const queryKey = [
      view.summary.sessionId,
      latestTurn.submittedMessageId,
      latestTurn.outputMessageId ?? "pending",
    ].join(":");
    if (queryKey === this.#spatialNeighborhoodQueryKey) {
      return;
    }
    this.#spatialNeighborhoodQueryKey = queryKey;
    this.#spatialNeighborhoodProblem = undefined;
    this.#spatialNeighborhoodFreshness = "refreshing";
    this.notifySpatialChange();
    const sequence = ++this.#spatialNeighborhoodSequence;
    const request = this.request(20_000);
    this.#spatialNeighborhoodRequest = request;
    const isCurrent = () =>
      sequence === this.#spatialNeighborhoodSequence &&
      this.#active &&
      !this.#disposed &&
      !this.context.abortSignal.aborted &&
      this.#spatialCandidateGeneration.isAvailable();
    const isEligible = () => isCurrent() && !request.signal.aborted;
    // Only explicit indexing-pending responses are polled. That state is
    // returned before any provider query is dispatched.
    void this.#spatialNeighborhoodQueryLane
      .invoke(
        () =>
          query({
            focusSessionId: view.summary.sessionId,
            pageSize: MAX_SPATIAL_NEIGHBORS,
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
      .catch((error: unknown) => {
        if (isEligible() && error instanceof SpatialRelevanceIndexingPending) {
          window.setTimeout(() => {
            if (!isEligible() || this.#selectedSession === undefined) return;
            this.#spatialNeighborhoodQueryKey = undefined;
            this.refreshSpatialNeighborhood(this.#selectedSession);
          }, 2_000);
          return;
        }
        if (isCurrent()) {
          // Request failure is separate from freshness. Routine invalidation
          // and indexing must not produce warning banners.
          this.#spatialNeighborhoodProblem = spatialReadProblem(error);
          this.#spatialNeighborhoodQueryKey = undefined;
          this.#spatialNeighborhood = discardSpatialContinuation(
            this.#spatialNeighborhood,
          );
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

  private async loadMoreSpatialNeighborhood(): Promise<boolean> {
    const query = this.#operations?.querySpatialSemanticNeighborhood;
    const current = this.#spatialNeighborhood;
    if (
      typeof query !== "function" ||
      current?.schemaId !== SPATIAL_SEMANTIC_NEIGHBORHOOD_V2_SCHEMA_ID ||
      current.nextCursor === null ||
      this.#spatialNeighborhoodFreshness !== "current" ||
      this.#spatialNeighborhoodRequest !== undefined ||
      this.#disposed ||
      !this.#active ||
      !this.#spatialCandidateGeneration.isAvailable()
    ) {
      return false;
    }

    const cursor = current.nextCursor;
    const sequence = this.#spatialNeighborhoodSequence;
    const request = this.request(QUERY_DEADLINE_MS);
    this.#spatialNeighborhoodRequest = request;
    const isEligible = () =>
      sequence === this.#spatialNeighborhoodSequence &&
      this.#spatialNeighborhood === current &&
      this.#spatialNeighborhoodFreshness === "current" &&
      this.#active &&
      !this.#disposed &&
      !request.signal.aborted &&
      this.#spatialCandidateGeneration.isAvailable();
    try {
      const nextPage = await this.#spatialNeighborhoodQueryLane.invoke(
        () =>
          query({
            focusSessionId: current.focusSessionId,
            ...(current.focusTurnId === null
              ? {}
              : { focusTurnId: current.focusTurnId }),
            cursor,
            signal: request.signal,
          }),
        isEligible,
      );
      if (!isEligible()) return false;
      this.#spatialNeighborhood = mergeSpatialNeighborhoodPages(
        current,
        nextPage,
      );
      this.notifySpatialChange();
      return true;
    } catch (error: unknown) {
      if (isEligible()) {
        // Cursor expiry, eviction, watermark drift, and malformed continuation
        // all invalidate this exact snapshot. Keep its already rendered prefix
        // only as stale context and never restart or merge implicitly.
        this.#spatialNeighborhood = discardSpatialContinuation(current);
        this.#spatialNeighborhoodFreshness = "degraded";
        this.#spatialNeighborhoodProblem = spatialReadProblem(error);
        this.notifySpatialChange();
      }
      return false;
    } finally {
      request.finish();
      if (this.#spatialNeighborhoodRequest === request) {
        this.#spatialNeighborhoodRequest = undefined;
      }
    }
  }

  private async reconcileSubmittedTurn(): Promise<void> {
    const elements = this.#elements;
    const operations = durableSessionOperations(this.#operations);
    if (elements === undefined || operations === undefined || this.#disposed) return;

    const sequence = ++this.#sessionReadSequence;
    const snapshotSequence = this.#sessionSnapshotSequence;
    const request = this.request(QUERY_DEADLINE_MS);
    this.showSessionLoading("Refreshing conversation…");
    elements.sessionStatus.setAttribute("aria-busy", "true");
    try {
      void this.recoverFunctionToolSubmission();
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
        this.hideSessionLoading(sequence);
        this.updateCommandAvailability();
      }
    }
  }

  private async recoverFunctionToolSubmission(): Promise<void> {
    const pending = this.#pendingFunctionToolSubmission;
    if (pending === undefined || pending.acceptedTurn !== undefined) return;
    if (pending.recovery !== undefined) return pending.recovery;
    const request = this.request(QUERY_DEADLINE_MS);
    const { signal } = request;
    const current = () => !this.#disposed && this.#elements !== undefined &&
      this.#pendingFunctionToolSubmission === pending;
    const recovery = (async () => {
      try {
        const receipt = await pending.operations.recoverSubmission({ sessionId: this.#sessionId, signal });
        if (!current()) return;
        pending.knownPending = receipt === null && !signal.aborted;
        if (receipt !== null) {
          // A validated receipt remains a durable fact when its read deadline
          // wins the race. Retain it for the next canonical read of this view.
          pending.acceptedTurn = receipt.turn;
          this.#submissionAcceptanceConfirmed = true;
        }
      } catch (error) {
        if (!current()) return;
        if (!signal.aborted && error instanceof FunctionToolProfileToolsChangedError) {
          this.#pendingFunctionToolSubmission = undefined;
          this.#uncertainLock = false;
          this.#uncertainTurnCount = undefined;
          this.#submissionAcceptanceConfirmed = false;
          this.clearSessionPoll();
          setRunActionLabel(this.#elements!.run, "Send");
          this.showProfileToolsChanged(pending.profile, pending.sessionId);
          return;
        }
        pending.knownPending = false;
      }
      if (current()) {
        if (signal.aborted) this.scheduleSessionPoll(SESSION_ACTIVE_POLL_MS);
        else this.renderSubmissionReconciliationNotice();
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

  private renderSubmissionReconciliationNotice(): void {
    const elements = this.#elements;
    if (elements === undefined || !this.#uncertainLock) return;
    const pending = this.#pendingFunctionToolSubmission;
    renderNotice(elements.result,
      this.#submissionAcceptanceConfirmed
        ? "Core accepted the message. Reconnecting to its durable conversation…"
        : pending?.knownPending
          ? "Waiting for confirmation…"
          : pending === undefined
            ? "The acceptance response was uncertain and no new turn is yet visible. Branespace will not resubmit automatically."
            : "The acceptance response was uncertain. Checking the original request; it will not be sent again automatically.",
      this.#submissionAcceptanceConfirmed || pending?.knownPending ? "working" : "warning",
    );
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

  private async handleOutputArtifactAction(
    button: HTMLButtonElement,
  ): Promise<void> {
    if (button.disabled || this.#disposed) return;
    const action = button.dataset.outputArtifactAction;
    const turnId = button.dataset.turnId;
    const versionId = button.dataset.artifactVersionId;
    const turn = this.#selectedSession?.turns.find((item) => item.turnId === turnId);
    const artifact = turn?.outputArtifacts.find(
      (item) => item.versionId === versionId,
    );
    if (
      artifact === undefined ||
      (action !== "preview" &&
        action !== "download" &&
        action !== "print")
    ) {
      setMessageActionState(button, "error");
      return;
    }
    if (action === "preview") {
      await this.openArtifactPreview(button);
      return;
    }
    const readContent = this.#operations?.getAgentSessionArtifactContent;
    if (typeof readContent !== "function") {
      setMessageActionState(button, "error");
      return;
    }

    let previewWindow: Window | null = null;
    if (action === "print") {
      previewWindow = window.open("", "_blank");
      if (previewWindow === null) {
        setMessageActionState(button, "error");
        if (this.#elements !== undefined) {
          renderNotice(
            this.#elements.result,
            "The browser blocked the file preview window.",
            "error",
          );
        }
        return;
      }
      try {
        previewWindow.opener = null;
      } catch {
        previewWindow.close();
        setMessageActionState(button, "error");
        return;
      }
    }

    button.disabled = true;
    button.dataset.state = "working";
    const request = this.request(SESSION_COMMAND_DEADLINE_MS);
    try {
      const content = await readContent({
        sessionId: this.#sessionId,
        turnId: artifact.turnId,
        artifact,
        signal: request.signal,
      });
      if (action === "print") {
        printArtifactContent(content, previewWindow!);
      } else {
        downloadArtifactContent(content, artifact.displayName);
      }
      setMessageActionState(button, "done");
    } catch (error) {
      previewWindow?.close();
      setMessageActionState(button, "error");
      if (this.#elements !== undefined) {
        renderNotice(this.#elements.result, commandError(error), "error");
      }
    } finally {
      request.finish();
      button.disabled = false;
    }
  }

  private hydrateArtifactPreviews(elements: WorkspaceElements): void {
    this.#artifactPreviewObserver?.disconnect();
    this.#artifactPreviewObserver = undefined;
    const previews = Array.from(
      elements.history.querySelectorAll<HTMLButtonElement>(
        'button[data-artifact-preview-kind="image"]',
      ),
    );
    const pending: HTMLButtonElement[] = [];
    for (const preview of previews) {
      const versionId = preview.dataset.artifactVersionId;
      if (versionId === undefined) continue;
      const cached = this.#artifactContentCache.get(versionId);
      if (cached !== undefined) {
        hydrateArtifactPreview(preview, cached.url);
      } else if (this.#artifactPreviewFailures.has(versionId)) {
        markArtifactPreviewUnavailable(preview);
      } else {
        pending.push(preview);
      }
    }
    if (pending.length === 0) return;
    if (typeof IntersectionObserver !== "function") {
      for (const preview of pending) void this.loadArtifactPreview(preview);
      return;
    }
    const observer = new IntersectionObserver(
      (entries) => {
        for (const entry of entries) {
          if (!entry.isIntersecting) continue;
          const preview = entry.target;
          if (!(preview instanceof HTMLButtonElement)) continue;
          observer.unobserve(preview);
          void this.loadArtifactPreview(preview);
        }
      },
      { root: elements.reader, rootMargin: "240px 0px" },
    );
    this.#artifactPreviewObserver = observer;
    for (const preview of pending) observer.observe(preview);
  }

  private async loadArtifactPreview(
    preview: HTMLButtonElement,
    allowRetry = false,
  ): Promise<CachedArtifactContent | undefined> {
    const turnId = preview.dataset.turnId;
    const versionId = preview.dataset.artifactVersionId;
    const artifact = this.findTurnArtifact(turnId, versionId);
    if (
      turnId === undefined ||
      versionId === undefined ||
      artifact === undefined ||
      !supportsSafeRasterPreview(artifact.mediaType)
    ) {
      markArtifactPreviewUnavailable(preview);
      return undefined;
    }
    if (allowRetry) this.#artifactPreviewFailures.delete(versionId);
    if (this.#artifactPreviewFailures.has(versionId)) {
      markArtifactPreviewUnavailable(preview);
      return undefined;
    }
    try {
      const cached = await this.readArtifactContent(turnId, artifact);
      this.hydrateConnectedArtifactPreviews(versionId, cached.url);
      return cached;
    } catch {
      if (!this.#disposed) {
        this.#artifactPreviewFailures.add(versionId);
        this.markConnectedArtifactPreviewsUnavailable(versionId);
      }
      return undefined;
    }
  }

  private findTurnArtifact(
    turnId: string | undefined,
    versionId: string | undefined,
  ): ImportedLocalArtifact | undefined {
    if (turnId === undefined || versionId === undefined) return undefined;
    const turn = this.#selectedSession?.turns.find(
      (candidate) => candidate.turnId === turnId,
    );
    return [...(turn?.attachments ?? []), ...(turn?.outputArtifacts ?? [])].find(
      (artifact) => artifact.versionId === versionId,
    );
  }

  private async readArtifactContent(
    turnId: string,
    artifact: ImportedLocalArtifact,
  ): Promise<CachedArtifactContent> {
    const cached = this.#artifactContentCache.get(artifact.versionId);
    if (cached !== undefined) {
      this.#artifactContentCache.delete(artifact.versionId);
      this.#artifactContentCache.set(artifact.versionId, cached);
      return cached;
    }
    const inFlight = this.#artifactContentRequests.get(artifact.versionId);
    if (inFlight !== undefined) return inFlight;
    const readContent = this.#operations?.getAgentSessionArtifactContent;
    if (typeof readContent !== "function") {
      throw new TypeError("Conversation artifact delivery is unavailable.");
    }
    const request = this.request(ARTIFACT_CONTENT_DEADLINE_MS);
    const pending = (async () => {
      try {
        const content = await readContent({
          sessionId: this.#sessionId,
          turnId,
          artifact,
          signal: request.signal,
        });
        if (this.#disposed) throw new DOMException("View closed.", "AbortError");
        const url = createArtifactContentUrl(content);
        const entry = { artifact, content, url };
        this.#artifactContentCache.set(artifact.versionId, entry);
        this.pruneArtifactContentCache(artifact.versionId);
        return entry;
      } finally {
        request.finish();
        this.#artifactContentRequests.delete(artifact.versionId);
      }
    })();
    this.#artifactContentRequests.set(artifact.versionId, pending);
    return pending;
  }

  private pruneArtifactContentCache(protectedVersionId: string): void {
    const cacheSize = () =>
      Array.from(this.#artifactContentCache.values()).reduce(
        (total, entry) => total + entry.content.size,
        0,
      );
    while (
      this.#artifactContentCache.size > MAX_ARTIFACT_PREVIEW_CACHE_ITEMS ||
      cacheSize() > MAX_ARTIFACT_PREVIEW_CACHE_BYTES
    ) {
      const candidate = Array.from(this.#artifactContentCache.entries()).find(
        ([versionId, entry]) =>
          versionId !== protectedVersionId &&
          entry !== this.#artifactDialogContent,
      );
      if (candidate === undefined) return;
      this.#artifactContentCache.delete(candidate[0]);
      revokeAttachmentPreviewUrl(candidate[1].url);
    }
  }

  private hydrateConnectedArtifactPreviews(versionId: string, url: string): void {
    const history = this.#elements?.history;
    if (history === undefined) return;
    for (const preview of history.querySelectorAll<HTMLButtonElement>(
      'button[data-artifact-preview-kind="image"]',
    )) {
      if (preview.dataset.artifactVersionId === versionId) {
        hydrateArtifactPreview(preview, url);
      }
    }
  }

  private markConnectedArtifactPreviewsUnavailable(versionId: string): void {
    const history = this.#elements?.history;
    if (history === undefined) return;
    for (const preview of history.querySelectorAll<HTMLButtonElement>(
      'button[data-artifact-preview-kind="image"]',
    )) {
      if (preview.dataset.artifactVersionId === versionId) {
        markArtifactPreviewUnavailable(preview);
      }
    }
  }

  private async openArtifactPreview(trigger: HTMLButtonElement): Promise<void> {
    const turnId = trigger.dataset.turnId;
    const versionId = trigger.dataset.artifactVersionId;
    const artifact = this.findTurnArtifact(turnId, versionId);
    if (
      this.#elements === undefined ||
      turnId === undefined ||
      versionId === undefined ||
      artifact === undefined
    ) {
      setMessageActionState(trigger, "error");
      return;
    }
    this.#artifactDialogTrigger = trigger;
    this.#artifactDialogTriggerIdentity = {
      turnId,
      versionId,
      accessibleLabel: trigger.getAttribute("aria-label"),
      occurrence: artifactPreviewTriggerOccurrence(trigger),
    };
    await this.presentArtifactPreview({ turnId, artifact });
  }

  private async navigateArtifactPreview(offset: -1 | 1): Promise<void> {
    if (this.#disposed) return;
    const sequence = conversationArtifactPreviewSequence(this.#selectedSession);
    const identity = this.#artifactDialogCurrentIdentity;
    if (identity === undefined) return;
    const currentIndex = sequence.findIndex(
      (item) =>
        item.turnId === identity.turnId &&
        item.artifact.versionId === identity.versionId,
    );
    const item = sequence[currentIndex + offset];
    if (item === undefined) return;
    await this.presentArtifactPreview(item);
  }

  private async presentArtifactPreview(
    item: ConversationArtifactPreviewItem,
  ): Promise<void> {
    const elements = this.#elements;
    if (elements === undefined || this.#disposed) return;
    const { turnId, artifact } = item;
    const versionId = artifact.versionId;
    const previewKind = artifactPreviewKind(artifact);
    const sequence = ++this.#artifactDialogSequence;
    this.#artifactDialogCurrentIdentity = { turnId, versionId };
    this.#artifactDialogContent = undefined;
    this.resetArtifactDialogRenderers();
    this.updateArtifactDialogFileNavigation();
    elements.artifactDialogBody.dataset.previewKind = previewKind;
    elements.artifactDialogBody.setAttribute("aria-busy", "true");
    elements.artifactDialogTitle.textContent = artifact.displayName;
    elements.artifactDialogMeta.textContent =
      `${artifact.mediaType} · ${humanFileSize(artifact.contentSizeBytes)}`;
    elements.artifactDialogFallbackType.textContent =
      attachmentTypeLabel(artifact);
    elements.artifactDialogStatus.textContent =
      previewKind === "download"
        ? "Loading the exact file for download…"
        : "Loading file preview…";
    elements.artifactDialogStatus.hidden = false;
    elements.artifactDialogImage.alt = artifact.displayName;
    elements.artifactDialogDownload.disabled = true;
    openDialog(elements.artifactDialog);
    try {
      if (previewKind === "image") {
        this.#artifactPreviewFailures.delete(versionId);
      }
      const cached = await this.readArtifactContent(turnId, artifact);
      if (sequence !== this.#artifactDialogSequence || this.#disposed) return;
      this.#artifactDialogContent = cached;
      elements.artifactDialogDownload.disabled = false;
      if (previewKind === "image") {
        this.hydrateConnectedArtifactPreviews(versionId, cached.url);
        elements.artifactDialogImage.onerror = () => {
          if (
            sequence !== this.#artifactDialogSequence ||
            !elements.artifactDialog.open ||
            elements.artifactDialogBody.dataset.previewKind !== "image" ||
            elements.artifactDialogImage.src !== cached.url
          ) {
            return;
          }
          this.showArtifactDialogFallback(
            "This file could not be decoded as an image. Download the exact file instead.",
          );
        };
        elements.artifactDialogImage.src = cached.url;
        elements.artifactDialogImage.hidden = false;
        elements.artifactDialogStatus.hidden = true;
      } else if (previewKind === "pdf") {
        if (!(await hasRecognizablePdfHeader(cached.content))) {
          if (sequence === this.#artifactDialogSequence && !this.#disposed) {
            this.showArtifactDialogFallback(
              "This file does not contain a recognizable PDF document. Download the exact file instead.",
            );
          }
          return;
        }
        if (sequence !== this.#artifactDialogSequence || this.#disposed) {
          return;
        }
        elements.artifactDialogStatus.textContent =
          "Preparing a local PDF preview…";
        const controller = new AbortController();
        this.#artifactPdfAbort = controller;
        const preview = await openLocalPdfPreview(cached.content, {
          signal: controller.signal,
        });
        if (
          sequence !== this.#artifactDialogSequence ||
          this.#disposed ||
          controller.signal.aborted
        ) {
          await preview.destroy();
          return;
        }
        this.#artifactPdfPreview = preview;
        this.#artifactPdfPage = 1;
        elements.artifactDialogPdf.hidden = false;
        await this.renderArtifactPdfPage(sequence);
      } else if (previewKind === "text") {
        elements.artifactDialogStatus.textContent = "Preparing text preview…";
        const preview = await readTextArtifactPreview(cached.content);
        if (sequence !== this.#artifactDialogSequence || this.#disposed) {
          return;
        }
        const sourceLanguage = renderArtifactTextSource(
          elements.artifactDialogText,
          preview.text,
          artifact,
        );
        this.#artifactDialogTextPreview = preview;
        if (sourceLanguage !== undefined) {
          elements.artifactDialogTextFrame.dataset.syntaxHighlighted = "true";
          elements.artifactDialogTextFrame.dataset.syntaxLanguage =
            sourceLanguage.id;
          elements.artifactDialogMeta.textContent += ` · ${sourceLanguage.label}`;
        }
        elements.artifactDialogTextFrame.hidden = false;
        this.prepareArtifactDialogCopy(artifact, preview);
        if (preview.truncated) {
          elements.artifactDialogStatus.textContent =
            "Preview truncated for responsiveness. Download the exact file to see all content.";
        } else if (preview.text.length === 0) {
          elements.artifactDialogStatus.textContent = "This text file is empty.";
        } else {
          elements.artifactDialogStatus.hidden = true;
        }
      } else {
        this.showArtifactDialogFallback(
          "No inline preview is available for this format. Download the exact file below.",
        );
      }
    } catch {
      if (sequence === this.#artifactDialogSequence && !this.#disposed) {
        if (previewKind === "image") {
          this.#artifactPreviewFailures.add(versionId);
          this.markConnectedArtifactPreviewsUnavailable(versionId);
        }
        if (this.#artifactDialogContent === undefined) {
          elements.artifactDialogDownload.disabled = true;
          this.showArtifactDialogFallback(
            "This file could not be loaded. Try again, or use the direct Download action.",
          );
        } else if (previewKind === "pdf") {
          this.showArtifactDialogFallback(
            "This PDF could not be rendered locally. Download the exact file instead.",
          );
        } else {
          this.showArtifactDialogFallback(
            "This file cannot be shown safely as text. Download the exact file instead.",
          );
        }
      }
    } finally {
      if (sequence === this.#artifactDialogSequence && !this.#disposed) {
        elements.artifactDialogBody.removeAttribute("aria-busy");
      }
    }
  }

  private updateArtifactDialogFileNavigation(): void {
    const elements = this.#elements;
    if (elements === undefined) return;
    const sequence = conversationArtifactPreviewSequence(this.#selectedSession);
    const identity = this.#artifactDialogCurrentIdentity;
    const currentIndex =
      identity === undefined
        ? -1
        : sequence.findIndex(
            (item) =>
              item.turnId === identity.turnId &&
              item.artifact.versionId === identity.versionId,
          );
    elements.artifactDialogFileNavigation.hidden =
      currentIndex < 0 || sequence.length <= 1;
    elements.artifactDialogFilePosition.textContent =
      currentIndex < 0
        ? "File"
        : this.#selectedSession?.hasMore === true
          ? `Loaded file ${currentIndex + 1} / ${sequence.length}`
          : `File ${currentIndex + 1} / ${sequence.length}`;
    elements.artifactDialogFilePrevious.disabled = currentIndex <= 0;
    elements.artifactDialogFileNext.disabled =
      currentIndex < 0 || currentIndex >= sequence.length - 1;
    const focused = elements.artifactDialog.ownerDocument.activeElement;
    if (
      focused === elements.artifactDialogFilePrevious &&
      elements.artifactDialogFilePrevious.disabled &&
      !elements.artifactDialogFileNext.disabled
    ) {
      elements.artifactDialogFileNext.focus({ preventScroll: true });
    } else if (
      focused === elements.artifactDialogFileNext &&
      elements.artifactDialogFileNext.disabled &&
      !elements.artifactDialogFilePrevious.disabled
    ) {
      elements.artifactDialogFilePrevious.focus({ preventScroll: true });
    }
  }

  private prepareArtifactDialogCopy(
    artifact: ImportedLocalArtifact,
    preview: { readonly text: string; readonly truncated: boolean },
  ): void {
    const elements = this.#elements;
    if (elements === undefined) return;
    const label = preview.truncated
      ? `Copy visible preview text from ${artifact.displayName}`
      : `Copy text preview from ${artifact.displayName}`;
    elements.artifactDialogCopy.hidden = false;
    elements.artifactDialogCopy.disabled = preview.text.length === 0;
    elements.artifactDialogCopy.setAttribute("aria-label", label);
    setUiTooltip(
      elements.artifactDialogCopy,
      preview.truncated
        ? `${label}; the full file is not loaded in this preview`
        : label,
    );
  }

  private async copyArtifactDialogText(): Promise<void> {
    const elements = this.#elements;
    const preview = this.#artifactDialogTextPreview;
    if (
      elements === undefined ||
      preview === undefined ||
      preview.text.length === 0 ||
      elements.artifactDialogCopy.disabled ||
      this.#disposed
    ) {
      return;
    }
    const sequence = this.#artifactDialogSequence;
    elements.artifactDialogCopy.disabled = true;
    elements.artifactDialogCopy.dataset.state = "working";
    elements.artifactDialogCopyStatus.textContent = "";
    try {
      await writeClipboardText(preview.text, elements.artifactDialog);
      if (sequence !== this.#artifactDialogSequence || this.#disposed) return;
      setMessageActionState(elements.artifactDialogCopy, "done");
      elements.artifactDialogCopyStatus.textContent = preview.truncated
        ? "Copied the visible preview text. Download the file for its remaining content."
        : "Copied the file preview text.";
    } catch {
      if (sequence !== this.#artifactDialogSequence || this.#disposed) return;
      setMessageActionState(elements.artifactDialogCopy, "error");
      elements.artifactDialogCopyStatus.textContent =
        "The file preview text could not be copied.";
    } finally {
      if (sequence === this.#artifactDialogSequence && !this.#disposed) {
        elements.artifactDialogCopy.disabled = false;
      }
    }
  }

  private async changeArtifactPdfPage(offset: -1 | 1): Promise<void> {
    const preview = this.#artifactPdfPreview;
    if (preview === undefined) return;
    const nextPage = Math.min(
      preview.pageCount,
      Math.max(1, this.#artifactPdfPage + offset),
    );
    if (nextPage === this.#artifactPdfPage) return;
    this.#artifactPdfPage = nextPage;
    await this.renderArtifactPdfPage(this.#artifactDialogSequence);
  }

  private async renderArtifactPdfPage(dialogSequence: number): Promise<void> {
    const elements = this.#elements;
    const preview = this.#artifactPdfPreview;
    const controller = this.#artifactPdfAbort;
    if (
      elements === undefined ||
      preview === undefined ||
      controller === undefined
    ) {
      return;
    }
    const pageNumber = this.#artifactPdfPage;
    const renderSequence = ++this.#artifactPdfRenderSequence;
    elements.artifactDialogPdfPrevious.disabled = true;
    elements.artifactDialogPdfNext.disabled = true;
    elements.artifactDialogStatus.hidden = false;
    elements.artifactDialogStatus.textContent =
      `Rendering PDF page ${pageNumber} of ${preview.pageCount}…`;
    elements.artifactDialogBody.setAttribute("aria-busy", "true");
    try {
      const viewportWidth = elements.artifactDialogPdfViewport.clientWidth;
      await preview.renderPage({
        pageNumber,
        canvas: elements.artifactDialogPdfCanvas,
        maxCssWidth: Math.max(240, viewportWidth > 0 ? viewportWidth - 24 : 960),
        maxCssHeight: Math.max(
          320,
          Math.min(window.innerHeight * 0.64, 720),
        ),
        devicePixelRatio: window.devicePixelRatio,
        signal: controller.signal,
      });
      if (
        dialogSequence !== this.#artifactDialogSequence ||
        renderSequence !== this.#artifactPdfRenderSequence ||
        controller.signal.aborted ||
        this.#artifactPdfPreview !== preview ||
        this.#disposed
      ) {
        return;
      }
      elements.artifactDialogPdfPage.textContent =
        `Page ${pageNumber} / ${preview.pageCount}`;
      const displayName = this.#artifactDialogContent?.artifact.displayName;
      elements.artifactDialogPdfCanvas.setAttribute(
        "aria-label",
        `Rendered PDF page ${pageNumber} of ${preview.pageCount}${displayName === undefined ? "" : ` from ${displayName}`}`,
      );
      elements.artifactDialogPdfPrevious.disabled = pageNumber <= 1;
      elements.artifactDialogPdfNext.disabled = pageNumber >= preview.pageCount;
      elements.artifactDialogStatus.hidden = true;
    } catch {
      if (
        dialogSequence !== this.#artifactDialogSequence ||
        renderSequence !== this.#artifactPdfRenderSequence ||
        controller.signal.aborted ||
        this.#disposed
      ) {
        return;
      }
      this.showArtifactDialogFallback(
        "This PDF could not be rendered locally. Download the exact file instead.",
      );
    } finally {
      if (
        dialogSequence === this.#artifactDialogSequence &&
        renderSequence === this.#artifactPdfRenderSequence &&
        !this.#disposed
      ) {
        elements.artifactDialogBody.removeAttribute("aria-busy");
      }
    }
  }

  private releaseArtifactPdfPreview(): void {
    this.#artifactPdfAbort?.abort();
    this.#artifactPdfAbort = undefined;
    this.#artifactPdfRenderSequence += 1;
    this.#artifactPdfPage = 1;
    const preview = this.#artifactPdfPreview;
    this.#artifactPdfPreview = undefined;
    if (preview !== undefined) {
      void preview.destroy().catch(() => undefined);
    }
  }

  private resetArtifactDialogRenderers(): void {
    this.releaseArtifactPdfPreview();
    const elements = this.#elements;
    if (elements === undefined) return;
    this.#artifactDialogTextPreview = undefined;
    elements.artifactDialogBody.removeAttribute("aria-busy");
    elements.artifactDialogBody.removeAttribute("data-preview-kind");
    elements.artifactDialogImage.hidden = true;
    elements.artifactDialogImage.onerror = null;
    elements.artifactDialogImage.removeAttribute("src");
    elements.artifactDialogImage.alt = "";
    elements.artifactDialogPdf.hidden = true;
    elements.artifactDialogPdfCanvas.width = 0;
    elements.artifactDialogPdfCanvas.height = 0;
    elements.artifactDialogPdfCanvas.removeAttribute("style");
    elements.artifactDialogPdfCanvas.setAttribute(
      "aria-label",
      "Rendered PDF page",
    );
    elements.artifactDialogPdfPage.textContent = "Page 1 / 1";
    elements.artifactDialogPdfPrevious.disabled = true;
    elements.artifactDialogPdfNext.disabled = true;
    elements.artifactDialogTextFrame.hidden = true;
    delete elements.artifactDialogTextFrame.dataset.syntaxHighlighted;
    delete elements.artifactDialogTextFrame.dataset.syntaxLanguage;
    resetArtifactTextSource(elements.artifactDialogText);
    elements.artifactDialogCopy.hidden = true;
    elements.artifactDialogCopy.disabled = true;
    delete elements.artifactDialogCopy.dataset.state;
    elements.artifactDialogCopy.setAttribute(
      "aria-label",
      "Copy preview text",
    );
    setUiTooltip(elements.artifactDialogCopy, "Copy preview text");
    elements.artifactDialogCopyStatus.textContent = "";
    elements.artifactDialogFallback.hidden = true;
    elements.artifactDialogStatus.hidden = false;
  }

  private showArtifactDialogFallback(message: string): void {
    const elements = this.#elements;
    if (elements === undefined) return;
    elements.artifactDialogBody.removeAttribute("aria-busy");
    elements.artifactDialogImage.hidden = true;
    elements.artifactDialogImage.onerror = null;
    elements.artifactDialogImage.removeAttribute("src");
    elements.artifactDialogPdf.hidden = true;
    this.releaseArtifactPdfPreview();
    elements.artifactDialogPdfPrevious.disabled = true;
    elements.artifactDialogPdfNext.disabled = true;
    elements.artifactDialogTextFrame.hidden = true;
    this.#artifactDialogTextPreview = undefined;
    delete elements.artifactDialogTextFrame.dataset.syntaxHighlighted;
    delete elements.artifactDialogTextFrame.dataset.syntaxLanguage;
    resetArtifactTextSource(elements.artifactDialogText);
    elements.artifactDialogCopy.hidden = true;
    elements.artifactDialogCopy.disabled = true;
    delete elements.artifactDialogCopy.dataset.state;
    elements.artifactDialogCopyStatus.textContent = "";
    elements.artifactDialogFallback.hidden = false;
    elements.artifactDialogStatus.textContent = message;
    elements.artifactDialogStatus.hidden = false;
  }

  private closeArtifactDialog(): void {
    const dialog = this.#elements?.artifactDialog;
    if (dialog === undefined || !dialog.open) return;
    this.#artifactDialogSequence += 1;
    this.#artifactDialogContent = undefined;
    this.#artifactDialogCurrentIdentity = undefined;
    if (typeof dialog.close === "function") {
      dialog.close();
    } else {
      dialog.removeAttribute("open");
      this.resetArtifactDialogRenderers();
      this.restoreArtifactDialogFocus();
    }
  }

  private restoreArtifactDialogFocus(): void {
    const trigger = this.#artifactDialogTrigger;
    const identity = this.#artifactDialogTriggerIdentity;
    this.#artifactDialogTrigger = undefined;
    this.#artifactDialogTriggerIdentity = undefined;
    if (trigger?.isConnected) {
      trigger.focus({ preventScroll: true });
      return;
    }
    if (identity === undefined) return;
    const replacement = Array.from(
      this.#elements?.history.querySelectorAll<HTMLButtonElement>(
        'button[data-artifact-preview-action="open"], button[data-output-artifact-action="preview"]',
      ) ?? [],
    ).find(
      (button) =>
        button.dataset.turnId === identity.turnId &&
        button.dataset.artifactVersionId === identity.versionId &&
        button.getAttribute("aria-label") === identity.accessibleLabel &&
        artifactPreviewTriggerOccurrence(button) === identity.occurrence,
    );
    replacement?.focus({ preventScroll: true });
  }

  private handleArtifactContextAction(
    button: HTMLButtonElement,
  ): void {
    const elements = this.#elements;
    const action = button.dataset.artifactContextAction;
    const turnId = button.dataset.turnId;
    const versionId = button.dataset.artifactVersionId;
    const turn = this.#selectedSession?.turns.find(
      (candidate) => candidate.turnId === turnId,
    );
    const artifact = [...(turn?.attachments ?? []), ...(turn?.outputArtifacts ?? [])].find(
      (candidate) => candidate.versionId === versionId,
    );
    if (
      elements === undefined ||
      artifact === undefined ||
      (action !== "include" && action !== "exclude") ||
      this.#running ||
      this.#importingArtifacts ||
      this.#authorityChanging ||
      this.#uncertainLock
    ) {
      setMessageActionState(button, "error");
      return;
    }
    const selected = this.#selectedSession;
    if (selected === undefined) {
      setMessageActionState(button, "error");
      return;
    }
    const previousAttachmentCount = this.submissionAttachmentCount();
    const restoreActionFocus = document.activeElement === button;
    // The one visible card can belong to an earlier failed occurrence. The
    // exact version must still be eligible through a completed turn now.
    const eligibleVersionIds = this.eligibleArtifactVersionIds(selected);
    if (
      !eligibleVersionIds.has(artifact.versionId) ||
      (action === "include" &&
        !this.#excludedContextArtifactVersionIds.has(artifact.versionId)) ||
      (action === "exclude" &&
        !this.includedArtifactVersionIds().has(artifact.versionId))
    ) {
      setMessageActionState(button, "error");
      return;
    }
    if (action === "include") {
      this.#excludedContextArtifactVersionIds.delete(artifact.versionId);
    } else {
      this.#excludedContextArtifactVersionIds.add(artifact.versionId);
    }
    this.syncDefaultArtifactContext(selected, false);
    const included = this.submissionAttachments().some(
      (candidate) => candidate.versionId === artifact.versionId,
    );
    if (action === "exclude") {
      if (!this.#defaultContextWarningVisible) {
        announceHiddenAttachmentStatus(elements, "File excluded from the next prompt.");
      }
    } else {
      setAttachmentStatus(
        elements,
        included
          ? `${artifact.displayName} will be used in the next prompt.`
          : `${artifact.displayName} could not be included because the bounded file context is full.`,
      );
    }
    this.invalidateAuthorityForAttachmentProfileTransition(previousAttachmentCount);
    this.renderSessionProjection(elements, selected);
    if (restoreActionFocus) {
      const replacement = Array.from(
        elements.history.querySelectorAll<HTMLButtonElement>(
          "button[data-artifact-context-action]",
        ),
      ).find(
        (candidate) =>
          candidate.dataset.turnId === turnId &&
          candidate.dataset.artifactVersionId === versionId,
      );
      replacement?.focus();
    }
    this.updateCommandAvailability();
    setMessageActionState(
      button,
      action === "include" && !included ? "error" : "done",
    );
  }

  private startSessionStream(allowTerminalReplay = false): void {
    const operations = durableSessionOperations(this.#operations);
    if (this.#disposed || operations === undefined) return;
    if (
      !allowTerminalReplay &&
      this.#selectedSession?.summary.activeTurnState === null
    ) {
      return;
    }
    const stream = operations.streamAgentSession;
    if (!this.#active) {
      const activeTurnState = this.#selectedSession?.summary.activeTurnState;
      if (activeTurnState !== null && activeTurnState !== undefined) {
        this.scheduleSessionPoll(SESSION_INACTIVE_APPROVAL_FENCE_MS, true);
      }
      return;
    }
    if (typeof stream !== "function") {
      if (
        this.#selectedSession?.summary.activeTurnState !== null ||
        this.#uncertainLock
      ) {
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
          (this.#selectedSession?.summary.activeTurnState !== null ||
            (this.#uncertainLock && this.#active))
        ) {
          this.scheduleSessionPoll(
            this.#active
              ? SESSION_ACTIVE_POLL_MS
              : SESSION_INACTIVE_APPROVAL_FENCE_MS,
            !this.#active,
          );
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
    if (
      (activity.kind === "output_text_delta" || activity.kind === "output_text_snapshot") &&
      (isTerminalSessionTurn(turn) || turn.state === "cancellation_requested")
    ) {
      return;
    }
    const current = this.#liveActivityByTurn.get(activity.turnId) ?? {
      outputText: "",
      items: [],
    };
    let outputText = current.outputText;
    let items = current.items;
    let newestOutputDelta: string | undefined;
    if (activity.kind === "output_text_snapshot") {
      outputText = activity.payload.text_blocks as readonly string[];
      newestOutputDelta = outputText.join("\n\n");
    } else if (activity.kind === "output_text_delta") {
      const delta = activity.payload.text;
      if (typeof delta === "string" && typeof outputText === "string") {
        outputText += delta;
        if (delta.length > 0) newestOutputDelta = delta;
      }
    } else {
      const item = liveActivityItem(activity);
      if (item !== undefined) {
        items = [...items.slice(-(MAX_LIVE_ACTIVITY_ITEMS - 1)), item];
      }
    }
    this.#liveActivityByTurn.set(activity.turnId, { outputText, items });
    this.renderSessionProjection(elements, selected);
    if (
      isActiveSessionTurn(turn) &&
      selected.summary.activeTurnId === turn.turnId
    ) {
      if (newestOutputDelta !== undefined) {
        elements.outputAnnouncer.dataset.turnId = turn.turnId;
        elements.outputAnnouncer.textContent = newestOutputDelta;
      }
      const sessionStatus = this.#pendingComputerOperation
        ? "Waiting for approval." : items.at(-1)?.text ?? "Working…";
      if (elements.sessionStatus.textContent !== sessionStatus) {
        elements.sessionStatus.textContent = sessionStatus;
      }
    }
  }

  private renderSessionProjection(
    elements: WorkspaceElements,
    view: AgentSessionView,
  ): void {
    this.#functionToolRun?.reconcile(view);
    this.#functionToolReceipts?.reconcile(view);
    this.syncActivityDisclosureState(view);
    renderAgentSession(
      elements,
      view,
      this.#liveActivityByTurn,
      this.includedArtifactVersionIds(),
      this.#excludedContextArtifactVersionIds,
      this.eligibleArtifactVersionIds(view),
      this.#activityDisclosureByTurn,
      (turnId, open) => this.rememberActivityDisclosure(turnId, open),
      (turn) => this.#functionToolReceipts?.elementFor(turn),
    );
    this.hydrateArtifactPreviews(elements);
    this.scheduleConversationFollow(elements);
  }

  private scheduleConversationFollow(elements: WorkspaceElements): void {
    if (!this.#active || !this.#autoFollowConversation || this.#disposed) return;
    this.cancelConversationFollow();
    this.#conversationFollowFrame = window.requestAnimationFrame(() => {
      this.#conversationFollowFrame = undefined;
      if (
        this.#active &&
        this.#autoFollowConversation &&
        !this.#disposed &&
        this.#elements === elements
      ) {
        elements.reader.scrollTop = elements.reader.scrollHeight;
        this.#conversationFollowScrollTop = elements.reader.scrollTop;
      }
    });
  }

  private cancelConversationFollow(): void {
    if (this.#conversationFollowFrame === undefined) return;
    window.cancelAnimationFrame(this.#conversationFollowFrame);
    this.#conversationFollowFrame = undefined;
  }

  private syncActivityDisclosureState(view: AgentSessionView): void {
    const retainedTurnIds = new Set(view.turns.map((turn) => turn.turnId));
    for (const turnId of this.#activityDisclosureByTurn.keys()) {
      if (!retainedTurnIds.has(turnId)) {
        this.#activityDisclosureByTurn.delete(turnId);
      }
    }
    for (const turn of view.turns) {
      const active = isActiveSessionTurn(turn);
      const current = this.#activityDisclosureByTurn.get(turn.turnId);
      if (current === undefined) {
        this.#activityDisclosureByTurn.set(turn.turnId, { open: active, active });
      } else if (current.active && !active) {
        // Collapse exactly once as durable terminal truth replaces the active
        // projection. A later manual reopen remains stable across rerenders.
        this.#activityDisclosureByTurn.set(turn.turnId, {
          open: false,
          active,
        });
      } else if (current.active !== active) {
        this.#activityDisclosureByTurn.set(turn.turnId, {
          open: current.open,
          active,
        });
      }
    }
  }

  private rememberActivityDisclosure(turnId: string, open: boolean): void {
    const current = this.#activityDisclosureByTurn.get(turnId);
    if (current === undefined || current.open === open) return;
    this.#activityDisclosureByTurn.set(turnId, { ...current, open });
  }

  private stopSessionStream(): void {
    this.#sessionStream?.abort();
    this.#sessionStream = undefined;
  }

  private syncComputerOperationApproval(view: AgentSessionView): void {
    const activeTurnId = view.summary.activeTurnId;
    // Function-tool Runs retain independently approved native computer operations.
    if (activeTurnId === null) {
      this.clearComputerOperationApproval();
      return;
    }
    this.scheduleComputerOperationPoll(0);
  }

  private scheduleComputerOperationPoll(delayMs: number): void {
    this.clearComputerOperationPoll();
    if (this.#disposed || this.#computerOperationDecisionInFlight) {
      return;
    }
    this.#computerOperationPollTimer = window.setTimeout(() => {
      this.#computerOperationPollTimer = undefined;
      void this.refreshComputerOperationApproval();
    }, delayMs);
  }

  private clearComputerOperationPoll(): void {
    if (this.#computerOperationPollTimer !== undefined) {
      window.clearTimeout(this.#computerOperationPollTimer);
      this.#computerOperationPollTimer = undefined;
    }
  }

  private async refreshComputerOperationApproval(): Promise<void> {
    const elements = this.#elements;
    const query = this.#operations?.getAgentSessionComputerOperationApproval;
    const turnId = this.#selectedSession?.summary.activeTurnId;
    if (
      elements === undefined ||
      typeof query !== "function" ||
      turnId === null ||
      turnId === undefined ||
      this.#disposed ||
      this.#computerOperationDecisionInFlight ||
      this.#computerOperationRequest !== undefined
    ) {
      return;
    }
    const request = this.request(QUERY_DEADLINE_MS);
    this.#computerOperationRequest = request;
    try {
      const result = await query({
        sessionId: this.#sessionId,
        turnId,
        signal: request.signal,
      });
      if (
        this.#disposed ||
        this.#selectedSession?.summary.activeTurnId !== turnId
      ) {
        return;
      }
      if (result.state === "pending") {
        const presentationChanged =
          this.#computerOperationApprovalIssue !== undefined ||
          !sameComputerOperationApprovalPresentation(
            this.#pendingComputerOperation,
            result.operation,
          );
        this.#computerOperationApprovalIssue = undefined;
        this.#pendingComputerOperation = result.operation;
        this.setComputerOperationApprovalAttention(true);
        renderComputerOperationApproval(
          elements,
          result.operation,
          presentationChanged,
          presentationChanged && this.#active,
        );
      } else if (result.state === "none") {
        this.#computerOperationApprovalIssue = undefined;
        this.#pendingComputerOperation = undefined;
        this.setComputerOperationApprovalAttention(false);
        if (!elements.operationApproval.hidden) {
          hideComputerOperationApproval(elements);
        }
      } else {
        const presentationChanged =
          this.#computerOperationApprovalIssue !== result.state;
        this.#computerOperationApprovalIssue = result.state;
        this.#pendingComputerOperation = undefined;
        this.setComputerOperationApprovalAttention(true);
        renderComputerOperationApprovalIssue(
          elements,
          result.state,
          presentationChanged,
          presentationChanged && this.#active,
        );
      }
    } catch (error) {
      if (
        !this.#disposed &&
        this.#selectedSession?.summary.activeTurnId === turnId
      ) {
        const presentationChanged =
          this.#computerOperationApprovalIssue !== "query_error";
        this.#computerOperationApprovalIssue = "query_error";
        this.#pendingComputerOperation = undefined;
        this.setComputerOperationApprovalAttention(true);
        renderComputerOperationApprovalIssue(
          elements,
          "query_error",
          presentationChanged,
          presentationChanged && this.#active,
        );
      }
    } finally {
      request.finish();
      if (this.#computerOperationRequest === request) {
        this.#computerOperationRequest = undefined;
      }
      if (
        !this.#disposed &&
        this.#selectedSession?.summary.activeTurnId === turnId
      ) {
        this.scheduleComputerOperationPoll(COMPUTER_OPERATION_POLL_MS);
      }
    }
  }

  private async decideComputerOperation(
    decision: "approve" | "deny",
  ): Promise<void> {
    const elements = this.#elements;
    const command = this.#operations?.decideAgentSessionComputerOperation;
    const operation = this.#pendingComputerOperation;
    const turnId = this.#selectedSession?.summary.activeTurnId;
    if (
      elements === undefined ||
      typeof command !== "function" ||
      operation === undefined ||
      turnId === null ||
      turnId === undefined ||
      this.#computerOperationDecisionInFlight ||
      this.#disposed
    ) {
      return;
    }
    this.#computerOperationDecisionInFlight = true;
    this.clearComputerOperationPoll();
    this.#computerOperationRequest?.abort();
    this.#computerOperationRequest = undefined;
    elements.approveOperation.disabled = true;
    elements.denyOperation.disabled = true;
    setComputerOperationApprovalStatus(
      elements,
      decision === "approve"
        ? "Approving this operation once…"
        : "Denying this operation…",
    );
    const request = this.request(SESSION_COMMAND_DEADLINE_MS);
    try {
      const result = await command({
        sessionId: this.#sessionId,
        turnId,
        approvalId: operation.approvalId,
        decision,
        signal: request.signal,
      });
      if (this.#disposed) return;
      if (result.state === "outcome_unknown") {
        setComputerOperationApprovalStatus(
          elements,
          "The decision outcome is unknown. Branespace will not submit it again automatically.",
        );
        return;
      }
      this.#pendingComputerOperation = undefined;
      this.setComputerOperationApprovalAttention(false);
      hideComputerOperationApproval(elements);
      elements.sessionStatus.textContent =
        result.state === "approved"
          ? "Approved once. The agent is continuing…"
          : result.state === "denied"
            ? "Operation denied."
            : "The operation approval was already settled.";
    } catch (error) {
      if (!this.#disposed) {
        setComputerOperationApprovalStatus(
          elements,
          mutationOutcomeMayBeUnknown(error)
            ? "The decision response is uncertain. Branespace will not submit it again automatically."
            : commandError(error),
        );
      }
    } finally {
      request.finish();
      this.#computerOperationDecisionInFlight = false;
      if (!this.#disposed && this.#selectedSession?.summary.activeTurnId === turnId) {
        this.scheduleComputerOperationPoll(COMPUTER_OPERATION_POLL_MS);
      }
    }
  }

  private clearComputerOperationApproval(): void {
    this.clearComputerOperationPoll();
    this.#computerOperationRequest?.abort();
    this.#computerOperationRequest = undefined;
    this.#pendingComputerOperation = undefined;
    this.#computerOperationApprovalIssue = undefined;
    this.setComputerOperationApprovalAttention(false);
    const elements = this.#elements;
    if (elements !== undefined) {
      hideComputerOperationApproval(elements);
      elements.approveOperation.disabled = false;
      elements.denyOperation.disabled = false;
    }
  }

  private setComputerOperationApprovalAttention(pending: boolean): void {
    const elements = this.#elements, summary = this.#selectedSession?.summary;
    if (elements && summary) {
      elements.sessionStatus.textContent = this.#pendingComputerOperation
        ? "Waiting for approval." : sessionStatusText(summary);
      elements.status.textContent = this.#pendingComputerOperation
        ? "Waiting for approval" : summary.activeTurnState === null ? "Ready" : "Working";
    }
    if (this.#computerOperationApprovalAttentionPending === pending) return;
    this.#computerOperationApprovalAttentionPending = pending;
    this.notifyApprovalAttention();
  }

  private notifyApprovalAttention(): void {
    try {
      this.#onComputerOperationApprovalAttentionChange?.(
        this.context.view.id,
        this.#computerOperationApprovalAttentionPending || this.#functionToolAttention,
      );
    } catch {
      // Attention is a disposable Shell projection and cannot affect approval
      // custody, polling, or the exact decision path.
    }
  }

  private async cancelActiveTurn(): Promise<void> {
    if (this.#defaultsCheck) {
      this.#defaultsCheck.abort();
      return;
    }
    if (this.#toolPreflight) {
      this.#toolPreflight.abort();
      return;
    }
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
    const loadingSequence = this.beginProfileLoading("Loading profiles…");
    if (operations === undefined) {
      elements.status.textContent = "Session unavailable";
      clearSelect(elements.profile, "Trusted Shell session unavailable");
      renderSelectedProfile(elements, undefined);
      elements.profileMessage.textContent =
        "This page could not reattach its trusted Shell session. Relaunch the Shell from the current Core process.";
      this.finishProfileLoading(loadingSequence);
      return;
    }
    const sequence = ++this.#presetSequence;
    const request = this.request(QUERY_DEADLINE_MS);
    elements.status.textContent = "Connecting";
    try {
      const listSequential = operations.listSequentialCompositionPresets;
      if (typeof listSequential !== "function") {
        throw new TypeError("Autonomous run profiles are unavailable.");
      }
      const [catalog, sequentialCatalog, toolProfiles] = await Promise.all([
        operations.listModelOnlyCompositionPresets({ signal: request.signal }),
        listSequential({ signal: request.signal }),
        operations.functionTools
          ? listConversationFunctionToolProfiles(operations.functionTools, request.signal).catch(() => null)
          : Promise.resolve([] as readonly FunctionToolProfile[]),
      ]);
      if (sequence !== this.#presetSequence || this.#disposed) {
        return;
      }
      this.#profileChoices = [
        ...selectableSequentialProfiles(catalog, sequentialCatalog),
        ...(toolProfiles === null
          ? this.#profileChoices.filter((choice) => choice.preset.family === FUNCTION_TOOL_FAMILY).map((choice) => ({ ...choice, availability: "unavailable" as const, availabilityReason: "Tool Profiles could not be refreshed. Refresh or review them in System → Profiles." }))
          : toolProfiles.map((preset) => ({
              preset,
              companion: undefined,
              availability: preset.availability,
              availabilityReason: preset.availability === "indeterminate"
                ? "Uses this profile’s saved model and tools."
                : preset.availabilityReason,
            }))),
      ];
      const previousId = this.#selectedProfile?.preset.presetId;
      const exactPreferredChoice = this.#profileChoices.find(
        (choice) => choice.preset.presetId === preferredPresetId,
      );
      const preferredCompanionChoices =
        preferredPresetId === undefined
          ? []
          : this.#profileChoices.filter(
              (choice) => choice.companion?.presetId === preferredPresetId,
            );
      const preferredDefaultChoice = preferredCompanionChoices.find(
        (choice) => choice.preset.presetId === sequentialCatalog.defaultPresetId,
      );
      const preferredChoice =
        exactPreferredChoice ??
        preferredDefaultChoice ??
        (preferredCompanionChoices.length === 1
          ? preferredCompanionChoices[0]
          : undefined);
      const preferredCompanionIsAmbiguous =
        preferredPresetId !== undefined &&
        exactPreferredChoice === undefined &&
        preferredDefaultChoice === undefined &&
        preferredCompanionChoices.length > 1;
      let selectedId: string | null | undefined;
      if (preferredCompanionIsAmbiguous) {
        selectedId = null;
      } else if (preferredChoice !== undefined) {
        selectedId = preferredChoice.preset.presetId;
      } else if (
        previousId !== undefined &&
        this.#profileChoices.some(
          (choice) => choice.preset.presetId === previousId,
        )
      ) {
        selectedId = previousId;
      } else {
        selectedId = sequentialCatalog.defaultPresetId;
      }
      renderPresetCatalog(
        elements,
        this.#profileChoices,
        sequentialCatalog.defaultPresetId,
        selectedId,
      );
      await this.selectProfile(selectedId ?? "", loadingSequence);
      if (
        sequence === this.#presetSequence &&
        loadingSequence === this.#profileLoadingSequence &&
        !this.#disposed
      ) {
        elements.status.textContent = "Ready";
      }
    } catch (error) {
      if (sequence === this.#presetSequence && !this.#disposed) {
        this.#profileChoices = [];
        this.#selectedProfile = undefined;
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
      this.finishProfileLoading(loadingSequence);
    }
  }

  private async selectProfile(
    presetId: string,
    inheritedLoadingSequence?: number,
  ): Promise<void> {
    this.#defaultsCheck?.abort();
    const elements = this.#elements;
    if (elements === undefined || this.#disposed) {
      return;
    }
    const ownsLoading = inheritedLoadingSequence === undefined;
    const loadingSequence =
      inheritedLoadingSequence ?? this.beginProfileLoading("Loading profile…");
    this.updateProfileLoading(loadingSequence, "Loading profile…");
    try {
      this.#authoritySequence += 1;
      this.#modelSequence += 1;
      this.#authority = undefined;
      this.#authorityRefreshDeferred = false;
      this.#authorityProfileRepairRequired = false;
      this.#selectedProfile = this.#profileChoices.find(
        (choice) => choice.preset.presetId === presetId,
      );
      this.#selectedModelId = this.#selectedProfile?.preset.modelId;
      elements.modelMessage.textContent = "";
      delete elements.modelMessage.dataset.visible;
      elements.modelMessage.hidden = true;
      renderSelectedProfile(
        elements,
        this.#selectedProfile,
        this.#selectedModelId,
      );
      const toolProfile = this.#selectedProfile?.preset.family === FUNCTION_TOOL_FAMILY
        ? {
            ...this.#selectedProfile.preset,
            availability: this.#selectedProfile.availability,
            availabilityReason: this.#selectedProfile.availabilityReason,
          }
        : undefined;
      const permissionRead = this.#functionToolProfiles?.select(toolProfile);
      if (toolProfile !== undefined) {
        // The saved selection is available synchronously. Typing need not wait
        // for its passive review; Send performs its own current preflight.
        void permissionRead;
        this.updateCommandAvailability();
        return;
      }
      await permissionRead;
      if (this.#selectedProfile?.availability === "available") {
        renderAuthorityPending(
          elements,
          "Loading this profile’s exact model and authorization state…",
        );
      } else if (
        this.#selectedProfile !== undefined &&
        !profileSupportsSequentialRun(this.#selectedProfile)
      ) {
        renderUnavailableProfileGuidance(elements);
      }
      this.updateCommandAvailability();
      if (
        this.#selectedProfile !== undefined &&
        profileSupportsSequentialRun(this.#selectedProfile)
      ) {
        await this.checkSavedModel(loadingSequence);
      }
    } finally {
      if (ownsLoading) this.finishProfileLoading(loadingSequence);
    }
  }

  private async checkSavedModel(loadingSequence: number): Promise<void> {
    const elements = this.#elements;
    const operations = this.#operations;
    const profile = this.#selectedProfile;
    if (
      elements === undefined ||
      operations === undefined ||
      profile === undefined ||
      !profileSupportsSequentialRun(profile) ||
      this.#disposed
    ) {
      return;
    }
    const preset = profile.preset;
    const sequence = ++this.#modelSequence;
    const request = this.request(MODEL_CATALOG_DEADLINE_MS);
    this.updateProfileLoading(loadingSequence, "Checking saved model…");
    this.#selectedModelId = preset.modelId;
    renderModelPending(elements, preset.modelId);
    this.updateCommandAvailability();
    try {
      let accountModels: readonly ProviderAccountModel[] | undefined;
      try {
        const accountCatalog = await operations.listProviderAccountModels(
          preset.modelProviderId,
          { signal: request.signal },
        );
        if (accountCatalog.state === "ready") {
          accountModels = accountCatalog.models;
        }
      } catch {
        accountModels = undefined;
      }
      if (
        sequence !== this.#modelSequence ||
        !this.selectedProfileMatches(profile) ||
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
          !this.selectedProfileMatches(profile) ||
          this.#disposed
        ) {
          return;
        }
        renderModelCatalog(elements, catalog.options, preset.modelId);
        this.#selectedModelId = preset.modelId;
      }
      renderSelectedProfile(elements, profile, this.#selectedModelId);
    } catch {
      if (
        sequence === this.#modelSequence &&
        this.selectedProfileMatches(profile) &&
        !this.#disposed
      ) {
        renderModelFallback(elements, preset.modelId);
        this.#selectedModelId = preset.modelId;
        renderSelectedProfile(elements, profile, this.#selectedModelId);
      }
    } finally {
      request.finish();
      if (
        sequence === this.#modelSequence &&
        this.selectedProfileMatches(profile) &&
        !this.#disposed
      ) {
        if (
          this.#selectedModelId !== undefined &&
          profileSupportsSequentialRun(profile)
        ) {
          await this.refreshAuthority(loadingSequence);
        } else {
          this.updateCommandAvailability();
        }
      }
    }
  }

  private async refreshAuthority(
    inheritedLoadingSequence?: number,
  ): Promise<void> {
    const elements = this.#elements;
    const operations = this.#operations;
    const profile = this.#selectedProfile;
    const companion = profile?.companion;
    const modelId = this.#selectedModelId;
    if (
      elements === undefined ||
      operations === undefined ||
      profile === undefined ||
      companion === undefined ||
      modelId === undefined ||
      !profileSupportsSequentialRun(profile) ||
      this.#disposed
    ) {
      return;
    }
    const sequentialPreset = profile.preset;
    const ownsLoading = inheritedLoadingSequence === undefined;
    this.#authorityRefreshDeferred = false;
    const loadingSequence =
      inheritedLoadingSequence ??
      this.beginProfileLoading("Checking profile authorization…");
    const attachmentCount = this.submissionAttachmentCount();
    const selection = authoritySelection(
      companion,
      sequentialPreset,
      attachmentCount,
      modelId,
    );
    const sequence = ++this.#authoritySequence;
    this.#authorityProfileRepairRequired = false;
    const request = this.request(QUERY_DEADLINE_MS);
    this.updateProfileLoading(
      loadingSequence,
      "Checking profile authorization…",
    );
    renderAuthorityPending(
      elements,
      "Checking this profile’s exact model authorization…",
    );
    this.updateCommandAvailability();
    try {
      const authority = await operations.inspectModelOnlyRunAuthority({
        selection,
        signal: request.signal,
      });
      if (
        sequence !== this.#authoritySequence ||
        !this.selectedProfileMatches(profile) ||
        this.#selectedModelId !== modelId ||
        this.submissionAttachmentCount() !== attachmentCount ||
        this.#disposed
      ) {
        return;
      }
      this.#authority = authority;
      this.#authorityProfileRepairRequired = false;
      renderAuthority(elements, sequentialPreset, authority);
    } catch (error) {
      if (sequence === this.#authoritySequence && !this.#disposed) {
        this.#authority = undefined;
        this.#authorityProfileRepairRequired =
          authorityInspectionRequiresProfileRepair(error);
        if (this.#authorityProfileRepairRequired) {
          renderAuthorityProfileRepairRequired(elements);
        } else {
          renderAuthorityError(elements, queryError(error));
        }
      }
    } finally {
      request.finish();
      this.updateCommandAvailability();
      if (ownsLoading) this.finishProfileLoading(loadingSequence);
    }
  }

  private async changeAuthority(
    operation: "grant" | "revoke",
    grantKind?: AgentRunAuthorityGrantKind,
  ): Promise<void> {
    const elements = this.#elements;
    const operations = this.#operations;
    const profile = this.#selectedProfile;
    const companion = profile?.companion;
    const modelId = this.#selectedModelId;
    if (
      elements === undefined ||
      operations === undefined ||
      profile === undefined ||
      companion === undefined ||
      modelId === undefined ||
      !profileSupportsSequentialRun(profile) ||
      this.#authorityChanging ||
      this.#running ||
      this.#uncertainLock
    ) {
      return;
    }
    const sequentialPreset = profile.preset;
    const attachmentCount = this.submissionAttachmentCount();
    const selection = authoritySelection(
      companion,
      sequentialPreset,
      attachmentCount,
      modelId,
    );
    if (
      operation === "revoke" &&
      isToolExecutionProfile(selection.executionProfile) !==
        (grantKind !== undefined)
    ) {
      return;
    }
    this.#authorityChanging = true;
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
            selection,
            signal: request.signal,
          })
        : operations.revokeModelOnlyRunAuthority({
            selection,
            grantKind,
            signal: request.signal,
          }));
      if (
        !this.selectedProfileMatches(profile) ||
        this.#selectedModelId !== modelId ||
        this.submissionAttachmentCount() !== attachmentCount ||
        this.#disposed
      ) {
        return;
      }
      this.#authority = authority;
      renderAuthority(elements, sequentialPreset, authority);
    } catch (error) {
      if (!this.#disposed && this.selectedProfileMatches(profile)) {
        if (mutationOutcomeMayBeUnknown(error)) {
          renderAuthorityPending(
            elements,
            "The command response was uncertain. Reconciling current state from Core…",
          );
          await this.reconcileAuthorityAfterMutation(
            profile,
            companion,
            modelId,
            attachmentCount,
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
    profile: SelectableSequentialProfile & { readonly preset: SequentialCompositionPreset },
    companion: ModelOnlyCompositionPreset,
    modelId: string,
    attachmentCount: number,
  ): Promise<void> {
    const elements = this.#elements;
    const operations = this.#operations;
    if (elements === undefined || operations === undefined) {
      return;
    }
    const request = this.request(QUERY_DEADLINE_MS);
    try {
      const authority = await operations.inspectModelOnlyRunAuthority({
        selection: authoritySelection(
          companion,
          profile.preset,
          attachmentCount,
          modelId,
        ),
        signal: request.signal,
      });
      if (
        this.selectedProfileMatches(profile) &&
        this.#selectedModelId === modelId &&
        this.submissionAttachmentCount() === attachmentCount &&
        !this.#disposed
      ) {
        this.#authority = authority;
        renderAuthority(elements, profile.preset, authority);
        elements.authorityStatus.prepend(
          "The current state was reconciled after an uncertain response. ",
        );
      }
    } catch (error) {
      if (!this.#disposed) {
        this.#authority = undefined;
        renderAuthorityError(
          elements,
          `The command outcome remains unknown. The command was not retried. ${queryError(error)}`,
        );
      }
    } finally {
      request.finish();
    }
  }

  private async submit(): Promise<void> {
    if (this.#defaultsCheck) return;
    const elements = this.#elements;
    const profile = this.#selectedProfile;
    if (!elements || !profile || this.#running || this.#authorityChanging ||
        this.#importingArtifacts || this.#uncertainLock || this.#profileLoading ||
        this.#selectedSession?.summary.activeTurnId != null || !elements.goal.value.trim()) return;
    if (!this.#runDefaults) return this.submitWithDefaults();
    const checking = (this.#defaultsCheck = this.request(SESSION_COMMAND_DEADLINE_MS));
    this.updateCommandAvailability();
    setRunActionLabel(elements.run, "Checking run settings…");
    try {
      const snapshot = await waitForRunDefaults(this.#runDefaults, checking.signal);
      if (this.#disposed) return;
      if (checking.signal.aborted || !this.selectedProfileMatches(profile)) {
        renderNotice(elements.result, "Settings check stopped. Your message has not been sent.", "warning");
        return;
      }
      const defaults: AgenticRunDefaults = {
        ...snapshot.defaults,
        responseOperators: snapshot.defaults.responseOperators === null ? null : [...snapshot.defaults.responseOperators],
      };
      if (profile.preset.family !== FUNCTION_TOOL_FAMILY && defaults.responseOperators !== null) {
        this.renderRunSettingsNotice("This profile does not support response filters. Turn them off in Agentic Engine settings or choose a profile that supports them.");
        return;
      }
      // Selection is captured only after the authoritative settings read. Once
      // accepted, the turn keeps this snapshot regardless of later settings edits.
      checking.finish();
      this.#defaultsCheck = undefined;
      await this.submitWithDefaults(defaults);
    } catch {
      if (!this.#disposed) this.renderRunSettingsNotice(
        checking.signal.aborted ? "Settings check stopped. Your message has not been sent."
          : "Run settings could not be checked. Your message has not been sent. Open Agentic Engine settings and reload them, then send again.");
    } finally {
      checking.finish();
      if (this.#defaultsCheck === checking) this.#defaultsCheck = undefined;
      if (this.#elements) {
        setRunActionLabel(this.#elements.run, this.#uncertainLock ? "Locked pending reconciliation" : "Send");
        this.#elements.cancelTurn.hidden = this.#selectedSession?.summary.activeTurnId == null;
        this.#elements.cancelTurn.textContent = "Stop";
        this.updateCommandAvailability();
      }
    }
  }

  private renderRunSettingsNotice(message: string): void {
    const elements = this.#elements;
    if (!elements) return;
    renderNotice(elements.result, message, "warning");
    if (!this.#onOpenAgenticSettings) return;
    const open = document.createElement("button");
    open.type = "button";
    open.className = "agentic-secondary-action";
    open.textContent = "Open Agentic Engine settings";
    open.addEventListener("click", this.#onOpenAgenticSettings, { signal: this.#lifecycle.signal });
    elements.result.append(open);
  }

  private showProfileToolsChanged(profile: SelectableSequentialProfile, sessionId: string): void {
    if (!this.#elements) return;
    if (this.selectedProfileMatches(profile) && this.#sessionId === sessionId &&
        this.#selectedSession?.summary.sessionId === sessionId)
      this.#functionToolProfiles?.profileToolsChanged();
    renderNotice(this.#elements.result, "Your message has not been sent.", "warning");
    this.updateCommandAvailability();
  }

  private async submitWithDefaults(runDefaults?: AgenticRunDefaults): Promise<void> {
    const elements = this.#elements;
    const operations = durableSessionOperations(this.#operations);
    const profile = this.#selectedProfile;
    const companion = profile?.companion;
    const toolProfile = profile?.preset.family === FUNCTION_TOOL_FAMILY ? profile.preset : undefined;
    const toolOperations = this.#operations?.functionTools;
    let toolSelection = this.#functionToolProfiles?.selection;
    const modelId = this.#selectedModelId;
    if (
      elements === undefined ||
      operations === undefined ||
      profile === undefined ||
      (toolProfile === undefined && companion === undefined) ||
      modelId === undefined ||
      (toolProfile === undefined && !profileSupportsSequentialRun(profile)) ||
      (toolProfile !== undefined && (toolOperations === undefined || toolSelection === undefined)) ||
      !(toolProfile ? this.#functionToolProfiles?.canPrepareForRun : this.currentAuthorityIsActive()) ||
      this.#running ||
      this.#authorityChanging ||
      this.#importingArtifacts ||
      this.#uncertainLock
    ) {
      return;
    }
    const sequentialPreset = profile.preset;
    if (toolProfile && (
      (toolProfile.executionProfile === CONTEXTUAL_FUNCTION_TOOLS && this.submissionAttachments().length === 0) ||
      (toolProfile.executionProfile === TEXT_FUNCTION_TOOLS && this.submissionAttachments().length > 0)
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
    this.#autoFollowConversation = true;
    this.scheduleConversationFollow(elements);
    this.#running = true;
    this.updateCommandAvailability();
    setRunActionLabel(elements.run, toolProfile ? "Checking tools…" : "Sending…");
    renderNotice(
      elements.result,
      toolProfile ? `Checking tools for ${sequentialPreset.displayName}…` : `Sending with ${sequentialPreset.displayName}…`,
      "working",
    );
    clearNode(elements.resultFacts);
    const previousTurnCount = session.summary.turnCount;
    const submittedAttachments = this.submissionAttachments();
    let request: BoundedRequest | undefined;
    try {
      if (toolProfile) {
        // Catalog preparation and permission inspection precede the existing
        // acceptance deadline; neither phase creates a conversation turn.
        const checking = (this.#toolPreflight = this.request(TOOL_PREFLIGHT_DEADLINE_MS));
        this.updateCommandAvailability();
        try {
          const prepared = await this.#functionToolProfiles?.prepareForRun(checking.signal);
          if (this.#disposed) return;
          if (!prepared || checking.signal.aborted || !this.selectedProfileMatches(profile) ||
              JSON.stringify(prepared) !== JSON.stringify(toolSelection) ||
              this.#selectedSession?.summary.sessionId !== session.summary.sessionId ||
              this.#selectedSession.summary.activeTurnId !== null) {
            renderNotice(elements.result, "Your message has not been sent.", "warning");
            return;
          }
          toolSelection = prepared;
        } finally {
          checking.finish();
          if (this.#toolPreflight === checking) this.#toolPreflight = undefined;
          elements.cancelTurn.hidden = this.#selectedSession?.summary.activeTurnId == null;
          elements.cancelTurn.textContent = "Stop";
        }
        setRunActionLabel(elements.run, "Sending…");
        renderNotice(elements.result, `Sending with ${sequentialPreset.displayName}…`, "working");
      }
      request = this.request(toolProfile ? 45_000 : SESSION_COMMAND_DEADLINE_MS);
      let submission: AgentSessionTurnSubmissionOutcome;
      if (toolProfile && toolOperations && toolSelection) {
        submission = await toolOperations.submit({ ...toolSelection, sessionId: session.summary.sessionId, goalTextBlocks: [goal], attachments: submittedAttachments, attachmentEgressConfirmed: submittedAttachments.length > 0, signal: request.signal });
      } else {
        if (companion === undefined) throw new Error("Conversation Profile is unavailable.");
        submission = await operations.submitAgentSessionTurn({
        sessionId: session.summary.sessionId,
        presetId: companion.presetId,
        presetRevision: companion.revision,
        sequentialPresetId: sequentialPreset.presetId,
        sequentialPresetRevision: sequentialPreset.revision,
        modelId,
        goalTextBlocks: [goal],
        attachments: submittedAttachments,
        attachmentEgressConfirmed: submittedAttachments.length > 0,
        ...(runDefaults ? { runDefaults } : {}),
        signal: request.signal,
      });
      }
      if (this.#disposed) {
        return;
      }
      this.#selectedSession = sessionViewWithAcceptedTurn(session, submission.turn);
      if (toolProfile) this.#functionToolRun?.start(submission.turn.turnId);
      elements.goal.value = "";
      this.clearComposedAttachments();
      this.context.view.state = {
        schemaVersion: 1,
        sessionId: this.#sessionId,
      };
      this.syncDefaultArtifactContext(this.#selectedSession);
      this.renderSessionProjection(elements, this.#selectedSession);
      elements.sessionStatus.textContent = "Working…";
      this.notifySpatialChange();
      this.startSessionStream();
    } catch (error) {
      if (!this.#disposed) {
        if (error instanceof FunctionToolProfileToolsChangedError) {
          this.showProfileToolsChanged(profile, session.summary.sessionId);
        } else if (
          request !== undefined && (mutationAcceptanceWasConfirmed(error) ||
          mutationOutcomeMayBeUnknown(error))
        ) {
          this.#uncertainLock = true;
          this.#uncertainTurnCount = previousTurnCount;
          if (toolProfile !== undefined && toolOperations !== undefined) {
            this.#pendingFunctionToolSubmission = {
              operations: toolOperations, profile, sessionId: session.summary.sessionId, knownPending: false,
            };
          }
          this.#submissionAcceptanceConfirmed =
            mutationAcceptanceWasConfirmed(error);
          this.renderSubmissionReconciliationNotice();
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
      request?.finish();
      this.#running = false;
      if (this.#elements !== undefined) {
        setRunActionLabel(
          this.#elements.run,
          this.#uncertainLock ? "Locked pending reconciliation" : "Send",
        );
        this.updateCommandAvailability();
      }
    }
  }

  private async importFiles(files: readonly File[]): Promise<void> {
    const elements = this.#elements;
    const operations = this.#operations;
    if (this.#selectedProfile?.preset.family === FUNCTION_TOOL_FAMILY && this.#selectedProfile.preset.executionProfile === TEXT_FUNCTION_TOOLS) {
      if (elements) renderNotice(elements.result, "Choose a contextual tool Profile to attach files.", "warning");
      return;
    }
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
    const pendingBytes = this.#attachments.reduce(
      (total, artifact) => total + artifact.contentSizeBytes,
      0,
    );
    const selectedBytes = files.reduce((total, file) => total + file.size, 0);
    if (pendingBytes + selectedBytes > MAX_COMPOSED_ARTIFACT_BYTES) {
      setAttachmentStatus(
        elements,
        "Newly selected files may total at most 16 MiB for one composition. " +
          "No files from this selection were imported.",
      );
      return;
    }

    const previousAttachmentCount = this.submissionAttachmentCount();
    this.#importingArtifacts = true;
    elements.attachmentStatus.dataset.visible = "false";
    setLoadingIndicator(
      elements.attachmentLoading,
      files.length === 1 ? "Importing file…" : `Importing ${files.length} files…`,
      true,
    );
    this.updateCommandAvailability();
    let imported = 0;
    try {
      for (const [index, file] of files.entries()) {
        if (this.#disposed) {
          return;
        }
        setLoadingIndicator(
          elements.attachmentLoading,
          files.length === 1
            ? `Importing ${file.name || "unnamed file"}…`
            : `Importing ${index + 1} of ${files.length}: ${file.name || "unnamed file"}…`,
          true,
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
          if (
            !this.#attachments.some(
              (item) => item.versionId === artifact.versionId,
            )
          ) {
            this.#attachments.push(artifact);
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
          "It will be used in the next prompt unless you remove it.",
      );
    } finally {
      this.#importingArtifacts = false;
      setLoadingIndicator(
        elements.attachmentLoading,
        "Importing files…",
        false,
      );
      if (this.#selectedSession !== undefined) {
        this.syncDefaultArtifactContext(this.#selectedSession, false);
      }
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
    const previousAttachmentCount = this.submissionAttachmentCount();
    const removed = this.#attachments.find(
      (artifact) => artifact.artifactId === artifactId,
    );
    if (removed === undefined) {
      return;
    }
    this.#attachments = this.#attachments.filter(
      (artifact) => artifact.artifactId !== artifactId,
    );
    const previewUrl = this.#attachmentPreviewUrls.get(artifactId);
    if (previewUrl !== undefined) {
      revokeAttachmentPreviewUrl(previewUrl);
      this.#attachmentPreviewUrls.delete(artifactId);
    }
    if (this.#selectedSession !== undefined) {
      this.syncDefaultArtifactContext(this.#selectedSession, false);
    } else {
      renderAttachments(elements, this.#attachments, this.#attachmentPreviewUrls);
    }
    setAttachmentStatus(
      elements,
      "Removed before sending. The imported artifact remains in local Branespace storage.",
    );
    this.invalidateAuthorityForAttachmentProfileTransition(
      previousAttachmentCount,
    );
    this.updateCommandAvailability();
  }

  private clearComposedAttachments(): void {
    const elements = this.#elements;
    const previousAttachmentCount = this.submissionAttachmentCount();
    for (const previewUrl of this.#attachmentPreviewUrls.values()) {
      revokeAttachmentPreviewUrl(previewUrl);
    }
    this.#attachmentPreviewUrls.clear();
    this.#attachments = [];
    this.#excludedContextArtifactVersionIds.clear();
    if (elements !== undefined) {
      renderAttachments(elements, [], this.#attachmentPreviewUrls);
      elements.attachmentStatus.dataset.visible = "false";
      this.#defaultContextWarningVisible = false;
    }
    this.invalidateAuthorityForAttachmentProfileTransition(
      previousAttachmentCount,
    );
  }

  private invalidateAuthorityForAttachmentProfileTransition(
    previousAttachmentCount: number,
  ): void {
    const sequentialPreset = this.selectedSequentialPreset();
    if (sequentialPreset === undefined) return;
    const previousProfile = agentSessionExecutionProfile(
      sequentialPreset,
      previousAttachmentCount,
    );
    const currentProfile = agentSessionExecutionProfile(
      sequentialPreset,
      this.submissionAttachmentCount(),
    );
    if (previousProfile === currentProfile) {
      return;
    }
    this.#authoritySequence += 1;
    this.#authority = undefined;
    this.#authorityProfileRepairRequired = false;
    const elements = this.#elements;
    if (elements !== undefined) {
      renderAuthorityPending(
        elements,
        "Checking this composition’s exact authorization…",
      );
    }
    this.updateCommandAvailability();
    if (this.#selectedSession?.summary.activeTurnId != null) {
      // Composer cleanup changes the next turn's profile, not the accepted Run.
      // Inspect it once completed file context is available (or the Run fails).
      this.#authorityRefreshDeferred = true;
      return;
    }
    if (
      !this.#disposed &&
      this.#selectedProfile !== undefined &&
      this.#selectedModelId !== undefined &&
      profileSupportsSequentialRun(this.#selectedProfile)
    ) {
      void this.refreshAuthority();
    }
  }

  private currentAuthorityIsActive(): boolean {
    if (this.#selectedProfile?.preset.family === FUNCTION_TOOL_FAMILY) return this.#functionToolProfiles?.ready === true;
    const sequentialPreset = this.selectedSequentialPreset();
    if (sequentialPreset === undefined) return false;
    return authorityIsActiveForExecutionProfile(
      this.#authority,
      agentSessionExecutionProfile(
        sequentialPreset,
        this.submissionAttachmentCount(),
      ),
    );
  }

  private selectedSequentialPreset(): SequentialCompositionPreset | undefined {
    const profile = this.#selectedProfile;
    return profile !== undefined && profileSupportsSequentialRun(profile)
      ? profile.preset
      : undefined;
  }

  private selectedProfileMatches(expected: SelectableSequentialProfile): boolean {
    const current = this.#selectedProfile;
    return (
      current?.preset.presetId === expected.preset.presetId &&
      current.preset.revision === expected.preset.revision &&
      current.companion?.presetId === expected.companion?.presetId &&
      current.companion?.revision === expected.companion?.revision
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
    const presetSelected = this.#selectedProfile !== undefined;
    const modelSelected = this.#selectedModelId !== undefined;
    const authorityActive = this.currentAuthorityIsActive();
    const canPrepareTools = this.#functionToolProfiles?.canPrepareForRun === true;
    const authorityHasActiveGrant = authorityHasAnyActiveGrant(this.#authority);
    const functionProfile = this.#selectedProfile?.preset.family === FUNCTION_TOOL_FAMILY;
    if (functionProfile) elements.runDetails.hidden = !this.#functionToolProfiles?.requiresAttention;
    const sequentialReady = this.selectedSequentialPreset() !== undefined || (functionProfile && this.#operations?.functionTools !== undefined);
    const locked =
      this.#defaultsCheck !== undefined ||
      this.#running ||
      this.#profileLoading ||
      this.#authorityChanging ||
      this.#importingArtifacts ||
      this.#cancelling ||
      this.#uncertainLock;
    const sessionActive = this.#selectedSession?.summary.activeTurnId != null;
    elements.profile.disabled = locked || !authorityAvailable;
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
      locked || !authorityAvailable || !sessionsAvailable || !presetSelected || sessionActive;
    elements.attachments.disabled =
      locked ||
      (functionProfile && this.#selectedProfile?.preset.executionProfile === TEXT_FUNCTION_TOOLS) ||
      !authorityAvailable ||
      this.#attachments.length >= MAX_COMPOSED_ARTIFACTS;
    for (const remove of elements.attachmentList.querySelectorAll("button")) {
      remove.disabled = locked;
    }
    elements.cancelTurn.disabled =
      !this.#defaultsCheck && !this.#toolPreflight && (this.#cancelling ||
      this.#selectedSession?.summary.activeTurnState === null ||
      this.#selectedSession?.summary.activeTurnState === "cancellation_requested");
    if (this.#toolPreflight) {
      elements.cancelTurn.hidden = false;
      elements.cancelTurn.textContent = "Cancel tool check";
    } else if (this.#defaultsCheck) {
      elements.cancelTurn.hidden = false;
      elements.cancelTurn.textContent = "Cancel settings check";
    }
    elements.run.disabled =
      locked ||
      !authorityAvailable ||
      !sessionsAvailable ||
      !presetSelected ||
      !modelSelected ||
      !sequentialReady ||
      !(functionProfile ? canPrepareTools : authorityActive) ||
      (functionProfile && (
        (this.#selectedProfile?.preset.executionProfile === CONTEXTUAL_FUNCTION_TOOLS && this.submissionAttachments().length === 0) ||
        (this.#selectedProfile?.preset.executionProfile === TEXT_FUNCTION_TOOLS && this.submissionAttachments().length > 0)
      )) ||
      sessionActive ||
      elements.goal.value.trim().length === 0;
    setUiTooltip(elements.run, !authorityAvailable || !sessionsAvailable
      ? "Trusted Shell session unavailable"
      : !presetSelected
        ? "Choose a run profile"
        : !modelSelected
          ? "This profile’s saved model is unavailable. Choose another profile or edit it in Settings → Profiles."
        : !sequentialReady
          ? "No compatible autonomous run profile is currently available"
          : this.#authorityProfileRepairRequired
            ? "Review this run profile in System → Profiles"
            : !(functionProfile ? canPrepareTools : authorityActive)
              ? functionProfile ? "Review this profile’s tool permissions" : "Authorize this exact profile before sending"
              : functionProfile && this.#selectedProfile?.preset.executionProfile === CONTEXTUAL_FUNCTION_TOOLS && this.submissionAttachments().length === 0
                ? "This older file Profile needs an attachment. Edit and save it in Settings → Profiles to make files optional."
              : sessionActive
                ? "This conversation is already working"
                : elements.goal.value.trim().length === 0
                  ? "Enter a message"
                  : locked
                    ? "The composer is busy"
                    : "Send message");
  }

  private syncDefaultArtifactContext(
    view: AgentSessionView,
    invalidateAuthority = true,
  ): void {
    const elements = this.#elements;
    if (elements === undefined) return;

    const previousAttachmentCount = this.submissionAttachmentCount();
    const candidates = this.completedConversationArtifactCandidates(view);
    const pendingVersionIds = new Set(
      this.#attachments.map((artifact) => artifact.versionId),
    );
    const selectedContextVersionIds = new Set<string>();
    let selectedCount = this.#attachments.length;
    let selectedBytes = this.#attachments.reduce(
      (total, artifact) => total + artifact.contentSizeBytes,
      0,
    );

    const admit = (artifact: ImportedLocalArtifact): void => {
      if (
        pendingVersionIds.has(artifact.versionId) ||
        selectedContextVersionIds.has(artifact.versionId) ||
        this.#excludedContextArtifactVersionIds.has(artifact.versionId) ||
        selectedCount >= MAX_COMPOSED_ARTIFACTS ||
        selectedBytes + artifact.contentSizeBytes > MAX_COMPOSED_ARTIFACT_BYTES
      ) {
        return;
      }
      selectedContextVersionIds.add(artifact.versionId);
      selectedCount += 1;
      selectedBytes += artifact.contentSizeBytes;
    };

    for (const artifact of [...candidates].reverse()) admit(artifact);

    const automatic = candidates.filter((artifact) =>
      selectedContextVersionIds.has(artifact.versionId),
    );
    const changed =
      automatic.length !== this.#conversationContextAttachments.length ||
      automatic.some(
        (artifact, index) =>
          artifact.versionId !==
          this.#conversationContextAttachments[index]?.versionId,
      );
    this.#conversationContextAttachments = automatic;
    if (view.hasMore) {
      setAttachmentStatus(
        elements,
        "Conversation file context is incomplete: the bounded session read could not prove the newest eligible versions, so no prior conversation files will be sent. Newly selected unsent files may still be sent.",
      );
      this.#defaultContextWarningVisible = true;
    } else if (this.#defaultContextWarningVisible) {
      elements.attachmentStatus.dataset.visible = "false";
      this.#defaultContextWarningVisible = false;
    }
    if (changed && invalidateAuthority) {
      this.invalidateAuthorityForAttachmentProfileTransition(previousAttachmentCount);
    }
  }

  private completedConversationArtifactCandidates(
    view: AgentSessionView,
  ): readonly ImportedLocalArtifact[] {
    if (view.summary.archived || view.hasMore) return [];
    const seenVersionIds = new Set<string>();
    const candidates: ImportedLocalArtifact[] = [];
    for (const turn of view.turns) {
      if (turn.state !== "completed") continue;
      for (const artifact of [...turn.attachments, ...turn.outputArtifacts]) {
        if (seenVersionIds.has(artifact.versionId)) continue;
        seenVersionIds.add(artifact.versionId);
        candidates.push({
          artifactId: artifact.artifactId,
          versionId: artifact.versionId,
          contentObjectId: artifact.contentObjectId,
          contentSizeBytes: artifact.contentSizeBytes,
          displayName: artifact.displayName,
          mediaType: artifact.mediaType,
        });
      }
    }
    return candidates;
  }

  private submissionAttachments(): readonly ImportedLocalArtifact[] {
    const seenVersionIds = new Set<string>();
    return [...this.#attachments, ...this.#conversationContextAttachments].filter(
      (artifact) => {
        if (seenVersionIds.has(artifact.versionId)) return false;
        seenVersionIds.add(artifact.versionId);
        return true;
      },
    );
  }

  private submissionAttachmentCount(): number {
    return this.submissionAttachments().length;
  }

  private includedArtifactVersionIds(): ReadonlySet<string> {
    return new Set(
      this.submissionAttachments().map((artifact) => artifact.versionId),
    );
  }

  private eligibleArtifactVersionIds(view: AgentSessionView): ReadonlySet<string> {
    return new Set(
      this.completedConversationArtifactCandidates(view).map(
        (artifact) => artifact.versionId,
      ),
    );
  }

  private async resolveMessagePresentation(
    query: SpatialSemanticMediaQuery,
  ): Promise<SpatialSemanticMessagePresentation> {
    const byteBudget = boundedSpatialMediaByteBudget(query.maxContentBytes);
    const itemBudget = boundedSpatialMediaItemBudget(query.maxItems);
    validateSpatialMediaTarget(query.target);
    if (
      query.sourceWatermark !== undefined &&
      (!Number.isSafeInteger(query.sourceWatermark) ||
        query.sourceWatermark < 0)
    ) {
      throw new TypeError("Spatial media watermark is invalid.");
    }
    if (
      query.sourceRevision !== undefined &&
      (!Number.isSafeInteger(query.sourceRevision) ||
        query.sourceRevision <= 0)
    ) {
      throw new TypeError("Spatial media source revision is invalid.");
    }
    throwIfAborted(query.signal);

    const target = query.target;
    const currentTarget = target.sessionId === this.#sessionId;
    if (
      (currentTarget && query.sourceWatermark !== undefined) ||
      (!currentTarget && query.sourceRevision !== undefined)
    ) {
      throw new TypeError("Spatial media freshness fence is invalid.");
    }
    let turn: AgentSessionTurn | undefined;
    let relatedProjection: SpatialSemanticNeighborhood | undefined;
    let relatedNode: SpatialSemanticNeighborhoodNode | undefined;
    if (currentTarget) {
      if (query.sourceRevision === undefined) {
        return emptySpatialMessagePresentation();
      }
      const projectedTurn = this.currentMediaTurn(target, query.sourceRevision);
      if (projectedTurn === undefined) return emptySpatialMessagePresentation();
      if (
        projectedTurn.submittedMessageId === target.messageBraneId &&
        !this.sessionProjectionProvesFirstAppearance(projectedTurn)
      ) {
        return emptySpatialMessagePresentation();
      }
      const projectedArtifacts = messageArtifactsForTarget(
        projectedTurn,
        target,
        undefined,
      );
      if (projectedArtifacts === undefined) {
        return emptySpatialMessagePresentation();
      }
      const firstAppearance = this.firstAppearanceArtifacts(
        projectedTurn,
        projectedArtifacts,
      );
      if (firstAppearance.length === 0) {
        return emptySpatialMessagePresentation();
      }
      const readTurn = this.#operations?.getAgentSessionTurn;
      if (typeof readTurn !== "function") {
        throw new TypeError("Exact conversation message delivery is unavailable.");
      }
      turn = await this.withSpatialMediaRequest(
        QUERY_DEADLINE_MS,
        query.signal,
        (signal) =>
          readTurn({
            sessionId: target.sessionId,
            turnId: target.turnId,
            signal,
          }),
      );
      if (
        turn.revision !== query.sourceRevision ||
        !this.currentMediaEvidenceIsCurrent(target, query.sourceRevision)
      ) {
        return emptySpatialMessagePresentation();
      }
    } else {
      const evidence = this.relatedMediaEvidence(
        target,
        query.sourceWatermark,
      );
      if (evidence === undefined) return emptySpatialMessagePresentation();
      relatedProjection = evidence.projection;
      relatedNode = evidence.node;
      if (relatedNode.role === "user") {
        // Exact cross-session turn reads retain inherited context selectors
        // but do not prove which earlier message introduced them. Never
        // decorate a later related user message with uncertain-origin media.
        return emptySpatialMessagePresentation();
      }
      const readTurn = this.#operations?.getAgentSessionTurn;
      if (typeof readTurn !== "function") {
        throw new TypeError("Exact conversation message delivery is unavailable.");
      }
      turn = await this.withSpatialMediaRequest(
        QUERY_DEADLINE_MS,
        query.signal,
        (signal) =>
          readTurn({
            sessionId: target.sessionId,
            turnId: target.turnId,
            signal,
          }),
      );
      if (
        !this.relatedMediaEvidenceIsCurrent(
          target,
          query.sourceWatermark,
          relatedProjection,
          relatedNode,
        ) ||
        turn.state !== "completed"
      ) {
        return emptySpatialMessagePresentation();
      }
    }

    if (
      turn === undefined ||
      turn.sessionId !== target.sessionId ||
      turn.turnId !== target.turnId
    ) {
      return emptySpatialMessagePresentation();
    }
    const role = relatedNode?.role;
    let artifacts = messageArtifactsForTarget(turn, target, role);
    if (artifacts === undefined) return emptySpatialMessagePresentation();
    if (currentTarget) {
      artifacts = this.firstAppearanceArtifacts(turn, artifacts);
    }
    const candidates = boundedSpatialMediaCandidates(
      artifacts,
      byteBudget,
      itemBudget,
    );
    const files = boundedSpatialFilePreviews(artifacts, candidates);
    if (candidates.length === 0) return { files, media: [] };

    const media: SpatialSemanticMedia[] = [];
    for (const artifact of candidates) {
      throwIfAborted(query.signal);
      if (
        !this.currentMediaEvidenceIsCurrent(target, query.sourceRevision) ||
        (relatedProjection !== undefined &&
          relatedNode !== undefined &&
          !this.relatedMediaEvidenceIsCurrent(
            target,
            query.sourceWatermark,
            relatedProjection,
            relatedNode,
          ))
      ) {
        return emptySpatialMessagePresentation();
      }
      const content = await this.readExactSpatialMediaContent(
        target.sessionId,
        target.turnId,
        artifact,
        query.signal,
      );
      if (
        content.size !== artifact.contentSizeBytes ||
        content.type !== artifact.mediaType
      ) {
        throw new TypeError(
          "Spatial media content does not match its exact durable selector.",
        );
      }
      if (
        !this.currentMediaEvidenceIsCurrent(target, query.sourceRevision) ||
        (relatedProjection !== undefined &&
          relatedNode !== undefined &&
          !this.relatedMediaEvidenceIsCurrent(
            target,
            query.sourceWatermark,
            relatedProjection,
            relatedNode,
          ))
      ) {
        return emptySpatialMessagePresentation();
      }
      media.push({
        versionId: artifact.versionId,
        displayName: artifact.displayName,
        mediaType: artifact.mediaType,
        contentSizeBytes: artifact.contentSizeBytes,
        content,
      });
    }
    return { files, media };
  }

  private currentMediaTurn(
    target: SpatialSemanticNavigationTarget,
    sourceRevision: number,
  ): AgentSessionTurn | undefined {
    const selected = this.#selectedSession;
    if (selected?.summary.sessionId !== target.sessionId) return undefined;
    return selected.turns.find(
      (candidate) =>
        candidate.turnId === target.turnId &&
        candidate.revision === sourceRevision &&
        (candidate.submittedMessageId === target.messageBraneId ||
          candidate.outputMessageId === target.messageBraneId),
    );
  }

  private currentMediaEvidenceIsCurrent(
    target: SpatialSemanticNavigationTarget,
    sourceRevision: number | undefined,
  ): boolean {
    return (
      target.sessionId !== this.#sessionId ||
      (sourceRevision !== undefined &&
        this.currentMediaTurn(target, sourceRevision) !== undefined)
    );
  }

  private firstAppearanceArtifacts(
    turn: AgentSessionTurn,
    artifacts: readonly ImportedLocalArtifact[],
  ): readonly ImportedLocalArtifact[] {
    const earlierVersionIds = new Set<string>();
    for (const candidate of this.#selectedSession?.turns ?? []) {
      if (
        candidate.turnId === turn.turnId ||
        candidate.acceptedEventSequence >= turn.acceptedEventSequence
      ) {
        continue;
      }
      for (const artifact of [
        ...candidate.attachments,
        ...candidate.outputArtifacts,
      ]) {
        earlierVersionIds.add(artifact.versionId);
      }
    }
    return artifacts.filter(
      (artifact) => !earlierVersionIds.has(artifact.versionId),
    );
  }

  private sessionProjectionProvesFirstAppearance(
    turn: AgentSessionTurn,
  ): boolean {
    const selected = this.#selectedSession;
    return (
      selected !== undefined &&
      selected.summary.sessionId === turn.sessionId &&
      !selected.hasMore &&
      selected.turns.length === selected.summary.turnCount &&
      selected.turns.some(
        (candidate) =>
          candidate.turnId === turn.turnId &&
          candidate.revision === turn.revision,
      )
    );
  }

  private relatedMediaEvidence(
    target: SpatialSemanticNavigationTarget,
    sourceWatermark: number | undefined,
  ):
    | {
        readonly projection: SpatialSemanticNeighborhood;
        readonly node: SpatialSemanticNeighborhoodNode;
      }
    | undefined {
    const projection = this.#spatialNeighborhood;
    if (
      sourceWatermark === undefined ||
      projection === null ||
      this.#spatialNeighborhoodFreshness !== "current" ||
      projection.sourceWatermark !== sourceWatermark ||
      projection.focusSessionId !== this.#sessionId
    ) {
      return undefined;
    }
    const matches = projection.nodes.filter(
      (node) =>
        !node.isFocus &&
        node.sessionId === target.sessionId &&
        node.turnId === target.turnId &&
        node.braneId === target.messageBraneId,
    );
    if (matches.length !== 1) return undefined;
    return { projection, node: matches[0]! };
  }

  private relatedMediaEvidenceIsCurrent(
    target: SpatialSemanticNavigationTarget,
    sourceWatermark: number | undefined,
    projection: SpatialSemanticNeighborhood,
    node: SpatialSemanticNeighborhoodNode,
  ): boolean {
    const current = this.relatedMediaEvidence(target, sourceWatermark);
    return current?.projection === projection && current.node === node;
  }

  private async readExactSpatialMediaContent(
    sessionId: string,
    turnId: string,
    artifact: ImportedLocalArtifact,
    signal: AbortSignal | undefined,
  ): Promise<Blob> {
    const readContent = this.#operations?.getAgentSessionArtifactContent;
    if (typeof readContent !== "function") {
      throw new TypeError("Conversation artifact delivery is unavailable.");
    }
    return this.withSpatialMediaRequest(
      ARTIFACT_CONTENT_DEADLINE_MS,
      signal,
      (requestSignal) =>
        readContent({
          sessionId,
          turnId,
          artifact,
          signal: requestSignal,
        }),
    );
  }

  private async withSpatialMediaRequest<T>(
    deadlineMs: number,
    signal: AbortSignal | undefined,
    operation: (requestSignal: AbortSignal) => Promise<T>,
  ): Promise<T> {
    throwIfAborted(signal);
    const request = this.request(deadlineMs);
    const abort = () => request.abort();
    signal?.addEventListener("abort", abort, { once: true });
    try {
      const value = await operation(request.signal);
      throwIfAborted(request.signal);
      throwIfAborted(signal);
      return value;
    } finally {
      signal?.removeEventListener("abort", abort);
      request.finish();
    }
  }

  private spatialSurface(elements: WorkspaceElements): AgenticSpatialSurfaceV3 {
    return {
      apiVersion: 3,
      viewId: this.context.view.id,
      readerRoot: elements.reader,
      composerRoot: elements.composer,
      getItems: (requiredSourceBraneIds) =>
        collectSpatialItems(
          elements,
          this.#sessionId,
          requiredSourceBraneIds,
        ),
      getSemanticNeighborhood: () => this.#spatialNeighborhood,
      getSemanticNeighborhoodFreshness: () =>
        this.#spatialNeighborhoodFreshness,
      getSemanticNeighborhoodProblem: () => this.#spatialNeighborhoodProblem,
      refreshSemanticNeighborhood: () => this.invalidateSpatialNeighborhood(),
      getSemanticFocus: () => {
        const selected = this.#selectedSession;
        if (selected === undefined || selected.turns.length === 0) return undefined;
        const latestCompletedTurn = [...selected.turns]
          .reverse()
          .find((candidate) => candidate.state === "completed");
        return {
          sessionId: selected.summary.sessionId,
          sourceTitle: selected.summary.title,
          ...(latestCompletedTurn === undefined
            ? {}
            : {
                conversationRevision:
                  latestCompletedTurn.latestEventSequence,
              }),
        };
      },
      loadMoreSemanticNeighborhood: () =>
        this.loadMoreSpatialNeighborhood(),
      resolveMessagePresentation: (query) =>
        this.resolveMessagePresentation(query),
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

function discardSpatialContinuation(
  projection: SpatialSemanticNeighborhood | null,
): SpatialSemanticNeighborhood | null {
  if (
    projection?.schemaId !== SPATIAL_SEMANTIC_NEIGHBORHOOD_V2_SCHEMA_ID ||
    projection.nextCursor === null
  ) {
    return projection;
  }
  return { ...projection, nextCursor: null };
}

function mergeSpatialNeighborhoodPages(
  current: SpatialSemanticNeighborhoodV2,
  incoming: SpatialSemanticNeighborhood,
): SpatialSemanticNeighborhoodV2 {
  if (
    incoming.schemaId !== SPATIAL_SEMANTIC_NEIGHBORHOOD_V2_SCHEMA_ID ||
    current.nextCursor === null ||
    incoming.state !== "ready" ||
    current.state !== "ready" ||
    incoming.focusSessionId !== current.focusSessionId ||
    incoming.focusTurnId !== current.focusTurnId ||
    incoming.conversationWatermark !== current.conversationWatermark ||
    incoming.sourceWatermark !== current.sourceWatermark ||
    incoming.providerId !== current.providerId ||
    incoming.providerPluginId !== current.providerPluginId ||
    incoming.providerCapabilityName !== current.providerCapabilityName ||
    incoming.candidateSnapshotTruncated !==
      current.candidateSnapshotTruncated ||
    incoming.edges.length === 0 ||
    current.edges.length === 0 ||
    incoming.edges[0]?.rank !== current.edges.at(-1)!.rank + 1 ||
    current.edges.length + incoming.edges.length > 256 ||
    (incoming.nextCursor !== null && incoming.nextCursor === current.nextCursor)
  ) {
    throw new TypeError("Spatial continuation page is inconsistent.");
  }

  const nodeById = new Map(
    current.nodes.map((node) => [node.braneId, node] as const),
  );
  const nodes = [...current.nodes];
  for (const node of incoming.nodes) {
    const retained = nodeById.get(node.braneId);
    if (retained !== undefined) {
      if (!sameSpatialNode(retained, node)) {
        throw new TypeError("Spatial continuation node identity drifted.");
      }
      continue;
    }
    nodeById.set(node.braneId, node);
    nodes.push(node);
  }

  const targetIds = new Set(current.edges.map((edge) => edge.targetBraneId));
  for (const edge of incoming.edges) {
    if (targetIds.has(edge.targetBraneId)) {
      throw new TypeError("Spatial continuation target is duplicated.");
    }
    targetIds.add(edge.targetBraneId);
  }

  return {
    ...current,
    nextCursor: incoming.nextCursor,
    nodes,
    edges: [...current.edges, ...incoming.edges],
  };
}

function sameSpatialNode(
  left: SpatialSemanticNeighborhoodNode,
  right: SpatialSemanticNeighborhoodNode,
): boolean {
  return (
    left.braneId === right.braneId &&
    left.sessionId === right.sessionId &&
    left.turnId === right.turnId &&
    left.role === right.role &&
    left.title === right.title &&
    left.summary === right.summary &&
    left.createdAt === right.createdAt &&
    left.sourceEventSequence === right.sourceEventSequence &&
    left.isFocus === right.isFocus
  );
}

function boundedSpatialMediaByteBudget(requested: number): number {
  if (!Number.isSafeInteger(requested) || requested < 0) {
    throw new TypeError("Spatial media byte budget is invalid.");
  }
  return Math.min(requested, MAX_SPATIAL_MESSAGE_MEDIA_BYTES);
}

function boundedSpatialMediaItemBudget(requested: number | undefined): number {
  if (requested === undefined) return MAX_SPATIAL_MESSAGE_MEDIA_ITEMS;
  if (!Number.isSafeInteger(requested) || requested < 0) {
    throw new TypeError("Spatial media item budget is invalid.");
  }
  return Math.min(requested, MAX_SPATIAL_MESSAGE_MEDIA_ITEMS);
}

function emptySpatialMessagePresentation(): SpatialSemanticMessagePresentation {
  return { files: [], media: [] };
}

function boundedSpatialFilePreviews(
  artifacts: readonly ImportedLocalArtifact[],
  prioritized: readonly ImportedLocalArtifact[] = [],
): readonly SpatialSemanticFilePreview[] {
  const seenVersionIds = new Set<string>();
  const files: SpatialSemanticFilePreview[] = [];
  // Preserve every already-admitted raster identity before filling the
  // descriptor cap in canonical artifact order. Otherwise a valid seventh
  // image behind six ordinary files would invalidate the combined response or
  // regress the thumbnail that the prior media-only seam could display.
  for (const artifact of [...prioritized, ...artifacts]) {
    if (seenVersionIds.has(artifact.versionId)) continue;
    seenVersionIds.add(artifact.versionId);
    files.push({
      versionId: artifact.versionId,
      displayName: artifact.displayName,
      mediaType: artifact.mediaType,
    });
    if (files.length === MAX_SPATIAL_MESSAGE_FILE_ITEMS) break;
  }
  return files;
}

function validateSpatialMediaTarget(
  target: SpatialSemanticNavigationTarget,
): void {
  if (
    target === null ||
    typeof target !== "object" ||
    !validSpatialMediaIdentity(target.sessionId) ||
    !validSpatialMediaIdentity(target.turnId) ||
    !validSpatialMediaIdentity(target.messageBraneId)
  ) {
    throw new TypeError("Spatial media target is invalid.");
  }
}

function validSpatialMediaIdentity(value: unknown): value is string {
  return (
    typeof value === "string" &&
    value.length > 0 &&
    value.length <= 255 &&
    !value.includes("\0")
  );
}

function supportsSpatialSafeRasterMedia(mediaType: string): boolean {
  return (
    mediaType === mediaType.trim() &&
    mediaType === mediaType.toLocaleLowerCase() &&
    !mediaType.includes(";") &&
    SPATIAL_SAFE_RASTER_MEDIA_TYPES.has(mediaType)
  );
}

function throwIfAborted(signal: AbortSignal | undefined): void {
  if (signal?.aborted !== true) return;
  if (signal.reason !== undefined) throw signal.reason;
  throw new DOMException("Spatial media read was aborted.", "AbortError");
}

function messageArtifactsForTarget(
  turn: AgentSessionTurn,
  target: SpatialSemanticNavigationTarget,
  requiredRole: SpatialSemanticNeighborhoodNode["role"] | undefined,
): readonly ImportedLocalArtifact[] | undefined {
  const userMatches = turn.submittedMessageId === target.messageBraneId;
  const assistantMatches = turn.outputMessageId === target.messageBraneId;
  if (requiredRole === "user") {
    return userMatches ? turn.attachments : undefined;
  }
  if (requiredRole === "assistant") {
    return assistantMatches
      ? turn.outputArtifacts.filter(
          (artifact) =>
            artifact.sessionId === target.sessionId &&
            artifact.turnId === target.turnId,
        )
      : undefined;
  }
  if (requiredRole === "neutral" || userMatches === assistantMatches) {
    return undefined;
  }
  return userMatches
    ? turn.attachments
    : turn.outputArtifacts.filter(
        (artifact) =>
          artifact.sessionId === target.sessionId &&
          artifact.turnId === target.turnId,
      );
}

function boundedSpatialMediaCandidates(
  artifacts: readonly ImportedLocalArtifact[],
  maxContentBytes: number,
  maxItems: number,
): readonly ImportedLocalArtifact[] {
  const candidates: ImportedLocalArtifact[] = [];
  const seenVersionIds = new Set<string>();
  let acceptedBytes = 0;
  for (const artifact of artifacts) {
    if (candidates.length >= maxItems) break;
    if (
      seenVersionIds.has(artifact.versionId) ||
      !supportsSpatialSafeRasterMedia(artifact.mediaType) ||
      !Number.isSafeInteger(artifact.contentSizeBytes) ||
      artifact.contentSizeBytes <= 0 ||
      artifact.contentSizeBytes > MAX_SPATIAL_MESSAGE_MEDIA_ITEM_BYTES ||
      acceptedBytes + artifact.contentSizeBytes > maxContentBytes
    ) {
      continue;
    }
    seenVersionIds.add(artifact.versionId);
    candidates.push(artifact);
    acceptedBytes += artifact.contentSizeBytes;
  }
  return candidates;
}

const RETAINED_SEQUENTIAL_PROFILE_REASON =
  "This historical autonomous profile can be inspected, but it must be edited and saved in System → Profiles before it can start a new conversation turn.";
const MISSING_CONVERSATION_AUTHORITY_COMPANION_REASON =
  "This autonomous profile has no unambiguous conversation-authority Agent companion in the current quick-profile family.";

function profileSupportsSequentialRun(
  profile: SelectableSequentialProfile,
): profile is SelectableSequentialProfile & { readonly preset: SequentialCompositionPreset; readonly companion: ModelOnlyCompositionPreset } {
  return (
    profile.preset.family ===
      "agent.run.composition_preset.sequential_trusted_host.v5" &&
    profile.companion !== undefined &&
    profile.availability === "available"
  );
}

function selectableSequentialProfiles(
  companionCatalog: ModelOnlyCompositionPresetCatalog,
  sequentialCatalog: SequentialCompositionPresetList,
): readonly SelectableSequentialProfile[] {
  return sequentialCatalog.presets.map((preset) => {
    const companion = resolveConversationAuthorityCompanion(
      companionCatalog,
      preset,
    );
    if (
      preset.family !==
      "agent.run.composition_preset.sequential_trusted_host.v5"
    ) {
      return {
        preset,
        companion,
        availability: "unavailable",
        availabilityReason: RETAINED_SEQUENTIAL_PROFILE_REASON,
      };
    }
    if (preset.availability !== "available") {
      return {
        preset,
        companion,
        availability: preset.availability,
        availabilityReason:
          preset.availabilityReason ??
          "This saved autonomous profile is currently unavailable.",
      };
    }
    if (companion === undefined) {
      return {
        preset,
        companion,
        availability: "unavailable",
        availabilityReason: MISSING_CONVERSATION_AUTHORITY_COMPANION_REASON,
      };
    }
    return {
      preset,
      companion,
      availability: "available",
      availabilityReason: null,
    };
  });
}

function resolveConversationAuthorityCompanion(
  catalog: ModelOnlyCompositionPresetCatalog,
  sequentialPreset: SequentialCompositionPreset,
): ModelOnlyCompositionPreset | undefined {
  const sameAgentPlugin = catalog.presets.filter(
    (candidate) =>
      candidate.agentProviderPluginId ===
      sequentialPreset.agentProviderPluginId,
  );
  const exactProviderAndModel = sameAgentPlugin.filter(
    (candidate) =>
      candidate.modelProviderId === sequentialPreset.modelProviderId &&
      candidate.modelProviderPluginId ===
        sequentialPreset.modelProviderPluginId &&
      candidate.modelId === sequentialPreset.modelId,
  );
  const exactDefault = exactProviderAndModel.find(
    (candidate) => candidate.presetId === catalog.defaultPresetId,
  );
  if (exactDefault !== undefined) return exactDefault;
  const exactCompanion = companionWithOneAgentProviderIdentity(
    exactProviderAndModel,
  );
  if (exactCompanion !== undefined) return exactCompanion;

  const familyDefault = sameAgentPlugin.find(
    (candidate) => candidate.presetId === catalog.defaultPresetId,
  );
  if (familyDefault !== undefined) return familyDefault;
  return companionWithOneAgentProviderIdentity(sameAgentPlugin);
}

function companionWithOneAgentProviderIdentity(
  candidates: readonly ModelOnlyCompositionPreset[],
): ModelOnlyCompositionPreset | undefined {
  if (candidates.length === 0) return undefined;
  if (
    new Set(candidates.map((candidate) => candidate.agentProviderId)).size !== 1
  ) {
    return undefined;
  }
  return [...candidates].sort((left, right) => {
    if (left.presetId < right.presetId) return -1;
    if (left.presetId > right.presetId) return 1;
    return 0;
  })[0];
}

function renderPresetCatalog(
  elements: WorkspaceElements,
  profiles: readonly SelectableSequentialProfile[],
  defaultPresetId: string | null,
  selectedPresetId: string | null,
): void {
  clearNode(elements.profile);
  elements.profile.append(option("", "Choose a saved run profile"));
  for (const profile of profiles) {
    const preset = profile.preset;
    const suffix = [
      preset.presetId === defaultPresetId ? "Default" : null,
      profile.availability === "available"
        ? null
        : preset.family === FUNCTION_TOOL_FAMILY && profile.availability === "indeterminate"
          ? null
          : "Unavailable",
    ]
      .filter((value): value is string => value !== null)
      .join(" · ");
    const label = `${preset.displayName} · ${preset.modelId}`;
    elements.profile.append(
      option(preset.presetId, suffix ? `${label} · ${suffix}` : label),
    );
  }
  elements.profile.value =
    selectedPresetId !== null &&
    profiles.some((profile) => profile.preset.presetId === selectedPresetId)
      ? selectedPresetId
      : "";
}

function renderComputerOperationApproval(
  elements: WorkspaceElements,
  operation: AgentSessionComputerOperationApproval,
  presentationChanged: boolean,
  focus: boolean,
): void {
  if (presentationChanged) {
    elements.operationApprovalHeading.textContent =
      COMPUTER_OPERATION_APPROVAL_TITLE;
    elements.operationApprovalCopy.textContent =
      COMPUTER_OPERATION_APPROVAL_COPY;
    elements.operationApprovalFacts.hidden = false;
    elements.operationApprovalActions.hidden = false;
    elements.operationApprovalCommand.textContent = [
      operation.executable,
      ...operation.arguments,
    ]
      .map((value) => JSON.stringify(value))
      .join(" ");
    elements.operationApprovalCwd.textContent = operation.cwd;
    elements.operationApprovalResource.textContent = operation.resourceReference;
    elements.operationApprovalFingerprint.textContent = operation.fingerprint;
    const expiry = new Date(operation.expiresAt);
    elements.operationApprovalExpiry.textContent = Number.isNaN(expiry.getTime())
      ? operation.expiresAt
      : expiry.toLocaleString();
    elements.operationApproval.dataset.approvalId = operation.approvalId;
  }
  setComputerOperationApprovalStatus(elements, "Waiting for your decision.");
  if (elements.approveOperation.disabled) elements.approveOperation.disabled = false;
  if (elements.denyOperation.disabled) elements.denyOperation.disabled = false;
  if (elements.operationApproval.hidden) elements.operationApproval.hidden = false;
  if (focus) {
    elements.operationApproval.focus({ preventScroll: true });
  }
}

function renderComputerOperationApprovalIssue(
  elements: WorkspaceElements,
  issue: ComputerOperationApprovalIssue,
  presentationChanged: boolean,
  focus: boolean,
): void {
  if (presentationChanged) {
    const outcomeUnknown = issue === "outcome_unknown";
    elements.operationApprovalHeading.textContent = outcomeUnknown
      ? "Computer-operation approval state unknown"
      : "Computer-operation approval unavailable";
    elements.operationApprovalCopy.textContent = outcomeUnknown
      ? "Core cannot currently prove the approval state. Branespace will not submit or repeat a decision automatically while it checks again."
      : "The agent may be waiting for an exact approval, but the Web Shell cannot currently present its controls. No decision was submitted; Branespace will keep checking.";
    elements.operationApprovalFacts.hidden = true;
    elements.operationApprovalActions.hidden = true;
    elements.approveOperation.disabled = true;
    elements.denyOperation.disabled = true;
    delete elements.operationApproval.dataset.approvalId;
  }
  setComputerOperationApprovalStatus(
    elements,
    "Keep this view open. The approval controls will appear here if Core can safely recover them.",
  );
  if (elements.operationApproval.hidden) elements.operationApproval.hidden = false;
  if (focus) {
    elements.operationApproval.focus({ preventScroll: true });
  }
}

function setComputerOperationApprovalStatus(
  elements: WorkspaceElements,
  status: string,
): void {
  if (elements.operationApprovalStatus.textContent !== status) {
    elements.operationApprovalStatus.textContent = status;
  }
}

function sameComputerOperationApprovalPresentation(
  current: AgentSessionComputerOperationApproval | undefined,
  next: AgentSessionComputerOperationApproval,
): boolean {
  return (
    current !== undefined &&
    current.approvalId === next.approvalId &&
    current.executable === next.executable &&
    current.cwd === next.cwd &&
    current.resourceReference === next.resourceReference &&
    current.principalClass === next.principalClass &&
    current.fingerprint === next.fingerprint &&
    current.expiresAt === next.expiresAt &&
    current.arguments.length === next.arguments.length &&
    current.arguments.every((argument, index) => argument === next.arguments[index])
  );
}

function hideComputerOperationApproval(elements: WorkspaceElements): void {
  const approvalOwnsFocus = elements.operationApproval.contains(
    document.activeElement,
  );
  elements.operationApproval.hidden = true;
  delete elements.operationApproval.dataset.approvalId;
  if (
    approvalOwnsFocus &&
    !elements.reader.hidden &&
    !elements.reader.inert &&
    elements.root.getAttribute("aria-hidden") !== "true"
  ) {
    elements.history.focus({ preventScroll: true });
  }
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
    return fenceTerminalActiveTurn(incoming);
  }
  const turns = new Map(current.turns.map((turn) => [turn.turnId, turn]));
  for (const turn of incoming.turns) {
    const previous = turns.get(turn.turnId);
    if (previous === undefined || (turn.revision >= previous.revision &&
        turn.latestEventSequence >= previous.latestEventSequence)) {
      turns.set(turn.turnId, turn);
    }
  }
  const mergedTurns = [...turns.values()].sort(
    (left, right) =>
      left.acceptedEventSequence - right.acceptedEventSequence ||
      left.turnId.localeCompare(right.turnId),
  );
  const summary = incoming.summary.turnCount < current.summary.turnCount
    ? current.summary : incoming.summary;
  const complete = mergedTurns.length >= summary.turnCount;
  return fenceTerminalActiveTurn({
    summary,
    turns: mergedTurns,
    hasMore: complete ? false : current.hasMore || incoming.hasMore,
    nextCursor: complete
      ? null
      : (incoming.nextCursor ?? current.nextCursor),
  });
}

function fenceTerminalActiveTurn(view: AgentSessionView): AgentSessionView {
  const activeTurnId = view.summary.activeTurnId;
  if (activeTurnId === null) return view;
  const activeTurn = view.turns.find((turn) => turn.turnId === activeTurnId);
  if (activeTurn === undefined || (
    !isTerminalSessionTurn(activeTurn) && activeTurn.state !== "cancellation_requested"
  )) return view;
  // Summary and turn pages can straddle cancellation or terminalization. Only
  // the exact summary-referenced turn disproves an older active state; an
  // absent turn remains uncertain and keeps the ordinary reconciliation path.
  return {
    ...view,
    summary: {
      ...view.summary,
      activeTurnId: activeTurn.state === "cancellation_requested" ? activeTurnId : null,
      activeTurnState: activeTurn.state === "cancellation_requested" ? "cancellation_requested" : null,
    },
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

async function writeClipboardText(
  value: string,
  fallbackMount: HTMLElement = document.body,
): Promise<void> {
  if (navigator.clipboard?.writeText !== undefined) {
    await navigator.clipboard.writeText(value);
    return;
  }
  const activeElement =
    document.activeElement instanceof HTMLElement
      ? document.activeElement
      : undefined;
  const field = document.createElement("textarea");
  field.value = value;
  field.readOnly = true;
  field.style.position = "fixed";
  field.style.opacity = "0";
  fallbackMount.append(field);
  field.select();
  try {
    if (!document.execCommand("copy")) {
      throw new TypeError("Clipboard access is unavailable.");
    }
  } finally {
    field.remove();
    if (activeElement?.isConnected) {
      activeElement.focus({ preventScroll: true });
    }
  }
}

function createArtifactContentUrl(content: Blob): string {
  if (typeof URL.createObjectURL !== "function") {
    throw new TypeError("Browser image preview is unavailable.");
  }
  return URL.createObjectURL(content);
}

function hydrateArtifactPreview(preview: HTMLButtonElement, url: string): void {
  const image = preview.querySelector<HTMLImageElement>(
    ".agentic-artifact-preview__image",
  );
  const fallback = preview.querySelector<HTMLElement>(
    ".agentic-artifact-preview__file-type",
  );
  if (image === null || fallback === null) return;
  image.src = url;
  image.hidden = false;
  fallback.hidden = true;
  preview.dataset.previewState = "ready";
}

function markArtifactPreviewUnavailable(preview: HTMLButtonElement): void {
  const image = preview.querySelector<HTMLImageElement>(
    ".agentic-artifact-preview__image",
  );
  const fallback = preview.querySelector<HTMLElement>(
    ".agentic-artifact-preview__file-type",
  );
  image?.removeAttribute("src");
  if (image !== null) image.hidden = true;
  if (fallback !== null) fallback.hidden = false;
  preview.dataset.previewState = "unavailable";
}

function openDialog(dialog: HTMLDialogElement): void {
  if (dialog.open) return;
  if (typeof dialog.showModal === "function") {
    dialog.showModal();
  } else {
    dialog.setAttribute("open", "");
  }
}

function printArtifactContent(content: Blob, printWindow: Window): void {
  if (content.type !== "application/pdf") {
    throw new TypeError("Only generated PDF files can be printed.");
  }
  const url = URL.createObjectURL(content);
  let handedOff = false;
  try {
    printWindow.addEventListener(
      "load",
      () => {
        printWindow.focus();
        printWindow.print();
      },
      { once: true },
    );
    printWindow.location.replace(url);
    window.setTimeout(() => URL.revokeObjectURL(url), 60_000);
    handedOff = true;
  } finally {
    if (!handedOff) URL.revokeObjectURL(url);
  }
}

function downloadArtifactContent(content: Blob, displayName: string): void {
  const url = URL.createObjectURL(content);
  const link = document.createElement("a");
  link.href = url;
  link.download = displayName;
  link.hidden = true;
  document.body.append(link);
  try {
    link.click();
  } finally {
    link.remove();
    window.setTimeout(() => URL.revokeObjectURL(url), 0);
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

function artifactPreviewTriggerOccurrence(
  trigger: HTMLButtonElement,
): "input_thumbnail" | "output_thumbnail" | "output_preview_action" {
  if (trigger.dataset.outputArtifactAction === "preview") {
    return "output_preview_action";
  }
  return trigger.closest(".agentic-turn-attachment") === null
    ? "output_thumbnail"
    : "input_thumbnail";
}

function readerIsNearBottom(reader: HTMLElement): boolean {
  return (
    reader.scrollHeight - reader.scrollTop - reader.clientHeight <=
    CONVERSATION_FOLLOW_THRESHOLD_PX
  );
}

function liveActivityItem(
  activity: AgentSessionActivity,
): AgentSessionLiveActivityItem | undefined {
  if (activity.kind === "output_text_delta" || activity.kind === "output_text_snapshot") return undefined;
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

function isActiveSessionTurn(
  turn: AgentSessionView["turns"][number],
): boolean {
  return (
    turn.state === "queued" ||
    turn.state === "running" ||
    turn.state === "cancellation_requested"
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
  profile: SelectableSequentialProfile | undefined,
  modelId: string | undefined = undefined,
): void {
  clearNode(elements.technicalFacts);
  elements.technicalDetails.open = false;
  renderAuthorityDormant(elements);
  elements.runDetailsSummary.textContent = "Authorization required";
  if (profile === undefined) {
    elements.profileMessage.textContent = "Choose a profile.";
    elements.profileName.textContent = "No run profile selected";
    elements.modelSummary.textContent = "Model will come from the saved profile.";
    elements.modelMessage.textContent = "";
    delete elements.modelMessage.dataset.visible;
    elements.modelMessage.hidden = true;
    elements.egress.textContent = "Data use: unavailable";
    elements.technicalDetails.hidden = true;
    elements.authorityStatus.textContent =
      "Select an available run profile to review authorization.";
    elements.authorize.hidden = true;
    elements.revoke.hidden = true;
    return;
  }
  const preset = profile.preset;
  const exactModelId = modelId ?? preset.modelId;
  elements.profileMessage.textContent =
    profile.availability === "available"
      ? "Profile ready."
      : profile.availabilityReason ??
        "This saved autonomous profile is currently unavailable.";
  elements.profileName.textContent = preset.displayName;
  elements.modelSummary.textContent = `Model ${exactModelId} · saved in profile`;
  elements.egress.textContent =
    profile.availability === "available"
      ? "Data use: checking"
      : "Data use: unavailable";
  elements.technicalDetails.hidden = false;
  appendTechnicalFact(elements.technicalFacts, "Agent provider", preset.agentProviderId);
  appendTechnicalFact(elements.technicalFacts, "Agent plugin", preset.agentProviderPluginId);
  appendTechnicalFact(elements.technicalFacts, "Model provider", preset.modelProviderId);
  appendTechnicalFact(elements.technicalFacts, "Model plugin", preset.modelProviderPluginId);
  appendTechnicalFact(elements.technicalFacts, "Selected model", exactModelId);
  appendTechnicalFact(elements.technicalFacts, "Autonomous profile", preset.presetId);
  if (profile.companion !== undefined) {
    appendTechnicalFact(
      elements.technicalFacts,
      "Conversation authority provider",
      profile.companion.agentProviderId,
    );
  }
  if (
    profile.availability !== "available" &&
    !(preset.family === FUNCTION_TOOL_FAMILY && profile.availability === "indeterminate")
  ) {
    renderProfileUnavailable(
      elements,
      profile.availabilityReason ??
        "This saved autonomous profile is currently unavailable.",
    );
  }
}

function renderUnavailableProfileGuidance(elements: WorkspaceElements): void {
  elements.modelMessage.textContent =
    "This profile is unavailable. Choose another profile or review it in Settings → Profiles.";
  elements.modelMessage.dataset.visible = "true";
}

function setAttachmentStatus(
  elements: WorkspaceElements,
  message: string,
): void {
  elements.attachmentStatus.textContent = message;
  elements.attachmentStatus.dataset.visible = "true";
}

function announceHiddenAttachmentStatus(
  elements: WorkspaceElements,
  message: string,
): void {
  elements.attachmentStatus.textContent = message;
  elements.attachmentStatus.dataset.visible = "false";
}

function authorityGrantKind(
  value: string | undefined,
): AgentRunAuthorityGrantKind | undefined {
  if (
    value === "leaf_model" ||
    value === "conversation_history" ||
    value === "memory_retention" ||
    value === "memory_embedding" ||
    value === "image_generation" ||
    value === "web_search"
  ) {
    return value;
  }
  return undefined;
}

function spatialReadProblem(
  error: unknown,
): "unavailable" | "permission_needed" | "indexing_needs_attention" | undefined {
  if (error instanceof SpatialRelevanceQueryError) {
    return error.outcome === "no_routes" ? undefined : error.outcome;
  }
  if (
    error instanceof SpatialRelevanceIndexingPending ||
    (error instanceof ApiClientError && error.status === 409)
  ) {
    return undefined;
  }
  return error instanceof ApiClientError && error.status === 403
    ? "permission_needed"
    : "unavailable";
}
