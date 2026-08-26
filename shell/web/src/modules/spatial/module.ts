import type {
  Disposable,
  ExtensionMountContext,
  FrontendContributionModule,
  FrontendModuleRuntime,
} from "../../composition/contracts";
import {
  AGENTIC_SPATIAL_EXTENSION_TARGET,
  SPATIAL_LOCAL_LEXICAL_PLUGIN_ID,
  SPATIAL_LOCAL_LEXICAL_PROVIDER_ID,
  SPATIAL_SEMANTIC_NEIGHBORHOOD_CAPABILITY,
  SPATIAL_SEMANTIC_NEIGHBORHOOD_SCHEMA_ID,
  type AgenticSpatialSurfaceV1,
  type SpatialSemanticItem,
  type SpatialSemanticNeighborhood,
  type SpatialSemanticNeighborhoodFreshness,
  type SpatialSemanticNeighborhoodNode,
} from "../../contracts/spatial";
import "./spatial.css";
import {
  mountThreeSpatialRenderer,
  type SpatialRendererInteraction,
  type SpatialRendererPrimary,
  type SpatialRendererProjection,
  type SpatialRendererRelation,
  type SpatialRendererSatellite,
  type ThreeSpatialRenderer,
} from "./threeRenderer";
import {
  MAX_READER_SEMANTIC_SATELLITES,
  placeReaderSemanticArtifact,
  readerArtifactClusterTransform,
  readerArtifactPresentation,
  readerContentColumnExclusion,
  selectReaderSemanticRelations,
  type ReaderArtifactLayout,
  type SemanticScreenRect,
} from "./semanticParticleField";

const MAX_SPATIAL_ITEMS = 64;
const MAX_IDENTITY_LENGTH = 255;
const MAX_TITLE_LENGTH = 160;
const MAX_NEIGHBOR_TITLE_LENGTH = 256;
const MAX_SUMMARY_LENGTH = 280;
const MAX_NEIGHBORHOOD_FOCUS_NODES = 16;
const MAX_NEIGHBORHOOD_NODES = 40;
const MAX_NEIGHBORHOOD_EDGES = 24;
const READER_INTERACTIVE_SELECTOR =
  "a[href], button, input, select, textarea, summary, [role='button'], [role='link'], [contenteditable='true'], [tabindex]:not([tabindex='-1'])";

export function createSpatialModule(): FrontendContributionModule {
  return {
    apiVersion: 1,
    activate(context): FrontendModuleRuntime {
      context.extensions.contribute<AgenticSpatialSurfaceV1>({
        id: "ai.branespace.shell.spatial.agentic-surface",
        target: AGENTIC_SPATIAL_EXTENSION_TARGET,
        priority: 100,
        mount(container, extensionContext) {
          const surface = requireSpatialSurface(extensionContext.getSnapshot());
          const controller = new SpatialFallbackController(
            container,
            surface,
            extensionContext,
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
  readonly #heading = element("h3", "spatial-heading", "Semantic space");
  readonly #mode = button("Enter spatial", "spatial-control spatial-control--primary");
  readonly #layout = button("Layout: helix", "spatial-control");
  readonly #rotateLeft = button("Rotate left", "spatial-control spatial-control--icon");
  readonly #rotateRight = button("Rotate right", "spatial-control spatial-control--icon");
  readonly #zoomOut = button("Zoom out", "spatial-control spatial-control--icon");
  readonly #zoomIn = button("Zoom in", "spatial-control spatial-control--icon");
  readonly #status = element("span", "spatial-status", "DOM spatial fallback ready");
  readonly #field = element("div", "spatial-field");
  readonly #readerSemanticLayer = element(
    "div",
    "spatial-reader-semantic-layer",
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
  readonly #readerSemanticCardById = new Map<string, HTMLButtonElement>();
  readonly #relatedButtonById = new Map<string, HTMLButtonElement>();
  readonly #satelliteById = new Map<string, SpatialSemanticNeighborhoodNode>();
  #items: readonly SpatialSemanticItem[] = [];
  #neighborhood: SpatialSemanticNeighborhood | null = null;
  #neighborhoodFreshness: SpatialSemanticNeighborhoodFreshness = "unavailable";
  #layoutMode: SpatialLayout = "helix";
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

  constructor(
    readonly container: HTMLElement,
    readonly surface: AgenticSpatialSurfaceV1,
    readonly context: ExtensionMountContext<AgenticSpatialSurfaceV1>,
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
    this.updateModeControl(false);
    this.#layout.hidden = true;
    this.#rotateLeft.hidden = true;
    this.#rotateRight.hidden = true;
    this.#zoomOut.hidden = true;
    this.#zoomIn.hidden = true;
    this.#toolbar.append(
      this.#heading,
      this.#mode,
      this.#layout,
      this.#rotateLeft,
      this.#rotateRight,
      this.#zoomOut,
      this.#zoomIn,
      this.#status,
    );
    this.#field.setAttribute("aria-label", "Semantic cards");
    this.#readerSemanticLayer.setAttribute(
      "aria-label",
      "Related semantic conversations",
    );
    this.#readerSemanticLayer.hidden = true;
    this.#field.append(this.#readerSemanticLayer);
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
      this.#field,
      this.#inspector,
      this.#alternative,
      this.#live,
    );
    this.container.append(this.#root);
    void mountThreeSpatialRenderer(this.#field, {
      onSatelliteHover: (satelliteId) => this.previewSatellite(satelliteId),
      onSatelliteSelect: ({ satelliteId }) =>
        this.selectSatellite(satelliteId),
      onAccelerationLost: () => this.handleAccelerationLoss(),
      onSemanticProjectionStatus: ({ omittedSatelliteIds }) => {
        if (this.#disposed) return;
        this.#gpuOmittedSemanticIds = new Set(
          omittedSatelliteIds.filter((id) => this.#satelliteById.has(id)),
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
    this.#relatedButtonById.clear();
    this.#gpuOmittedSemanticIds.clear();
    this.#root.remove();
  }

  private refresh(): void {
    if (this.#disposed) {
      return;
    }
    const previousFreshness = this.#neighborhoodFreshness;
    let items: readonly SpatialSemanticItem[];
    try {
      items = validateItems(this.surface.getItems());
    } catch {
      items = [];
      this.#status.textContent = "Semantic projection unavailable";
    }
    this.#items = items;
    try {
      this.#neighborhood = validateNeighborhood(
        this.surface.getSemanticNeighborhood(),
      );
      this.#neighborhoodFreshness = validateNeighborhoodFreshness(
        this.surface.getSemanticNeighborhoodFreshness(),
        this.#neighborhood,
      );
    } catch {
      this.#neighborhood = null;
      this.#neighborhoodFreshness = "unavailable";
    }
    this.#root.dataset.semanticProjectionState = this.#neighborhoodFreshness;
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
    if (
      this.#selectedSatelliteId !== undefined &&
      (!this.#satelliteById.has(this.#selectedSatelliteId) ||
        this.#neighborhoodFreshness !== "current")
    ) {
      this.#selectedSatelliteId = undefined;
    }
    if (
      this.#hoveredSatelliteId !== undefined &&
      (!this.#satelliteById.has(this.#hoveredSatelliteId) ||
        this.#neighborhoodFreshness !== "current")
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
    const primaryBraneIds = new Set(
      this.#items
        .map((item) => item.braneId)
        .filter((braneId): braneId is string => braneId !== undefined),
    );
    const neighborhood = this.#neighborhood;
    if (neighborhood === null) {
      return;
    }
    const nodeById = new Map(
      neighborhood.nodes.map((node) => [node.braneId, node]),
    );
    for (const edge of neighborhood.edges) {
      if (!primaryBraneIds.has(edge.sourceBraneId)) {
        continue;
      }
      const target = nodeById.get(edge.targetBraneId);
      if (target !== undefined && !primaryBraneIds.has(target.braneId)) {
        this.#satelliteById.set(target.braneId, target);
      }
    }
  }

  private rebuildCards(): void {
    const retainedIds = new Set(this.#items.map((item) => item.id));
    for (const [itemId, card] of this.#cardById) {
      if (!retainedIds.has(itemId)) {
        card.remove();
        this.#cardById.delete(itemId);
      }
    }
    this.updateRelatedControl();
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
      card.setAttribute("aria-label", `${item.title}: ${item.summary}`);
      requireCardPart(card, ".spatial-card__title").textContent = item.title;
      requireCardPart(card, ".spatial-card__ordinal").textContent = String(
        index + 1,
      ).padStart(2, "0");
      requireCardPart(card, ".spatial-card__summary").textContent = item.summary;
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
        card = button("", "spatial-reader-semantic-card");
        card.append(
          element("span", "spatial-reader-semantic-card__type"),
          element("strong", "spatial-reader-semantic-card__title"),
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
        card.addEventListener("focus", () => {
          this.setReaderClusterExpanded(card?.dataset.spatialAnchorId);
          this.previewSatellite(node.braneId);
        }, { signal: this.#abort.signal });
        card.addEventListener("blur", (event) => {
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
        this.#readerSemanticLayer.append(card);
      }
      card.hidden = true;
      card.dataset.spatialBraneId = node.braneId;
      card.dataset.spatialSessionId = node.sessionId;
      card.dataset.spatialTurnId = node.turnId;
      card.dataset.spatialRole = node.role;
      card.disabled = this.#neighborhoodFreshness !== "current";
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
        `Open related session: ${node.title}. ${node.role} message; ` +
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
    const relatedCount = this.#satelliteById.size;
    this.#alternative.hidden = relatedCount === 0;
    if (relatedCount === 0) {
      this.#alternative.open = false;
    }
    this.#alternativeCount.textContent = String(relatedCount);
    this.#alternative.dataset.projectionState = this.#neighborhoodFreshness;
    this.#alternativeLabel.textContent =
      this.#neighborhoodFreshness === "current"
        ? "Related"
        : this.#neighborhoodFreshness === "refreshing"
          ? "Related · updating"
          : "Related · stale";
    this.#alternativeSummary.setAttribute(
      "aria-label",
      this.#neighborhoodFreshness === "current"
        ? `Related semantic conversation${relatedCount === 1 ? "" : "s"}, ${relatedCount}`
        : this.#neighborhoodFreshness === "refreshing"
          ? `Related semantic conversations updating, ${relatedCount} stale result${relatedCount === 1 ? "" : "s"}; navigation paused`
          : `Related semantic conversations stale, ${relatedCount} result${relatedCount === 1 ? "" : "s"}; navigation paused`,
    );
    this.updateReaderNavigationMode();
  }

  private updateReaderNavigationMode(): void {
    this.#root.dataset.readerSemanticNavigation = "semantic-cards";
  }

  private readerAnchorForTarget(target: EventTarget | null): string | undefined {
    return target instanceof Element
      ? target.closest<HTMLElement>(".spatial-reader-semantic-card")?.dataset
        .spatialAnchorId
      : undefined;
  }

  private setReaderClusterExpanded(anchorId?: string): void {
    for (const card of this.#readerSemanticCardById.values()) {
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
    const message =
      this.#neighborhoodFreshness === "current"
        ? `Related semantic conversations current. ${suffix}.`
        : this.#neighborhoodFreshness === "refreshing"
          ? `Related semantic conversations updating. ${suffix} stale; navigation paused.`
          : this.#neighborhoodFreshness === "degraded"
            ? `Related semantic conversations stale. ${suffix}; navigation paused.`
            : "Related semantic conversations unavailable.";
    this.announce(message);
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
    card.addEventListener("click", () => this.toggleSelection(itemId), {
      signal: this.#abort.signal,
    });
    return card;
  }

  private syncRendererProjection(): void {
    const renderer = this.#threeRenderer;
    if (renderer === undefined) {
      return;
    }
    const primary: SpatialRendererPrimary[] = [];
    const primaryIdByBraneId = new Map<string, string>();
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
    const satellites: SpatialRendererSatellite[] =
      this.#neighborhoodFreshness === "current"
        ? [...this.#satelliteById.values()].map((node) => ({
            id: node.braneId,
            type:
              node.role === "user" ? "Related question" : "Related response",
            title: node.title,
            summary: node.summary,
            accent: accentForRole(node.role),
            sessionId: node.sessionId,
          }))
        : [];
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
        });
      }
    }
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
    if (this.#neighborhoodFreshness !== "current") {
      satelliteId = undefined;
    }
    if (
      satelliteId !== undefined &&
      !this.#satelliteById.has(satelliteId)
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
    this.#fullSpatial = true;
    this.hideReaderSemanticFallback();
    this.surface.readerRoot.hidden = true;
    this.surface.readerRoot.inert = true;
    this.surface.readerRoot.setAttribute("aria-hidden", "true");
    this.surface.composerRoot.hidden = true;
    this.surface.composerRoot.inert = true;
    this.surface.composerRoot.setAttribute("aria-hidden", "true");
    this.#root.classList.add("spatial-enhancement--full");
    renderer.setMode(this.#layoutMode);
    this.setCardsHidden(false);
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
    if (!fullSpatial && this.#reducedMotion?.matches === true) {
      this.#mode.textContent = "Spatial unavailable";
      this.#mode.setAttribute(
        "aria-label",
        "3D spatial mode unavailable because reduced motion is requested; the linear reader remains available",
      );
      this.#mode.setAttribute("aria-pressed", "false");
      this.#mode.title =
        "Reduced motion keeps Spatial in the linear reader.";
      this.#mode.disabled = true;
      return;
    }
    if (!fullSpatial && !this.#rendererSettled) {
      this.#mode.textContent = "Checking spatial";
      this.#mode.setAttribute(
        "aria-label",
        "Checking 3D spatial mode availability",
      );
      this.#mode.setAttribute("aria-pressed", "false");
      this.#mode.title = "Checking WebGL or WebGPU acceleration";
      this.#mode.disabled = true;
      return;
    }
    if (!fullSpatial && this.#threeRenderer === undefined) {
      this.#mode.textContent = "Spatial unavailable";
      this.#mode.setAttribute(
        "aria-label",
        "3D spatial mode unavailable because WebGL or WebGPU acceleration is unavailable; reader semantic artifacts remain available",
      );
      this.#mode.setAttribute("aria-pressed", "false");
      this.#mode.title =
        "3D spatial mode requires WebGL or WebGPU acceleration. Reader semantic artifacts remain available.";
      this.#mode.disabled = true;
      return;
    }
    if (!fullSpatial && this.#gpuOmittedSemanticIds.size > 0) {
      this.#mode.textContent = "Spatial unavailable";
      this.#mode.setAttribute(
        "aria-label",
        "3D spatial mode unavailable because labeled semantic projection could not initialize; reader semantic artifacts remain available",
      );
      this.#mode.setAttribute("aria-pressed", "false");
      this.#mode.title =
        "3D spatial mode requires labeled semantic rendering. Reader semantic artifacts remain available.";
      this.#mode.disabled = true;
      return;
    }
    const label = fullSpatial ? "Exit spatial" : "Enter spatial";
    this.#mode.textContent = label;
    this.#mode.setAttribute("aria-label", `${label} mode`);
    this.#mode.setAttribute("aria-pressed", fullSpatial ? "true" : "false");
    this.#mode.title = `${label} mode`;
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

  private renderInspector(): void {
    const primaryId = this.#selectedId ?? this.#hoveredId;
    // Reader satellite previews stay attached to the satellite itself. The
    // detached inspector is reserved for explicit selections and primary
    // spatial objects, so pointer exploration never summons a remote panel.
    const satelliteId = this.#selectedSatelliteId;
    const item = this.#itemById.get(primaryId ?? "");
    const satellite = this.#satelliteById.get(satelliteId ?? "");
    this.#inspector.replaceChildren();
    this.#inspector.hidden = item === undefined && satellite === undefined;
    if (item === undefined && satellite === undefined) {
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
    this.syncRendererInteraction();
  }

  private updateStatus(): void {
    const rendererState = !this.#rendererSettled
      ? "pending"
      : this.#threeRenderer === undefined
        ? "reader-only"
        : "accelerated";
    const mode = this.#fullSpatial
      ? `Full spatial · ${this.#layoutMode}`
      : this.#reducedMotion?.matches === true
        ? "DOM reader · reduced motion"
        : rendererState === "reader-only" || this.#gpuOmittedSemanticIds.size > 0
          ? "DOM reader · labeled semantic artifacts"
          : "DOM reader · semantic neighborhood";
    const renderer =
      rendererState === "pending"
        ? "checking WebGL or WebGPU acceleration"
        : this.#threeRenderer === undefined
          ? "accessible DOM fallback · 3D spatial mode unavailable"
          : this.#gpuOmittedSemanticIds.size > 0
            ? `${this.#threeRenderer.backend} · labeled semantic DOM fallback`
            : this.#threeRenderer.backend;
    const objectCount = this.#items.length + this.#satelliteById.size;
    const semanticState =
      this.#neighborhoodFreshness === "current"
        ? "semantic neighborhood current"
        : this.#neighborhoodFreshness === "refreshing"
          ? "semantic neighborhood updating · previous relations stale"
          : this.#neighborhoodFreshness === "degraded"
            ? "semantic neighborhood stale · navigation paused"
            : "semantic neighborhood unavailable";
    this.#status.dataset.semanticState = this.#neighborhoodFreshness;
    this.#status.dataset.rendererState = rendererState;
    this.#status.textContent = `${semanticState} · ${mode} · ${objectCount} object${objectCount === 1 ? "" : "s"} · ${renderer}`;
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
      this.#neighborhoodFreshness === "current" &&
      this.#satelliteById.size > 0;
  }

  private hideReaderSemanticFallback(): void {
    this.setReaderClusterExpanded();
    this.#readerSemanticLayer.hidden = true;
    for (const card of this.#readerSemanticCardById.values()) {
      card.hidden = true;
    }
  }

  private layoutReaderSemanticFallback(): void {
    this.hideReaderSemanticFallback();
    this.#readerSemanticLayer.dataset.projectionState =
      this.#neighborhoodFreshness;
    if (!this.readerSemanticFallbackEligible()) return;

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
    const eligibleRelations = (this.#neighborhood?.edges ?? []).flatMap(
      (edge) => {
        const item = itemByBraneId.get(edge.sourceBraneId);
        const node = this.#satelliteById.get(edge.targetBraneId);
        const card = this.#readerSemanticCardById.get(edge.targetBraneId);
        if (item === undefined || node === undefined || card === undefined) {
          return [];
        }
        const anchorRect = item.element.getBoundingClientRect();
        if (!screenRectsOverlapVertically(anchorRect, readerRect)) return [];
        return [{
          anchorId: edge.sourceBraneId,
          satelliteId: edge.targetBraneId,
          similarity: edge.score,
          rank: edge.rank,
          edge,
          item,
          card,
          anchorRect,
        }];
      },
    );
    const readerCandidatePool = selectReaderSemanticRelations(
      eligibleRelations,
      MAX_READER_SEMANTIC_SATELLITES,
    );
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
      if (placedCardCount >= MAX_READER_SEMANTIC_SATELLITES) break;
      const candidate = candidates[0];
      if (candidate === undefined) continue;
      const { item, anchorRect } = candidate;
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
      const boundedCandidates = candidates.slice(
        0,
        MAX_READER_SEMANTIC_SATELLITES - placedCardCount,
      );
      successfulClusters.push({
        candidates: boundedCandidates,
        layout,
        side,
      });
      placedCardCount += boundedCandidates.length;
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

  private layoutReaderSatellites(): void {
    this.layoutReaderSemanticFallback();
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

function requireSpatialSurface(value: unknown): AgenticSpatialSurfaceV1 {
  if (
    value === null ||
    typeof value !== "object" ||
    (value as Partial<AgenticSpatialSurfaceV1>).apiVersion !== 1 ||
    typeof (value as Partial<AgenticSpatialSurfaceV1>).viewId !== "string" ||
    !((value as Partial<AgenticSpatialSurfaceV1>).readerRoot instanceof HTMLElement) ||
    !((value as Partial<AgenticSpatialSurfaceV1>).composerRoot instanceof HTMLElement) ||
    typeof (value as Partial<AgenticSpatialSurfaceV1>).getItems !== "function" ||
    typeof (value as Partial<AgenticSpatialSurfaceV1>).getSemanticNeighborhood !==
      "function" ||
    typeof (value as Partial<AgenticSpatialSurfaceV1>)
      .getSemanticNeighborhoodFreshness !== "function" ||
    typeof (value as Partial<AgenticSpatialSurfaceV1>).navigateToTarget !==
      "function" ||
    typeof (value as Partial<AgenticSpatialSurfaceV1>).subscribe !== "function"
  ) {
    throw new TypeError("Agentic spatial surface contract is invalid.");
  }
  return value as AgenticSpatialSurfaceV1;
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
      !(item.element instanceof HTMLElement)
    ) {
      throw new TypeError("Spatial semantic item is invalid.");
    }
    ids.add(item.id);
    return item;
  });
}

function validateNeighborhood(
  value: SpatialSemanticNeighborhood | null,
): SpatialSemanticNeighborhood | null {
  if (value === null) {
    return null;
  }
  if (
    value === undefined ||
    typeof value !== "object" ||
    value.schemaId !== SPATIAL_SEMANTIC_NEIGHBORHOOD_SCHEMA_ID ||
    (value.state !== "ready" && value.state !== "empty") ||
    !boundedString(value.focusSessionId, 1, MAX_IDENTITY_LENGTH) ||
    (value.focusTurnId !== null &&
      !boundedString(value.focusTurnId, 1, MAX_IDENTITY_LENGTH)) ||
    !Number.isSafeInteger(value.sourceWatermark) ||
    value.sourceWatermark < 0 ||
    value.providerId !== SPATIAL_LOCAL_LEXICAL_PROVIDER_ID ||
    value.providerPluginId !== SPATIAL_LOCAL_LEXICAL_PLUGIN_ID ||
    value.providerCapabilityName !==
      SPATIAL_SEMANTIC_NEIGHBORHOOD_CAPABILITY ||
    typeof value.truncated !== "boolean" ||
    !Array.isArray(value.nodes) ||
    value.nodes.length > MAX_NEIGHBORHOOD_NODES ||
    !Array.isArray(value.edges) ||
    value.edges.length > MAX_NEIGHBORHOOD_EDGES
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
      edge.score < 0 ||
      edge.score > 1 ||
      !Number.isSafeInteger(edge.rank) ||
      edge.rank < 1 ||
      edge.rank > MAX_NEIGHBORHOOD_EDGES ||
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
    focusNodes.length > MAX_NEIGHBORHOOD_FOCUS_NODES ||
    targetNodes.length > MAX_NEIGHBORHOOD_EDGES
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
