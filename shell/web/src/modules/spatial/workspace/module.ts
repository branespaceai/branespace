import type {
  Disposable,
  ExtensionMountContext,
  FrontendContributionModule,
  FrontendModuleRuntime,
} from "../../../composition/contracts";
import type { FeedbackSubject } from "../../../contracts/feedback/feedback";
import {
  AGENTIC_SPATIAL_EXTENSION_TARGET,
  SPATIAL_SEMANTIC_NEIGHBORHOOD_V2_SCHEMA_ID,
  type AgenticSpatialSurfaceV3,
  type SpatialSemanticItem,
  type SpatialSemanticNeighborhood,
  type SpatialProviderBody,
  type SpatialSemanticNeighborhoodFreshness,
  type SpatialSemanticNeighborhoodNode,
  type SpatialTurnFact,
  type SpatialSemanticArtifactPreviewQuery,
  type SpatialAcquiredFilePreviewQuery,
} from "../../../contracts/relevance/spatial";
import { SpatialPresentationMedia } from "../media/presentationMedia";
import type { SpatialMediaTarget } from "../media/types";
import { feedbackControls } from "../records/feedbackControls";
import { FeedbackVisibility } from "../filtering/feedbackVisibility";
import { SpatialInstrumentBay } from "../instruments/instrumentBay";
import type { SpatialRendererInteraction } from "../scene/renderer/host/contracts";
import { SpatialCards } from "../presentation/cards";
import { SpatialChrome } from "../presentation/chrome";
import { cancelFrame, requestFrame } from "../presentation/dom";
import { SpatialPerspective } from "../presentation/perspective";
import { type SpatialViewProjection } from "../presentation/projection";
import { SpatialReaderLayout } from "../presentation/readerLayout";
import { rendererProjection } from "../presentation/rendererProjection";
import { SpatialRecordNeighborhood, type RecordNeighborhoodChange } from "../records/neighborhood";
import type { SpatialModuleOptions } from "./options";
import "../styles/spatial.css";
import {
  requireSpatialSurface,
  semanticLineageSourceBraneIds,
  validateItems,
  validateNeighborhood,
  validateNeighborhoodFreshness,
  validateProviderBodies,
  validateTurnFacts
} from "./validation";

import { FilePreviewSlot } from "../../../host/contextualViews/FilePreviewHost";

export function createSpatialModule(
  options: SpatialModuleOptions = {}
): FrontendContributionModule {
  return {
    apiVersion: 1,
    activate(context): FrontendModuleRuntime {
      const workspaceOptions = { ...options, filePreviewSlot: new FilePreviewSlot() };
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
            workspaceOptions
          );
          controller.mount();
          return controller;
        },
      });
      return {
        createView() {
          throw new Error(
            "Spatial presentation enhances eligible views and has no standalone view."
          );
        },
        dispose() { },
      };
    },
  };
}
const READER_INTERACTIVE_SELECTOR = "a[href], button, input, select, textarea, summary, [role='button'], [role='link'], [contenteditable='true'], [tabindex]:not([tabindex='-1'])";

type SelectedSatellite =
  | { kind: "record"; id: string }
  | {
    kind: "message";
    id: string;
    focusSessionId: string;
    sessionId: string;
    turnId: string;
    role: SpatialSemanticNeighborhoodNode["role"];
  };

class SpatialFallbackController implements Disposable {
  readonly #abort = new AbortController();
  readonly #surfaceSubscription: Disposable;
  readonly chrome: SpatialChrome;
  readonly #cards: SpatialCards;
  #bay?: SpatialInstrumentBay;
  readonly #reader: SpatialReaderLayout;
  readonly #perspective: SpatialPerspective;
  readonly #records: SpatialRecordNeighborhood;
  readonly #presentationMedia: SpatialPresentationMedia;
  readonly #feedbackVisibility: FeedbackVisibility;
  readonly #feedbackVisibilitySubscription: Disposable | undefined;
  #toolResultSubjects: readonly FeedbackSubject[] = [];
  #itemById = new Map<string, SpatialSemanticItem>();
  #satelliteById = new Map<string, SpatialSemanticNeighborhoodNode>();
  #items: readonly SpatialSemanticItem[] = [];
  #itemProjectionAvailable = false;
  #neighborhood: SpatialSemanticNeighborhood | null = null;
  #neighborhoodProjectionAvailable = false;
  #neighborhoodFreshness: SpatialSemanticNeighborhoodFreshness = "unavailable";
  #turnFacts: readonly SpatialTurnFact[] = [];
  #providerBodies: readonly SpatialProviderBody[] = [];
  #selectedId: string | undefined;
  #hoveredId: string | undefined;
  #selectedSatellite?: SelectedSatellite;
  #hoveredSatelliteId: string | undefined;
  #semanticNavigationSequence = 0;
  #artifactPreview: AbortController | undefined;
  #layoutFrame: number | undefined;
  #resizeObserver: ResizeObserver | undefined;
  #disposed = false;

  constructor(
    readonly container: HTMLElement,
    readonly surface: AgenticSpatialSurfaceV3,
    readonly context: ExtensionMountContext<AgenticSpatialSurfaceV3>,
    readonly options: SpatialModuleOptions
  ) {
    this.chrome = new SpatialChrome(container, this.#abort.signal, lane => {
      if (this.#disposed || !surface.isActive()) return;
      if (lane !== "records") surface.refreshSemanticNeighborhood?.();
      if (lane !== "conversations") this.#records.invalidateDomainRecordProjection();
    }, () => this.scheduleLayout(), surface.composerRoot, surface.recoveryNotice, options.sourceName);
    this.#feedbackVisibility = new FeedbackVisibility(() => {
      if (this.#disposed) return;
      const focused = document.activeElement;
      this.rebuildCards();
      this.#records.refreshFeedbackVisibility();
      this.renderInspector();
      this.syncRendererProjection();
      this.updateStatus();
      this.scheduleLayout();
      if (focused instanceof HTMLElement && (!focused.isConnected || focused.closest("[hidden], [inert]")))
        (this.#feedbackVisibility.control.hidden ? this.chrome.mode : this.#feedbackVisibility.control)
          .focus({ preventScroll: true });
    }, this.#abort.signal, () => this.options.feedback?.());
    this.chrome.toolbar.append(this.#feedbackVisibility.control);
    this.#feedbackVisibilitySubscription = options.subscribeFeedbackInvalidation?.(() => this.#feedbackVisibility.invalidate());
    this.#records = new SpatialRecordNeighborhood(
      options,
      (change) => this.recordProjectionChanged(change),
      id => this.allowsContextualPresentation(id)
        ? this.#feedbackVisibility.eligibleForAutomaticOffer(this.feedbackSubject(id)) : Promise.resolve(false),
      id => this.allowsContextualPresentation(id) && this.#feedbackVisibility.allowsAutomaticOffer(this.feedbackSubject(id)),
      {
        controls: (subject, signal) => feedbackControls({
          operations: () => options.feedback?.(), subject, signal, visibility: this.#feedbackVisibility,
        }),
        suppresses: subject => this.#feedbackVisibility.suppresses(subject),
        allowsAutomaticOpen: subject => this.#feedbackVisibility.allowsAutomaticOffer(subject),
        subjectsChanged: subjects => {
          if (this.#disposed || JSON.stringify(subjects) === JSON.stringify(this.#toolResultSubjects)) return;
          this.#toolResultSubjects = subjects;
          this.rebuildCards();
          this.scheduleLayout();
        },
      },
    );
    this.#presentationMedia = new SpatialPresentationMedia(
      (request) => surface.resolveMessagePresentation(request),
      () => {
        this.rebuildCards();
        this.syncRendererProjection();
        this.scheduleLayout();
        // Media arriving after the panel opened must reach it too.
        this.renderInspector();
      }
    );
    this.#cards = new SpatialCards(this.chrome, this.#presentationMedia, this.#abort.signal, {
      onLayoutChanged: () => this.scheduleLayout(),
      isFullSpatial: () => this.#perspective.fullSpatial,
      isAccelerated: () => this.#perspective.accelerated,
      createFeedbackControls: (id, defer) => this.createFeedbackControls(id, defer),
      previewSatellite: (id) => this.previewSatellite(id),
      selectSatellite: (id) => this.selectSatellite(id),
      openSatellite: (id) => this.openSatellite(id),
      openPrimary: (id) => this.openPrimary(id),
      clearSelection: () => this.clearSelection(),
      restoreSourceFocus: () => this.#perspective.focusSourceMemberControl(),
      previewArtifact: (query) => this.previewArtifact(query),
      interactiveCardsFor: (item, files) => this.#records.interactiveCardsFor(item, files),
      beforeInspectCard: () => this.#bay?.fold(),
      ...(surface.previewAcquiredFile && { previewAcquiredFile: query => this.previewArtifact(query) }),
      selectDomainRecord: (id, trigger) => this.selectDomainRecord(id, trigger),
      supportsInteractiveRecord: (id) => this.#records.supportsInteractive(id),
      recordViewFor: record => this.#records.recordViewFor(record),
      openInteractiveRecord: (id, trigger, stillSelected) => this.openInteractiveRecord(id, trigger, stillSelected),
      preview: (id) => this.preview(id),
      clearPreview: (id) => this.clearPreview(id),
      toggleSelection: (id) => this.toggleSelection(id),
      syncRendererInteraction: () => this.syncRendererInteraction(),
    });
    this.#reader = new SpatialReaderLayout(this.chrome, this.#cards, surface, {
      hasMessageContinuation: () => this.hasMessageContinuation(),
      hasDomainRecordContinuation: () => this.#records.hasDomainRecordContinuation(),
      loadMessages: () => surface.loadMoreSemanticNeighborhood!(),
      loadMoreDomainRecordNeighborhood: () => this.#records.loadMoreDomainRecordNeighborhood(),
    }, () => this.scheduleLayout(), this.#abort.signal);
    this.#perspective = new SpatialPerspective(this.chrome, surface, {
      sourceContinuation: kind => {
        if (kind === "module" && this.#records.hasDomainRecordContinuation())
          return () => this.#records.loadMoreDomainRecordNeighborhood();
        if (kind === "conversation" && this.hasMessageContinuation())
          return () => surface.loadMoreSemanticNeighborhood!();
        return undefined;
      },
      satelliteExists: (id) => this.#satelliteById.has(id) || this.#records.targets.has(id),
      clearPrimaryHover: () => {
        if (this.#hoveredId !== undefined)
          this.clearPreview(this.#hoveredId);
      },
      preview: (id) => this.preview(id),
      selectPrimary: (id) => this.selectPrimary(id),
      previewSatellite: (id) => this.previewSatellite(id),
      selectSatellite: (id) => this.selectSatellite(id),
      clearHover: () => {
        this.#hoveredId = undefined;
        this.#hoveredSatelliteId = undefined;
        this.syncRendererInteraction();
      },
      hasSelection: () => this.#selectedId !== undefined || this.#selectedSatellite !== undefined,
      clearSelection: () => this.clearSelection(),
      primaryItems: () => this.#items,
      primaryCard: (id) => this.#cards.primary.get(id),
      setCardsHidden: (hidden) => this.#cards.setCardsHidden(hidden),
      renderInspector: () => this.renderInspector(),
      updateStatus: () => this.updateStatus(),
      scheduleLayout: () => this.scheduleLayout(),
      hideReaderSemanticFallback: () => this.#reader.hideReaderSemanticFallback(),
    });
    this.#surfaceSubscription = surface.subscribe(() => this.refresh());
  }

  mount(): void {
    if (this.context.abortSignal.aborted) {
      this.dispose();
      return;
    }
    this.chrome.mount();
    // Interactive views rest as instrument tiles while the full scene is up;
    // the abort signal owns the bay's lifetime. A view in hand attaches the
    // scene to the record particle it stands for.
    this.#bay = new SpatialInstrumentBay(this.chrome.root, this.chrome.readerContextualLayer, this.#abort.signal, {
      onProjectedChange: (article) => {
        if (article && this.chrome.inspector.closest('[data-spatial-instrument="inspected"]')) this.clearSelection();
        const satelliteId = article === undefined ? undefined : SpatialInstrumentBay.identityOf(article);
        this.#perspective.setInstrument(
          article === undefined || satelliteId === undefined ? undefined : { satelliteId, element: article },
        );
      },
    });
    this.#records.mount(this.chrome.toolbar, this.chrome.root,
      this.chrome.readerContextualLayer, () => this.scheduleLayout(), () => {
        if (!this.#disposed) this.renderInspector();
      });
    // Keep related-item details directly below the relevance slider.
    this.chrome.toolbar.append(this.#feedbackVisibility.control, this.chrome.readerSemanticFilter,
      this.chrome.relatedStatusAnchor, this.chrome.relevanceLoading);
    this.ensureDomainRecordCatalog();
    this.#perspective.mount(this.#abort.signal);
    const signal = this.#abort.signal;
    this.chrome.indexingSetup.addEventListener("click", () => {
      this.options.onOpenIndexing?.();
    }, { signal });
    this.chrome.sourcePlugins.addEventListener("click", () => {
      this.options.onOpenPlugins?.();
    }, { signal });
    this.chrome.relevancePermissions.addEventListener(
      "click",
      () => {
        if (this.chrome.relevancePermissions.dataset.recoveryTarget === "operational") {
          this.options.onOpenOperationalStatus?.();
        } else {
          this.options.onOpenRelevancePermissions?.(
            this.chrome.relevancePermissions.dataset.permissionCategory === "maintenance" ? "maintenance" : "query",
          );
        }
      },
      { signal }
    );
    this.surface.readerRoot.addEventListener("scroll", () => {
      this.#perspective.refreshAnchors();
      this.scheduleLayout();
    }, { signal, passive: true });
    window.addEventListener("resize", () => this.scheduleLayout(), { signal, passive: true });
    this.context.abortSignal.addEventListener(
      "abort",
      () => this.dispose(),
      {
        once: true,
        signal
      }
    );
    if (typeof ResizeObserver !== "undefined") {
      this.#resizeObserver = new ResizeObserver(() => this.scheduleLayout());
      this.#resizeObserver.observe(this.chrome.root);
      this.#resizeObserver.observe(this.surface.readerRoot);
      this.#resizeObserver.observe(this.surface.composerRoot);
    }
    this.refresh();
  }

  dispose(): void {
    if (this.#disposed)
      return;
    this.#disposed = true;
    this.#perspective.dispose();
    this.#abort.abort();
    this.#artifactPreview?.abort();
    this.#feedbackVisibilitySubscription?.dispose();
    this.#presentationMedia.dispose();
    this.#records.dispose();
    this.#reader.dispose();
    this.#surfaceSubscription.dispose();
    this.#resizeObserver?.disconnect();
    if (this.#layoutFrame !== undefined) {
      cancelFrame(this.#layoutFrame);
      this.#layoutFrame = undefined;
    }
    this.#itemById.clear();
    this.#satelliteById.clear();
    this.#cards.dispose();
    this.chrome.dispose();
    this.chrome.root.remove();
  }

  private snapshot(): SpatialViewProjection {
    const targets = [...this.#satelliteById.keys(), ...this.#records.targets.keys()];
    this.#feedbackVisibility.update(
      this.surface.getSemanticFocus?.()?.sessionId ?? this.#neighborhood?.focusSessionId ??
        this.#records.neighborhood?.focusSessionId,
      [...targets.map(id => this.feedbackSubject(id)), ...this.#toolResultSubjects],
    );
    const visible = (id: string) => !this.#feedbackVisibility.suppresses(this.feedbackSubject(id));
    return {
      items: this.#items,
      itemById: this.#itemById,
      satelliteById: new Map([...this.#satelliteById].filter(([id]) => visible(id))),
      neighborhood: this.#neighborhood,
      neighborhoodFreshness: this.#neighborhoodFreshness,
      itemProjectionAvailable: this.#itemProjectionAvailable,
      neighborhoodProjectionAvailable: this.#neighborhoodProjectionAvailable,
      domainRecordTargetById: new Map([...this.#records.targets].filter(([id]) => visible(id))),
      domainRecordNeighborhood: this.#records.neighborhood,
      domainRecordFreshness: this.#records.freshness,
      domainRecordRelevanceState: this.#records.relevanceState,
      turnFacts: this.#turnFacts,
      providerBodies: this.#providerBodies
    };
  }

  private interaction(): SpatialRendererInteraction {
    const selected = this.#selectedSatellite?.id;
    return {
      hoveredPrimaryId: this.#hoveredId,
      selectedPrimaryId: this.#selectedId,
      hoveredSatelliteId: this.#hoveredSatelliteId,
      selectedSatelliteId: selected !== undefined && this.satelliteIsCurrent(selected) ? selected : undefined
    };
  }

  private ensureDomainRecordCatalog(): void {
    this.#records.sync({
      active: this.surface.isActive(),
      turnActive: this.#turnFacts.some(fact =>
        fact.state === "queued" || fact.state === "running" || fact.state === "cancellation_requested"),
      focus: this.surface.getSemanticFocus?.(),
      neighborhood: this.#neighborhood,
      neighborhoodFreshness: this.#neighborhoodFreshness,
      turnFacts: this.#turnFacts,
      items: this.#items
    });
  }

  private allowsContextualPresentation(identity: string): boolean {
    const target = this.#records.targets.get(identity)?.node;
    return target !== undefined && (this.#records.neighborhood?.edges.some(edge =>
      edge.targetRecordTypeId === target.recordTypeId && edge.targetRecordId === target.recordId &&
      edge.targetRevision === target.revision && this.#reader.allowsContextualOffer(edge, this.#perspective.fullSpatial)) ?? false);
  }

  private allowsPresentationRead(identity: string): boolean {
    if (this.#selectedSatellite?.id === identity || this.#hoveredSatelliteId === identity) return true;
    const edges = this.#neighborhood?.edges.filter(item => item.targetBraneId === identity);
    return !edges?.length ? this.allowsContextualPresentation(identity) :
      edges.some(edge => this.#reader.allowsContextualOffer(edge, this.#perspective.fullSpatial));
  }

  private recordProjectionChanged(change: RecordNeighborhoodChange): void {
    if (this.#disposed)
      return;
    this.chrome.root.dataset.domainRecordProjectionState = this.#records.freshness;
    this.chrome.root.dataset.domainRecordRelevanceState = this.#records.relevanceState;
    if (change === "result") {
      this.refresh();
    } else if (change === "catalog") {
      this.rebuildCards();
    } else {
      // Currentness changes must also fence the retained cards and media-facing
      // renderer, even when the record result itself has not changed yet.
      this.rebuildCards();
      this.renderInspector();
      this.syncRendererProjection();
      this.syncRendererInteraction();
      this.updateStatus();
      this.scheduleLayout();
    }
  }

  private rebuildCards(): void { this.#cards.sync(this.snapshot()); }

  private renderInspector(): void { this.#cards.renderInspector(this.interaction()); }

  private updateCardStates(): void { this.#cards.updateCardStates(this.interaction()); }

  private syncRendererProjection(): void {
    this.#perspective.syncProjection(
      rendererProjection(
        this.snapshot(),
        this.surface,
        this.#cards,
        this.#presentationMedia,
        this.options.conversationName,
      )
    );
  }

  private syncRendererInteraction(): void { this.#perspective.syncInteraction(this.interaction()); }

  private updateStatus(): void {
    this.chrome.updateStatus(
      this.snapshot(),
      this.#perspective.state,
      this.#perspective.fullSpatial,
      this.surface.getSemanticFocus !== undefined && this.surface.getSemanticFocus() === undefined,
        this.surface.getSemanticNeighborhoodProblem?.(),
      { conversations: this.surface.isActive() && this.surface.refreshSemanticNeighborhood !== undefined,
        records: this.surface.isActive() && this.options.semanticRecords?.() !== undefined },
      this.surface.getSemanticFocus?.()?.sessionId,
    );
  }

  private scheduleLayout(): void {
    if (this.#disposed || this.#layoutFrame !== undefined)
      return;
    this.#layoutFrame = requestFrame(() => {
      this.#layoutFrame = undefined;
      this.#perspective.layout();
      this.#reader.layout(this.snapshot(), this.#perspective.fullSpatial);
      if (this.surface.isActive()) {
        this.#cards.refreshVisibleFeedback(this.#perspective.fullSpatial);
        this.syncMessageMedia();
      }
    });
  }

  private refresh(): void {
    if (this.#disposed) {
      return;
    }
    const previousFreshness = this.#neighborhoodFreshness;
    try {
      this.#neighborhood = validateNeighborhood(this.surface.getSemanticNeighborhood());
      this.#neighborhoodFreshness = validateNeighborhoodFreshness(
        this.surface.getSemanticNeighborhoodFreshness(),
        this.#neighborhood
      );
      this.#neighborhoodProjectionAvailable = true;
    }
    catch {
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
            this.#records.freshness === "current"
              ? this.#records.neighborhood
              : null
          )
        )
      );
      this.#itemProjectionAvailable = true;
    }
    catch {
      items = [];
      this.#itemProjectionAvailable = false;
    }
    this.#items = items;
    // Optional enrichment read from the same seam; invalid facts are dropped.
    try {
      this.#turnFacts = validateTurnFacts(this.surface.getTurnFacts?.());
      this.#providerBodies = validateProviderBodies(this.surface.getProviderBodies?.());
    } catch {
      this.#turnFacts = [];
      this.#providerBodies = [];
    }
    this.chrome.root.dataset.semanticProjectionState =
      this.#itemProjectionAvailable && this.#neighborhoodProjectionAvailable
        ? this.#neighborhoodFreshness
        : "unavailable";
    this.chrome.root.dataset.domainRecordProjectionState = this.#records.freshness;
    this.chrome.root.dataset.domainRecordRelevanceState =
      this.#records.relevanceState;
    this.#itemById = new Map();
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
    this.#records.rebuildDomainRecordIndex();
    const previousPin = this.#selectedSatellite;
    this.reconcileSelection();
    if (previousPin !== undefined && this.#selectedSatellite === undefined) this.#perspective.clearMemberFocus();
    if (this.#hoveredSatelliteId !== undefined &&
      !this.satelliteIsCurrent(this.#hoveredSatelliteId)) {
      this.#hoveredSatelliteId = undefined;
    }
    this.rebuildCards();
    this.syncRendererProjection();
    this.syncRendererInteraction();
    this.updateStatus();
    // Fresh previews wait for layout to apply the reader filter. Stale media
    // loses custody immediately, without waiting for the next animation frame.
    if (this.#neighborhoodFreshness !== "current") this.syncMessageMedia();
    this.announceNeighborhoodFreshness(previousFreshness);
    this.scheduleLayout();
    this.ensureDomainRecordCatalog();
    this.renderInspector();
  }

  private observeReaderGeometry(): void {
    const observer = this.#resizeObserver;
    if (observer === undefined)
      return;
    for (const item of this.#items)
      observer.observe(item.element);
    for (const control of this.surface.readerRoot.querySelectorAll<HTMLElement>(READER_INTERACTIVE_SELECTOR)) {
      observer.observe(control);
    }
  }

  private rebuildSatelliteIndex(): void {
    this.#satelliteById = new Map();
    const neighborhood = this.#neighborhood;
    if (neighborhood === null) {
      return;
    }
    const nodeById = new Map(neighborhood.nodes.map((node) => [node.braneId, node]));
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
    const desired: SpatialMediaTarget[] = [];
    if (this.#neighborhoodFreshness === "current" &&
      this.#neighborhood !== null) {
      for (const node of this.#satelliteById.values()) {
        if (!this.allowsPresentationRead(node.braneId)) continue;
        const mediaTarget = {
          target: {
            sessionId: node.sessionId,
            turnId: node.turnId,
            messageBraneId: node.braneId,
          },
          sourceWatermark: this.#neighborhood.sourceWatermark,
        } satisfies SpatialMediaTarget;
        desired.push(mediaTarget);
      }
    }
    // Related reader particles are visible before spatial entry. Prioritize
    // them, then the newest current-session message particles.
    for (const item of [...this.#items].reverse()) {
      if (item.target === undefined)
        continue;
      const mediaTarget = {
        target: item.target,
        sourceRevision: item.sourceRevision,
      } satisfies SpatialMediaTarget;
      desired.push(mediaTarget);
    }
    this.#presentationMedia.sync(desired);
  }

  private satelliteIsCurrent(id: string): boolean {
    return ((this.#satelliteById.has(id) && this.#neighborhoodFreshness === "current") ||
      (this.#records.targets.has(id) && this.#records.freshness === "current"));
  }

  /** A pending selection holds identity only. Its controls require a current projection. */
  private reconcileSelection(): void {
    const pin = this.#selectedSatellite;
    if (!pin) return;
    if (pin.kind === "record") {
      if (this.#records.freshness !== "refreshing" && !this.satelliteIsCurrent(pin.id)) this.#selectedSatellite = undefined;
      return;
    }
    const neighborhood = this.#neighborhood;
    if (this.#neighborhoodFreshness === "refreshing" && neighborhood === null) return;
    const node = this.#satelliteById.get(pin.id);
    if (neighborhood?.focusSessionId !== pin.focusSessionId || node?.sessionId !== pin.sessionId ||
        node.turnId !== pin.turnId || node.role !== pin.role) this.#selectedSatellite = undefined;
  }

  private announceNeighborhoodFreshness(previous: SpatialSemanticNeighborhoodFreshness): void {
    if (previous === this.#neighborhoodFreshness)
      return;
    const count = this.#satelliteById.size;
    const suffix = `${count} related result${count === 1 ? "" : "s"}`;
    // Routine background refresh stays quiet. Invalidation alone is not a
    // warning, including for screen-reader users; announce validated results.
    this.chrome.announce(this.#neighborhoodFreshness === "current"
      ? `${suffix} loaded.`
      : "");
  }

  private previewSatellite(satelliteId: string | undefined): void {
    if (satelliteId !== undefined && !this.satelliteIsCurrent(satelliteId)) {
      satelliteId = undefined;
    }
    if (satelliteId !== undefined &&
      !this.#satelliteById.has(satelliteId) &&
      !this.#records.targets.has(satelliteId)) {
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
    if (this.#records.targets.has(satelliteId)) {
      await this.selectDomainRecord(satelliteId, this.#cards.records.get(satelliteId));
      return;
    }
    if (this.#neighborhoodFreshness !== "current") {
      this.chrome.announce("Related conversations are stale; navigation is paused.");
      return;
    }
    const node = this.#satelliteById.get(satelliteId);
    if (node === undefined || this.#neighborhood === null) {
      return;
    }
    this.#selectedId = undefined;
    this.#selectedSatellite = {
      kind: "message",
      id: satelliteId,
      focusSessionId: this.#neighborhood.focusSessionId,
      sessionId: node.sessionId,
      turnId: node.turnId,
      role: node.role,
    };
    this.renderInspector();
    this.updateCardStates();
    this.syncRendererInteraction();
    this.#perspective.focus(satelliteId);
    this.chrome.alternative.open = false;
    // In the full scene a click reads the particle in place; leaving the
    // scene for its conversation is a separate, explicit action.
    if (this.#perspective.fullSpatial) {
      this.chrome.announce(`Related message selected: ${node.title}. Open it from the preview.`);
      return;
    }
    await this.openSatellite(satelliteId);
  }

  /** The conversation's own file preview, reached through the same seam as its media. */
  private async previewArtifact(query: SpatialSemanticArtifactPreviewQuery | SpatialAcquiredFilePreviewQuery): Promise<boolean> {
    if (this.#disposed || query.signal?.aborted) return false;
    this.#artifactPreview?.abort();
    const messageFile = "versionId" in query;
    if (!(messageFile ? this.surface.previewArtifact : this.surface.previewAcquiredFile)) {
      this.chrome.announce("File preview is unavailable here.");
      return false;
    }
    const request = new AbortController();
    this.#artifactPreview = request;
    const signal = query.signal ? AbortSignal.any([query.signal, request.signal]) : request.signal;
    let shown = false;
    try {
      const { sessionId, turnId, messageBraneId } = query.target;
      const fallbackFocus = () => {
        if (this.#disposed) return undefined;
        const replacement = query.fallbackFocus?.();
        if (replacement?.isConnected && !replacement.closest("[hidden], [inert], :disabled")) return replacement;
        const item = this.#items.find(item => item.target?.sessionId === sessionId
          && item.target.turnId === turnId && item.target.messageBraneId === messageBraneId);
        const node = this.#satelliteById.get(messageBraneId);
        const id = item?.id ?? (node?.sessionId === sessionId && node.turnId === turnId ? node.braneId : undefined);
        const row = id === undefined ? undefined : this.#perspective.sourceItemButton(id);
        return row?.isConnected && !row.closest("[hidden], [inert], :disabled") ? row : this.chrome.mode;
      };
      shown = messageFile
        ? await this.surface.previewArtifact!({ ...query, signal, fallbackFocus })
        : await this.surface.previewAcquiredFile!({ ...query, signal, fallbackFocus });
    }
    catch {
      shown = false;
    }
    if (this.#artifactPreview === request) this.#artifactPreview = undefined;
    if (signal.aborted) return false;
    if (!shown) {
      this.chrome.announce(messageFile ? "This file cannot be previewed from here."
        : "The acquired file is unavailable. Show this turn in the conversation to review its files.");
    }
    return shown;
  }

  private async openSatellite(satelliteId: string): Promise<void> {
    if (this.#neighborhoodFreshness !== "current") {
      this.chrome.announce("Related conversations are stale; navigation is paused.");
      return;
    }
    const node = this.#satelliteById.get(satelliteId);
    if (node === undefined) return;
    const navigationSequence = ++this.#semanticNavigationSequence;
    let navigated = false;
    try {
      navigated = await this.surface.navigateToTarget({
        sessionId: node.sessionId,
        messageBraneId: node.braneId,
        turnId: node.turnId,
      });
    }
    catch {
      navigated = false;
    }
    if (this.#disposed ||
      navigationSequence !== this.#semanticNavigationSequence) {
      return;
    }
    this.chrome.announce(navigated
      ? `Opened related session: ${node.title}.`
      : `Could not open the exact related message: ${node.title}.`);
  }

  private async selectPrimary(itemId: string): Promise<void> {
    const item = this.#itemById.get(itemId);
    // In the full scene a click selects the card and reads it in the
    // inspector; returning to the reader is the inspector's explicit action.
    if (item?.target === undefined || this.#perspective.fullSpatial) {
      this.toggleSelection(itemId);
      return;
    }
    await this.openPrimary(itemId);
  }

  private async openPrimary(itemId: string): Promise<void> {
    const item = this.#itemById.get(itemId);
    if (item?.target === undefined) return;
    this.#selectedId = undefined;
    this.#selectedSatellite = undefined;
    this.chrome.alternative.open = false;
    // The exact-message host observer can acknowledge navigation only after
    // the canonical reader is visible. Restore it before publishing the
    // already validated target; the host owns URL state and auto-scroll.
    this.#perspective.exitFullSpatial(false);
    const navigationSequence = ++this.#semanticNavigationSequence;
    let navigated = false;
    try {
      navigated = await this.surface.navigateToTarget(item.target);
    }
    catch {
      navigated = false;
    }
    if (this.#disposed ||
      navigationSequence !== this.#semanticNavigationSequence) {
      return;
    }
    this.chrome.announce(navigated
      ? `Opened conversation message: ${item.title}.`
      : `Could not open the exact conversation message: ${item.title}.`);
  }

  private async selectDomainRecord(identity: string, trigger?: HTMLElement): Promise<void> {
    if (this.#records.freshness !== "current") {
      this.chrome.announce("Related records are stale; record actions are paused.");
      return;
    }
    const target = this.#records.targets.get(identity);
    if (target === undefined)
      return;
    this.#selectedId = undefined;
    this.#selectedSatellite = { id: identity, kind: "record" };
    this.renderInspector();
    this.updateCardStates();
    this.syncRendererInteraction();
    this.#perspective.focus(identity);
    this.chrome.alternative.open = false;
    const opened = await this.#records.open(identity, trigger);
    if (!this.#disposed) {
      this.chrome.announce(opened
        ? `Opened record: ${target.node.label}.`
        : `Could not open the current record: ${target.node.label}.`);
    }
  }

  private async openInteractiveRecord(identity: string, trigger?: HTMLElement, stillSelected?: () => boolean): Promise<void> {
    const target = this.#records.targets.get(identity);
    if (target === undefined) return;
    const opened = await this.#records.openInteractive(identity, trigger, false, stillSelected);
    if (!this.#disposed && stillSelected?.() !== false) this.chrome.announce(opened
      ? `Opened interactive view: ${target.node.label}.`
      : `Could not open the current interactive view: ${target.node.label}.`);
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
    this.#selectedSatellite = undefined;
    this.#selectedId = this.#selectedId === itemId ? undefined : itemId;
    this.renderInspector();
    this.updateCardStates();
    this.syncRendererInteraction();
    if (this.#selectedId === undefined) {
      this.#perspective.clearMemberFocus();
    } else if (this.#perspective.fullSpatial) {
      this.#perspective.focus(itemId);
    }
    const item = this.#itemById.get(itemId);
    this.chrome.announce(this.#selectedId === undefined
      ? "Spatial selection cleared."
      : `${item?.title ?? "Semantic object"} selected.`);
  }

  private clearSelection(): void {
    if (this.#selectedId === undefined &&
      this.#selectedSatellite === undefined) {
      return;
    }
    this.#selectedId = undefined;
    this.#selectedSatellite = undefined;
    this.#hoveredId = undefined;
    this.#hoveredSatelliteId = undefined;
    this.renderInspector();
    this.updateCardStates();
    this.syncRendererInteraction();
    this.#perspective.clearMemberFocus();
    this.chrome.announce("Spatial selection cleared.");
  }

  private feedbackSubject(identity: string): FeedbackSubject | undefined {
    const message = this.#satelliteById.get(identity);
    const record = this.#records.targets.get(identity)?.node;
    const projection = message ? this.#neighborhood : this.#records.neighborhood;
    if (!projection || !("focusVersionId" in projection) || !projection.focusVersionId ||
      !this.satelliteIsCurrent(identity))
      return undefined;
    const authorityId = "ai.branespace.core.conversations/local";
    const target = message
      ? { authorityId, braneId: message.braneId, versionId: message.braneId }
      : record && "relevance" in record
        ? {
          authorityId: (record as import("../../../contracts/relevance/spatial").SpatialRelevanceRecordNode).relevance.authorityId,
          braneId: record.recordId,
          versionId: record.versionBraneId
        }
        : undefined;
    if (!target)
      return undefined;
    return {
      context: {
        authorityId,
        braneId: projection.focusSessionId,
        versionId: projection.focusVersionId as string
      },
      target,
      kind: "context_usefulness"
    };
  }

  private createFeedbackControls(identity: string, deferInspection = false): HTMLElement {
    return feedbackControls({
      operations: () => this.options.feedback?.(),
      subject: () => this.feedbackSubject(identity),
      signal: this.#abort.signal,
      visibility: this.#feedbackVisibility,
      deferInspection,
    });
  }

  private hasMessageContinuation(): boolean {
    return (this.#neighborhood?.schemaId ===
      SPATIAL_SEMANTIC_NEIGHBORHOOD_V2_SCHEMA_ID &&
      this.#neighborhood.nextCursor !== null &&
      this.#neighborhoodFreshness === "current" &&
      typeof this.surface.loadMoreSemanticNeighborhood === "function");
  }
}
