import { feedbackNotice } from "../../host/feedbackNotice";
import type { FeedbackOperations, FeedbackSubject } from "../../contracts/feedback";
import { feedbackControls } from "./feedbackControls";
import type {
  Disposable,
  ExtensionMountContext,
  FrontendContributionModule,
  FrontendModuleRuntime,
} from "../../composition/contracts";
import { setUiTooltip } from "../../host/tooltipOverlay";
import {
  AGENTIC_SPATIAL_EXTENSION_TARGET,
  MAX_SPATIAL_MESSAGE_FILE_ITEMS,
  MAX_SPATIAL_MESSAGE_MEDIA_BYTES,
  MAX_SPATIAL_MESSAGE_MEDIA_ITEM_BYTES,
  MAX_SPATIAL_MESSAGE_MEDIA_ITEMS,
  SPATIAL_LOCAL_LEXICAL_PROVIDER_ID,
  SPATIAL_LOCAL_LEXICAL_RECORD_V2_PROVIDER_ID,
  SPATIAL_RELEVANCE_RECORD_NEIGHBORHOOD_SCHEMA_ID,
  SPATIAL_SEMANTIC_NEIGHBORHOOD_CAPABILITY,
  SPATIAL_SEMANTIC_NEIGHBORHOOD_SCHEMA_ID,
  SPATIAL_SEMANTIC_NEIGHBORHOOD_V2_SCHEMA_ID,
  SPATIAL_SEMANTIC_RECORD_NEIGHBORHOOD_V2_SCHEMA_ID,
  type AgenticSpatialSurfaceV3,
  type SpatialSemanticFilePreview,
  type SpatialSemanticFocus,
  type SpatialSemanticMedia,
  type SpatialSemanticMessagePresentation,
  type SpatialSemanticItem,
  type SpatialSemanticNavigationTarget,
  type SpatialSemanticNeighborhood,
  type SpatialSemanticNeighborhoodFreshness,
  type SpatialSemanticNeighborhoodNode,
  type SpatialSemanticRecordNeighborhood,
  type SpatialSemanticRecordNeighborhoodV2,
  type SpatialSemanticRecordNode,
  type SpatialSemanticRecordOperations,
  type SpatialRelevanceFederationState,
  SpatialRelevanceQueryError,
} from "../../contracts/spatial";
import type { DomainRecordOperations } from "../../contracts/domainRecords";
import "./spatial.css";
import "./domain-records.css";
import { DomainRecordPresentationHost } from "./domainRecordPresentationHost";
import {
  mountThreeSpatialRenderer,
  type SpatialRendererFile,
  type SpatialRendererMedia,
  type SpatialRendererInteraction,
  type SpatialRendererPrimary,
  type SpatialRendererProjection,
  type SpatialRendererRelation,
  type SpatialRendererSatellite,
  type ThreeSpatialRenderer,
} from "./threeRenderer";
import {
  placeReaderSemanticArtifact,
  readerArtifactClusterTransform,
  readerArtifactPresentation,
  readerContentColumnExclusion,
  readerMasonryRowSpan,
  rankReaderSemanticRelations,
  selectReaderSemanticRelations,
  type ReaderArtifactLayout,
  type SemanticScreenRect,
} from "./semanticParticleField";
import { compareOpaqueSpatialIds } from "./spatialIdentityOrder";

const MAX_SPATIAL_ITEMS = 64;
const MAX_IDENTITY_LENGTH = 255;
const MAX_FILE_DISPLAY_NAME_LENGTH = 255;
const MAX_MEDIA_TYPE_LENGTH = 127;
const MAX_TITLE_LENGTH = 160;
const MAX_NEIGHBOR_TITLE_LENGTH = 256;
const MAX_SUMMARY_LENGTH = 280;
const MAX_NEIGHBORHOOD_FOCUS_NODES = 16;
const MAX_NEIGHBORHOOD_NODES = 512;
const MAX_NEIGHBORHOOD_EDGES = 256;
const MAX_DOMAIN_RECORD_NEIGHBORS = 24;
const DOMAIN_RECORD_QUERY_DEADLINE_MS = 20_000;
const MAX_SPATIAL_MEDIA_ITEMS = 24;
const MAX_SPATIAL_MEDIA_BYTES = 48 * 1024 * 1024;
const MAX_SPATIAL_MEDIA_EDGE_PX = 8_192;
const MAX_SPATIAL_MEDIA_PIXELS = 33_554_432;
const MAX_SPATIAL_THUMBNAIL_EDGE_PX = 512;
const MAX_SPATIAL_MEDIA_DECODE_CONCURRENCY = 2;
const SPATIAL_MEDIA_DECODE_DEADLINE_MS = 5_000;
const SPATIAL_PERSPECTIVE_LABEL = "Semantic 3D spatial perspective";
const READER_MASONRY_COLUMN_MIN_PX = 240;
const READER_MASONRY_COLUMN_GAP_PX = 24;
const READER_MASONRY_ROW_PX = 4;
const READER_MASONRY_ROW_GAP_PX = 16;
const READER_MASONRY_PADDING_PX = 24;
const READER_MASONRY_CARD_MIN_HEIGHT_PX = 160;
const READER_MASONRY_FOOTER_MIN_HEIGHT_PX = 44;
const READER_INTERACTIVE_SELECTOR =
  "a[href], button, input, select, textarea, summary, [role='button'], [role='link'], [contenteditable='true'], [tabindex]:not([tabindex='-1'])";

interface SpatialModuleOptions {
  readonly domainRecords?: () => DomainRecordOperations | undefined;
  readonly semanticRecords?: () => SpatialSemanticRecordOperations | undefined;
  readonly feedback?: () => FeedbackOperations | undefined;
  readonly onFeedbackChanged?: () => void;
  readonly catalogRevision?: () => number;
  readonly onOpenRelevancePermissions?: () => void;
  readonly subscribeRelevanceAuthorizationInvalidation?: (
    listener: () => void,
  ) => Disposable;
}

interface DomainRecordSpatialTarget {
  readonly id: string;
  readonly node: SpatialSemanticRecordNode;
  readonly typeLabel: string;
  readonly declaringPluginId: string;
  readonly sourceTitle: string;
}

type DomainRecordRelevanceUiState =
  | SpatialRelevanceFederationState
  | "permission_needed"
  | "indexing_needs_attention"
  | "idle";

interface ReaderSemanticCandidate {
  readonly anchorId: string;
  readonly satelliteId: string;
  readonly similarity: number;
  readonly rank: number;
  readonly streamOrder: number;
  readonly edge: { readonly score: number };
  readonly item?: SpatialSemanticItem;
  readonly card: HTMLElement;
  readonly anchorRect?: DOMRect;
}

interface SpatialMediaTarget {
  readonly target: SpatialSemanticNavigationTarget;
  readonly sourceRevision?: number;
  readonly sourceWatermark?: number;
}

interface SpatialMediaPreview {
  readonly versionId: string;
  readonly displayName: string;
  readonly mediaType: string;
  readonly contentSizeBytes: number;
  readonly url: string;
  readonly image: HTMLImageElement;
}

interface SpatialMediaPreviewBatch {
  readonly previews: readonly SpatialMediaPreview[];
  readonly decodePoisoned: boolean;
}

class SpatialMediaDecodePoisonedError extends Error {
  constructor() {
    super("A browser-native spatial image decode did not settle.");
    this.name = "SpatialMediaDecodePoisonedError";
  }
}

let readerSemanticLayerSequence = 0;

export function createSpatialModule(
  options: SpatialModuleOptions = {},
): FrontendContributionModule {
  return {
    apiVersion: 1,
    activate(context): FrontendModuleRuntime {
      context.extensions.contribute<AgenticSpatialSurfaceV3>({
        id: "ai.branespace.shell.spatial.agentic-surface",
        target: AGENTIC_SPATIAL_EXTENSION_TARGET,
        priority: 100,
        mount(container, extensionContext) {
          const surface = requireSpatialSurface(extensionContext.getSnapshot());
          const controller = new SpatialFallbackController(
            container,
            surface,
            extensionContext,
            options,
          );
          controller.mount();
          return controller;
        },
      });
      return {
        createView() {
          throw new Error(
            "Spatial presentation enhances eligible views and has no standalone view.",
          );
        },
        dispose() {},
      };
    },
  };
}

type SpatialLayout = "helix" | "sphere";

interface ReaderRestoreState {
  readonly readerHidden: string | null;
  readonly readerInert: boolean;
  readonly readerAriaHidden: string | null;
  readonly composerHidden: string | null;
  readonly composerInert: boolean;
  readonly composerAriaHidden: string | null;
  readonly focused: HTMLElement | null;
}

class SpatialFallbackController implements Disposable {
  readonly #root = element("section", "spatial-enhancement");
  readonly #atmosphere = element("div", "spatial-atmosphere");
  readonly #toolbar = element("div", "spatial-toolbar");
  readonly #heading = element(
    "h3",
    "spatial-heading",
    SPATIAL_PERSPECTIVE_LABEL,
  );
  readonly #mode = button("Enter spatial", "spatial-control spatial-control--primary");
  readonly #rendererLoading = loadingIndicator(
    "Checking 3D spatial mode availability…",
    "spatial-renderer-loading",
  );
  readonly #semanticLoading = particleSkeletons();
  readonly #layout = button("Layout: sphere", "spatial-control");
  readonly #rotateLeft = button("Rotate left", "spatial-control spatial-control--icon");
  readonly #rotateRight = button("Rotate right", "spatial-control spatial-control--icon");
  readonly #zoomOut = button("Zoom out", "spatial-control spatial-control--icon");
  readonly #zoomIn = button("Zoom in", "spatial-control spatial-control--icon");
  readonly #relevancePermissions = button(
    "Open permissions",
    "spatial-control spatial-relevance-permissions",
  );
  readonly #status = element("div", "spatial-status");
  readonly #field = element("div", "spatial-field");
  readonly #readerSemanticLayer = element(
    "div",
    "spatial-reader-semantic-layer",
  );
  readonly #readerSemanticFooter = element(
    "div",
    "spatial-reader-semantic-footer",
  );
  readonly #readerSemanticCount = element(
    "span",
    "spatial-reader-semantic-count",
  );
  readonly #readerSemanticMore = button(
    "Show more related objects",
    "spatial-reader-semantic-more",
  );
  readonly #inspector = element("aside", "spatial-inspector");
  readonly #alternative = document.createElement("details");
  readonly #alternativeSummary = element(
    "summary",
    "spatial-alternative__summary",
  );
  readonly #alternativeLabel = element(
    "span",
    "spatial-alternative__label",
    "Related",
  );
  readonly #alternativeCount = element(
    "span",
    "spatial-alternative__count",
  );
  readonly #alternativeList = element("div", "spatial-alternative__list");
  readonly #live = element("p", "spatial-live");
  readonly #abort = new AbortController();
  readonly #surfaceSubscription: Disposable;
  readonly #reducedMotion: MediaQueryList | undefined;
  readonly #onReducedMotionChange = (): void => {
    this.handleReducedMotionChange();
  };
  readonly #itemById = new Map<string, SpatialSemanticItem>();
  readonly #cardById = new Map<string, HTMLButtonElement>();
  readonly #readerSemanticCardById = new Map<string, HTMLElement>();
  readonly #readerDomainRecordCardById = new Map<string, HTMLElement>();
  readonly #relatedButtonById = new Map<string, HTMLButtonElement>();
  readonly #relatedDomainRecordButtonById = new Map<string, HTMLButtonElement>();
  readonly #satelliteById = new Map<string, SpatialSemanticNeighborhoodNode>();
  readonly #domainRecordTargetById = new Map<string, DomainRecordSpatialTarget>();
  readonly #mediaDesiredByKey = new Map<string, SpatialMediaTarget>();
  readonly #filesByKey = new Map<
    string,
    readonly SpatialSemanticFilePreview[]
  >();
  readonly #mediaByKey = new Map<string, readonly SpatialMediaPreview[]>();
  readonly #mediaAdmissionByKey = new Map<
    string,
    { readonly items: number; readonly bytes: number }
  >();
  readonly #mediaResolvedKeys = new Set<string>();
  readonly #mediaQueuedKeys = new Set<string>();
  #mediaQueue: string[] = [];
  #mediaRequest:
    | {
        readonly key: string;
        readonly controller: AbortController;
      }
    | undefined;
  #mediaDecodePoisoned = false;
  #items: readonly SpatialSemanticItem[] = [];
  #itemProjectionAvailable = false;
  #neighborhood: SpatialSemanticNeighborhood | null = null;
  #neighborhoodProjectionAvailable = false;
  #neighborhoodFreshness: SpatialSemanticNeighborhoodFreshness = "unavailable";
  #domainRecordNeighborhood: SpatialSemanticRecordNeighborhood | null = null;
  #domainRecordFreshness: SpatialSemanticNeighborhoodFreshness = "unavailable";
  #domainRecordRelevanceState: DomainRecordRelevanceUiState = "idle";
  #domainRecordQueryKey: string | undefined;
  #domainRecordQuerySequence = 0;
  #domainRecordRequest: AbortController | undefined;
  #domainRecordHost: DomainRecordPresentationHost | undefined;
  #domainRecordCatalogRevision: number | undefined;
  #domainRecordCatalogRefresh: Promise<void> | undefined;
  #layoutMode: SpatialLayout = "sphere";
  #fullSpatial = false;
  #selectedId: string | undefined;
  #hoveredId: string | undefined;
  #selectedSatelliteId: string | undefined;
  #hoveredSatelliteId: string | undefined;
  #readerRestore: ReaderRestoreState | undefined;
  #layoutFrame: number | undefined;
  #resizeObserver: ResizeObserver | undefined;
  #rotation = 0;
  #zoom = 1;
  #dragPointer: number | undefined;
  #dragX = 0;
  #disposed = false;
  #threeRenderer: ThreeSpatialRenderer | undefined;
  #rendererSettled = false;
  #accelerationLost = false;
  #gpuOmittedSemanticIds = new Set<string>();
  #semanticNavigationSequence = 0;
  #readerVisibleHighWater = 0;
  #readerRevealBatchSize = 1;
  #readerGridProjectionKey: string | undefined;
  #readerLoadingMore = false;
  #relevanceAuthorizationSubscription: Disposable | undefined;

  constructor(
    readonly container: HTMLElement,
    readonly surface: AgenticSpatialSurfaceV3,
    readonly context: ExtensionMountContext<AgenticSpatialSurfaceV3>,
    readonly options: SpatialModuleOptions,
  ) {
    this.#reducedMotion = typeof window === "undefined"
      ? undefined
      : window.matchMedia?.("(prefers-reduced-motion: reduce)");
    this.#surfaceSubscription = surface.subscribe(() => this.refresh());
  }

  mount(): void {
    if (this.context.abortSignal.aborted) {
      this.dispose();
      return;
    }
    this.#root.setAttribute("aria-label", "Spatial presentation enhancement");
    this.#heading.tabIndex = -1;
    this.#mode.setAttribute("aria-label", SPATIAL_PERSPECTIVE_LABEL);
    setUiTooltip(this.#mode, SPATIAL_PERSPECTIVE_LABEL);
    this.updateModeControl(false);
    this.#layout.hidden = true;
    this.#rotateLeft.hidden = true;
    this.#rotateRight.hidden = true;
    this.#zoomOut.hidden = true;
    this.#zoomIn.hidden = true;
    this.#relevancePermissions.hidden = true;
    this.#toolbar.append(
      this.#heading,
      this.#mode,
      this.#rendererLoading,
      this.#layout,
      this.#rotateLeft,
      this.#rotateRight,
      this.#zoomOut,
      this.#zoomIn,
      this.#relevancePermissions,
    );
    this.#field.setAttribute("aria-label", "Semantic cards");
    this.#readerSemanticLayer.setAttribute(
      "aria-label",
      "Semantic neighborhood",
    );
    this.#readerSemanticLayer.id =
      `spatial-reader-semantic-layer-${++readerSemanticLayerSequence}`;
    this.#readerSemanticLayer.setAttribute("role", "region");
    this.#readerSemanticLayer.hidden = true;
    this.#readerSemanticCount.setAttribute("role", "status");
    this.#readerSemanticCount.setAttribute("aria-live", "polite");
    this.#readerSemanticCount.setAttribute("aria-atomic", "true");
    this.#readerSemanticMore.setAttribute(
      "aria-controls",
      this.#readerSemanticLayer.id,
    );
    this.#readerSemanticFooter.append(
      this.#readerSemanticCount,
      this.#readerSemanticMore,
    );
    this.#readerSemanticFooter.hidden = true;
    this.#readerSemanticLayer.append(this.#readerSemanticFooter);
    this.#field.append(this.#readerSemanticLayer, this.#semanticLoading);
    this.#semanticLoading.hidden = true;
    this.#status.hidden = true;
    this.#inspector.hidden = true;
    this.#inspector.setAttribute("aria-live", "polite");
    this.#alternative.className = "spatial-alternative";
    this.#alternative.hidden = true;
    this.#alternativeSummary.tabIndex = 0;
    this.#alternativeSummary.append(
      this.#alternativeLabel,
      this.#alternativeCount,
    );
    this.#alternative.append(this.#alternativeSummary, this.#alternativeList);
    this.#live.setAttribute("aria-live", "polite");
    this.#live.setAttribute("aria-atomic", "true");
    this.#root.append(
      this.#atmosphere,
      this.#toolbar,
      this.#status,
      this.#field,
      this.#inspector,
      this.#alternative,
      this.#live,
    );
    this.container.append(this.#root);
    this.#domainRecordHost = new DomainRecordPresentationHost({
      toolbar: this.#toolbar,
      overlayOwner: this.#root,
      operations: () => this.options.domainRecords?.(),
      onRecordsChanged: () => this.invalidateDomainRecordProjection(),
    });
    this.#relevanceAuthorizationSubscription =
      this.options.subscribeRelevanceAuthorizationInvalidation?.(() =>
        this.invalidateDomainRecordProjection()
      );
    this.ensureDomainRecordCatalog();
    void mountThreeSpatialRenderer(this.#field, {
      onPrimaryHover: (primaryId) => {
        if (primaryId === undefined) {
          const hoveredId = this.#hoveredId;
          if (hoveredId !== undefined) this.clearPreview(hoveredId);
          return;
        }
        this.preview(primaryId);
      },
      onPrimarySelect: (primaryId) => this.selectPrimary(primaryId),
      onSatelliteHover: (satelliteId) => this.previewSatellite(satelliteId),
      onSatelliteSelect: ({ satelliteId }) =>
        this.selectSatellite(satelliteId),
      onFocusedCardRemoved: () => {
        if (!this.#disposed) this.#mode.focus({ preventScroll: true });
      },
      onAccelerationLost: () => this.handleAccelerationLoss(),
      onSemanticProjectionStatus: ({ omittedSatelliteIds }) => {
        if (this.#disposed) return;
        this.#gpuOmittedSemanticIds = new Set(
          omittedSatelliteIds.filter(
            (id) =>
              this.#satelliteById.has(id) ||
              this.#domainRecordTargetById.has(id),
          ),
        );
        if (this.#fullSpatial && this.#gpuOmittedSemanticIds.size > 0) {
          this.exitFullSpatial(false);
          this.announce(
            "Full spatial mode closed because labeled semantic projection became unavailable. Reader semantic artifacts remain available.",
          );
        }
        this.updateModeControl(this.#fullSpatial);
        this.updateStatus();
        this.scheduleLayout();
      },
    }).then((renderer) => {
      if (this.#disposed) {
        renderer?.dispose();
        return;
      }
      this.#rendererSettled = true;
      if (this.#accelerationLost) {
        renderer?.dispose();
        this.#threeRenderer = undefined;
        this.updateModeControl(false);
        this.updateStatus();
        this.scheduleLayout();
        return;
      }
      this.#threeRenderer = renderer;
      this.syncRendererProjection();
      renderer?.setMode(this.#fullSpatial ? this.#layoutMode : "reader");
      this.syncRendererInteraction();
      this.updateFieldTransform();
      if (renderer !== undefined && this.#fullSpatial) {
        this.#rotateLeft.hidden = true;
        this.#rotateRight.hidden = true;
        this.#zoomOut.hidden = true;
        this.#zoomIn.hidden = true;
      }
      this.updateModeControl(this.#fullSpatial);
      this.updateStatus();
      this.scheduleLayout();
    }, () => {
      if (this.#disposed) return;
      this.#rendererSettled = true;
      this.#threeRenderer = undefined;
      this.#gpuOmittedSemanticIds.clear();
      this.#field
        .querySelectorAll(".spatial-three-canvas, .spatial-css3d-host")
        .forEach((element) => element.remove());
      this.updateModeControl(false);
      this.updateStatus();
      this.scheduleLayout();
    });

    const signal = this.#abort.signal;
    this.#mode.addEventListener("click", () => this.toggleMode(), { signal });
    this.#layout.addEventListener("click", () => this.toggleLayout(), { signal });
    this.#rotateLeft.addEventListener("click", () => this.rotateBy(-18), { signal });
    this.#rotateRight.addEventListener("click", () => this.rotateBy(18), { signal });
    this.#zoomOut.addEventListener("click", () => this.zoomBy(-0.1), { signal });
    this.#zoomIn.addEventListener("click", () => this.zoomBy(0.1), { signal });
    this.#relevancePermissions.addEventListener(
      "click",
      () => this.options.onOpenRelevancePermissions?.(),
      { signal },
    );
    this.#readerSemanticMore.addEventListener("click", () => {
      if (this.#readerSemanticMore.getAttribute("aria-disabled") === "true") {
        return;
      }
      if (this.#readerSemanticMore.dataset.action === "load") {
        void this.loadMoreReaderSemantics();
        return;
      }
      this.#readerVisibleHighWater += this.#readerRevealBatchSize;
      this.scheduleLayout();
    }, { signal });
    this.#field.addEventListener("wheel", (event) => this.onWheel(event), {
      signal,
      passive: false,
    });
    this.#field.addEventListener(
      "pointerdown",
      (event) => this.onPointerDown(event),
      { signal },
    );
    this.#field.addEventListener(
      "pointermove",
      (event) => this.onPointerMove(event),
      { signal },
    );
    this.#field.addEventListener(
      "pointerup",
      (event) => this.onPointerUp(event),
      { signal },
    );
    this.surface.readerRoot.addEventListener(
      "scroll",
      () => {
        // Recompute reader safe slots before the next paint so a scrolled DOM
        // message never passes underneath a stale semantic card position.
        this.#threeRenderer?.refreshAnchors();
        this.scheduleLayout();
      },
      { signal, passive: true },
    );
    window.addEventListener("resize", () => this.scheduleLayout(), {
      signal,
      passive: true,
    });
    window.addEventListener("keydown", (event) => this.onWindowKeyDown(event), {
      signal,
    });
    this.#reducedMotion?.addEventListener?.(
      "change",
      this.#onReducedMotionChange,
    );
    this.context.abortSignal.addEventListener("abort", () => this.dispose(), {
      once: true,
      signal,
    });
    if (typeof ResizeObserver !== "undefined") {
      this.#resizeObserver = new ResizeObserver(() => this.scheduleLayout());
      this.#resizeObserver.observe(this.#root);
      this.#resizeObserver.observe(this.surface.readerRoot);
      this.#resizeObserver.observe(this.surface.composerRoot);
    }
    this.refresh();
  }

  dispose(): void {
    if (this.#disposed) {
      return;
    }
    this.#disposed = true;
    this.exitFullSpatial(false);
    this.#reducedMotion?.removeEventListener?.(
      "change",
      this.#onReducedMotionChange,
    );
    this.#abort.abort();
    this.#mediaRequest?.controller.abort();
    this.#mediaRequest = undefined;
    this.#mediaQueue = [];
    this.#mediaQueuedKeys.clear();
    this.#mediaDesiredByKey.clear();
    this.releaseAllMessageMedia();
    this.#mediaResolvedKeys.clear();
    this.#domainRecordRequest?.abort();
    this.#domainRecordRequest = undefined;
    this.#domainRecordHost?.dispose();
    this.#domainRecordHost = undefined;
    this.#relevanceAuthorizationSubscription?.dispose();
    this.#relevanceAuthorizationSubscription = undefined;
    this.#surfaceSubscription.dispose();
    this.#resizeObserver?.disconnect();
    this.#threeRenderer?.dispose();
    if (this.#layoutFrame !== undefined) {
      cancelFrame(this.#layoutFrame);
      this.#layoutFrame = undefined;
    }
    this.#itemById.clear();
    this.#cardById.clear();
    this.#readerSemanticCardById.clear();
    this.#readerDomainRecordCardById.clear();
    this.#relatedButtonById.clear();
    this.#relatedDomainRecordButtonById.clear();
    this.#domainRecordTargetById.clear();
    this.#gpuOmittedSemanticIds.clear();
    this.#root.remove();
  }

  private refresh(): void {
    if (this.#disposed) {
      return;
    }
    const previousFreshness = this.#neighborhoodFreshness;
    try {
      this.#neighborhood = validateNeighborhood(
        this.surface.getSemanticNeighborhood(),
      );
      this.#neighborhoodFreshness = validateNeighborhoodFreshness(
        this.surface.getSemanticNeighborhoodFreshness(),
        this.#neighborhood,
      );
      this.#neighborhoodProjectionAvailable = true;
    } catch {
      this.#neighborhood = null;
      this.#neighborhoodFreshness = "unavailable";
      this.#neighborhoodProjectionAvailable = false;
    }
    let items: readonly SpatialSemanticItem[];
    try {
      items = validateItems(
        this.surface.getItems(
          semanticLineageSourceBraneIds(
            this.#neighborhoodFreshness === "current"
              ? this.#neighborhood
              : null,
            this.#domainRecordFreshness === "current"
              ? this.#domainRecordNeighborhood
              : null,
          ),
        ),
      );
      this.#itemProjectionAvailable = true;
    } catch {
      items = [];
      this.#itemProjectionAvailable = false;
    }
    this.#items = items;
    this.#root.dataset.semanticProjectionState =
      this.#itemProjectionAvailable && this.#neighborhoodProjectionAvailable
        ? this.#neighborhoodFreshness
        : "unavailable";
    this.#root.dataset.domainRecordProjectionState = this.#domainRecordFreshness;
    this.#root.dataset.domainRecordRelevanceState =
      this.#domainRecordRelevanceState;
    this.#itemById.clear();
    for (const item of items) {
      this.#itemById.set(item.id, item);
    }
    this.observeReaderGeometry();
    if (this.#selectedId !== undefined && !this.#itemById.has(this.#selectedId)) {
      this.#selectedId = undefined;
    }
    if (this.#hoveredId !== undefined && !this.#itemById.has(this.#hoveredId)) {
      this.#hoveredId = undefined;
    }
    this.rebuildSatelliteIndex();
    this.syncMessageMedia();
    this.rebuildDomainRecordIndex();
    if (
      this.#selectedSatelliteId !== undefined &&
      !this.satelliteIsCurrent(this.#selectedSatelliteId)
    ) {
      this.#selectedSatelliteId = undefined;
    }
    if (
      this.#hoveredSatelliteId !== undefined &&
      !this.satelliteIsCurrent(this.#hoveredSatelliteId)
    ) {
      this.#hoveredSatelliteId = undefined;
    }
    this.rebuildCards();
    this.renderInspector();
    this.syncRendererProjection();
    this.syncRendererInteraction();
    this.updateStatus();
    this.announceNeighborhoodFreshness(previousFreshness);
    this.scheduleLayout();
    this.ensureDomainRecordCatalog();
  }

  private observeReaderGeometry(): void {
    const observer = this.#resizeObserver;
    if (observer === undefined) return;
    for (const item of this.#items) observer.observe(item.element);
    for (const control of this.surface.readerRoot.querySelectorAll<HTMLElement>(
      READER_INTERACTIVE_SELECTOR,
    )) {
      observer.observe(control);
    }
  }

  private rebuildSatelliteIndex(): void {
    this.#satelliteById.clear();
    const neighborhood = this.#neighborhood;
    if (neighborhood === null) {
      return;
    }
    const nodeById = new Map(
      neighborhood.nodes.map((node) => [node.braneId, node]),
    );
    for (const edge of neighborhood.edges) {
      const target = nodeById.get(edge.targetBraneId);
      if (target !== undefined && !target.isFocus) {
        this.#satelliteById.set(target.braneId, target);
      }
    }
  }

  /**
   * Joins only the exact message targets already admitted to this disposable
   * projection. Agentic retains Core custody; Spatial owns only bounded local
   * thumbnail URLs and releases them as soon as the target or watermark leaves
   * the live projection.
   */
  private syncMessageMedia(): void {
    const desired = new Map<string, SpatialMediaTarget>();
    if (
      this.#neighborhoodFreshness === "current" &&
      this.#neighborhood !== null
    ) {
      for (const node of this.#satelliteById.values()) {
        const mediaTarget = {
          target: {
            sessionId: node.sessionId,
            turnId: node.turnId,
            messageBraneId: node.braneId,
          },
          sourceWatermark: this.#neighborhood.sourceWatermark,
        } satisfies SpatialMediaTarget;
        desired.set(spatialMediaTargetKey(mediaTarget), mediaTarget);
      }
    }
    // Related reader particles are visible before spatial entry. Prioritize
    // them, then the newest current-session message particles.
    for (const item of [...this.#items].reverse()) {
      if (item.target === undefined) continue;
      const mediaTarget = {
        target: item.target,
        sourceRevision: item.sourceRevision,
      } satisfies SpatialMediaTarget;
      desired.set(spatialMediaTargetKey(mediaTarget), mediaTarget);
    }

    for (const key of this.#mediaDesiredByKey.keys()) {
      if (desired.has(key)) continue;
      if (this.#mediaRequest?.key === key) {
        this.#mediaRequest.controller.abort();
      }
      this.releaseMessageMedia(key);
      this.#mediaResolvedKeys.delete(key);
      this.#mediaQueuedKeys.delete(key);
    }
    this.#mediaQueue = this.#mediaQueue.filter((key) => desired.has(key));
    this.#mediaDesiredByKey.clear();
    for (const [key, target] of desired) {
      this.#mediaDesiredByKey.set(key, target);
      if (
        this.#mediaResolvedKeys.has(key) ||
        this.#mediaQueuedKeys.has(key) ||
        this.#mediaRequest?.key === key
      ) {
        continue;
      }
      this.#mediaQueuedKeys.add(key);
      this.#mediaQueue.push(key);
    }
    this.pumpMessageMedia();
  }

  private pumpMessageMedia(): void {
    if (this.#disposed || this.#mediaRequest !== undefined) return;
    while (this.#mediaQueue.length > 0) {
      const queued = this.#mediaQueue[0]!;
      if (
        this.#mediaDesiredByKey.has(queued) &&
        !this.#mediaResolvedKeys.has(queued)
      ) {
        break;
      }
      this.#mediaQueue.shift();
      this.#mediaQueuedKeys.delete(queued);
    }
    const nextQueuedKey = this.#mediaQueue[0];
    if (nextQueuedKey === undefined) return;
    let admittedItemCount = Array.from(this.#mediaAdmissionByKey.values()).reduce(
      (total, admission) => total + admission.items,
      0,
    );
    let admittedBytes = Array.from(this.#mediaAdmissionByKey.values()).reduce(
      (total, admission) => total + admission.bytes,
      0,
    );
    let remainingItems = MAX_SPATIAL_MEDIA_ITEMS - admittedItemCount;
    let remainingBytes = MAX_SPATIAL_MEDIA_BYTES - admittedBytes;
    if (remainingItems <= 0 || remainingBytes <= 0) {
      const desiredPriority = [...this.#mediaDesiredByKey.keys()];
      const nextPriority = desiredPriority.indexOf(nextQueuedKey);
      const evictedKey = [...desiredPriority].reverse().find(
        (candidate) => {
          const admission = this.#mediaAdmissionByKey.get(candidate);
          return (
            desiredPriority.indexOf(candidate) > nextPriority &&
            admission !== undefined &&
            (admission.items > 0 || admission.bytes > 0)
          );
        },
      );
      if (evictedKey === undefined) {
        // The queued target ranks below every admitted thumbnail. Still read
        // its bounded content-free descriptors; a full media budget must not
        // hide ordinary file metadata from a source card.
        remainingItems = 0;
        remainingBytes = 0;
      } else {
        const evicted = this.#mediaAdmissionByKey.get(evictedKey)!;
        // Preserve the evicted target's resolved descriptor projection while
        // freeing only its lower-priority thumbnail custody.
        this.releaseMessageMediaContent(evictedKey);
        admittedItemCount -= evicted.items;
        admittedBytes -= evicted.bytes;
        remainingItems = MAX_SPATIAL_MEDIA_ITEMS - admittedItemCount;
        remainingBytes = MAX_SPATIAL_MEDIA_BYTES - admittedBytes;
        this.rebuildCards();
        this.syncRendererProjection();
        this.scheduleLayout();
      }
    }
    const mediaCapacityAvailable = !this.#mediaDecodePoisoned &&
      remainingItems > 0 && remainingBytes > 0;
    const requestItemLimit = mediaCapacityAvailable
      ? Math.min(remainingItems, MAX_SPATIAL_MESSAGE_MEDIA_ITEMS)
      : 0;
    const requestByteLimit = mediaCapacityAvailable
      ? Math.min(remainingBytes, MAX_SPATIAL_MESSAGE_MEDIA_BYTES)
      : 0;

    let key: string | undefined;
    let mediaTarget: SpatialMediaTarget | undefined;
    while (this.#mediaQueue.length > 0 && mediaTarget === undefined) {
      const candidate = this.#mediaQueue.shift();
      if (candidate === undefined) break;
      this.#mediaQueuedKeys.delete(candidate);
      const desired = this.#mediaDesiredByKey.get(candidate);
      if (desired === undefined || this.#mediaResolvedKeys.has(candidate)) {
        continue;
      }
      key = candidate;
      mediaTarget = desired;
    }
    if (key === undefined || mediaTarget === undefined) return;

    const controller = new AbortController();
    this.#mediaRequest = { key, controller };
    void this.surface.resolveMessagePresentation({
      target: mediaTarget.target,
      ...(mediaTarget.sourceRevision === undefined
        ? {}
        : { sourceRevision: mediaTarget.sourceRevision }),
      ...(mediaTarget.sourceWatermark === undefined
        ? {}
        : { sourceWatermark: mediaTarget.sourceWatermark }),
      maxContentBytes: requestByteLimit,
      maxItems: requestItemLimit,
      signal: controller.signal,
    }).then(async (presentation) => {
      const current = this.#mediaDesiredByKey.get(key);
      if (
        this.#disposed ||
        controller.signal.aborted ||
        current === undefined ||
        spatialMediaTargetKey(current) !== key
      ) {
        return;
      }
      const exact = validateResolvedSpatialMessagePresentation(
        presentation,
        requestItemLimit,
        requestByteLimit,
      );
      this.releaseMessageMedia(key);
      this.#filesByKey.set(key, exact.files);
      this.#mediaAdmissionByKey.set(key, {
        items: exact.media.length,
        bytes: exact.media.reduce(
          (total, item) => total + item.contentSizeBytes,
          0,
        ),
      });
      const previewBatch = await createSpatialMediaPreviews(
        exact.media,
        controller.signal,
      );
      if (previewBatch.decodePoisoned) this.#mediaDecodePoisoned = true;
      const previews = previewBatch.previews;
      if (
        this.#disposed ||
        controller.signal.aborted ||
        !this.#mediaDesiredByKey.has(key)
      ) {
        for (const preview of previews) revokeSpatialMediaUrl(preview.url);
        this.releaseMessageMedia(key);
        return;
      }
      this.#mediaByKey.set(key, previews);
      this.#mediaResolvedKeys.add(key);
      this.rebuildCards();
      this.syncRendererProjection();
      this.scheduleLayout();
    }).catch(() => {
      if (!controller.signal.aborted && this.#mediaDesiredByKey.has(key)) {
        // One bounded attempt per exact live projection. A failed thumbnail is
        // a presentation fallback, never a reason to retry content reads.
        if (!this.#filesByKey.has(key)) this.#filesByKey.set(key, []);
        if (!this.#mediaByKey.has(key)) this.#mediaByKey.set(key, []);
        this.#mediaResolvedKeys.add(key);
      } else {
        this.releaseMessageMedia(key);
      }
    }).finally(() => {
      if (this.#mediaRequest?.key === key) this.#mediaRequest = undefined;
      this.pumpMessageMedia();
    });
  }

  private mediaForItem(item: SpatialSemanticItem): readonly SpatialMediaPreview[] {
    if (item.target === undefined) return [];
    return this.#mediaByKey.get(
      spatialMediaTargetKey({
        target: item.target,
        sourceRevision: item.sourceRevision,
      }),
    ) ?? [];
  }

  private filesForItem(
    item: SpatialSemanticItem,
  ): readonly SpatialSemanticFilePreview[] {
    if (item.target === undefined) return [];
    return this.#filesByKey.get(
      spatialMediaTargetKey({
        target: item.target,
        sourceRevision: item.sourceRevision,
      }),
    ) ?? [];
  }

  private mediaForSatellite(
    node: SpatialSemanticNeighborhoodNode,
  ): readonly SpatialMediaPreview[] {
    if (
      this.#neighborhood === null ||
      this.#neighborhoodFreshness !== "current"
    ) {
      return [];
    }
    return this.#mediaByKey.get(
      spatialMediaTargetKey({
        target: {
          sessionId: node.sessionId,
          turnId: node.turnId,
          messageBraneId: node.braneId,
        },
        sourceWatermark: this.#neighborhood.sourceWatermark,
      }),
    ) ?? [];
  }

  private filesForSatellite(
    node: SpatialSemanticNeighborhoodNode,
  ): readonly SpatialSemanticFilePreview[] {
    if (
      this.#neighborhood === null ||
      this.#neighborhoodFreshness !== "current"
    ) {
      return [];
    }
    return this.#filesByKey.get(
      spatialMediaTargetKey({
        target: {
          sessionId: node.sessionId,
          turnId: node.turnId,
          messageBraneId: node.braneId,
        },
        sourceWatermark: this.#neighborhood.sourceWatermark,
      }),
    ) ?? [];
  }

  private releaseMessageMedia(key: string): void {
    this.#filesByKey.delete(key);
    this.releaseMessageMediaContent(key);
  }

  private releaseMessageMediaContent(key: string): void {
    const previews = this.#mediaByKey.get(key);
    this.#mediaAdmissionByKey.delete(key);
    if (previews === undefined) return;
    this.#mediaByKey.delete(key);
    for (const preview of previews) revokeSpatialMediaUrl(preview.url);
  }

  private releaseAllMessageMedia(): void {
    for (const key of new Set([
      ...this.#filesByKey.keys(),
      ...this.#mediaByKey.keys(),
      ...this.#mediaAdmissionByKey.keys(),
    ])) {
      this.releaseMessageMedia(key);
    }
  }

  private ensureDomainRecordCatalog(): void {
    if (this.#disposed) return;
    const operations = this.options.domainRecords?.();
    const revision = this.options.catalogRevision?.() ?? 0;
    if (operations === undefined) {
      this.#domainRecordCatalogRevision = undefined;
      this.#domainRecordCatalogRefresh = undefined;
      this.#domainRecordHost?.releaseCatalog();
      this.clearDomainRecordProjection();
      return;
    }
    if (
      this.#domainRecordCatalogRevision === revision ||
      this.#domainRecordCatalogRefresh !== undefined
    ) {
      if (this.#domainRecordHost?.catalog() !== undefined) {
        this.refreshDomainRecordProjection();
      }
      return;
    }
    this.#domainRecordCatalogRevision = revision;
    const refresh = this.#domainRecordHost?.refreshCatalog() ?? Promise.resolve();
    this.#domainRecordCatalogRefresh = refresh;
    void refresh.finally(() => {
      if (this.#domainRecordCatalogRefresh !== refresh || this.#disposed) return;
      this.#domainRecordCatalogRefresh = undefined;
      this.#domainRecordQueryKey = undefined;
      this.rebuildDomainRecordIndex();
      this.rebuildCards();
      this.refreshDomainRecordProjection();
    });
  }

  private invalidateDomainRecordProjection(): void {
    this.#domainRecordQueryKey = undefined;
    this.refreshDomainRecordProjection();
  }

  private clearDomainRecordProjection(): void {
    this.#domainRecordQuerySequence += 1;
    this.#domainRecordRequest?.abort();
    this.#domainRecordRequest = undefined;
    if (
      this.#domainRecordNeighborhood === null &&
      this.#domainRecordFreshness === "unavailable" &&
      this.#domainRecordRelevanceState === "idle" &&
      this.#domainRecordTargetById.size === 0
    ) return;
    this.#domainRecordNeighborhood = null;
    this.#domainRecordFreshness = "unavailable";
    this.#domainRecordRelevanceState = "idle";
    this.#domainRecordQueryKey = undefined;
    this.#root.dataset.domainRecordProjectionState = "unavailable";
    this.#root.dataset.domainRecordRelevanceState = "idle";
    this.rebuildDomainRecordIndex();
    this.rebuildCards();
    this.renderInspector();
    this.syncRendererProjection();
    this.syncRendererInteraction();
    this.updateStatus();
    this.scheduleLayout();
  }

  private refreshDomainRecordProjection(): void {
    const operations = this.options.semanticRecords?.();
    const query = operations?.queryPagedSpatialSemanticRecordNeighborhood;
    const focus = this.surface.getSemanticFocus?.();
    const catalog = this.#domainRecordHost?.catalog();
    const presentationAnchorBraneId = focus === undefined
      ? undefined
      : domainRecordPresentationAnchor(
        focus,
        this.#neighborhood,
        this.#items,
      );
    if (
      operations === undefined ||
      typeof query !== "function" ||
      focus === undefined ||
      catalog === undefined ||
      presentationAnchorBraneId === undefined ||
      this.#disposed
    ) {
      this.clearDomainRecordProjection();
      return;
    }
    // Conversation indexing and its query already own the current refresh.
    // Do not spend the record query on that intermediate state and retain its
    // failure for the rest of the conversation revision.
    if (this.#neighborhoodFreshness === "refreshing") {
      if (this.#domainRecordQueryKey !== undefined) {
        this.#domainRecordQuerySequence += 1;
        this.#domainRecordRequest?.abort();
        this.#domainRecordRequest = undefined;
        this.#domainRecordQueryKey = undefined;
      }
      this.#domainRecordFreshness = "refreshing";
      this.#root.dataset.domainRecordProjectionState = "refreshing";
      return;
    }
    const catalogFence = catalog.recordTypes
      .map((item) => `${item.recordTypeId}:${item.declarationDigest}`)
      .sort()
      .join("|");
    const queryKey = [
      focus.sessionId,
      focus.conversationRevision ?? focus.turnId ?? "",
      catalogFence,
    ].join(":");
    if (queryKey === this.#domainRecordQueryKey) return;
    this.#domainRecordQueryKey = queryKey;
    this.#domainRecordFreshness = "refreshing";
    this.#root.dataset.domainRecordProjectionState = "refreshing";
    this.updateStatus();
    const sequence = ++this.#domainRecordQuerySequence;
    this.#domainRecordRequest?.abort();
    const request = new AbortController();
    this.#domainRecordRequest = request;
    const timeout = window.setTimeout(
      () => request.abort(),
      DOMAIN_RECORD_QUERY_DEADLINE_MS,
    );
    void query({
      focusSessionId: focus.sessionId,
      pageSize: MAX_DOMAIN_RECORD_NEIGHBORS,
      presentationAnchorBraneId,
      ...(focus.conversationRevision === undefined
        ? {}
        : { conversationRevision: focus.conversationRevision }),
      signal: request.signal,
    }).then((projection) => {
      if (
        this.#disposed ||
        request.signal.aborted ||
        sequence !== this.#domainRecordQuerySequence ||
        operations !== this.options.semanticRecords?.()
      ) return;
      this.#domainRecordNeighborhood = projection;
      if (
        projection.schemaId ===
          SPATIAL_RELEVANCE_RECORD_NEIGHBORHOOD_SCHEMA_ID
      ) {
        this.#domainRecordRelevanceState = projection.federationState;
        this.#domainRecordFreshness = projection.federationState === "unavailable"
          ? "unavailable"
          : "current";
      } else {
        this.#domainRecordRelevanceState = "complete";
        this.#domainRecordFreshness = "current";
      }
      this.refresh();
    }).catch((error: unknown) => {
      if (
        this.#disposed ||
        sequence !== this.#domainRecordQuerySequence
      ) return;
      this.#domainRecordRelevanceState =
        error instanceof SpatialRelevanceQueryError &&
          (error.outcome === "permission_needed" ||
            error.outcome === "indexing_needs_attention")
          ? error.outcome
          : error instanceof SpatialRelevanceQueryError && error.outcome === "no_routes"
            ? "idle"
            : "unavailable";
      // One bounded read only. Preserve a previous result as visibly stale;
      // the same focus key is not retried automatically.
      this.#domainRecordFreshness = this.#domainRecordNeighborhood === null
        ? "unavailable"
        : "degraded";
      this.refresh();
    }).finally(() => {
      window.clearTimeout(timeout);
      if (this.#domainRecordRequest === request) {
        this.#domainRecordRequest = undefined;
      }
    });
  }

  private rebuildDomainRecordIndex(): void {
    this.#domainRecordTargetById.clear();
    const neighborhood = this.#domainRecordNeighborhood;
    const host = this.#domainRecordHost;
    if (neighborhood === null || host === undefined) return;
    const related = new Set(
      neighborhood.edges
        .map((edge) => domainRecordTargetIdentity(
          edge.targetRecordTypeId,
          edge.targetRecordId,
          edge.targetRevision,
        )),
    );
    for (const node of neighborhood.records) {
      const identity = domainRecordTargetIdentity(
        node.recordTypeId,
        node.recordId,
        node.revision,
      );
      const recordType = host.recordType(node.recordTypeId);
      const read = recordType?.presentations.find(
        (candidate) => candidate.operation === "read",
      );
      if (!related.has(identity) || recordType === undefined || read === undefined) {
        continue;
      }
      this.#domainRecordTargetById.set(identity, {
        id: identity,
        node,
        typeLabel: read.title,
        declaringPluginId: recordType.declaringPluginId,
        sourceTitle: semanticProviderLabel(recordType.declaringPluginId),
      });
    }
  }

  private satelliteIsCurrent(id: string): boolean {
    return (
      (this.#satelliteById.has(id) && this.#neighborhoodFreshness === "current") ||
      (this.#domainRecordTargetById.has(id) && this.#domainRecordFreshness === "current")
    );
  }

  private rebuildCards(): void {
    const retainedIds = new Set(this.#items.map((item) => item.id));
    for (const [itemId, card] of this.#cardById) {
      if (!retainedIds.has(itemId)) {
        if (this.#threeRenderer === undefined) {
          if (card.contains(card.ownerDocument.activeElement)) {
            this.#mode.focus({ preventScroll: true });
          }
          card.remove();
        }
        this.#cardById.delete(itemId);
      }
    }
    this.#items.forEach((item, index) => {
      let card = this.#cardById.get(item.id);
      if (card === undefined) {
        card = this.createCard(item.id);
        this.#cardById.set(item.id, card);
        this.#field.append(card);
      }
      // The linear conversation and the spatial scene are alternative
      // projections of the same durable items. Keep the keyed cards mounted so
      // entering spatial mode is instant, but do not place interactive
      // satellites over the ordinary conversation reader.
      card.hidden = !this.#fullSpatial;
      card.classList.toggle("spatial-card--user", item.role === "user");
      card.classList.toggle(
        "spatial-card--assistant",
        item.role === "assistant",
      );
      card.classList.toggle("spatial-card--neutral", item.role === "neutral");
      card.dataset.spatialItemId = item.id;
      const media = this.mediaForItem(item);
      card.setAttribute(
        "aria-label",
        spatialCardAccessibleLabel(item.title, item.summary, media),
      );
      requireCardPart(card, ".spatial-card__title").textContent = item.title;
      requireCardPart(card, ".spatial-card__ordinal").textContent = String(
        index + 1,
      ).padStart(2, "0");
      requireCardPart(card, ".spatial-card__summary").textContent = item.summary;
      renderSpatialMediaStrip(
        requireCardPart(card, ".spatial-card__media"),
        media,
        "spatial-card__thumbnail",
      );
      requireCardPart(card, ".spatial-card__time").textContent =
        formatSpatialTime(item.createdAt);
    });
    const retainedRelatedIds = new Set(this.#satelliteById.keys());
    for (const [braneId, alternative] of this.#relatedButtonById) {
      if (retainedRelatedIds.has(braneId)) continue;
      if (document.activeElement === alternative) this.#alternativeSummary.focus();
      alternative.remove();
      this.#relatedButtonById.delete(braneId);
    }
    let relatedCursor: ChildNode | null = this.#alternativeList.firstChild;
    for (const node of this.#satelliteById.values()) {
      let alternative = this.#relatedButtonById.get(node.braneId);
      if (alternative === undefined) {
        alternative = button("", "spatial-alternative__item");
        alternative.append(element("strong"), element("span"));
        alternative.addEventListener(
          "click",
          () => this.selectSatellite(node.braneId),
          { signal: this.#abort.signal },
        );
        this.#relatedButtonById.set(node.braneId, alternative);
      }
      requireElementPart(alternative, "strong").textContent = node.title;
      requireElementPart(alternative, "span").textContent = node.summary;
      alternative.setAttribute(
        "aria-label",
        `Open related session: ${node.title}`,
      );
      alternative.dataset.spatialBraneId = node.braneId;
      alternative.dataset.spatialSessionId = node.sessionId;
      alternative.dataset.spatialTurnId = node.turnId;
      const disabled = this.#neighborhoodFreshness !== "current";
      if (disabled && document.activeElement === alternative) {
        this.#alternativeSummary.focus();
      }
      alternative.disabled = disabled;
      if (alternative !== relatedCursor) {
        this.#alternativeList.insertBefore(alternative, relatedCursor);
      }
      relatedCursor = alternative.nextSibling;
    }
    this.rebuildReaderSemanticCards();
    this.rebuildDomainRecordCards();
    this.updateRelatedControl();
  }

  private rebuildDomainRecordCards(): void {
    const retainedIds = new Set(this.#domainRecordTargetById.keys());
    for (const [identity, card] of this.#readerDomainRecordCardById) {
      if (retainedIds.has(identity)) continue;
      card.remove();
      this.#readerDomainRecordCardById.delete(identity);
    }
    for (const [identity, control] of this.#relatedDomainRecordButtonById) {
      if (retainedIds.has(identity)) continue;
      control.remove();
      this.#relatedDomainRecordButtonById.delete(identity);
    }
    for (const target of this.#domainRecordTargetById.values()) {
      let card = this.#readerDomainRecordCardById.get(target.id);
      if (card === undefined) {
        card = element("article", "spatial-reader-semantic-card spatial-reader-domain-record-card");
        card.tabIndex = -1;
        const open = button("", "spatial-reader-semantic-card__open");
        card.append(open, this.createFeedbackControls(target.id));
        open.append(
          element("span", "spatial-reader-semantic-card__type"),
          element("strong", "spatial-reader-semantic-card__title"),
          element("span", "spatial-reader-semantic-card__summary"),
          semanticCardDetails(),
        );
        card.addEventListener("mouseenter", () => {
          this.setReaderClusterExpanded(card?.dataset.spatialAnchorId);
          this.previewSatellite(target.id);
        }, { signal: this.#abort.signal });
        card.addEventListener("mouseleave", (event) => {
          if (
            this.readerAnchorForTarget(event.relatedTarget) ===
              card?.dataset.spatialAnchorId
          ) return;
          this.setReaderClusterExpanded();
          this.previewSatellite(undefined);
        }, { signal: this.#abort.signal });
        card.addEventListener("focusin", () => {
          this.setReaderClusterExpanded(card?.dataset.spatialAnchorId);
          this.previewSatellite(target.id);
        }, { signal: this.#abort.signal });
        card.addEventListener("focusout", (event) => {
          if (
            this.readerAnchorForTarget(event.relatedTarget) ===
              card?.dataset.spatialAnchorId
          ) return;
          this.setReaderClusterExpanded();
          this.previewSatellite(undefined);
        }, { signal: this.#abort.signal });
        card.addEventListener(
          "click",
          () => void this.selectDomainRecord(target.id, card),
          { signal: this.#abort.signal },
        );
        this.#readerDomainRecordCardById.set(target.id, card);
        this.#readerSemanticLayer.insertBefore(
          card,
          this.#readerSemanticFooter,
        );
      }
      card.hidden = true;
      card.dataset.spatialDomainRecordId = target.node.recordId;
      card.dataset.spatialDomainRecordTypeId = target.node.recordTypeId;
      card.dataset.spatialRole = "neutral";
      card.inert = this.#domainRecordFreshness !== "current";
      card.querySelector(".spatial-feedback")?.dispatchEvent(new Event("feedbackrefresh"));
      requireElementPart(
        card,
        ".spatial-reader-semantic-card__type",
      ).textContent = target.typeLabel;
      requireElementPart(
        card,
        ".spatial-reader-semantic-card__title",
      ).textContent = target.node.label;
      requireElementPart(
        card,
        ".spatial-reader-semantic-card__summary",
      ).textContent = target.node.summary;
      const provider = semanticProviderLabel(
        this.#domainRecordNeighborhood?.providerPluginId ?? "Core",
      );
      setSemanticCardDetail(card, "role", "record");
      setSemanticCardDetail(card, "session", `r${target.node.revision}`);
      setSemanticCardDetail(card, "provider", provider);
      card.setAttribute(
        "aria-label",
        `Open record: ${target.node.label}. ${target.typeLabel}; revision ` +
          `${target.node.revision}; provider ${provider}.`,
      );

      card.querySelector("button")?.setAttribute("aria-label", card.getAttribute("aria-label") ?? "Open record");
      let alternative = this.#relatedDomainRecordButtonById.get(target.id);
      if (alternative === undefined) {
        alternative = button("", "spatial-alternative__item");
        alternative.append(element("strong"), element("span"));
        alternative.addEventListener(
          "click",
          () => void this.selectDomainRecord(target.id, alternative),
          { signal: this.#abort.signal },
        );
        this.#relatedDomainRecordButtonById.set(target.id, alternative);
      }
      requireElementPart(alternative, "strong").textContent = target.node.label;
      requireElementPart(alternative, "span").textContent = target.node.summary;
      alternative.setAttribute("aria-label", `Open record: ${target.node.label}`);
      alternative.disabled = this.#domainRecordFreshness !== "current";
      this.#alternativeList.append(alternative);
    }
  }

  private rebuildReaderSemanticCards(): void {
    const retainedIds = new Set(this.#satelliteById.keys());
    for (const [braneId, card] of this.#readerSemanticCardById) {
      if (!retainedIds.has(braneId)) {
        card.remove();
        this.#readerSemanticCardById.delete(braneId);
      }
    }
    for (const node of this.#satelliteById.values()) {
      let card = this.#readerSemanticCardById.get(node.braneId);
      if (card === undefined) {
        card = element("article", "spatial-reader-semantic-card");
        card.tabIndex = -1;
        const open = button("", "spatial-reader-semantic-card__open");
        card.append(open, this.createFeedbackControls(node.braneId));
        open.append(
          element("span", "spatial-reader-semantic-card__type"),
          element("strong", "spatial-reader-semantic-card__title"),
          element("span", "spatial-reader-semantic-card__media"),
          element("span", "spatial-reader-semantic-card__summary"),
          semanticCardDetails(),
        );
        card.addEventListener("mouseenter", () => {
          this.setReaderClusterExpanded(card?.dataset.spatialAnchorId);
          this.previewSatellite(node.braneId);
        }, { signal: this.#abort.signal });
        card.addEventListener("mouseleave", (event) => {
          if (this.readerAnchorForTarget(event.relatedTarget) ===
            card?.dataset.spatialAnchorId) return;
          this.setReaderClusterExpanded();
          this.previewSatellite(undefined);
        }, { signal: this.#abort.signal });
        card.addEventListener("focusin", () => {
          this.setReaderClusterExpanded(card?.dataset.spatialAnchorId);
          this.previewSatellite(node.braneId);
        }, { signal: this.#abort.signal });
        card.addEventListener("focusout", (event) => {
          if (this.readerAnchorForTarget(event.relatedTarget) ===
            card?.dataset.spatialAnchorId) return;
          this.setReaderClusterExpanded();
          this.previewSatellite(undefined);
        }, { signal: this.#abort.signal });
        card.addEventListener("keydown", (event) => {
          if (event.key !== "Escape") return;
          event.preventDefault();
          event.stopPropagation();
          this.setReaderClusterExpanded();
          this.previewSatellite(undefined);
        }, { signal: this.#abort.signal });
        card.addEventListener(
          "click",
          () => this.selectSatellite(node.braneId),
          { signal: this.#abort.signal },
        );
        this.#readerSemanticCardById.set(node.braneId, card);
        this.#readerSemanticLayer.insertBefore(
          card,
          this.#readerSemanticFooter,
        );
      }
      card.hidden = true;
      card.dataset.spatialBraneId = node.braneId;
      card.dataset.spatialSessionId = node.sessionId;
      card.dataset.spatialTurnId = node.turnId;
      card.dataset.spatialRole = node.role;
      card.inert = this.#neighborhoodFreshness !== "current";
      card.querySelector(".spatial-feedback")?.dispatchEvent(new Event("feedbackrefresh"));
      card.setAttribute("aria-label", `Open related session: ${node.title}`);
      requireElementPart(
        card,
        ".spatial-reader-semantic-card__type",
      ).textContent = node.role === "user"
        ? "Related question"
        : "Related response";
      requireElementPart(
        card,
        ".spatial-reader-semantic-card__title",
      ).textContent = node.title;
      requireElementPart(
        card,
        ".spatial-reader-semantic-card__summary",
      ).textContent = node.summary;
      const media = this.mediaForSatellite(node);
      renderSpatialMediaStrip(
        requireElementPart(card, ".spatial-reader-semantic-card__media"),
        media,
        "spatial-reader-semantic-card__thumbnail",
      );
      const provider = semanticProviderLabel(
        this.#neighborhood?.providerPluginId ?? "Core",
      );
      setSemanticCardDetail(card, "role", node.role);
      setSemanticCardDetail(
        card,
        "session",
        compactSemanticIdentity(node.sessionId),
        node.sessionId,
      );
      setSemanticCardDetail(card, "provider", provider);
      card.setAttribute(
        "aria-label",
        `${spatialCardAccessibleLabel(
          `Open related session: ${node.title}`,
          node.summary,
          media,
        )} ${node.role} message; ` +
          `session ${compactSemanticIdentity(node.sessionId)}; ` +
          `provider ${provider}.`,
      );
    }
    this.#readerSemanticLayer.dataset.projectionState =
      this.#neighborhoodFreshness;
    if (!this.readerSemanticFallbackEligible()) {
      this.#readerSemanticLayer.hidden = true;
    }
  }

  private updateRelatedControl(): void {
    const relatedCount =
      this.#satelliteById.size + this.#domainRecordTargetById.size;
    this.#alternative.hidden = relatedCount === 0;
    if (relatedCount === 0) {
      this.#alternative.open = false;
    }
    this.#alternativeCount.textContent = String(relatedCount);
    const freshness = this.combinedSemanticFreshness();
    const relatedKind = this.#domainRecordTargetById.size > 0
      ? "semantic object"
      : "semantic conversation";
    const pausedAction = this.#domainRecordTargetById.size > 0
      ? "actions paused"
      : "navigation paused";
    this.#alternative.dataset.projectionState = freshness;
    this.#alternativeLabel.textContent =
      freshness === "current"
        ? "Related"
        : freshness === "refreshing"
          ? "Related · updating"
          : "Related · stale";
    this.#alternativeSummary.setAttribute(
      "aria-label",
      freshness === "current"
        ? `Related ${relatedKind}${relatedCount === 1 ? "" : "s"}, ${relatedCount}`
        : freshness === "refreshing"
          ? `Related ${relatedKind}s updating, ${relatedCount} stale result${relatedCount === 1 ? "" : "s"}; ${pausedAction}`
          : `Related ${relatedKind}s stale, ${relatedCount} result${relatedCount === 1 ? "" : "s"}; ${pausedAction}`,
    );
    this.updateReaderNavigationMode();
  }

  private updateReaderNavigationMode(): void {
    this.#root.dataset.readerSemanticNavigation = "semantic-cards";
  }

  private combinedSemanticFreshness(): SpatialSemanticNeighborhoodFreshness {
    if (
      this.#neighborhoodFreshness === "refreshing" ||
      this.#domainRecordFreshness === "refreshing"
    ) return "refreshing";
    if (
      this.#neighborhoodFreshness === "degraded" ||
      this.#domainRecordFreshness === "degraded"
    ) return "degraded";
    if (
      this.#neighborhoodFreshness === "current" ||
      this.#domainRecordFreshness === "current"
    ) return "current";
    return "unavailable";
  }

  private readerAnchorForTarget(target: EventTarget | null): string | undefined {
    return target instanceof Element
      ? target.closest<HTMLElement>(".spatial-reader-semantic-card")?.dataset
        .spatialAnchorId
      : undefined;
  }

  private setReaderClusterExpanded(anchorId?: string): void {
    for (const card of [
      ...this.#readerSemanticCardById.values(),
      ...this.#readerDomainRecordCardById.values(),
    ]) {
      card.dataset.spatialClusterExpanded = String(
        anchorId !== undefined && card.dataset.spatialAnchorId === anchorId,
      );
    }
  }

  private announceNeighborhoodFreshness(
    previous: SpatialSemanticNeighborhoodFreshness,
  ): void {
    if (previous === this.#neighborhoodFreshness) return;
    const count = this.#satelliteById.size;
    const suffix = `${count} related result${count === 1 ? "" : "s"}`;
    // Loading is announced by the skeleton's status region. Invalidation
    // alone is not a warning, including for screen-reader users.
    this.announce(this.#neighborhoodFreshness === "current"
      ? `${suffix} loaded.`
      : "");
  }

  private createCard(itemId: string): HTMLButtonElement {
    const card = button("", "spatial-card");
    const header = element("span", "spatial-card__header");
    header.append(
      element("strong", "spatial-card__title"),
      element("span", "spatial-card__ordinal"),
    );
    const footer = element("span", "spatial-card__footer");
    footer.append(
      element("span", "spatial-card__projection", "Brane projection"),
      element("span", "spatial-card__time"),
    );
    card.append(
      header,
      element("span", "spatial-card__media"),
      element("span", "spatial-card__summary"),
      footer,
    );
    card.addEventListener("mouseenter", () => this.preview(itemId), {
      signal: this.#abort.signal,
    });
    card.addEventListener("mouseleave", () => this.clearPreview(itemId), {
      signal: this.#abort.signal,
    });
    card.addEventListener("focus", () => this.preview(itemId), {
      signal: this.#abort.signal,
    });
    card.addEventListener("click", () => {
      // SpatialConversation owns clicks after this card moves into CSS3D.
      // Keeping this listener reader-only prevents one activation from being
      // handled twice while retaining the bounded legacy fallback.
      if (!this.#fullSpatial) this.toggleSelection(itemId);
    }, { signal: this.#abort.signal });
    return card;
  }

  private syncRendererProjection(): void {
    const renderer = this.#threeRenderer;
    if (renderer === undefined) {
      return;
    }
    const primary: SpatialRendererPrimary[] = [];
    const primaryIdByBraneId = new Map<string, string>();
    const semanticFocus = this.surface.getSemanticFocus?.();
    const currentSessionId = semanticFocus?.sessionId ??
      this.#neighborhood?.focusSessionId ??
      this.#domainRecordNeighborhood?.focusSessionId ??
      `view:${this.surface.viewId}`;
    const currentSourceTitle = semanticFocus?.sourceTitle ??
      "Current conversation";
    for (const item of this.#items) {
      const card = this.#cardById.get(item.id);
      if (card === undefined) {
        continue;
      }
      primary.push({
        id: item.id,
        type: item.type,
        role: item.role,
        title: item.title,
        summary: item.summary,
        createdAt: item.createdAt,
        sourceId: `conversation:${item.target?.sessionId ?? currentSessionId}`,
        sourceTitle: currentSourceTitle,
        sourceKind: "conversation",
        media: spatialRendererMedia(this.mediaForItem(item)),
        files: spatialRendererFiles(this.filesForItem(item)),
        element: item.element,
        cardElement: card,
      });
      if (item.braneId !== undefined) {
        primaryIdByBraneId.set(item.braneId, item.id);
      }
    }
    // Retain an invalidated projection only in the explicitly stale Related
    // list. Semantic particles are eligible presentation targets only while
    // the exact Core projection is current.
    const satelliteCandidates: SpatialRendererSatellite[] = [];
    if (this.#neighborhoodFreshness === "current") {
      satelliteCandidates.push(...[...this.#satelliteById.values()].map((node) => ({
            ...spatialSatelliteMedia(this.mediaForSatellite(node)),
            id: node.braneId,
            type:
              node.role === "user" ? "Related question" : "Related response",
            title: node.title,
            summary: node.summary,
            role: node.role,
            accent: accentForRole(node.role),
            sessionId: node.sessionId,
            sourceId: `conversation:${node.sessionId}`,
            sourceTitle: node.title,
            sourceKind: "conversation" as const,
            media: spatialRendererMedia(this.mediaForSatellite(node)),
            files: spatialRendererFiles(this.filesForSatellite(node)),
            readerElement: this.#readerSemanticCardById.get(node.braneId),
          })));
    }
    if (this.#domainRecordFreshness === "current") {
      satelliteCandidates.push(...[...this.#domainRecordTargetById.values()].map(
        (target) => ({
          id: target.id,
          type: target.typeLabel,
          title: target.node.label,
          summary: target.node.summary,
          role: "neutral" as const,
          accent: accentForRole("neutral"),
          sourceId: `module:${target.declaringPluginId}`,
          sourceTitle: target.sourceTitle,
          sourceKind: "module" as const,
          readerElement: this.#readerDomainRecordCardById.get(target.id),
        }),
      ));
    }
    const relations: SpatialRendererRelation[] = [];
    for (
      const edge of this.#neighborhoodFreshness === "current"
        ? (this.#neighborhood?.edges ?? [])
        : []
    ) {
      const sourcePrimary = primaryIdByBraneId.get(edge.sourceBraneId);
      if (
        sourcePrimary !== undefined &&
        this.#satelliteById.has(edge.targetBraneId)
      ) {
        relations.push({
          anchorId: sourcePrimary,
          satelliteId: edge.targetBraneId,
          similarity: edge.score,
          rank: edge.rank,
          streamOrder: 0,
        });
      }
    }
    if (this.#domainRecordFreshness === "current") {
      for (const edge of this.#domainRecordNeighborhood?.edges ?? []) {
        const sourcePrimary = primaryIdByBraneId.get(edge.sourceBraneId);
        const targetIdentity = domainRecordTargetIdentity(
          edge.targetRecordTypeId,
          edge.targetRecordId,
          edge.targetRevision,
        );
        if (
          sourcePrimary !== undefined &&
          this.#domainRecordTargetById.has(targetIdentity)
        ) {
          relations.push({
            anchorId: sourcePrimary,
            satelliteId: targetIdentity,
            similarity: edge.score,
            rank: edge.rank,
            streamOrder: 1,
          });
        }
      }
    }
    const connectedSatelliteIds = new Set(
      relations.map((relation) => relation.satelliteId),
    );
    const satellites = satelliteCandidates.filter((satellite) =>
      connectedSatelliteIds.has(satellite.id)
    );
    const projection: SpatialRendererProjection = {
      readerRoot: this.surface.readerRoot,
      composerRoot: this.surface.composerRoot,
      primary,
      satellites,
      relations,
    };
    renderer.syncProjection(projection);
    renderer.setMode(this.#fullSpatial ? this.#layoutMode : "reader");
  }

  private syncRendererInteraction(): void {
    const interaction: SpatialRendererInteraction = {
      hoveredPrimaryId: this.#hoveredId,
      selectedPrimaryId: this.#selectedId,
      hoveredSatelliteId: this.#hoveredSatelliteId,
      selectedSatelliteId: this.#selectedSatelliteId,
    };
    this.#threeRenderer?.setInteraction(interaction);
  }

  private previewSatellite(satelliteId: string | undefined): void {
    if (satelliteId === undefined && this.#fullSpatial && this.#hoveredSatelliteId) return;
    if (satelliteId !== undefined && !this.satelliteIsCurrent(satelliteId)) {
      satelliteId = undefined;
    }
    if (
      satelliteId !== undefined &&
      !this.#satelliteById.has(satelliteId) &&
      !this.#domainRecordTargetById.has(satelliteId)
    ) {
      return;
    }
    if (this.#hoveredSatelliteId === satelliteId) {
      return;
    }
    this.#hoveredSatelliteId = satelliteId;
    if (satelliteId !== undefined) {
      this.#hoveredId = undefined;
    }
    this.renderInspector();
    this.syncRendererInteraction();
  }

  private async selectSatellite(satelliteId: string): Promise<void> {
    if (this.#domainRecordTargetById.has(satelliteId)) {
      await this.selectDomainRecord(
        satelliteId,
        this.#readerDomainRecordCardById.get(satelliteId),
      );
      return;
    }
    if (this.#neighborhoodFreshness !== "current") {
      this.announce("Related conversations are stale; navigation is paused.");
      return;
    }
    const node = this.#satelliteById.get(satelliteId);
    if (node === undefined) {
      return;
    }
    this.#selectedId = undefined;
    this.#selectedSatelliteId = satelliteId;
    this.renderInspector();
    this.updateCardStates();
    this.syncRendererInteraction();
    this.#threeRenderer?.focus(satelliteId);
    this.#alternative.open = false;
    const navigationSequence = ++this.#semanticNavigationSequence;
    let navigated = false;
    try {
      navigated = await this.surface.navigateToTarget({
        sessionId: node.sessionId,
        messageBraneId: node.braneId,
        turnId: node.turnId,
      });
    } catch {
      navigated = false;
    }
    if (
      this.#disposed ||
      navigationSequence !== this.#semanticNavigationSequence
    ) {
      return;
    }
    this.announce(
      navigated
        ? `Opened related session: ${node.title}.`
        : `Could not open the exact related message: ${node.title}.`,
    );
  }

  private async selectPrimary(itemId: string): Promise<void> {
    const item = this.#itemById.get(itemId);
    if (item?.target === undefined) {
      this.toggleSelection(itemId);
      return;
    }
    this.#selectedId = undefined;
    this.#selectedSatelliteId = undefined;
    this.#alternative.open = false;
    // The exact-message host observer can acknowledge navigation only after
    // the canonical reader is visible. Restore it before publishing the
    // already validated target; the host owns URL state and auto-scroll.
    this.exitFullSpatial(false);
    const navigationSequence = ++this.#semanticNavigationSequence;
    let navigated = false;
    try {
      navigated = await this.surface.navigateToTarget(item.target);
    } catch {
      navigated = false;
    }
    if (
      this.#disposed ||
      navigationSequence !== this.#semanticNavigationSequence
    ) {
      return;
    }
    this.announce(
      navigated
        ? `Opened conversation message: ${item.title}.`
        : `Could not open the exact conversation message: ${item.title}.`,
    );
  }

  private async selectDomainRecord(
    identity: string,
    trigger?: HTMLElement,
  ): Promise<void> {
    if (this.#domainRecordFreshness !== "current") {
      this.announce("Related records are stale; record actions are paused.");
      return;
    }
    const target = this.#domainRecordTargetById.get(identity);
    const host = this.#domainRecordHost;
    if (target === undefined || host === undefined) return;
    this.#selectedId = undefined;
    this.#selectedSatelliteId = identity;
    this.renderInspector();
    this.updateCardStates();
    this.syncRendererInteraction();
    this.#threeRenderer?.focus(identity);
    this.#alternative.open = false;
    const opened = await host.openRecord(
      target.node.recordTypeId,
      target.node.recordId,
      trigger,
    );
    if (!this.#disposed) {
      this.announce(
        opened
          ? `Opened record: ${target.node.label}.`
          : `Could not open the current record: ${target.node.label}.`,
      );
    }
  }

  private toggleMode(): void {
    if (this.#fullSpatial) {
      this.exitFullSpatial(true);
    } else {
      this.enterFullSpatial();
    }
  }

  private enterFullSpatial(): void {
    if (this.#fullSpatial || this.#disposed) {
      return;
    }
    if (this.#reducedMotion?.matches === true) {
      this.updateModeControl(false);
      this.updateStatus();
      this.announce(
        "Full spatial mode is unavailable while reduced motion is requested. The linear reader remains operable.",
      );
      return;
    }
    const renderer = this.#threeRenderer;
    if (renderer === undefined) {
      this.updateModeControl(false);
      this.updateStatus();
      this.announce(
        "3D spatial mode is unavailable because WebGL or WebGPU acceleration is unavailable. Reader semantic artifacts remain available.",
      );
      return;
    }
    if (this.#gpuOmittedSemanticIds.size > 0) {
      this.updateModeControl(false);
      this.updateStatus();
      this.announce(
        "3D spatial mode is unavailable because labeled semantic projection could not initialize. Reader semantic artifacts remain available.",
      );
      return;
    }
    const focused =
      document.activeElement instanceof HTMLElement ? document.activeElement : null;
    this.#readerRestore = {
      readerHidden: this.surface.readerRoot.getAttribute("hidden"),
      readerInert: this.surface.readerRoot.inert,
      readerAriaHidden: this.surface.readerRoot.getAttribute("aria-hidden"),
      composerHidden: this.surface.composerRoot.getAttribute("hidden"),
      composerInert: this.surface.composerRoot.inert,
      composerAriaHidden: this.surface.composerRoot.getAttribute("aria-hidden"),
      focused,
    };
    renderer.captureReaderTransition();
    this.#fullSpatial = true;
    this.#root.classList.add("spatial-enhancement--full");
    // The full scene owns a different viewport from the reader grid. Resize
    // synchronously while the measured reader elements still exist so both
    // layers begin in one coordinate system on the first animation frame.
    renderer.resize();
    this.hideReaderSemanticFallback();
    this.surface.readerRoot.hidden = true;
    this.surface.readerRoot.inert = true;
    this.surface.readerRoot.setAttribute("aria-hidden", "true");
    this.surface.composerRoot.hidden = true;
    this.surface.composerRoot.inert = true;
    this.surface.composerRoot.setAttribute("aria-hidden", "true");
    renderer.setMode(this.#layoutMode);
    this.setCardsHidden(false);
    this.renderInspector();
    this.updateModeControl(true);
    this.#layout.hidden = false;
    this.#rotateLeft.hidden = true;
    this.#rotateRight.hidden = true;
    this.#zoomOut.hidden = true;
    this.#zoomIn.hidden = true;
    this.announce(`Full spatial ${this.#layoutMode} layout active.`);
    this.updateStatus();
    this.scheduleLayout();
    queueMicrotask(() => this.#heading.focus());
  }

  private exitFullSpatial(restoreFocus: boolean): void {
    if (!this.#fullSpatial) {
      return;
    }
    this.#fullSpatial = false;
    const restore = this.#readerRestore;
    this.#readerRestore = undefined;
    if (restore !== undefined) {
      restoreAttribute(this.surface.readerRoot, "hidden", restore.readerHidden);
      this.surface.readerRoot.inert = restore.readerInert;
      restoreAttribute(
        this.surface.readerRoot,
        "aria-hidden",
        restore.readerAriaHidden,
      );
      restoreAttribute(this.surface.composerRoot, "hidden", restore.composerHidden);
      this.surface.composerRoot.inert = restore.composerInert;
      restoreAttribute(
        this.surface.composerRoot,
        "aria-hidden",
        restore.composerAriaHidden,
      );
    }
    this.#root.classList.remove("spatial-enhancement--full");
    this.#threeRenderer?.setMode("reader");
    this.setCardsHidden(true);
    this.#hoveredId = undefined;
    this.#hoveredSatelliteId = undefined;
    this.renderInspector();
    this.updateModeControl(false);
    this.#layout.hidden = true;
    this.#rotateLeft.hidden = true;
    this.#rotateRight.hidden = true;
    this.#zoomOut.hidden = true;
    this.#zoomIn.hidden = true;
    this.announce("DOM reader restored.");
    this.updateStatus();
    this.scheduleLayout();
    if (restoreFocus) {
      queueMicrotask(() => {
        if (restore?.focused?.isConnected === true) {
          restore.focused.focus();
        } else {
          this.#mode.focus();
        }
      });
    }
  }

  private toggleLayout(): void {
    this.#layoutMode = this.#layoutMode === "helix" ? "sphere" : "helix";
    this.#layout.textContent = `Layout: ${this.#layoutMode}`;
    if (this.#fullSpatial) {
      this.#threeRenderer?.setMode(this.#layoutMode);
    }
    this.announce(`${this.#layoutMode} layout active.`);
    this.scheduleLayout();
  }

  private setCardsHidden(hidden: boolean): void {
    for (const card of this.#cardById.values()) {
      card.hidden = hidden;
    }
  }

  private updateModeControl(fullSpatial: boolean): void {
    const rendererPending =
      !fullSpatial &&
      !this.#rendererSettled &&
      this.#reducedMotion?.matches !== true;
    this.#rendererLoading.hidden = !rendererPending;
    this.#toolbar.setAttribute("aria-busy", String(rendererPending));
    if (!fullSpatial && this.#reducedMotion?.matches === true) {
      this.#mode.textContent = "Spatial unavailable";
      this.#mode.setAttribute("aria-pressed", "false");
      this.#mode.setAttribute(
        "aria-description",
        "Unavailable because reduced motion is requested; the linear reader remains available.",
      );
      this.#mode.disabled = true;
      return;
    }
    if (!fullSpatial && !this.#rendererSettled) {
      this.#mode.textContent = "Checking spatial";
      this.#mode.setAttribute("aria-pressed", "false");
      this.#mode.setAttribute(
        "aria-description",
        "Checking WebGL or WebGPU acceleration availability.",
      );
      this.#mode.disabled = true;
      return;
    }
    if (!fullSpatial && this.#threeRenderer === undefined) {
      this.#mode.textContent = "Spatial unavailable";
      this.#mode.setAttribute("aria-pressed", "false");
      this.#mode.setAttribute(
        "aria-description",
        "Unavailable because WebGL or WebGPU acceleration is unavailable; reader semantic artifacts remain available.",
      );
      this.#mode.disabled = true;
      return;
    }
    if (!fullSpatial && this.#gpuOmittedSemanticIds.size > 0) {
      this.#mode.textContent = "Spatial unavailable";
      this.#mode.setAttribute("aria-pressed", "false");
      this.#mode.setAttribute(
        "aria-description",
        "Unavailable because labeled semantic projection could not initialize; reader semantic artifacts remain available.",
      );
      this.#mode.disabled = true;
      return;
    }
    const label = fullSpatial ? "Exit spatial" : "Enter spatial";
    this.#mode.textContent = label;
    this.#mode.setAttribute("aria-pressed", fullSpatial ? "true" : "false");
    this.#mode.removeAttribute("aria-description");
    this.#mode.disabled = false;
  }

  private preview(itemId: string): void {
    this.#hoveredId = itemId;
    this.#hoveredSatelliteId = undefined;
    this.renderInspector();
    this.syncRendererInteraction();
  }

  private clearPreview(itemId: string): void {
    if (this.#hoveredId === itemId) {
      this.#hoveredId = undefined;
      this.renderInspector();
      this.syncRendererInteraction();
    }
  }

  private toggleSelection(itemId: string): void {
    this.#selectedSatelliteId = undefined;
    this.#selectedId = this.#selectedId === itemId ? undefined : itemId;
    this.renderInspector();
    this.updateCardStates();
    this.syncRendererInteraction();
    if (this.#selectedId === undefined) {
      this.#threeRenderer?.clearFocus();
    } else if (this.#fullSpatial) {
      this.#threeRenderer?.focus(itemId);
    }
    const item = this.#itemById.get(itemId);
    this.announce(
      this.#selectedId === undefined
        ? "Spatial selection cleared."
        : `${item?.title ?? "Semantic object"} selected.`,
    );
  }

  private clearSelection(): void {
    if (
      this.#selectedId === undefined &&
      this.#selectedSatelliteId === undefined
    ) {
      return;
    }
    this.#selectedId = undefined;
    this.#selectedSatelliteId = undefined;
    this.renderInspector();
    this.updateCardStates();
    this.syncRendererInteraction();
    this.#threeRenderer?.clearFocus();
    this.announce("Spatial selection cleared.");
  }

  private feedbackSubject(identity: string): FeedbackSubject | undefined {
    const message = this.#satelliteById.get(identity);
    const record = this.#domainRecordTargetById.get(identity)?.node;
    const projection = message ? this.#neighborhood : this.#domainRecordNeighborhood;
    if (!projection || !("focusVersionId" in projection) || !projection.focusVersionId ||
      !this.satelliteIsCurrent(identity)) return undefined;
    const authorityId = "ai.branespace.core.conversations/local";
    const target = message
      ? { authorityId, braneId: message.braneId, versionId: message.braneId }
      : record && "relevance" in record
        ? { authorityId: (record as import("../../contracts/spatial").SpatialRelevanceRecordNode).relevance.authorityId,
            braneId: record.recordId, versionId: record.versionBraneId }
        : undefined;
    if (!target) return undefined;
    return { context: { authorityId, braneId: projection.focusSessionId,
      versionId: projection.focusVersionId as string }, target, kind: "context_usefulness" };
  }

  private createFeedbackControls(identity: string): HTMLElement {
    return feedbackControls({ operations: () => this.options.feedback?.(),
      subject: () => this.feedbackSubject(identity), signal: this.#abort.signal,
      changed: () => this.options.onFeedbackChanged?.() });
  }

  private renderInspector(): void {
    this.#inspector.replaceChildren();
    if (!this.#fullSpatial) {
      this.#inspector.hidden = true;
      this.updateCardStates();
      return;
    }
    const hoverActive =
      this.#hoveredId !== undefined || this.#hoveredSatelliteId !== undefined;
    const primaryId = this.#hoveredId ?? (
      hoverActive ? undefined : this.#selectedId
    );
    const satelliteId = this.#hoveredSatelliteId ?? (
      hoverActive ? undefined : this.#selectedSatelliteId
    );
    const item = this.#itemById.get(primaryId ?? "");
    const satellite = this.#satelliteById.get(satelliteId ?? "");
    const recordTarget = this.#domainRecordTargetById.get(satelliteId ?? "");
    this.#inspector.hidden =
      item === undefined && satellite === undefined && recordTarget === undefined;
    if (
      item === undefined &&
      satellite === undefined &&
      recordTarget === undefined
    ) {
      this.updateCardStates();
      return;
    }
    if (item !== undefined) {
      const state = this.#selectedId === item.id ? "Locked selection" : "Preview";
      this.#inspector.append(
        element("p", "spatial-inspector__eyebrow", state),
        element("h4", "", item.title),
        element("p", "spatial-inspector__summary", item.summary),
        facts([
          ["Type", item.type],
          ["Role", item.role],
        ]),
      );
    } else if (satellite !== undefined) {
      const state =
        this.#selectedSatelliteId === satellite.braneId
          ? "Related session"
          : "Semantic preview";
      this.#inspector.append(
        element("p", "spatial-inspector__eyebrow", state),
        element("h4", "", satellite.title),
        element("p", "spatial-inspector__summary", satellite.summary),
        facts([
          ["Role", satellite.role],
          ["Session", satellite.sessionId],
          ["Provider", this.#neighborhood?.providerPluginId ?? "Core"],
        ]),
      );
    } else if (recordTarget !== undefined) {
      const state = this.#selectedSatelliteId === recordTarget.id
        ? "Record selected"
        : "Record preview";
      this.#inspector.append(
        element("p", "spatial-inspector__eyebrow", state),
        element("h4", "", recordTarget.node.label),
        element("p", "spatial-inspector__summary", recordTarget.node.summary),
        facts([
          ["Type", recordTarget.typeLabel],
          ["Revision", String(recordTarget.node.revision)],
          [
            "Provider",
            this.#domainRecordNeighborhood?.providerPluginId ?? "Core",
          ],
        ]),
      );
    }
    if (satelliteId && (satellite || recordTarget)) {
      this.#inspector.append(this.createFeedbackControls(satelliteId));
    }
    this.updateCardStates();
  }

  private updateCardStates(): void {
    for (const [itemId, card] of this.#cardById) {
      const selected = itemId === this.#selectedId;
      const previewed = itemId === this.#hoveredId;
      card.classList.toggle("spatial-card--selected", selected);
      card.classList.toggle("spatial-card--preview", previewed && !selected);
      card.setAttribute("aria-pressed", selected ? "true" : "false");
    }
    for (const [braneId, card] of this.#readerSemanticCardById) {
      card.dataset.spatialPreviewed = String(
        braneId === this.#hoveredSatelliteId,
      );
    }
    for (const [identity, card] of this.#readerDomainRecordCardById) {
      card.dataset.spatialPreviewed = String(
        identity === this.#hoveredSatelliteId,
      );
    }
    this.syncRendererInteraction();
  }

  private updateStatus(): void {
    const emptyConversation = this.surface.getSemanticFocus !== undefined &&
      this.surface.getSemanticFocus() === undefined;
    const projectionsAvailable =
      this.#itemProjectionAvailable && this.#neighborhoodProjectionAvailable;
    const freshness = this.combinedSemanticFreshness();
    const updating = !emptyConversation && projectionsAvailable && freshness === "refreshing";
    // Keep usable results visible when another source is loading. With no
    // usable cards, the placeholders occupy the actual particles field.
    this.#semanticLoading.hidden = !updating || this.readerSemanticFallbackEligible();
    if (updating) {
      this.#root.setAttribute("aria-busy", "true");
    } else {
      this.#root.removeAttribute("aria-busy");
    }
    this.#status.dataset.semanticState = projectionsAvailable ? freshness : "unavailable";
    this.#status.dataset.rendererState = !this.#rendererSettled
      ? "pending"
      : this.#threeRenderer === undefined ? "reader-only" : "accelerated";

    const messageProblem = this.#neighborhoodFreshness === "refreshing"
      ? undefined
      : this.surface.getSemanticNeighborhoodProblem?.();
    const recordProblem = this.#domainRecordFreshness === "refreshing"
      ? "idle"
      : this.#domainRecordRelevanceState;
    const indexingNeedsAttention = messageProblem === "indexing_needs_attention" ||
      recordProblem === "indexing_needs_attention";
    const permissionNeeded = messageProblem === "permission_needed" ||
      recordProblem === "permission_needed";
    this.#relevancePermissions.hidden = emptyConversation || updating || !permissionNeeded;
    const failure = !projectionsAvailable || messageProblem === "unavailable" ||
      recordProblem === "unavailable";
    const unavailableSources = [
      ...(messageProblem === "unavailable" ? ["Related conversations"] : []),
      ...(recordProblem === "unavailable" ? ["Related records"] : []),
    ];
    const message = emptyConversation || updating
      ? ""
      : indexingNeedsAttention
        ? "Related items are paused after an indexing request could not be confirmed. Indexing needs recovery; you can continue chatting."
        : failure
          ? unavailableSources.length > 0
            ? `${unavailableSources.join(" and ")} could not be checked.`
            : "The related-item view could not be displayed."
          : permissionNeeded
            ? "Allow access to your selected sources in Settings → Permissions to load related items."
            : "";
    // Reuse the conversation notice, and avoid re-announcing it on every
    // render. Freshness and graphics fallback alone are never warnings.
    if ((this.#status.querySelector(".agentic-notice__message")?.textContent ?? "") !== message) {
      this.#status.replaceChildren();
      if (message !== "") {
        this.#status.append(feedbackNotice(
          message,
          failure && !indexingNeedsAttention ? "error" : "warning",
        ));
        if (failure && !indexingNeedsAttention &&
          (this.surface.refreshSemanticNeighborhood !== undefined ||
            this.options.semanticRecords?.() !== undefined)) {
          const retry = button("Try again", "spatial-control spatial-retrieval-retry");
          retry.addEventListener("click", () => {
            this.surface.refreshSemanticNeighborhood?.();
            this.invalidateDomainRecordProjection();
          }, { signal: this.#abort.signal });
          this.#status.append(retry);
        }
      }
    }
    this.#status.hidden = message === "";
    this.scheduleLayout();
  }

  private handleReducedMotionChange(): void {
    if (this.#disposed) return;
    if (this.#reducedMotion?.matches !== true) {
      this.updateModeControl(this.#fullSpatial);
      this.updateStatus();
      return;
    }
    if (!this.#fullSpatial) {
      this.updateModeControl(false);
      this.updateStatus();
      return;
    }
    this.exitFullSpatial(true);
    this.announce(
      "Reduced motion requested. The linear reader and composer were restored.",
    );
  }

  private handleAccelerationLoss(): void {
    if (this.#disposed || this.#accelerationLost) return;
    this.#accelerationLost = true;
    this.#rendererSettled = true;
    const renderer = this.#threeRenderer;
    this.#threeRenderer = undefined;
    renderer?.dispose();
    this.#gpuOmittedSemanticIds.clear();
    if (this.#fullSpatial) {
      this.exitFullSpatial(true);
    } else {
      this.updateModeControl(false);
      this.updateStatus();
      this.scheduleLayout();
    }
    this.announce(
      "WebGL acceleration was lost. The linear reader and composer remain operable.",
    );
  }

  private scheduleLayout(): void {
    if (this.#disposed || this.#layoutFrame !== undefined) {
      return;
    }
    this.#layoutFrame = requestFrame(() => {
      this.#layoutFrame = undefined;
      if (this.#threeRenderer !== undefined) {
        this.#threeRenderer.resize();
        this.#threeRenderer.refreshAnchors();
        this.layoutReaderSemanticFallback();
        this.updateFieldTransform();
      } else {
        this.layoutCards();
      }
    });
  }

  private layoutCards(): void {
    if (this.#fullSpatial) {
      this.layoutFullSpatial();
    } else {
      this.layoutReaderSatellites();
    }
    this.updateFieldTransform();
  }

  private readerSemanticFallbackEligible(): boolean {
    return !this.#fullSpatial &&
      ((this.#neighborhoodFreshness === "current" && this.#satelliteById.size > 0) ||
        (this.#domainRecordFreshness === "current" &&
          this.#domainRecordTargetById.size > 0));
  }

  private hideReaderSemanticFallback(): void {
    this.setReaderClusterExpanded();
    this.#readerSemanticLayer.hidden = true;
    this.#readerSemanticFooter.hidden = true;
    for (const card of this.#readerSemanticCardById.values()) {
      card.hidden = true;
    }
    for (const card of this.#readerDomainRecordCardById.values()) {
      card.hidden = true;
    }
  }

  private layoutReaderSemanticFallback(): void {
    this.hideReaderSemanticFallback();
    this.#readerSemanticLayer.dataset.projectionState =
      this.combinedSemanticFreshness();
    const fieldRect = this.#field.getBoundingClientRect();
    const readerRect = this.surface.readerRoot.getBoundingClientRect();
    if (
      fieldRect.width <= 0 ||
      fieldRect.height <= 0 ||
      readerRect.width <= 0 ||
      readerRect.height <= 0
    ) {
      return;
    }
    const dedicatedGrid = !this.#fullSpatial &&
      fieldRect.right <= readerRect.left + 1;
    this.#root.dataset.readerLayout = dedicatedGrid ? "grid" : "ambient";
    this.#semanticLoading.style.gridTemplateColumns =
      `repeat(${fieldRect.width >= 552 ? 2 : 1}, minmax(0, 1fr))`;
    if (!this.readerSemanticFallbackEligible()) return;

    const itemByBraneId = new Map<string, SpatialSemanticItem>();
    const occupied: SemanticScreenRect[] = [];
    const contentRects: SemanticScreenRect[] = [];
    for (const item of this.#items) {
      if (item.braneId !== undefined) itemByBraneId.set(item.braneId, item);
      const itemRect = item.element.getBoundingClientRect();
      appendVisibleScreenRect(occupied, itemRect);
      appendVisibleScreenRect(contentRects, itemRect);
    }
    for (const control of this.surface.readerRoot.querySelectorAll<HTMLElement>(
      READER_INTERACTIVE_SELECTOR,
    )) {
      appendVisibleScreenRect(occupied, control.getBoundingClientRect());
    }
    const composerRect = this.surface.composerRoot.getBoundingClientRect();
    appendVisibleScreenRect(occupied, composerRect);
    appendVisibleScreenRect(contentRects, composerRect);
    const contentColumn = readerContentColumnExclusion(
      readerRect,
      contentRects,
    );
    if (contentColumn !== undefined) occupied.push(contentColumn);
    appendVisibleScreenRect(occupied, this.#toolbar.getBoundingClientRect());
    appendVisibleScreenRect(occupied, this.#alternative.getBoundingClientRect());

    const placed: SemanticScreenRect[] = [];
    const eligibleRelations: ReaderSemanticCandidate[] = [];
    if (this.#neighborhoodFreshness === "current") {
      for (const edge of this.#neighborhood?.edges ?? []) {
        const item = itemByBraneId.get(edge.sourceBraneId);
        const node = this.#satelliteById.get(edge.targetBraneId);
        const card = this.#readerSemanticCardById.get(edge.targetBraneId);
        if (node === undefined || card === undefined) {
          continue;
        }
        if (item === undefined && !dedicatedGrid) {
          continue;
        }
        const anchorRect = item?.element.getBoundingClientRect();
        if (
          !dedicatedGrid &&
          anchorRect !== undefined &&
          !screenRectsOverlapVertically(anchorRect, readerRect)
        ) continue;
        eligibleRelations.push({
          anchorId: edge.sourceBraneId,
          satelliteId: edge.targetBraneId,
          similarity: edge.score,
          rank: edge.rank,
          streamOrder: 0,
          edge,
          item,
          card,
          anchorRect,
        });
      }
    }
    if (this.#domainRecordFreshness === "current") {
      for (const edge of this.#domainRecordNeighborhood?.edges ?? []) {
        const item = itemByBraneId.get(edge.sourceBraneId);
        const identity = domainRecordTargetIdentity(
          edge.targetRecordTypeId,
          edge.targetRecordId,
          edge.targetRevision,
        );
        const target = this.#domainRecordTargetById.get(identity);
        const card = this.#readerDomainRecordCardById.get(identity);
        if (target === undefined || card === undefined) {
          continue;
        }
        if (item === undefined && !dedicatedGrid) {
          continue;
        }
        const anchorRect = item?.element.getBoundingClientRect();
        if (
          !dedicatedGrid &&
          anchorRect !== undefined &&
          !screenRectsOverlapVertically(anchorRect, readerRect)
        ) continue;
        eligibleRelations.push({
          anchorId: edge.sourceBraneId,
          satelliteId: identity,
          similarity: edge.score,
          rank: edge.rank,
          streamOrder: 1,
          edge: { score: edge.score },
          item,
          card,
          anchorRect,
        });
      }
    }
    const readerCandidatePool = dedicatedGrid
      ? rankReaderSemanticRelations(eligibleRelations)
      : selectReaderSemanticRelations(
        eligibleRelations,
        eligibleRelations.length,
      );
    if (dedicatedGrid) {
      this.layoutDedicatedReaderSemanticGrid(readerCandidatePool, fieldRect);
      return;
    }
    this.#readerSemanticLayer.style.gridTemplateColumns = "";
    this.#readerSemanticFooter.hidden = true;
    for (const card of [
      ...this.#readerSemanticCardById.values(),
      ...this.#readerDomainRecordCardById.values(),
    ]) {
      card.style.order = "";
      card.style.gridColumn = "";
      card.style.gridRow = "";
    }
    const candidatesByAnchor = new Map<
      string,
      Array<(typeof readerCandidatePool)[number]>
    >();
    for (const candidate of readerCandidatePool) {
      const cluster = candidatesByAnchor.get(candidate.anchorId) ?? [];
      cluster.push(candidate);
      candidatesByAnchor.set(candidate.anchorId, cluster);
    }
    const successfulClusters: Array<{
      readonly candidates: Array<(typeof readerCandidatePool)[number]>;
      readonly layout: ReaderArtifactLayout;
      readonly side: -1 | 1;
    }> = [];
    let placedCardCount = 0;
    for (const candidates of candidatesByAnchor.values()) {
      const candidate = candidates[0];
      if (candidate === undefined) continue;
      const { item, anchorRect } = candidate;
      if (item === undefined || anchorRect === undefined) continue;
      const visibleTop = Math.max(anchorRect.top, readerRect.top);
      const visibleBottom = Math.min(anchorRect.bottom, readerRect.bottom);
      const layout = placeReaderSemanticArtifact({
        anchor: {
          side: item.role === "user" ? -1 : 1,
          screenY: (visibleTop + visibleBottom) * 0.5,
          rect: anchorRect,
          readerRect,
        },
        viewport: fieldRect,
        occupied,
        artifacts: placed,
      });
      if (layout === undefined) continue;

      placed.push(layout.rect);
      const side: -1 | 1 = layout.centerX < anchorRect.left
        ? -1
        : layout.centerX > anchorRect.right
          ? 1
          : item.role === "user"
            ? -1
            : 1;
      successfulClusters.push({
        candidates,
        layout,
        side,
      });
      placedCardCount += candidates.length;
    }
    for (const { candidates, layout, side } of successfulClusters) {
      candidates.forEach((candidate, clusterIndex) => {
        const { edge, card } = candidate;
        const presentation = readerArtifactPresentation(
          clusterIndex,
          candidates.length,
          edge.score,
        );
        const collapsed = readerArtifactClusterTransform(
          clusterIndex,
          candidates.length,
          side,
          false,
        );
        const expanded = readerArtifactClusterTransform(
          clusterIndex,
          candidates.length,
          side,
          true,
        );
        card.style.left = `${layout.rect.left - fieldRect.left}px`;
        card.style.top = `${layout.rect.top - fieldRect.top}px`;
        card.style.width = `${layout.width}px`;
        card.style.height = `${layout.height}px`;
        card.dataset.spatialAnchorId = candidate.anchorId;
        card.dataset.spatialClusterIndex = String(clusterIndex);
        card.dataset.spatialClusterCount = String(candidates.length);
        card.dataset.spatialClusterExpanded = "false";
        card.dataset.spatialDepthBand = presentation.band;
        card.style.setProperty("--spatial-reader-depth", `${presentation.cssDepthPx}px`);
        card.style.setProperty("--spatial-reader-scale", String(presentation.scale));
        card.style.setProperty("--spatial-reader-opacity", String(presentation.opacity));
        card.style.setProperty("--spatial-reader-stack-order", String(candidates.length - clusterIndex));
        card.style.setProperty("--spatial-reader-collapsed-x", `${collapsed.x}px`);
        card.style.setProperty("--spatial-reader-collapsed-y", `${collapsed.y}px`);
        card.style.setProperty("--spatial-reader-collapsed-rotation", `${collapsed.rotationDegrees}deg`);
        card.style.setProperty("--spatial-reader-expanded-x", `${expanded.x}px`);
        card.style.setProperty("--spatial-reader-expanded-y", `${expanded.y}px`);
        card.style.setProperty("--spatial-reader-expanded-rotation", `${expanded.rotationDegrees}deg`);
        card.hidden = false;
      });
    }
    this.#readerSemanticLayer.hidden = placedCardCount === 0;
  }

  private layoutDedicatedReaderSemanticGrid(
    candidates: readonly ReaderSemanticCandidate[],
    fieldRect: DOMRect,
  ): void {
    if (candidates.length === 0) {
      this.#readerSemanticLayer.hidden = true;
      this.#readerSemanticFooter.hidden = true;
      return;
    }
    const projectionKey = [
      this.#neighborhood?.schemaId ?? "",
      this.#neighborhood?.focusSessionId ?? "",
      this.#neighborhood?.focusTurnId ?? "",
      this.#neighborhood?.sourceWatermark ?? "",
      this.#neighborhood?.providerId ?? "",
      this.#neighborhood?.providerPluginId ?? "",
      domainRecordProjectionIdentity(this.#domainRecordNeighborhood),
    ].join("|");
    if (projectionKey !== this.#readerGridProjectionKey) {
      this.#readerGridProjectionKey = projectionKey;
      this.#readerVisibleHighWater = 0;
      this.#readerRevealBatchSize = 1;
    }

    const contentWidth = Math.max(
      1,
      fieldRect.width - READER_MASONRY_PADDING_PX * 2,
    );
    const columnCount = Math.max(
      1,
      Math.min(
        2,
        Math.floor(
          (contentWidth + READER_MASONRY_COLUMN_GAP_PX) /
            (READER_MASONRY_COLUMN_MIN_PX + READER_MASONRY_COLUMN_GAP_PX),
        ),
      ),
    );
    this.#readerSemanticLayer.style.gridTemplateColumns =
      `repeat(${columnCount}, minmax(0, 1fr))`;
    this.#readerSemanticLayer.hidden = false;
    const orderedCards = candidates.map((candidate) => candidate.card);
    const mountedCards = [...this.#readerSemanticLayer.children]
      .filter((child): child is HTMLButtonElement =>
        child instanceof HTMLButtonElement
      );
    const orderChanged = mountedCards.length !== orderedCards.length ||
      mountedCards.some((card, index) => card !== orderedCards[index]);
    if (orderChanged) {
      const activeElement = document.activeElement;
      const focused = activeElement instanceof HTMLElement &&
          orderedCards.some((card) =>
            card === activeElement || card.contains(activeElement)
          )
        ? activeElement
        : undefined;
      const fragment = document.createDocumentFragment();
      fragment.append(...orderedCards);
      this.#readerSemanticLayer.insertBefore(
        fragment,
        this.#readerSemanticFooter,
      );
      focused?.focus({ preventScroll: true });
    }

    candidates.forEach((candidate, index) => {
      const { edge, card } = candidate;
      const presentation = readerArtifactPresentation(0, 1, edge.score);
      card.style.left = "";
      card.style.top = "";
      card.style.width = "";
      card.style.height = "";
      card.style.order = "";
      card.style.gridColumn = String(index % columnCount + 1);
      card.style.gridRow = "auto";
      card.dataset.spatialAnchorId = candidate.anchorId;
      card.dataset.spatialClusterIndex = "0";
      card.dataset.spatialClusterCount = "1";
      card.dataset.spatialClusterExpanded = "false";
      card.dataset.spatialDepthBand = presentation.band;
      card.style.setProperty("--spatial-reader-depth", "0px");
      card.style.setProperty("--spatial-reader-scale", "1");
      card.style.setProperty(
        "--spatial-reader-opacity",
        String(presentation.opacity),
      );
      card.style.setProperty("--spatial-reader-stack-order", "1");
      card.style.setProperty("--spatial-reader-collapsed-x", "0px");
      card.style.setProperty("--spatial-reader-collapsed-y", "0px");
      card.style.setProperty("--spatial-reader-collapsed-rotation", "0deg");
      card.style.setProperty("--spatial-reader-expanded-x", "0px");
      card.style.setProperty("--spatial-reader-expanded-y", "0px");
      card.style.setProperty("--spatial-reader-expanded-rotation", "0deg");
      card.hidden = false;
    });

    const rowEnds = Array.from({ length: columnCount }, () => 1);
    const visibleRowEnds = Array.from({ length: columnCount }, () => 1);
    const viewportHeight = Math.max(
      READER_MASONRY_CARD_MIN_HEIGHT_PX,
      fieldRect.height - READER_MASONRY_PADDING_PX * 2,
    );
    let viewportVisibleCount = 0;
    const placements: Array<{
      readonly candidate: ReaderSemanticCandidate;
      readonly column: number;
      readonly startRow: number;
      readonly rowSpan: number;
    }> = [];
    for (const candidate of candidates) {
      const { card } = candidate;
      let column = 0;
      for (let index = 1; index < rowEnds.length; index += 1) {
        if (rowEnds[index]! < rowEnds[column]!) column = index;
      }
      const startRow = rowEnds[column]!;
      const measuredHeight = Math.max(
        READER_MASONRY_CARD_MIN_HEIGHT_PX,
        card.scrollHeight,
        card.getBoundingClientRect().height,
      );
      const rowSpan = readerMasonryRowSpan(
        measuredHeight,
        READER_MASONRY_ROW_PX,
        READER_MASONRY_ROW_GAP_PX,
      );
      card.style.gridColumn = String(column + 1);
      card.style.gridRow = `${startRow} / span ${rowSpan}`;
      rowEnds[column] = startRow + rowSpan;
      const startPx = (startRow - 1) *
        (READER_MASONRY_ROW_PX + READER_MASONRY_ROW_GAP_PX);
      if (startPx < viewportHeight) viewportVisibleCount += 1;
      placements.push({ candidate, column, startRow, rowSpan });
    }
    this.#readerRevealBatchSize = Math.max(1, viewportVisibleCount);
    const visibleCount = Math.min(
      candidates.length,
      Math.max(viewportVisibleCount, this.#readerVisibleHighWater),
    );
    this.#readerVisibleHighWater = Math.max(
      this.#readerVisibleHighWater,
      visibleCount,
    );
    placements.forEach((placement, index) => {
      const visible = index < visibleCount;
      placement.candidate.card.hidden = !visible;
      if (!visible) return;
      visibleRowEnds[placement.column] = Math.max(
        visibleRowEnds[placement.column]!,
        placement.startRow + placement.rowSpan,
      );
    });

    const footerStartRow = Math.max(...visibleRowEnds);
    const footerRowSpan = readerMasonryRowSpan(
      READER_MASONRY_FOOTER_MIN_HEIGHT_PX,
      READER_MASONRY_ROW_PX,
      READER_MASONRY_ROW_GAP_PX,
    );
    this.#readerSemanticFooter.style.gridColumn = "1 / -1";
    this.#readerSemanticFooter.style.gridRow =
      `${footerStartRow} / span ${footerRowSpan}`;
    this.#readerSemanticFooter.hidden = false;
    const hasContinuation = this.hasMessageContinuation() ||
      this.hasDomainRecordContinuation();
    const countText =
      `Showing ${visibleCount} of ${candidates.length} loaded related objects` +
      (hasContinuation ? "; more available" : "");
    if (this.#readerSemanticCount.textContent !== countText) {
      this.#readerSemanticCount.textContent = countText;
    }
    const allRevealed = visibleCount >= candidates.length;
    const action = !allRevealed
      ? "reveal"
      : hasContinuation
        ? "load"
        : "none";
    this.#readerSemanticMore.hidden = false;
    this.#readerSemanticMore.dataset.action = action;
    this.#readerSemanticMore.textContent = this.#readerLoadingMore
      ? "Loading more related objects…"
      : action === "reveal"
        ? "Show more related objects"
        : action === "load"
          ? "Load more related objects"
          : "All loaded related objects shown";
    this.#readerSemanticMore.setAttribute(
      "aria-disabled",
      action === "none" || this.#readerLoadingMore ? "true" : "false",
    );
    this.#readerSemanticMore.setAttribute(
      "aria-busy",
      String(this.#readerLoadingMore),
    );
  }

  private layoutReaderSatellites(): void {
    this.layoutReaderSemanticFallback();
  }

  private async loadMoreReaderSemantics(): Promise<void> {
    if (this.#readerLoadingMore) return;
    const loadMessages = this.hasMessageContinuation();
    const loadRecords = this.hasDomainRecordContinuation();
    if (!loadMessages && !loadRecords) return;
    this.#readerLoadingMore = true;
    this.scheduleLayout();
    try {
      const loads: Array<Promise<boolean>> = [];
      if (loadMessages) {
        loads.push(
          Promise.resolve().then(() =>
            this.surface.loadMoreSemanticNeighborhood!()
          ),
        );
      }
      if (loadRecords) {
        loads.push(this.loadMoreDomainRecordNeighborhood());
      }
      const outcomes = await Promise.allSettled(loads);
      const loaded = outcomes.some(
        (outcome) => outcome.status === "fulfilled" && outcome.value,
      );
      if (!this.#disposed) {
        this.announce(
          loaded
            ? "More related objects loaded."
            : "More related objects could not be loaded from the current snapshot.",
        );
      }
    } catch {
      if (!this.#disposed) {
        this.announce(
          "More related objects could not be loaded from the current snapshot.",
        );
      }
    } finally {
      this.#readerLoadingMore = false;
      if (!this.#disposed) this.scheduleLayout();
    }
  }

  private hasMessageContinuation(): boolean {
    return (
      this.#neighborhood?.schemaId ===
        SPATIAL_SEMANTIC_NEIGHBORHOOD_V2_SCHEMA_ID &&
      this.#neighborhood.nextCursor !== null &&
      this.#neighborhoodFreshness === "current" &&
      typeof this.surface.loadMoreSemanticNeighborhood === "function"
    );
  }

  private hasDomainRecordContinuation(): boolean {
    return (
      this.#domainRecordNeighborhood?.schemaId ===
        SPATIAL_SEMANTIC_RECORD_NEIGHBORHOOD_V2_SCHEMA_ID &&
      this.#domainRecordNeighborhood.nextCursor !== null &&
      this.#domainRecordFreshness === "current" &&
      typeof this.options.semanticRecords?.()
          ?.queryPagedSpatialSemanticRecordNeighborhood === "function"
    );
  }

  private async loadMoreDomainRecordNeighborhood(): Promise<boolean> {
    const operations = this.options.semanticRecords?.();
    const query = operations?.queryPagedSpatialSemanticRecordNeighborhood;
    const current = this.#domainRecordNeighborhood;
    if (
      typeof query !== "function" ||
      current?.schemaId !==
        SPATIAL_SEMANTIC_RECORD_NEIGHBORHOOD_V2_SCHEMA_ID ||
      current.nextCursor === null ||
      this.#domainRecordFreshness !== "current" ||
      this.#domainRecordRequest !== undefined ||
      this.#disposed
    ) {
      return false;
    }
    const cursor = current.nextCursor;
    const sequence = this.#domainRecordQuerySequence;
    const request = new AbortController();
    this.#domainRecordRequest = request;
    const timeout = window.setTimeout(
      () => request.abort(),
      DOMAIN_RECORD_QUERY_DEADLINE_MS,
    );
    const isCurrent = () =>
      sequence === this.#domainRecordQuerySequence &&
      this.#domainRecordNeighborhood === current &&
      this.#domainRecordFreshness === "current" &&
      operations === this.options.semanticRecords?.() &&
      !this.#disposed;
    try {
      const page = await query({
        focusSessionId: current.focusSessionId,
        ...(current.focusTurnId === null
          ? {}
          : { focusTurnId: current.focusTurnId }),
        cursor,
        signal: request.signal,
      });
      if (!isCurrent() || request.signal.aborted) return false;
      if (
        page.schemaId !==
          SPATIAL_SEMANTIC_RECORD_NEIGHBORHOOD_V2_SCHEMA_ID
      ) {
        throw new TypeError(
          "Semantic record continuation changed projection protocols.",
        );
      }
      this.#domainRecordNeighborhood = mergeDomainRecordNeighborhoodPages(
        current,
        page,
      );
      this.refresh();
      return true;
    } catch {
      if (isCurrent()) {
        this.#domainRecordNeighborhood = discardDomainRecordContinuation(
          current,
        );
        this.#domainRecordFreshness = "degraded";
        this.refresh();
      }
      return false;
    } finally {
      window.clearTimeout(timeout);
      if (this.#domainRecordRequest === request) {
        this.#domainRecordRequest = undefined;
      }
    }
  }

  private layoutFullSpatial(): void {
    const count = Math.max(1, this.#items.length);
    this.#items.forEach((item, index) => {
      const card = this.#cardById.get(item.id);
      if (card === undefined) {
        return;
      }
      const position =
        this.#layoutMode === "helix"
          ? helixPosition(index, count, this.#rotation)
          : spherePosition(index, count, this.#rotation);
      card.style.setProperty("--spatial-x", `${position.x}%`);
      card.style.setProperty("--spatial-y", `${position.y}%`);
      card.style.setProperty("--spatial-scale", String(position.scale));
      card.style.setProperty("--spatial-depth", String(position.depth));
      card.style.setProperty("--spatial-z", `${position.z}px`);
      card.style.setProperty("--spatial-yaw", `${position.yaw}deg`);
      card.style.setProperty("--spatial-opacity", String(position.opacity));
    });
  }

  private rotateBy(degrees: number): void {
    this.#rotation += degrees;
    if (this.#threeRenderer === undefined) {
      this.updateFieldTransform();
    } else {
      this.#threeRenderer.setTransform(this.#rotation, this.#zoom);
    }
    this.scheduleLayout();
    this.announce(`Spatial field rotated ${degrees < 0 ? "left" : "right"}.`);
  }

  private zoomBy(delta: number): void {
    this.#zoom = clamp(this.#zoom + delta, 0.7, 1.35);
    if (this.#threeRenderer === undefined) {
      this.updateFieldTransform();
    } else {
      this.#threeRenderer.setTransform(this.#rotation, this.#zoom);
    }
    this.announce(`Spatial zoom ${Math.round(this.#zoom * 100)} percent.`);
  }

  private updateFieldTransform(): void {
    this.#field.style.setProperty(
      "--spatial-zoom",
      String(
        this.#threeRenderer === undefined && this.#fullSpatial ? this.#zoom : 1,
      ),
    );
  }

  private onWheel(event: WheelEvent): void {
    if (
      this.#threeRenderer !== undefined ||
      !this.#fullSpatial ||
      !this.isVisible()
    ) {
      return;
    }
    event.preventDefault();
    this.zoomBy(event.deltaY > 0 ? -0.05 : 0.05);
  }

  private onPointerDown(event: PointerEvent): void {
    if (
      this.#threeRenderer !== undefined ||
      !this.#fullSpatial ||
      event.target !== this.#field
    ) {
      return;
    }
    this.#dragPointer = event.pointerId;
    this.#dragX = event.clientX;
    this.#field.setPointerCapture?.(event.pointerId);
  }

  private onPointerMove(event: PointerEvent): void {
    if (
      this.#threeRenderer !== undefined ||
      this.#dragPointer !== event.pointerId
    ) {
      return;
    }
    const delta = event.clientX - this.#dragX;
    this.#dragX = event.clientX;
    this.#rotation += delta * 0.24;
    this.updateFieldTransform();
    this.scheduleLayout();
  }

  private onPointerUp(event: PointerEvent): void {
    if (
      this.#threeRenderer !== undefined ||
      this.#dragPointer !== event.pointerId
    ) {
      return;
    }
    this.#dragPointer = undefined;
    this.#field.releasePointerCapture?.(event.pointerId);
  }

  private onWindowKeyDown(event: KeyboardEvent): void {
    if (event.key !== "Escape" || !this.isVisible()) {
      return;
    }
    if (!this.#fullSpatial && this.#alternative.open) {
      event.preventDefault();
      this.#alternative.open = false;
      this.#alternativeSummary.focus();
      return;
    }
    if (!this.#fullSpatial) {
      return;
    }
    event.preventDefault();
    if (this.#threeRenderer?.clearFocus() === true) {
      this.announce("Spatial source focus cleared.");
      return;
    }
    if (
      this.#selectedId !== undefined ||
      this.#selectedSatelliteId !== undefined
    ) {
      this.clearSelection();
    } else {
      this.exitFullSpatial(true);
    }
  }

  private isVisible(): boolean {
    const pane = this.#root.closest<HTMLElement>(".workspace-pane");
    return pane?.hidden !== true && this.#root.isConnected;
  }

  private announce(message: string): void {
    this.#live.textContent = "";
    queueMicrotask(() => {
      if (!this.#disposed) {
        this.#live.textContent = message;
      }
    });
  }
}

function requireSpatialSurface(value: unknown): AgenticSpatialSurfaceV3 {
  if (
    value === null ||
    typeof value !== "object" ||
    (value as Partial<AgenticSpatialSurfaceV3>).apiVersion !== 3 ||
    typeof (value as Partial<AgenticSpatialSurfaceV3>).viewId !== "string" ||
    !((value as Partial<AgenticSpatialSurfaceV3>).readerRoot instanceof HTMLElement) ||
    !((value as Partial<AgenticSpatialSurfaceV3>).composerRoot instanceof HTMLElement) ||
    typeof (value as Partial<AgenticSpatialSurfaceV3>).getItems !== "function" ||
    typeof (value as Partial<AgenticSpatialSurfaceV3>).getSemanticNeighborhood !==
      "function" ||
    typeof (value as Partial<AgenticSpatialSurfaceV3>)
      .getSemanticNeighborhoodFreshness !== "function" ||
    typeof (value as Partial<AgenticSpatialSurfaceV3>)
      .resolveMessagePresentation !== "function" ||
    typeof (value as Partial<AgenticSpatialSurfaceV3>).navigateToTarget !==
      "function" ||
    typeof (value as Partial<AgenticSpatialSurfaceV3>).subscribe !== "function"
  ) {
    throw new TypeError("Agentic spatial surface contract is invalid.");
  }
  return value as AgenticSpatialSurfaceV3;
}

function spatialMediaTargetKey(value: SpatialMediaTarget): string {
  const { target } = value;
  return [
    value.sourceWatermark === undefined
      ? `revision:${value.sourceRevision ?? "missing"}`
      : `watermark:${value.sourceWatermark}`,
    target.sessionId,
    target.turnId,
    target.messageBraneId,
  ].join("\0");
}

function validateResolvedSpatialMedia(
  value: readonly SpatialSemanticMedia[],
  maximumItems: number,
  maximumBytes: number,
): readonly SpatialSemanticMedia[] {
  if (!Array.isArray(value) || value.length > maximumItems) {
    throw new TypeError("Spatial message media collection is invalid.");
  }
  const versionIds = new Set<string>();
  let contentBytes = 0;
  for (const item of value) {
    if (
      item === null ||
      typeof item !== "object" ||
      !boundedString(item.versionId, 1, MAX_IDENTITY_LENGTH) ||
      versionIds.has(item.versionId) ||
      !boundedString(item.displayName, 1, 512) ||
      !safeSpatialRasterMediaType(item.mediaType) ||
      !Number.isSafeInteger(item.contentSizeBytes) ||
      item.contentSizeBytes <= 0 ||
      item.contentSizeBytes > MAX_SPATIAL_MESSAGE_MEDIA_ITEM_BYTES ||
      !(item.content instanceof Blob) ||
      item.content.size !== item.contentSizeBytes ||
      item.content.type.toLocaleLowerCase() !== item.mediaType.toLocaleLowerCase()
    ) {
      throw new TypeError("Spatial message media item is invalid.");
    }
    contentBytes += item.contentSizeBytes;
    if (contentBytes > maximumBytes) {
      throw new TypeError("Spatial message media byte bound was exceeded.");
    }
    versionIds.add(item.versionId);
  }
  return value;
}

function validateResolvedSpatialMessagePresentation(
  value: SpatialSemanticMessagePresentation,
  maximumMediaItems: number,
  maximumBytes: number,
): SpatialSemanticMessagePresentation {
  if (
    value === null ||
    typeof value !== "object" ||
    !Array.isArray(value.files) ||
    !validSpatialFilePreviews(value.files)
  ) {
    throw new TypeError("Spatial message presentation is invalid.");
  }
  const media = validateResolvedSpatialMedia(
    value.media,
    maximumMediaItems,
    maximumBytes,
  ).map((item) => ({
    versionId: item.versionId,
    displayName: item.displayName,
    mediaType: item.mediaType,
    contentSizeBytes: item.contentSizeBytes,
    content: item.content,
  }));
  const files = value.files.map((file) => ({
    versionId: file.versionId,
    displayName: file.displayName,
    mediaType: file.mediaType,
  }));
  const filesByVersionId = new Map(
    files.map((file) => [file.versionId, file]),
  );
  for (const item of media) {
    const file = filesByVersionId.get(item.versionId);
    if (
      file === undefined ||
      file.displayName !== item.displayName ||
      file.mediaType !== item.mediaType
    ) {
      throw new TypeError("Spatial message media descriptor is invalid.");
    }
  }
  return { files, media };
}

function safeSpatialRasterMediaType(value: unknown): value is string {
  return typeof value === "string" &&
    value === value.trim() &&
    value === value.toLocaleLowerCase() &&
    !value.includes(";") && [
    "image/avif",
    "image/bmp",
    "image/gif",
    "image/jpeg",
    "image/png",
    "image/webp",
  ].includes(value);
}

async function createSpatialMediaPreviews(
  media: readonly SpatialSemanticMedia[],
  signal: AbortSignal,
): Promise<SpatialMediaPreviewBatch> {
  const results = new Array<SpatialMediaPreview | undefined>(media.length);
  let nextIndex = 0;
  let decodePoisoned = false;
  const worker = async (): Promise<void> => {
    while (!signal.aborted && !decodePoisoned) {
      const index = nextIndex;
      nextIndex += 1;
      const item = media[index];
      if (item === undefined) return;
      try {
        results[index] = await createSpatialMediaPreview(item, signal);
      } catch (error) {
        if (error instanceof SpatialMediaDecodePoisonedError) {
          decodePoisoned = true;
          return;
        }
        throw error;
      }
    }
  };
  await Promise.all(
    Array.from(
      { length: Math.min(MAX_SPATIAL_MEDIA_DECODE_CONCURRENCY, media.length) },
      () => worker(),
    ),
  );
  return {
    previews: results.filter(
      (item): item is SpatialMediaPreview => item !== undefined,
    ),
    decodePoisoned,
  };
}

async function createSpatialMediaPreview(
  media: SpatialSemanticMedia,
  signal: AbortSignal,
): Promise<SpatialMediaPreview | undefined> {
  let ownedUrl: string | undefined;
  try {
    if (signal.aborted) return undefined;
    ownedUrl = URL.createObjectURL(media.content);
    let image = await decodeSpatialMediaImage(ownedUrl, signal);
    const sourceWidth = image.naturalWidth;
    const sourceHeight = image.naturalHeight;
    if (
      sourceWidth <= 0 ||
      sourceHeight <= 0 ||
      sourceWidth > MAX_SPATIAL_MEDIA_EDGE_PX ||
      sourceHeight > MAX_SPATIAL_MEDIA_EDGE_PX ||
      sourceWidth * sourceHeight > MAX_SPATIAL_MEDIA_PIXELS
    ) {
      return undefined;
    }
    const thumbnail = await downscaleSpatialMediaImage(image, signal);
    if (
      thumbnail === undefined ||
      thumbnail.size <= 0 ||
      thumbnail.size > MAX_SPATIAL_MESSAGE_MEDIA_ITEM_BYTES ||
      signal.aborted
    ) {
      return undefined;
    }
    revokeSpatialMediaUrl(ownedUrl);
    ownedUrl = URL.createObjectURL(thumbnail);
    image = await decodeSpatialMediaImage(ownedUrl, signal);
    if (
      image.naturalWidth <= 0 ||
      image.naturalHeight <= 0 ||
      image.naturalWidth > MAX_SPATIAL_THUMBNAIL_EDGE_PX ||
      image.naturalHeight > MAX_SPATIAL_THUMBNAIL_EDGE_PX
    ) {
      return undefined;
    }
    if (signal.aborted) return undefined;
    const preview = {
      versionId: media.versionId,
      displayName: media.displayName,
      mediaType: media.mediaType,
      contentSizeBytes: media.contentSizeBytes,
      url: ownedUrl,
      image,
    } satisfies SpatialMediaPreview;
    ownedUrl = undefined;
    return preview;
  } catch (error) {
    if (error instanceof SpatialMediaDecodePoisonedError) throw error;
    return undefined;
  } finally {
    if (ownedUrl !== undefined) revokeSpatialMediaUrl(ownedUrl);
  }
}

async function decodeSpatialMediaImage(
  url: string,
  signal: AbortSignal,
): Promise<HTMLImageElement> {
  const image = document.createElement("img");
  image.decoding = "async";
  let cancelFallback: (() => void) | undefined;
  let decode: Promise<void>;
  let nativeDecodePending = false;
  if (typeof image.decode === "function") {
    image.src = url;
    nativeDecodePending = true;
    decode = image.decode();
    void decode.then(
      () => (nativeDecodePending = false),
      () => (nativeDecodePending = false),
    );
  } else {
    decode = new Promise<void>((resolve, reject) => {
      const cleanup = () => {
        image.removeEventListener("load", onLoad);
        image.removeEventListener("error", onError);
      };
      const onLoad = () => {
        cleanup();
        resolve();
      };
      const onError = () => {
        cleanup();
        reject(new TypeError("Spatial thumbnail image is invalid."));
      };
      cancelFallback = () => {
        cleanup();
        reject(new DOMException("Spatial image decode cancelled.", "AbortError"));
      };
      image.addEventListener("load", onLoad, { once: true });
      image.addEventListener("error", onError, { once: true });
    });
    image.src = url;
  }
  try {
    await promiseWithAbort(decode, signal);
  } catch (error) {
    image.removeAttribute("src");
    cancelFallback?.();
    // Native `HTMLImageElement.decode()` has no cancellation API and may
    // remain pending after its source is cleared. Observe a later rejection
    // without awaiting it so the deadline/abort fence can release the owned
    // object URL immediately.
    void decode.catch(() => {});
    if (nativeDecodePending) throw new SpatialMediaDecodePoisonedError();
    throw error;
  }
  return image;
}

async function downscaleSpatialMediaImage(
  image: HTMLImageElement,
  signal: AbortSignal,
): Promise<Blob | undefined> {
  if (signal.aborted) return undefined;
  const scale = Math.min(
    1,
    MAX_SPATIAL_THUMBNAIL_EDGE_PX / image.naturalWidth,
    MAX_SPATIAL_THUMBNAIL_EDGE_PX / image.naturalHeight,
  );
  const canvas = document.createElement("canvas");
  canvas.width = Math.max(1, Math.round(image.naturalWidth * scale));
  canvas.height = Math.max(1, Math.round(image.naturalHeight * scale));
  let context: CanvasRenderingContext2D | null = null;
  try {
    context = canvas.getContext("2d");
  } catch {
    return undefined;
  }
  if (context === null) return undefined;
  context.drawImage(image, 0, 0, canvas.width, canvas.height);
  const thumbnail = await new Promise<Blob | undefined>((resolve, reject) => {
    try {
      canvas.toBlob(
        (blob) => resolve(blob ?? undefined),
        "image/webp",
        0.82,
      );
    } catch (error) {
      reject(error);
    }
  });
  return signal.aborted ? undefined : thumbnail;
}

async function promiseWithAbort<T>(
  promise: Promise<T>,
  signal: AbortSignal,
): Promise<T> {
  if (signal.aborted) throw new DOMException("Aborted", "AbortError");
  return new Promise<T>((resolve, reject) => {
    let settled = false;
    let deadline = 0;
    const finish = (operation: () => void) => {
      if (settled) return;
      settled = true;
      window.clearTimeout(deadline);
      signal.removeEventListener("abort", onAbort);
      operation();
    };
    const onAbort = () =>
      finish(() => reject(new DOMException("Aborted", "AbortError")));
    deadline = window.setTimeout(
      () =>
        finish(() =>
          reject(
            new DOMException(
              "Spatial media decode timed out.",
              "TimeoutError",
            ),
          ),
        ),
      SPATIAL_MEDIA_DECODE_DEADLINE_MS,
    );
    signal.addEventListener("abort", onAbort, { once: true });
    void promise.then(
      (value) => finish(() => resolve(value)),
      (error: unknown) => finish(() => reject(error)),
    );
  });
}

function renderSpatialMediaStrip(
  container: HTMLElement,
  media: readonly SpatialMediaPreview[],
  imageClassName: string,
): void {
  container.replaceChildren();
  for (const item of media) {
    const image = document.createElement("img");
    image.className = imageClassName;
    image.src = item.url;
    image.alt = "";
    image.draggable = false;
    image.setAttribute("aria-hidden", "true");
    container.append(image);
  }
}

function spatialCardAccessibleLabel(
  title: string,
  summary: string,
  media: readonly SpatialMediaPreview[],
): string {
  const mediaLabel = media.length === 0
    ? ""
    : ` Includes ${media.length === 1 ? "image" : `${media.length} images`}: ${
      media.map((item) => item.displayName).join(", ")
    }.`;
  return `${title}: ${summary}.${mediaLabel}`;
}

function spatialSatelliteMedia(
  media: readonly SpatialMediaPreview[],
): Pick<SpatialRendererSatellite, "thumbnail" | "thumbnailIdentity"> {
  const preview = media[0];
  return preview === undefined
    ? {}
    : {
        thumbnail: preview.image,
        thumbnailIdentity: preview.versionId,
      };
}

function spatialRendererMedia(
  media: readonly SpatialMediaPreview[],
): readonly SpatialRendererMedia[] {
  return media.map((preview) => ({
    identity: preview.versionId,
    displayName: preview.displayName,
    url: preview.url,
  }));
}

function spatialRendererFiles(
  files: readonly SpatialSemanticFilePreview[],
): readonly SpatialRendererFile[] {
  return files.map((file) => ({
    identity: file.versionId,
    displayName: file.displayName,
    mediaType: file.mediaType,
  }));
}

function revokeSpatialMediaUrl(url: string): void {
  try {
    URL.revokeObjectURL(url);
  } catch {
    // A disposable thumbnail URL may already have been released by teardown.
  }
}

function domainRecordTargetIdentity(
  recordTypeId: string,
  recordId: string,
  revision: number,
): string {
  return `domain-record:${recordTypeId}:${recordId}:${revision}`;
}

function domainRecordProjectionIdentity(
  projection: SpatialSemanticRecordNeighborhood | null,
): string {
  if (projection === null) return "";
  if (
    projection.schemaId === SPATIAL_RELEVANCE_RECORD_NEIGHBORHOOD_SCHEMA_ID
  ) {
    return projection.projectionIdentity;
  }
  return `${projection.conversationWatermark}:${projection.domainRecordCorpusWatermark}`;
}

function domainRecordPresentationAnchor(
  focus: SpatialSemanticFocus,
  neighborhood: SpatialSemanticNeighborhood | null,
  items: readonly SpatialSemanticItem[],
): string | undefined {
  const eligibleFocusNodes = (neighborhood?.nodes ?? [])
    .filter((node) =>
      node.isFocus &&
      node.sessionId === focus.sessionId
    )
    .sort((left, right) =>
      right.sourceEventSequence - left.sourceEventSequence ||
      compareOpaqueSpatialIds(left.braneId, right.braneId)
    );
  const exactFocusNode = focus.turnId === undefined
    ? undefined
    : eligibleFocusNodes.find((node) => node.turnId === focus.turnId);
  if (exactFocusNode !== undefined) return exactFocusNode.braneId;
  if (eligibleFocusNodes[0] !== undefined) return eligibleFocusNodes[0].braneId;

  const exactItem = [...items].reverse().find((item) =>
    item.braneId !== undefined &&
    item.target?.sessionId === focus.sessionId &&
    (focus.turnId === undefined || item.target.turnId === focus.turnId)
  );
  return exactItem?.braneId;
}

function discardDomainRecordContinuation(
  projection: SpatialSemanticRecordNeighborhoodV2,
): SpatialSemanticRecordNeighborhoodV2 {
  return projection.nextCursor === null
    ? projection
    : { ...projection, nextCursor: null };
}

function mergeDomainRecordNeighborhoodPages(
  current: SpatialSemanticRecordNeighborhoodV2,
  incoming: SpatialSemanticRecordNeighborhoodV2,
): SpatialSemanticRecordNeighborhoodV2 {
  if (
    current.nextCursor === null ||
    current.state !== "ready" ||
    incoming.state !== "ready" ||
    incoming.focusSessionId !== current.focusSessionId ||
    incoming.focusTurnId !== current.focusTurnId ||
    incoming.conversationWatermark !== current.conversationWatermark ||
    incoming.domainRecordCorpusWatermark !==
      current.domainRecordCorpusWatermark ||
    incoming.providerId !== SPATIAL_LOCAL_LEXICAL_RECORD_V2_PROVIDER_ID ||
    incoming.providerId !== current.providerId ||
    incoming.providerPluginId !== current.providerPluginId ||
    incoming.providerCapabilityName !== current.providerCapabilityName ||
    incoming.candidateSnapshotTruncated !==
      current.candidateSnapshotTruncated ||
    current.edges.length === 0 ||
    incoming.edges.length === 0 ||
    incoming.edges[0]?.rank !== current.edges.at(-1)!.rank + 1 ||
    current.edges.length + incoming.edges.length > 256 ||
    (incoming.nextCursor !== null &&
      incoming.nextCursor === current.nextCursor)
  ) {
    throw new TypeError("Semantic record continuation page is inconsistent.");
  }

  const records = [...current.records];
  const recordKeys = new Set(current.records.map(domainRecordNodeKey));
  for (const record of incoming.records) {
    const key = domainRecordNodeKey(record);
    if (recordKeys.has(key)) {
      throw new TypeError("Semantic record continuation target is duplicated.");
    }
    recordKeys.add(key);
    records.push(record);
  }

  const edgeTargets = new Set(current.edges.map(domainRecordEdgeTargetKey));
  for (const edge of incoming.edges) {
    const key = domainRecordEdgeTargetKey(edge);
    if (edgeTargets.has(key)) {
      throw new TypeError("Semantic record continuation edge is duplicated.");
    }
    edgeTargets.add(key);
  }

  return {
    ...current,
    nextCursor: incoming.nextCursor,
    records,
    edges: [...current.edges, ...incoming.edges],
  };
}

function domainRecordNodeKey(node: SpatialSemanticRecordNode): string {
  return `${node.recordTypeId}\0${node.recordId}\0${node.revision}`;
}

function domainRecordEdgeTargetKey(
  edge: SpatialSemanticRecordNeighborhood["edges"][number],
): string {
  return `${edge.targetRecordTypeId}\0${edge.targetRecordId}\0${edge.targetRevision}`;
}

/**
 * Preserves provider-owned rank while asking Agentic for only the exact
 * rendered messages needed as semantic lineage anchors. Message and record
 * scores are not comparable, so equal rank ordinals are interleaved by lane.
 * The ordinary reader/full-spatial primary bound remains unchanged.
 */
function semanticLineageSourceBraneIds(
  messageNeighborhood: SpatialSemanticNeighborhood | null,
  recordNeighborhood: SpatialSemanticRecordNeighborhood | null,
): readonly string[] {
  const candidates = [
    ...(messageNeighborhood?.edges ?? []).map((edge) => ({
      sourceBraneId: edge.sourceBraneId,
      rank: edge.rank,
      streamOrder: 0,
    })),
    ...(recordNeighborhood?.edges ?? []).map((edge) => ({
      sourceBraneId: edge.sourceBraneId,
      rank: edge.rank,
      streamOrder: 1,
    })),
  ].sort(
    (left, right) =>
      left.rank - right.rank ||
      left.streamOrder - right.streamOrder ||
      compareOpaqueSpatialIds(left.sourceBraneId, right.sourceBraneId),
  );
  const sourceBraneIds = new Set<string>();
  for (const candidate of candidates) {
    sourceBraneIds.add(candidate.sourceBraneId);
    if (sourceBraneIds.size >= MAX_SPATIAL_ITEMS) break;
  }
  return [...sourceBraneIds];
}

function validateItems(value: readonly SpatialSemanticItem[]): readonly SpatialSemanticItem[] {
  if (!Array.isArray(value) || value.length > MAX_SPATIAL_ITEMS) {
    throw new TypeError("Spatial semantic item collection is invalid.");
  }
  const ids = new Set<string>();
  return value.map((item) => {
    if (
      item === null ||
      typeof item !== "object" ||
      !boundedString(item.id, 1, MAX_IDENTITY_LENGTH) ||
      ids.has(item.id) ||
      (item.braneId !== undefined &&
        !boundedString(item.braneId, 1, MAX_IDENTITY_LENGTH)) ||
      !boundedString(item.type, 1, MAX_IDENTITY_LENGTH) ||
      (item.role !== "user" && item.role !== "assistant" && item.role !== "neutral") ||
      !boundedString(item.title, 1, MAX_TITLE_LENGTH) ||
      !boundedString(item.summary, 0, MAX_SUMMARY_LENGTH) ||
      (item.createdAt !== undefined &&
        !boundedString(item.createdAt, 1, MAX_IDENTITY_LENGTH)) ||
      (item.sourceRevision !== undefined &&
        (!Number.isSafeInteger(item.sourceRevision) ||
          item.sourceRevision <= 0)) ||
      (item.target !== undefined &&
        (!validSpatialNavigationTarget(item.target) ||
          item.braneId !== item.target.messageBraneId ||
          item.sourceRevision === undefined)) ||
      !(item.element instanceof HTMLElement)
    ) {
      throw new TypeError("Spatial semantic item is invalid.");
    }
    ids.add(item.id);
    return item;
  });
}

function validSpatialFilePreviews(
  value: readonly SpatialSemanticFilePreview[] | undefined,
): boolean {
  if (value === undefined) {
    return true;
  }
  if (!Array.isArray(value) || value.length > MAX_SPATIAL_MESSAGE_FILE_ITEMS) {
    return false;
  }
  const versionIds = new Set<string>();
  for (const file of value) {
    if (
      file === null ||
      typeof file !== "object" ||
      !boundedString(file.versionId, 1, MAX_IDENTITY_LENGTH) ||
      versionIds.has(file.versionId) ||
      !boundedString(file.displayName, 1, MAX_FILE_DISPLAY_NAME_LENGTH) ||
      file.displayName !== file.displayName.trim() ||
      !boundedString(file.mediaType, 1, MAX_MEDIA_TYPE_LENGTH) ||
      file.mediaType !== file.mediaType.trim()
    ) {
      return false;
    }
    versionIds.add(file.versionId);
  }
  return true;
}

function validSpatialNavigationTarget(
  value: SpatialSemanticNavigationTarget,
): boolean {
  return (
    value !== null &&
    typeof value === "object" &&
    boundedString(value.sessionId, 1, MAX_IDENTITY_LENGTH) &&
    boundedString(value.turnId, 1, MAX_IDENTITY_LENGTH) &&
    boundedString(value.messageBraneId, 1, MAX_IDENTITY_LENGTH)
  );
}

function validateNeighborhood(
  value: SpatialSemanticNeighborhood | null,
): SpatialSemanticNeighborhood | null {
  if (value === null) {
    return null;
  }
  if (value === undefined || typeof value !== "object") {
    throw new TypeError("Spatial semantic neighborhood is invalid.");
  }
  const v1 = value.schemaId === SPATIAL_SEMANTIC_NEIGHBORHOOD_SCHEMA_ID;
  const v2 = value.schemaId === SPATIAL_SEMANTIC_NEIGHBORHOOD_V2_SCHEMA_ID;
  if (
    (!v1 && !v2) ||
    (value.state !== "ready" && value.state !== "empty") ||
    !boundedString(value.focusSessionId, 1, MAX_IDENTITY_LENGTH) ||
    (value.focusTurnId !== null &&
      !boundedString(value.focusTurnId, 1, MAX_IDENTITY_LENGTH)) ||
    !Number.isSafeInteger(value.sourceWatermark) ||
    value.sourceWatermark < 0 ||
    (v1
      ? value.providerId !== SPATIAL_LOCAL_LEXICAL_PROVIDER_ID ||
        typeof value.truncated !== "boolean"
      : !boundedString(value.providerId, 1, MAX_IDENTITY_LENGTH) ||
        value.conversationWatermark !== value.sourceWatermark ||
        !Number.isSafeInteger(value.conversationWatermark) ||
        value.conversationWatermark < 0 ||
        typeof value.candidateSnapshotTruncated !== "boolean" ||
        (value.nextCursor !== null &&
          !boundedString(value.nextCursor, 1, 160))) ||
    !boundedString(value.providerPluginId, 1, MAX_IDENTITY_LENGTH) ||
    value.providerCapabilityName !== (v1 ? SPATIAL_SEMANTIC_NEIGHBORHOOD_CAPABILITY : "relevance.query") ||
    !Array.isArray(value.nodes) ||
    value.nodes.length > (v1 ? 40 : MAX_NEIGHBORHOOD_NODES) ||
    !Array.isArray(value.edges) ||
    value.edges.length > (v1 ? 24 : MAX_NEIGHBORHOOD_EDGES)
  ) {
    throw new TypeError("Spatial semantic neighborhood is invalid.");
  }
  const nodeIds = new Set<string>();
  const nodeById = new Map<string, SpatialSemanticNeighborhoodNode>();
  for (const node of value.nodes) {
    if (
      node === null ||
      typeof node !== "object" ||
      !boundedString(node.braneId, 1, MAX_IDENTITY_LENGTH) ||
      nodeIds.has(node.braneId) ||
      !boundedString(node.sessionId, 1, MAX_IDENTITY_LENGTH) ||
      !boundedString(node.turnId, 1, MAX_IDENTITY_LENGTH) ||
      (node.role !== "user" && node.role !== "assistant") ||
      !boundedString(node.title, 0, MAX_NEIGHBOR_TITLE_LENGTH) ||
      !boundedString(node.summary, 0, MAX_SUMMARY_LENGTH) ||
      !boundedString(node.createdAt, 1, 64) ||
      !Number.isSafeInteger(node.sourceEventSequence) ||
      node.sourceEventSequence < 0 ||
      typeof node.isFocus !== "boolean"
    ) {
      throw new TypeError("Spatial semantic neighborhood node is invalid.");
    }
    nodeIds.add(node.braneId);
    nodeById.set(node.braneId, node);
  }
  const edgeKeys = new Set<string>();
  const edgeRanks = new Set<number>();
  const reachableTargets = new Set<string>();
  for (const [index, edge] of value.edges.entries()) {
    const edgeKey = `${edge.sourceBraneId}\0${edge.targetBraneId}`;
    const source = nodeById.get(edge.sourceBraneId);
    const target = nodeById.get(edge.targetBraneId);
    if (
      edge === null ||
      typeof edge !== "object" ||
      source === undefined ||
      target === undefined ||
      edge.sourceBraneId === edge.targetBraneId ||
      edge.kind !== "semantic_similarity" ||
      typeof edge.score !== "number" ||
      !Number.isFinite(edge.score) ||
      edge.score < (v1 ? 0 : -1) ||
      edge.score > 1 ||
      !Number.isSafeInteger(edge.rank) ||
      edge.rank < 1 ||
      edge.rank > (v1 ? 24 : MAX_NEIGHBORHOOD_EDGES) ||
      edge.rank !== index + 1 ||
      edgeRanks.has(edge.rank) ||
      edgeKeys.has(edgeKey)
    ) {
      throw new TypeError("Spatial semantic neighborhood edge is invalid.");
    }
    if (
      !source.isFocus ||
      source.sessionId !== value.focusSessionId ||
      target.isFocus ||
      target.sessionId === value.focusSessionId
    ) {
      throw new TypeError(
        "Spatial semantic neighborhood edge direction is invalid.",
      );
    }
    edgeKeys.add(edgeKey);
    edgeRanks.add(edge.rank);
    reachableTargets.add(target.braneId);
  }
  const focusNodes = value.nodes.filter((node) => node.isFocus);
  const targetNodes = value.nodes.filter((node) => !node.isFocus);
  if (
    focusNodes.length >
      (v1 ? MAX_NEIGHBORHOOD_FOCUS_NODES : MAX_NEIGHBORHOOD_EDGES) ||
    targetNodes.length > (v1 ? 24 : MAX_NEIGHBORHOOD_EDGES)
  ) {
    throw new TypeError("Spatial semantic neighborhood node bound is invalid.");
  }
  if (
    focusNodes.some(
      (node) =>
        node.sessionId !== value.focusSessionId ||
        (value.focusTurnId !== null && node.turnId !== value.focusTurnId),
    )
  ) {
    throw new TypeError("Spatial semantic neighborhood focus is invalid.");
  }
  if (targetNodes.some((node) => node.sessionId === value.focusSessionId)) {
    throw new TypeError("Spatial semantic neighborhood target is invalid.");
  }
  if (value.state === "empty") {
    if (targetNodes.length !== 0 || value.edges.length !== 0) {
      throw new TypeError("Spatial semantic empty neighborhood is invalid.");
    }
    return value;
  }
  if (
    focusNodes.length === 0 ||
    targetNodes.length === 0 ||
    value.edges.length === 0 ||
    targetNodes.some((node) => !reachableTargets.has(node.braneId))
  ) {
    throw new TypeError("Spatial semantic neighborhood graph is incomplete.");
  }
  return value;
}

function validateNeighborhoodFreshness(
  value: SpatialSemanticNeighborhoodFreshness,
  neighborhood: SpatialSemanticNeighborhood | null,
): SpatialSemanticNeighborhoodFreshness {
  if (
    value !== "unavailable" &&
    value !== "current" &&
    value !== "refreshing" &&
    value !== "degraded"
  ) {
    throw new TypeError("Spatial semantic neighborhood freshness is invalid.");
  }
  if (
    ((value === "current" || value === "degraded") && neighborhood === null) ||
    (value === "unavailable" && neighborhood !== null)
  ) {
    throw new TypeError(
      "Spatial semantic neighborhood freshness is inconsistent.",
    );
  }
  return value;
}

function accentForRole(role: SpatialSemanticNeighborhoodNode["role"]): string {
  if (role === "user") {
    return "#78a8ff";
  }
  if (role === "assistant") {
    return "#62d3c3";
  }
  return "#9bb1c2";
}

function boundedString(value: unknown, minimum: number, maximum: number): value is string {
  return (
    typeof value === "string" &&
    value.length >= minimum &&
    value.length <= maximum &&
    !value.includes("\0")
  );
}

function helixPosition(index: number, count: number, rotationDegrees: number) {
  const angle = index * 0.82 + Math.PI / 2 + degreesToRadians(rotationDegrees);
  const progress = count === 1 ? 0.5 : index / (count - 1);
  const normalizedDepth = (Math.cos(angle) + 1) / 2;
  return {
    x: 50 + Math.sin(angle) * 35,
    y: 16 + progress * 68,
    z: (normalizedDepth - 0.5) * 520,
    yaw: Math.sin(angle) * -7,
    scale: 0.9 + normalizedDepth * 0.12,
    opacity: 0.56 + normalizedDepth * 0.44,
    depth: Math.round(normalizedDepth * 100) + 1,
  };
}

function spherePosition(index: number, count: number, rotationDegrees: number) {
  const y = 1 - (2 * (index + 0.5)) / count;
  const radius = Math.sqrt(Math.max(0, 1 - y * y));
  const angle =
    index * Math.PI * (3 - Math.sqrt(5)) + degreesToRadians(rotationDegrees);
  const normalizedZ = radius * Math.cos(angle);
  const depth = (normalizedZ + 1) / 2;
  return {
    x: 50 + radius * Math.sin(angle) * 37,
    y: 50 + y * 36,
    z: normalizedZ * 280,
    yaw: radius * Math.sin(angle) * -7,
    scale: 0.9 + depth * 0.12,
    opacity: 0.56 + depth * 0.44,
    depth: Math.round(depth * 100) + 1,
  };
}

function degreesToRadians(value: number): number {
  return (value * Math.PI) / 180;
}

function formatSpatialTime(value: string | undefined): string {
  if (value === undefined) {
    return "Projected now";
  }
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) {
    return "Projected";
  }
  return new Intl.DateTimeFormat(undefined, {
    hour: "2-digit",
    minute: "2-digit",
  }).format(date);
}

function facts(entries: readonly (readonly [string, string])[]): HTMLDListElement {
  const list = document.createElement("dl");
  list.className = "spatial-inspector__facts";
  for (const [label, value] of entries) {
    const row = element("div", "");
    row.append(element("dt", "", label), element("dd", "", value));
    list.append(row);
  }
  return list;
}

function semanticCardDetails(): HTMLSpanElement {
  const details = element("span", "spatial-reader-semantic-card__details");
  details.setAttribute("aria-hidden", "true");
  for (const [key, label] of [
    ["role", "Role"],
    ["session", "Session"],
    ["provider", "Provider"],
  ] as const) {
    const fact = element("span", "spatial-reader-semantic-card__fact");
    fact.dataset.semanticFact = key;
    fact.append(
      element("span", "spatial-reader-semantic-card__fact-label", label),
      element("span", "spatial-reader-semantic-card__fact-value"),
    );
    details.append(fact);
  }
  return details;
}

function setSemanticCardDetail(
  card: HTMLElement,
  key: "role" | "session" | "provider",
  value: string,
  accessibleValue = value,
): void {
  const fact = requireElementPart(
    card,
    `[data-semantic-fact="${key}"]`,
  );
  requireElementPart(
    fact,
    ".spatial-reader-semantic-card__fact-value",
  ).textContent = value;
  fact.setAttribute("aria-label", `${key}: ${accessibleValue}`);
}

function compactSemanticIdentity(value: string): string {
  return value.length <= 10 ? value : `${value.slice(0, 8)}\u2026`;
}

function semanticProviderLabel(value: string): string {
  const leaf = value.split(".").at(-1) ?? value;
  return leaf
    .split(/[_-]+/u)
    .filter((part) => part.length > 0)
    .map((part) => `${part.charAt(0).toUpperCase()}${part.slice(1)}`)
    .join(" ") || "Core";
}

function requireCardPart(card: HTMLButtonElement, selector: string): HTMLElement {
  const part = card.querySelector<HTMLElement>(selector);
  if (part === null) {
    throw new TypeError("Spatial card structure is invalid.");
  }
  return part;
}

function requireElementPart(root: HTMLElement, selector: string): HTMLElement {
  const part = root.querySelector<HTMLElement>(selector);
  if (part === null) {
    throw new TypeError("Spatial semantic card structure is invalid.");
  }
  return part;
}

function appendVisibleScreenRect(
  target: SemanticScreenRect[],
  rect: DOMRect,
): void {
  if (
    rect.width > 0 &&
    rect.height > 0 &&
    Number.isFinite(rect.left) &&
    Number.isFinite(rect.top) &&
    Number.isFinite(rect.right) &&
    Number.isFinite(rect.bottom)
  ) {
    target.push(rect);
  }
}

function screenRectsOverlapVertically(
  left: Pick<DOMRect, "top" | "bottom">,
  right: Pick<DOMRect, "top" | "bottom">,
): boolean {
  return left.bottom >= right.top && left.top <= right.bottom;
}

function restoreAttribute(
  target: HTMLElement,
  name: string,
  value: string | null,
): void {
  if (value === null) {
    target.removeAttribute(name);
  } else {
    target.setAttribute(name, value);
  }
}

function requestFrame(callback: FrameRequestCallback): number {
  return typeof window.requestAnimationFrame === "function"
    ? window.requestAnimationFrame(callback)
    : window.setTimeout(() => callback(performance.now()), 16);
}

function cancelFrame(frame: number): void {
  if (typeof window.cancelAnimationFrame === "function") {
    window.cancelAnimationFrame(frame);
  } else {
    window.clearTimeout(frame);
  }
}

function clamp(value: number, minimum: number, maximum: number): number {
  return Math.min(maximum, Math.max(minimum, value));
}

function button(label: string, className: string): HTMLButtonElement {
  const value = document.createElement("button");
  value.type = "button";
  value.className = className;
  value.textContent = label;
  return value;
}

function loadingIndicator(
  label: string,
  className: string,
  variant: "circular" | "linear" = "circular",
): HTMLDivElement {
  const value = element(
    "div",
    `ui-loading-indicator ui-loading-indicator--${variant} ${className}`,
  );
  value.setAttribute("role", "status");
  value.setAttribute("aria-live", "polite");
  value.setAttribute("aria-atomic", "true");
  const graphic = element("span", "ui-loading-indicator__graphic");
  graphic.setAttribute("aria-hidden", "true");
  graphic.append(element("span", "ui-loading-indicator__bar"));
  value.append(
    graphic,
    element("span", "ui-loading-indicator__label", label),
  );
  return value;
}

function element<K extends keyof HTMLElementTagNameMap>(
  name: K,
  className = "",
  text?: string,
): HTMLElementTagNameMap[K] {
  const value = document.createElement(name);
  value.className = className;
  if (text !== undefined) {
    value.textContent = text;
  }
  return value;
}

function particleSkeletons(): HTMLDivElement {
  const loading = element("div", "spatial-semantic-loading");
  loading.setAttribute("role", "status");
  loading.setAttribute("aria-live", "polite");
  loading.append(element("span", "spatial-semantic-loading__label", "Loading related items…"));
  for (let index = 0; index < 4; index += 1) {
    const card = element("div", "spatial-particle-skeleton");
    card.setAttribute("aria-hidden", "true");
    card.append(
      element("span", "spatial-particle-skeleton__source"),
      element("span", "spatial-particle-skeleton__title"),
      element("span", "spatial-particle-skeleton__line"),
      element("span", "spatial-particle-skeleton__line spatial-particle-skeleton__line--short"),
      element("span", "spatial-particle-skeleton__footer"),
    );
    loading.append(card);
  }
  return loading;
}
