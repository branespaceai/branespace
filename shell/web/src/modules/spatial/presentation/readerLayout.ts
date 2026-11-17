import { createIconElement } from "@brane-uikit";
import { type AgenticSpatialSurfaceV3, type SpatialRelevanceScore, type SpatialSemanticItem } from "../../../contracts/relevance/spatial";
import {
  placeReaderSemanticArtifact,
  readerArtifactClusterTransform,
  readerArtifactPresentation,
  readerContentColumnExclusion,
  readerMasonryRowSpan,
  type ReaderArtifactLayout,
  type SemanticScreenRect,
} from "../scene/semantics/readerSemanticLayout";
import {
  rankReaderSemanticRelations,
  selectReaderSemanticRelations,
} from "../scene/semantics/semanticRelations";
import {
  domainRecordProjectionIdentity,
  domainRecordTargetIdentity
} from "../records/neighborhoodPages";
import { SpatialCards } from "./cards";
import { SpatialChrome } from "./chrome";
import { setUiTooltip } from "../../../host/ui/tooltipOverlay";
import { hasCompleteCosineScores, meetsCosineThreshold, strongestCosineScores } from "../filtering/predicate";
import { DEFAULT_COSINE_THRESHOLD, mountCosineThreshold } from "../filtering/threshold";
import { combinedSemanticFreshness, readerSemanticFallbackVisible, type SpatialViewProjection } from "./projection";
interface ReaderContinuation {
  readonly hasMessageContinuation: () => boolean;
  readonly hasDomainRecordContinuation: () => boolean;
  readonly loadMessages: () => Promise<boolean>;
  readonly loadMoreDomainRecordNeighborhood: () => Promise<boolean>;
}
const READER_MASONRY_COLUMN_MIN_PX = 240;
const READER_MASONRY_COLUMN_GAP_PX = 12;
const READER_MASONRY_ROW_PX = 4;
const READER_MASONRY_ROW_GAP_PX = 8;
const READER_MASONRY_PADDING_PX = 12;
const READER_MASONRY_CARD_MIN_HEIGHT_PX = 80;
const READER_MASONRY_FOOTER_MIN_HEIGHT_PX = 32;
const READER_INTERACTIVE_SELECTOR = "a[href], button, input, select, textarea, summary, [role='button'], [role='link'], [contenteditable='true'], [tabindex]:not([tabindex='-1'])";
interface ReaderSemanticCandidate {
  readonly anchorId: string;
  readonly satelliteId: string;
  readonly similarity: number;
  readonly rank: number;
  readonly streamOrder: number;
  readonly edge: {
    readonly score: number;
    readonly relevanceScores?: readonly (SpatialRelevanceScore | null)[];
  };
  readonly item?: SpatialSemanticItem;
  readonly card: HTMLElement;
  readonly anchorRect?: DOMRect;
}
type MovableParent = HTMLElement & { moveBefore?: (node: Node, child: Node | null) => void };

function canMovePreservingState(parent: HTMLElement): boolean {
  return typeof (parent as MovableParent).moveBefore === "function";
}

/** Reorders cards in place: moveBefore keeps their rendering state, so a reorder never
 * replays an entrance transition; without it one fragment re-inserts them. */
function moveCardsBefore(parent: HTMLElement, cards: readonly HTMLElement[], reference: Node): void {
  if (canMovePreservingState(parent)) {
    try {
      for (const card of cards) (parent as MovableParent).moveBefore!(card, reference);
      return;
    } catch {
      // A rejected move falls through to the fragment re-insert below.
    }
  }
  const fragment = document.createDocumentFragment();
  fragment.append(...cards);
  parent.insertBefore(fragment, reference);
}

/** The rail switch that shows every Regular card in the reader grid as Compact. */
function densityControl(): HTMLButtonElement {
  const control = document.createElement("button");
  control.type = "button";
  // Not a .spatial-control: those are the full scene's own controls.
  control.className = "br-button spatial-reader-density";
  control.setAttribute("aria-label", "Compact cards");
  control.setAttribute("aria-pressed", "false");
  control.append(createIconElement("density"));
  control.hidden = true;
  setUiTooltip(control, "Compact cards");
  return control;
}

/** Owns reader geometry, reveal pagination and in-flight load-more feedback. */
export class SpatialReaderLayout {
  #projection!: SpatialViewProjection;
  #fullSpatial = false;
  #disposed = false;
  #readerVisibleHighWater = 0;
  #readerRevealBatchSize = 1;
  #readerGridProjectionKey: string | undefined;
  #readerLoadingMore = false;
  #minimumCosine = DEFAULT_COSINE_THRESHOLD;
  #disposeThreshold: (() => void) | undefined;
  readonly #density = densityControl();
  #compactDensity = false;

  constructor(
    private readonly chrome: SpatialChrome,
    private readonly cards: SpatialCards,
    private readonly surface: Pick<AgenticSpatialSurfaceV3, "readerRoot" | "composerRoot">,
    private readonly callbacks: ReaderContinuation,
    private readonly requestLayout: () => void,
    signal: AbortSignal
  ) {
    // Cards fade in only where reordering can move them without re-inserting them.
    chrome.readerSemanticLayer.dataset.cardEntrance = String(canMovePreservingState(chrome.readerSemanticLayer));
    // Local to this view, like the relevance threshold; chosen card sizes keep their own.
    this.#density.addEventListener("click", () => {
      this.#compactDensity = !this.#compactDensity;
      chrome.root.dataset.readerDensity = this.#compactDensity ? "compact" : "regular";
      this.#density.setAttribute("aria-pressed", String(this.#compactDensity));
      this.requestLayout();
    }, { signal });
    chrome.readerSemanticMore.addEventListener("click", () => {
      if (chrome.readerSemanticMore.getAttribute("aria-disabled") === "true")
        return;
      if (chrome.readerSemanticMore.dataset.action === "load") {
        void this.loadMoreReaderSemantics();
        return;
      }
      this.#readerVisibleHighWater += this.#readerRevealBatchSize;
      this.requestLayout();
    }, { signal });
  }

  dispose(): void {
    this.#disposed = true;
    this.#disposeThreshold?.();
    this.#disposeThreshold = undefined;
    this.#density.remove();
  }

  allowsContextualOffer(edge: Parameters<typeof meetsCosineThreshold>[0], fullSpatial: boolean): boolean {
    const field = (this.chrome.field.hidden ? this.chrome.root : this.chrome.field).getBoundingClientRect();
    const reader = this.surface.readerRoot.getBoundingClientRect();
    const dedicatedGrid = !fullSpatial && field.width > 0 && reader.width > 0 && field.right <= reader.left + 1;
    return !dedicatedGrid || meetsCosineThreshold(edge, this.#minimumCosine);
  }

  private readerSemanticFallbackEligible(): boolean {
    return readerSemanticFallbackVisible(this.#projection, this.#fullSpatial);
  }

  hideReaderSemanticFallback(): void {
    this.chrome.placeRelatedStatus();
    this.cards.setReaderClusterExpanded();
    this.chrome.readerSemanticLayer.hidden = this.chrome.readerContextualLayer.hidden;
    this.chrome.readerSemanticFooter.hidden = true;
    for (const card of this.cards.messages.values()) {
      card.hidden = true;
    }
    for (const card of this.cards.records.values()) {
      card.hidden = true;
    }
  }

  layout(projection: SpatialViewProjection, fullSpatial: boolean): void {
    if (this.#disposed)
      return;
    this.#projection = projection;
    this.#fullSpatial = fullSpatial;
    this.chrome.readerSemanticLayer.dataset.projectionState =
      combinedSemanticFreshness(this.#projection);
    const fieldRect = this.chrome.field.getBoundingClientRect();
    const readerRect = this.surface.readerRoot.getBoundingClientRect();
    // The rail still has geometry when the particle field is collapsed.
    const panelRect = this.chrome.field.hidden ? this.chrome.root.getBoundingClientRect() : fieldRect;
    const dedicatedGrid = !this.#fullSpatial && panelRect.width > 0 && readerRect.width > 0 &&
      panelRect.right <= readerRect.left + 1;
    this.chrome.readerSemanticFilter.hidden = !dedicatedGrid;
    // The rail is mounted after this layout is built, so the switch joins it here, beside Enter spatial.
    if (this.chrome.mode.parentElement && this.#density.previousElementSibling !== this.chrome.mode)
      this.chrome.mode.after(this.#density);
    this.#density.hidden = !dedicatedGrid || this.chrome.field.hidden;
    this.chrome.root.dataset.readerLayout = dedicatedGrid ? "grid" : "ambient";
    if (dedicatedGrid && !this.#disposeThreshold) {
      this.#disposeThreshold = mountCosineThreshold(this.chrome.readerSemanticFilter, minimum => {
        this.#minimumCosine = minimum;
        this.#readerVisibleHighWater = 0;
        this.requestLayout();
      }, this.chrome.readerSemanticLayer.id);
    }
    if (this.chrome.field.hidden || fieldRect.width <= 0 ||
      fieldRect.height <= 0 ||
      readerRect.width <= 0 ||
      readerRect.height <= 0) {
      this.hideReaderSemanticFallback();
      return;
    }
    if (dedicatedGrid) this.layoutContextualCards();
    else {
      this.chrome.readerContextualLayer.style.gridColumn = "";
      this.chrome.readerContextualLayer.style.gridRow = "";
    }
    this.chrome.semanticLoading.style.gridTemplateColumns =
      `repeat(${fieldRect.width >= 552 ? 2 : 1}, minmax(0, 1fr))`;
    if (!this.readerSemanticFallbackEligible()) {
      this.hideReaderSemanticFallback();
      return;
    }
    const itemByBraneId = new Map<string, SpatialSemanticItem>();
    const occupied: SemanticScreenRect[] = [];
    const contentRects: SemanticScreenRect[] = [];
    for (const item of this.#projection.items) {
      if (item.braneId !== undefined)
        itemByBraneId.set(item.braneId, item);
      const itemRect = item.element.getBoundingClientRect();
      appendVisibleScreenRect(occupied, itemRect);
      appendVisibleScreenRect(contentRects, itemRect);
    }
    for (const control of this.surface.readerRoot.querySelectorAll<HTMLElement>(READER_INTERACTIVE_SELECTOR)) {
      appendVisibleScreenRect(occupied, control.getBoundingClientRect());
    }
    const composerRect = this.surface.composerRoot.getBoundingClientRect();
    appendVisibleScreenRect(occupied, composerRect);
    appendVisibleScreenRect(contentRects, composerRect);
    const contentColumn = readerContentColumnExclusion(readerRect, contentRects);
    if (contentColumn !== undefined)
      occupied.push(contentColumn);
    appendVisibleScreenRect(occupied, this.chrome.toolbar.getBoundingClientRect());
    appendVisibleScreenRect(occupied, this.chrome.alternative.getBoundingClientRect());
    const placed: SemanticScreenRect[] = [];
    const eligibleRelations: ReaderSemanticCandidate[] = [];
    if (this.#projection.neighborhoodFreshness !== "unavailable") {
      for (const edge of this.#projection.neighborhood?.edges ?? []) {
        const item = itemByBraneId.get(edge.sourceBraneId);
        const node = this.#projection.satelliteById.get(edge.targetBraneId);
        const card = this.cards.messages.get(edge.targetBraneId);
        if (node === undefined || card === undefined) {
          continue;
        }
        if (item === undefined && !dedicatedGrid) {
          continue;
        }
        const anchorRect = item?.element.getBoundingClientRect();
        if (!dedicatedGrid &&
          anchorRect !== undefined &&
          !screenRectsOverlapVertically(anchorRect, readerRect))
          continue;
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
    if (this.#projection.domainRecordFreshness !== "unavailable") {
      for (const edge of this.#projection.domainRecordNeighborhood?.edges ?? []) {
        const item = itemByBraneId.get(edge.sourceBraneId);
        const identity = domainRecordTargetIdentity(
          edge.targetRecordTypeId,
          edge.targetRecordId,
          edge.targetRevision
        );
        const target = this.#projection.domainRecordTargetById.get(identity);
        const card = this.cards.records.get(identity);
        if (target === undefined || card === undefined) {
          continue;
        }
        if (item === undefined && !dedicatedGrid) {
          continue;
        }
        const anchorRect = item?.element.getBoundingClientRect();
        if (!dedicatedGrid &&
          anchorRect !== undefined &&
          !screenRectsOverlapVertically(anchorRect, readerRect))
          continue;
        eligibleRelations.push({
          anchorId: edge.sourceBraneId,
          satelliteId: identity,
          similarity: edge.score,
          rank: edge.rank,
          streamOrder: 1,
          edge,
          item,
          card,
          anchorRect,
        });
      }
    }
    const readerCandidatePool = dedicatedGrid
      ? rankReaderSemanticRelations(eligibleRelations)
      : selectReaderSemanticRelations(eligibleRelations, eligibleRelations.length);
    if (dedicatedGrid) {
      // Keep the loaded projection and provider order intact. This cutoff only
      // controls the reader's visible related objects, without a query or write.
      const matching = rankReaderSemanticRelations(eligibleRelations.filter(candidate =>
        meetsCosineThreshold(candidate.edge, this.#minimumCosine)));
      const unscored = new Set(eligibleRelations.filter(candidate =>
        !hasCompleteCosineScores(candidate.edge)).map(candidate => candidate.satelliteId));
      // A card's menu states its strongest cosine score over every relation that reaches it.
      this.layoutDedicatedReaderSemanticGrid(matching, fieldRect, readerCandidatePool.length, unscored.size,
        strongestCosineScores(eligibleRelations));
      return;
    }
    this.chrome.readerSemanticLayer.style.gridTemplateColumns = "";
    this.chrome.readerSemanticFooter.hidden = true;
    this.chrome.placeRelatedStatus();
    for (const card of [
      ...this.cards.messages.values(),
      ...this.cards.records.values(),
    ]) {
      card.style.order = "";
      card.style.gridColumn = "";
      card.style.gridRow = "";
    }
    const candidatesByAnchor = new Map<string, Array<(typeof readerCandidatePool)[number]>>();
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
      if (candidate === undefined)
        continue;
      const { item, anchorRect } = candidate;
      if (item === undefined || anchorRect === undefined)
        continue;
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
      if (layout === undefined)
        continue;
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
    const visibleCards = new Set<HTMLElement>();
    for (const { candidates, layout, side } of successfulClusters) {
      candidates.forEach((candidate, clusterIndex) => {
        const { edge, card } = candidate;
        visibleCards.add(card);
        const presentation = readerArtifactPresentation(
          clusterIndex,
          candidates.length,
          edge.score
        );
        const collapsed = readerArtifactClusterTransform(
          clusterIndex,
          candidates.length,
          side,
          false
        );
        const expanded = readerArtifactClusterTransform(
          clusterIndex,
          candidates.length,
          side,
          true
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
        card.style.setProperty(
          "--spatial-reader-stack-order",
          String(
            candidates.length - clusterIndex
          )
        );
        card.style.setProperty("--spatial-reader-collapsed-x", `${collapsed.x}px`);
        card.style.setProperty("--spatial-reader-collapsed-y", `${collapsed.y}px`);
        card.style.setProperty(
          "--spatial-reader-collapsed-rotation",
          `${collapsed.rotationDegrees}deg`
        );
        card.style.setProperty("--spatial-reader-expanded-x", `${expanded.x}px`);
        card.style.setProperty("--spatial-reader-expanded-y", `${expanded.y}px`);
        card.style.setProperty(
          "--spatial-reader-expanded-rotation",
          `${expanded.rotationDegrees}deg`
        );
        card.hidden = false;
      });
    }
    this.hideUnplacedCards(visibleCards);
    this.chrome.readerSemanticLayer.hidden = placedCardCount === 0 && this.chrome.readerContextualLayer.hidden;
  }

  private layoutDedicatedReaderSemanticGrid(
    candidates: readonly ReaderSemanticCandidate[],
    fieldRect: DOMRect,
    loadedCount: number,
    unscoredCount: number,
    strongestCosine: ReadonlyMap<string, string>,
  ): void {
    const projectionKey = [
      this.#projection.neighborhood?.schemaId ?? "",
      this.#projection.neighborhood?.focusSessionId ?? "",
      this.#projection.neighborhood?.focusTurnId ?? "",
      this.#projection.neighborhood?.sourceWatermark ?? "",
      this.#projection.neighborhood?.providerId ?? "",
      this.#projection.neighborhood?.providerPluginId ?? "",
      domainRecordProjectionIdentity(this.#projection.domainRecordNeighborhood),
    ].join("|");
    if (projectionKey !== this.#readerGridProjectionKey) {
      this.#readerGridProjectionKey = projectionKey;
      this.#readerVisibleHighWater = 0;
      this.#readerRevealBatchSize = 1;
    }
    const contentWidth = Math.max(1, fieldRect.width - READER_MASONRY_PADDING_PX * 2);
    const columnCount = Math.max(
      1,
      Math.min(
        2,
        Math.floor(
          (contentWidth + READER_MASONRY_COLUMN_GAP_PX) /
          (READER_MASONRY_COLUMN_MIN_PX + READER_MASONRY_COLUMN_GAP_PX)
        )
      )
    );
    this.chrome.readerSemanticLayer.style.gridTemplateColumns =
      `repeat(${columnCount}, minmax(0, 1fr))`;
    this.chrome.readerSemanticLayer.hidden = false;
    const orderedCards = candidates.map((candidate) => candidate.card);
    const mountedCards = [...this.chrome.readerSemanticLayer.children]
      .filter((child): child is HTMLElement => child instanceof HTMLElement &&
        orderedCards.includes(child));
    const orderChanged = mountedCards.length !== orderedCards.length ||
      mountedCards.some((card, index) => card !== orderedCards[index]);
    let focused: HTMLElement | undefined;
    if (orderChanged) {
      const activeElement = document.activeElement;
      focused = activeElement instanceof HTMLElement &&
        orderedCards.some((card) => card === activeElement || card.contains(activeElement))
        ? activeElement
        : undefined;
      moveCardsBefore(this.chrome.readerSemanticLayer, orderedCards, this.chrome.readerSemanticFooter);
    }
    candidates.forEach((candidate, index) => {
      const { edge, card } = candidate;
      this.cards.setReaderRelevance(card, strongestCosine.get(candidate.satelliteId));
      const presentation = readerArtifactPresentation(0, 1, edge.score);
      card.style.left = "";
      card.style.top = "";
      card.style.width = "";
      card.style.height = "";
      card.style.order = "";
      // Measure content at the chosen width before computing its masonry span.
      card.style.gridColumn = card.dataset.particleWide === "true" ? "1 / -1" : String(index % columnCount + 1);
      card.style.gridRow = "auto";
      card.dataset.spatialAnchorId = candidate.anchorId;
      card.dataset.spatialClusterIndex = "0";
      card.dataset.spatialClusterCount = "1";
      card.dataset.spatialClusterExpanded = "false";
      card.dataset.spatialDepthBand = presentation.band;
      card.style.setProperty("--spatial-reader-depth", "0px");
      card.style.setProperty("--spatial-reader-scale", "1");
      card.style.setProperty("--spatial-reader-opacity", String(presentation.opacity));
      card.style.setProperty("--spatial-reader-stack-order", "1");
      card.style.setProperty("--spatial-reader-collapsed-x", "0px");
      card.style.setProperty("--spatial-reader-collapsed-y", "0px");
      card.style.setProperty("--spatial-reader-collapsed-rotation", "0deg");
      card.style.setProperty("--spatial-reader-expanded-x", "0px");
      card.style.setProperty("--spatial-reader-expanded-y", "0px");
      card.style.setProperty("--spatial-reader-expanded-rotation", "0deg");
      card.hidden = false;
    });
    // One spare row under app cards leaves room for the toolbar on the edge of the card below.
    const contextualRows = this.layoutContextualCards();
    const firstRankedRow = 1 + contextualRows + (contextualRows > 0 ? 1 : 0);
    const rowEnds = Array.from({ length: columnCount }, () => firstRankedRow);
    const visibleRowEnds = Array.from({ length: columnCount }, () => firstRankedRow);
    const viewportHeight = Math.max(
      READER_MASONRY_CARD_MIN_HEIGHT_PX,
      fieldRect.height - READER_MASONRY_PADDING_PX * 2
    );
    let viewportVisibleCount = 0;
    const placements: Array<{
      readonly candidate: ReaderSemanticCandidate;
      readonly column: number;
      readonly columnSpan: number;
      readonly startRow: number;
      readonly rowSpan: number;
    }> = [];
    for (const candidate of candidates) {
      const { card } = candidate;
      const wide = card.dataset.particleWide === "true";
      let column = 0;
      for (let index = 1;index < rowEnds.length;index += 1) {
        if (rowEnds[index]! < rowEnds[column]!)
          column = index;
      }
      // A wide card starts below both columns and reserves both for later cards.
      const startRow = wide ? Math.max(...rowEnds) : rowEnds[column]!;
      const measuredHeight = Math.max(
        READER_MASONRY_CARD_MIN_HEIGHT_PX,
        card.scrollHeight,
        card.getBoundingClientRect().height
      );
      const rowSpan = readerMasonryRowSpan(
        measuredHeight,
        READER_MASONRY_ROW_PX,
        READER_MASONRY_ROW_GAP_PX
      );
      card.style.gridColumn = wide ? "1 / -1" : String(column + 1);
      card.style.gridRow = `${startRow} / span ${rowSpan}`;
      if (wide) rowEnds.fill(startRow + rowSpan);
      else rowEnds[column] = startRow + rowSpan;
      const startPx = (startRow - 1) *
        (READER_MASONRY_ROW_PX + READER_MASONRY_ROW_GAP_PX);
      if (startPx < viewportHeight)
        viewportVisibleCount += 1;
      placements.push({ candidate, column: wide ? 0 : column, columnSpan: wide ? columnCount : 1, startRow, rowSpan });
    }
    this.#readerRevealBatchSize = Math.max(1, viewportVisibleCount);
    const visibleCount = Math.min(
      candidates.length,
      Math.max(
        viewportVisibleCount,
        this.#readerVisibleHighWater
      )
    );
    this.#readerVisibleHighWater = Math.max(this.#readerVisibleHighWater, visibleCount);
    placements.forEach((placement, index) => {
      const visible = index < visibleCount;
      placement.candidate.card.hidden = !visible;
      if (!visible)
        return;
      for (let column = placement.column; column < placement.column + placement.columnSpan; column += 1) {
        visibleRowEnds[column] = Math.max(visibleRowEnds[column]!, placement.startRow + placement.rowSpan);
      }
    });
    this.hideUnplacedCards(new Set(orderedCards.slice(0, visibleCount)));
    const focusedCard = focused?.closest<HTMLElement>(".spatial-reader-semantic-card");
    if (focused?.isConnected && focusedCard && !focusedCard.hidden && !focusedCard.inert)
      focused.focus({ preventScroll: true });
    // A card resized live can move below a taller column; it stays in view while the grid reflows.
    orderedCards.find(card => card.dataset.particleResizing === "true" && !card.hidden)
      ?.scrollIntoView?.({ block: "nearest" });
    this.chrome.readerSemanticFooter.style.gridColumn = "1 / -1";
    this.chrome.readerSemanticFooter.hidden = false;
    this.chrome.placeRelatedStatus();
    const hasContinuation = this.callbacks.hasMessageContinuation() ||
      this.callbacks.hasDomainRecordContinuation();
    const countText = (candidates.length === loadedCount
      ? `Showing ${visibleCount} of ${loadedCount} loaded related objects`
      : `Showing ${visibleCount} of ${candidates.length} matching related objects (${loadedCount} loaded)`) +
      (hasContinuation ? "; more available" : "");
    this.chrome.setReaderCount(visibleCount === loadedCount
      ? `${visibleCount} related ${visibleCount === 1 ? "item" : "items"}`
      : `${visibleCount} shown · ${loadedCount} loaded`, countText);
    this.chrome.readerSemanticUnscored.hidden = unscoredCount === 0;
    this.chrome.readerSemanticUnscored.textContent = unscoredCount === 0 ? "" :
      `Cosine scores unavailable for ${unscoredCount} ${unscoredCount === 1 ? "item" : "items"}; kept visible.`;
    const allRevealed = visibleCount >= candidates.length;
    const action = !allRevealed
      ? "reveal"
      : hasContinuation
        ? "load"
        : "none";
    const hideMore = action === "none" && !this.#readerLoadingMore;
    if (hideMore && document.activeElement === this.chrome.readerSemanticMore)
      this.chrome.readerSemanticCount.focus({ preventScroll: true });
    this.chrome.readerSemanticMore.hidden = hideMore;
    this.chrome.readerSemanticMore.dataset.action = action;
    const moreLabel = this.#readerLoadingMore
      ? "Loading more related objects…"
      : action === "reveal"
        ? "Show more related objects"
        : "Load more related objects";
    if (this.chrome.readerSemanticMore.getAttribute("aria-label") !== moreLabel) {
      this.chrome.readerSemanticMore.setAttribute("aria-label", moreLabel);
      setUiTooltip(this.chrome.readerSemanticMore, moreLabel);
    }
    this.chrome.readerSemanticMore.setAttribute(
      "aria-disabled",
      action === "none" || this.#readerLoadingMore ? "true" : "false"
    );
    this.chrome.readerSemanticMore.setAttribute("aria-busy", String(this.#readerLoadingMore));
    const footerRowSpan = readerMasonryRowSpan(
      Math.max(READER_MASONRY_FOOTER_MIN_HEIGHT_PX, this.chrome.readerSemanticFooter.scrollHeight,
        this.chrome.readerSemanticFooter.getBoundingClientRect().height),
      READER_MASONRY_ROW_PX,
      READER_MASONRY_ROW_GAP_PX
    );
    this.chrome.readerSemanticFooter.style.gridRow =
      `${Math.max(...visibleRowEnds)} / span ${footerRowSpan}`;
  }

  private hideUnplacedCards(visible: ReadonlySet<HTMLElement>): void {
    for (const card of [...this.cards.messages.values(), ...this.cards.records.values()]) {
      if (!visible.has(card)) card.hidden = true;
    }
  }

  private layoutContextualCards(): number {
    const region = this.chrome.readerContextualLayer;
    if (region.hidden) return 0;
    const rows = readerMasonryRowSpan(region.scrollHeight, READER_MASONRY_ROW_PX,
      READER_MASONRY_ROW_GAP_PX);
    region.style.gridColumn = "1 / -1";
    region.style.gridRow = `1 / span ${rows}`;
    return rows;
  }

  private async loadMoreReaderSemantics(): Promise<void> {
    if (this.#readerLoadingMore)
      return;
    const loadMessages = this.callbacks.hasMessageContinuation();
    const loadRecords = this.callbacks.hasDomainRecordContinuation();
    if (!loadMessages && !loadRecords)
      return;
    this.#readerLoadingMore = true;
    this.requestLayout();
    try {
      const loads: Array<Promise<boolean>> = [];
      if (loadMessages) {
        loads.push(Promise.resolve().then(() => this.callbacks.loadMessages()));
      }
      if (loadRecords) {
        loads.push(this.callbacks.loadMoreDomainRecordNeighborhood());
      }
      const outcomes = await Promise.allSettled(loads);
      const loaded = outcomes.some((outcome) => outcome.status === "fulfilled" && outcome.value);
      if (!this.#disposed) {
        this.chrome.announce(loaded
          ? "More related objects loaded."
          : "More related objects could not be loaded from the current snapshot.");
      }
    }
    catch {
      if (!this.#disposed) {
        this.chrome.announce("More related objects could not be loaded from the current snapshot.");
      }
    }
    finally {
      this.#readerLoadingMore = false;
      if (!this.#disposed)
        this.requestLayout();
    }
  }
}
function appendVisibleScreenRect(target: SemanticScreenRect[], rect: DOMRect): void {
  if (rect.width > 0 &&
    rect.height > 0 &&
    Number.isFinite(rect.left) &&
    Number.isFinite(rect.top) &&
    Number.isFinite(rect.right) &&
    Number.isFinite(rect.bottom)) {
    target.push(rect);
  }
}
function screenRectsOverlapVertically(
  left: Pick<DOMRect, "top" | "bottom">,
  right: Pick<DOMRect, "top" | "bottom">
): boolean {
  return left.bottom >= right.top && left.top <= right.bottom;
}
