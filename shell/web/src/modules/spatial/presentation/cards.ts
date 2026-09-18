import { SpatialPresentationMedia } from "../media/presentationMedia";
import type { SpatialRendererInteraction } from "../scene/renderer/contracts";
import { SpatialChrome } from "./chrome";
import {
  button,
  compactSemanticIdentity,
  element,
  facts,
  formatSpatialTime,
  renderSpatialMediaStrip,
  requireCardPart,
  requireElementPart,
  semanticCardDetails,
  semanticProviderLabel,
  setSemanticCardDetail,
  spatialCardAccessibleLabel
} from "./dom";
import { mediaForItem, mediaForSatellite } from "./media";
import {
  combinedSemanticFreshness,
  readerSemanticFallbackEligible,
  type SpatialViewProjection
} from "./projection";
interface CardInteractions {
  readonly isFullSpatial: () => boolean;
  readonly isAccelerated: () => boolean;
  readonly createFeedbackControls: (identity: string) => HTMLElement;
  readonly previewSatellite: (identity: string | undefined) => void;
  readonly selectSatellite: (identity: string) => Promise<void>;
  readonly selectDomainRecord: (identity: string, trigger?: HTMLElement) => Promise<void>;
  readonly preview: (identity: string) => void;
  readonly clearPreview: (identity: string) => void;
  readonly toggleSelection: (identity: string) => void;
  readonly syncRendererInteraction: () => void;
}
/** Keyed presentation elements, their labels and their local DOM event lifetime. */
export class SpatialCards {
  readonly #cardById = new Map<string, HTMLButtonElement>();
  readonly #readerSemanticCardById = new Map<string, HTMLElement>();
  readonly #readerDomainRecordCardById = new Map<string, HTMLElement>();
  readonly #relatedButtonById = new Map<string, HTMLButtonElement>();
  readonly #relatedDomainRecordButtonById = new Map<string, HTMLButtonElement>();
  #projection!: SpatialViewProjection;
  #interaction: SpatialRendererInteraction = {};

  constructor(
    private readonly chrome: SpatialChrome,
    private readonly media: SpatialPresentationMedia,
    private readonly signal: AbortSignal,
    private readonly callbacks: CardInteractions
  ) { }

  get primary(): ReadonlyMap<string, HTMLButtonElement> { return this.#cardById; }

  get messages(): ReadonlyMap<string, HTMLElement> { return this.#readerSemanticCardById; }

  get records(): ReadonlyMap<string, HTMLElement> { return this.#readerDomainRecordCardById; }

  dispose(): void {
    for (const map of [this.#cardById, this.#readerSemanticCardById, this.#readerDomainRecordCardById, this.#relatedButtonById, this.#relatedDomainRecordButtonById])
      map.clear();
  }

  sync(projection: SpatialViewProjection): void {
    this.#projection = projection;
    const retainedIds = new Set(this.#projection.items.map((item) => item.id));
    for (const [itemId, card] of this.#cardById) {
      if (!retainedIds.has(itemId)) {
        if (!this.callbacks.isAccelerated()) {
          if (card.contains(card.ownerDocument.activeElement)) {
            this.chrome.mode.focus({ preventScroll: true });
          }
          card.remove();
        }
        this.#cardById.delete(itemId);
      }
    }
    this.#projection.items.forEach((item, index) => {
      let card = this.#cardById.get(item.id);
      if (card === undefined) {
        card = this.createCard(item.id);
        this.#cardById.set(item.id, card);
        this.chrome.field.append(card);
      }
      // The linear conversation and the spatial scene are alternative
      // projections of the same durable items. Keep the keyed cards mounted so
      // entering spatial mode is instant, but do not place interactive
      // satellites over the ordinary conversation reader.
      card.hidden = !this.callbacks.isFullSpatial();
      card.classList.toggle("spatial-card--user", item.role === "user");
      card.classList.toggle("spatial-card--assistant", item.role === "assistant");
      card.classList.toggle("spatial-card--neutral", item.role === "neutral");
      card.dataset.spatialItemId = item.id;
      const media = mediaForItem(this.media, item);
      card.setAttribute("aria-label", spatialCardAccessibleLabel(item.title, item.summary, media));
      requireCardPart(card, ".spatial-card__title").textContent = item.title;
      requireCardPart(
        card,
        ".spatial-card__ordinal"
      ).textContent = String(
        index + 1
      ).padStart(
        2,
        "0"
      );
      requireCardPart(card, ".spatial-card__summary").textContent = item.summary;
      renderSpatialMediaStrip(
        requireCardPart(
          card,
          ".spatial-card__media"
        ),
        media,
        "spatial-card__thumbnail"
      );
      requireCardPart(card, ".spatial-card__time").textContent =
        formatSpatialTime(item.createdAt);
    });
    const retainedRelatedIds = new Set(this.#projection.satelliteById.keys());
    for (const [braneId, alternative] of this.#relatedButtonById) {
      if (retainedRelatedIds.has(braneId))
        continue;
      if (document.activeElement === alternative)
        this.chrome.alternativeSummary.focus();
      alternative.remove();
      this.#relatedButtonById.delete(braneId);
    }
    let relatedCursor: ChildNode | null = this.chrome.alternativeList.firstChild;
    for (const node of this.#projection.satelliteById.values()) {
      let alternative = this.#relatedButtonById.get(node.braneId);
      if (alternative === undefined) {
        alternative = button("", "spatial-alternative__item");
        alternative.append(element("strong"), element("span"));
        alternative.addEventListener(
          "click",
          () => this.callbacks.selectSatellite(node.braneId),
          {
            signal: this.signal
          }
        );
        this.#relatedButtonById.set(node.braneId, alternative);
      }
      requireElementPart(alternative, "strong").textContent = node.title;
      requireElementPart(alternative, "span").textContent = node.summary;
      alternative.setAttribute("aria-label", `Open related session: ${node.title}`);
      alternative.dataset.spatialBraneId = node.braneId;
      alternative.dataset.spatialSessionId = node.sessionId;
      alternative.dataset.spatialTurnId = node.turnId;
      const disabled = this.#projection.neighborhoodFreshness !== "current";
      if (disabled && document.activeElement === alternative) {
        this.chrome.alternativeSummary.focus();
      }
      alternative.disabled = disabled;
      if (alternative !== relatedCursor) {
        this.chrome.alternativeList.insertBefore(alternative, relatedCursor);
      }
      relatedCursor = alternative.nextSibling;
    }
    this.rebuildReaderSemanticCards();
    this.rebuildDomainRecordCards();
    this.updateRelatedControl();
  }

  private rebuildDomainRecordCards(): void {
    const retainedIds = new Set(this.#projection.domainRecordTargetById.keys());
    for (const [identity, card] of this.#readerDomainRecordCardById) {
      if (retainedIds.has(identity))
        continue;
      card.remove();
      this.#readerDomainRecordCardById.delete(identity);
    }
    for (const [identity, control] of this.#relatedDomainRecordButtonById) {
      if (retainedIds.has(identity))
        continue;
      control.remove();
      this.#relatedDomainRecordButtonById.delete(identity);
    }
    for (const target of this.#projection.domainRecordTargetById.values()) {
      let card = this.#readerDomainRecordCardById.get(target.id);
      if (card === undefined) {
        card = element("article", "spatial-reader-semantic-card spatial-reader-domain-record-card");
        card.tabIndex = -1;
        const open = button("", "spatial-reader-semantic-card__open");
        card.append(open, this.callbacks.createFeedbackControls(target.id));
        open.append(
          element(
            "span",
            "spatial-reader-semantic-card__type"
          ),
          element(
            "strong",
            "spatial-reader-semantic-card__title"
          ),
          element(
            "span",
            "spatial-reader-semantic-card__summary"
          ),
          semanticCardDetails()
        );
        card.addEventListener("mouseenter", () => {
          this.setReaderClusterExpanded(card?.dataset.spatialAnchorId);
          this.callbacks.previewSatellite(target.id);
        }, { signal: this.signal });
        card.addEventListener("mouseleave", (event) => {
          if (this.readerAnchorForTarget(event.relatedTarget) ===
            card?.dataset.spatialAnchorId)
            return;
          this.setReaderClusterExpanded();
          this.callbacks.previewSatellite(undefined);
        }, { signal: this.signal });
        card.addEventListener("focusin", () => {
          this.setReaderClusterExpanded(card?.dataset.spatialAnchorId);
          this.callbacks.previewSatellite(target.id);
        }, { signal: this.signal });
        card.addEventListener("focusout", (event) => {
          if (this.readerAnchorForTarget(event.relatedTarget) ===
            card?.dataset.spatialAnchorId)
            return;
          this.setReaderClusterExpanded();
          this.callbacks.previewSatellite(undefined);
        }, { signal: this.signal });
        card.addEventListener(
          "click",
          () => void this.callbacks.selectDomainRecord(
            target.id,
            card
          ),
          {
            signal: this.signal
          }
        );
        this.#readerDomainRecordCardById.set(target.id, card);
        this.chrome.readerSemanticLayer.insertBefore(card, this.chrome.readerSemanticFooter);
      }
      card.hidden = true;
      card.dataset.spatialDomainRecordId = target.node.recordId;
      card.dataset.spatialDomainRecordTypeId = target.node.recordTypeId;
      card.dataset.spatialRole = "neutral";
      card.inert = this.#projection.domainRecordFreshness !== "current";
      card.querySelector(".spatial-feedback")?.dispatchEvent(new Event("feedbackrefresh"));
      requireElementPart(
        card,
        ".spatial-reader-semantic-card__type"
      ).textContent = target.typeLabel;
      requireElementPart(
        card,
        ".spatial-reader-semantic-card__title"
      ).textContent = target.node.label;
      requireElementPart(
        card,
        ".spatial-reader-semantic-card__summary"
      ).textContent = target.node.summary;
      const provider = semanticProviderLabel(
        this.#projection.domainRecordNeighborhood?.providerPluginId ?? "Core"
      );
      setSemanticCardDetail(card, "role", "record");
      setSemanticCardDetail(card, "session", `r${target.node.revision}`);
      setSemanticCardDetail(card, "provider", provider);
      card.setAttribute(
        "aria-label",
        `Open record: ${target.node.label}. ${target.typeLabel}; revision ` +
        `${target.node.revision}; provider ${provider}.`
      );
      card.querySelector(
        "button"
      )?.setAttribute(
        "aria-label",
        card.getAttribute(
          "aria-label"
        ) ?? "Open record"
      );
      let alternative = this.#relatedDomainRecordButtonById.get(target.id);
      if (alternative === undefined) {
        alternative = button("", "spatial-alternative__item");
        alternative.append(element("strong"), element("span"));
        alternative.addEventListener(
          "click",
          () => void this.callbacks.selectDomainRecord(
            target.id,
            alternative
          ),
          {
            signal: this.signal
          }
        );
        this.#relatedDomainRecordButtonById.set(target.id, alternative);
      }
      requireElementPart(alternative, "strong").textContent = target.node.label;
      requireElementPart(alternative, "span").textContent = target.node.summary;
      alternative.setAttribute("aria-label", `Open record: ${target.node.label}`);
      alternative.disabled = this.#projection.domainRecordFreshness !== "current";
      this.chrome.alternativeList.append(alternative);
    }
  }

  private rebuildReaderSemanticCards(): void {
    const retainedIds = new Set(this.#projection.satelliteById.keys());
    for (const [braneId, card] of this.#readerSemanticCardById) {
      if (!retainedIds.has(braneId)) {
        card.remove();
        this.#readerSemanticCardById.delete(braneId);
      }
    }
    for (const node of this.#projection.satelliteById.values()) {
      let card = this.#readerSemanticCardById.get(node.braneId);
      if (card === undefined) {
        card = element("article", "spatial-reader-semantic-card");
        card.tabIndex = -1;
        const open = button("", "spatial-reader-semantic-card__open");
        card.append(open, this.callbacks.createFeedbackControls(node.braneId));
        open.append(
          element(
            "span",
            "spatial-reader-semantic-card__type"
          ),
          element(
            "strong",
            "spatial-reader-semantic-card__title"
          ),
          element(
            "span",
            "spatial-reader-semantic-card__media"
          ),
          element(
            "span",
            "spatial-reader-semantic-card__summary"
          ),
          semanticCardDetails()
        );
        card.addEventListener("mouseenter", () => {
          this.setReaderClusterExpanded(card?.dataset.spatialAnchorId);
          this.callbacks.previewSatellite(node.braneId);
        }, { signal: this.signal });
        card.addEventListener("mouseleave", (event) => {
          if (this.readerAnchorForTarget(event.relatedTarget) ===
            card?.dataset.spatialAnchorId)
            return;
          this.setReaderClusterExpanded();
          this.callbacks.previewSatellite(undefined);
        }, { signal: this.signal });
        card.addEventListener("focusin", () => {
          this.setReaderClusterExpanded(card?.dataset.spatialAnchorId);
          this.callbacks.previewSatellite(node.braneId);
        }, { signal: this.signal });
        card.addEventListener("focusout", (event) => {
          if (this.readerAnchorForTarget(event.relatedTarget) ===
            card?.dataset.spatialAnchorId)
            return;
          this.setReaderClusterExpanded();
          this.callbacks.previewSatellite(undefined);
        }, { signal: this.signal });
        card.addEventListener("keydown", (event) => {
          if (event.key !== "Escape")
            return;
          event.preventDefault();
          event.stopPropagation();
          this.setReaderClusterExpanded();
          this.callbacks.previewSatellite(undefined);
        }, { signal: this.signal });
        card.addEventListener(
          "click",
          () => this.callbacks.selectSatellite(node.braneId),
          {
            signal: this.signal
          }
        );
        this.#readerSemanticCardById.set(node.braneId, card);
        this.chrome.readerSemanticLayer.insertBefore(card, this.chrome.readerSemanticFooter);
      }
      card.hidden = true;
      card.dataset.spatialBraneId = node.braneId;
      card.dataset.spatialSessionId = node.sessionId;
      card.dataset.spatialTurnId = node.turnId;
      card.dataset.spatialRole = node.role;
      card.inert = this.#projection.neighborhoodFreshness !== "current";
      card.querySelector(".spatial-feedback")?.dispatchEvent(new Event("feedbackrefresh"));
      card.setAttribute("aria-label", `Open related session: ${node.title}`);
      requireElementPart(
        card,
        ".spatial-reader-semantic-card__type"
      ).textContent = node.role === "user"
          ? "Related question"
          : "Related response";
      requireElementPart(card, ".spatial-reader-semantic-card__title").textContent = node.title;
      requireElementPart(card, ".spatial-reader-semantic-card__summary").textContent = node.summary;
      const media = mediaForSatellite(this.media, this.#projection, node);
      renderSpatialMediaStrip(
        requireElementPart(
          card,
          ".spatial-reader-semantic-card__media"
        ),
        media,
        "spatial-reader-semantic-card__thumbnail"
      );
      const provider = semanticProviderLabel(
        this.#projection.neighborhood?.providerPluginId ?? "Core"
      );
      setSemanticCardDetail(card, "role", node.role);
      setSemanticCardDetail(
        card,
        "session",
        compactSemanticIdentity(node.sessionId),
        node.sessionId
      );
      setSemanticCardDetail(card, "provider", provider);
      card.setAttribute(
        "aria-label",
        `${spatialCardAccessibleLabel(
          `Open related session: ${node.title}`,
          node.summary,
          media
        )} ${node.role} message; ` +
        `session ${compactSemanticIdentity(node.sessionId)}; ` +
        `provider ${provider}.`
      );
    }
    this.chrome.readerSemanticLayer.dataset.projectionState =
      this.#projection.neighborhoodFreshness;
    if (!readerSemanticFallbackEligible(this.#projection, this.callbacks.isFullSpatial())) {
      this.chrome.readerSemanticLayer.hidden = true;
    }
  }

  private updateRelatedControl(): void {
    const relatedCount = this.#projection.satelliteById.size + this.#projection.domainRecordTargetById.size;
    this.chrome.alternative.hidden = relatedCount === 0;
    if (relatedCount === 0) {
      this.chrome.alternative.open = false;
    }
    this.chrome.alternativeCount.textContent = String(relatedCount);
    const freshness = combinedSemanticFreshness(this.#projection);
    const relatedKind = this.#projection.domainRecordTargetById.size > 0
      ? "semantic object"
      : "semantic conversation";
    const pausedAction = this.#projection.domainRecordTargetById.size > 0
      ? "actions paused"
      : "navigation paused";
    this.chrome.alternative.dataset.projectionState = freshness;
    this.chrome.alternativeLabel.textContent =
      freshness === "current"
        ? "Related"
        : freshness === "refreshing"
          ? "Related · updating"
          : "Related · stale";
    this.chrome.alternativeSummary.setAttribute("aria-label", freshness === "current"
      ? `Related ${relatedKind}${relatedCount === 1 ? "" : "s"}, ${relatedCount}`
      : freshness === "refreshing"
        ? `Related ${relatedKind}s updating, ${relatedCount} stale result${relatedCount === 1 ? "" : "s"}; ${pausedAction}`
        : `Related ${relatedKind}s stale, ${relatedCount} result${relatedCount === 1 ? "" : "s"}; ${pausedAction}`);
    this.updateReaderNavigationMode();
  }

  private updateReaderNavigationMode(): void {
    this.chrome.root.dataset.readerSemanticNavigation = "semantic-cards";
  }

  private readerAnchorForTarget(target: EventTarget | null): string | undefined {
    return target instanceof Element
      ? target.closest<HTMLElement>(".spatial-reader-semantic-card")?.dataset
        .spatialAnchorId
      : undefined;
  }

  setReaderClusterExpanded(anchorId?: string): void {
    for (const card of [
      ...this.#readerSemanticCardById.values(),
      ...this.#readerDomainRecordCardById.values(),
    ]) {
      card.dataset.spatialClusterExpanded = String(
        anchorId !== undefined && card.dataset.spatialAnchorId === anchorId
      );
    }
  }

  private createCard(itemId: string): HTMLButtonElement {
    const card = button("", "spatial-card");
    const header = element("span", "spatial-card__header");
    header.append(
      element(
        "strong",
        "spatial-card__title"
      ),
      element(
        "span",
        "spatial-card__ordinal"
      )
    );
    const footer = element("span", "spatial-card__footer");
    footer.append(
      element(
        "span",
        "spatial-card__projection",
        "Brane projection"
      ),
      element(
        "span",
        "spatial-card__time"
      )
    );
    card.append(
      header,
      element(
        "span",
        "spatial-card__media"
      ),
      element(
        "span",
        "spatial-card__summary"
      ),
      footer
    );
    card.addEventListener("mouseenter", () => this.callbacks.preview(itemId), {
      signal: this.signal,
    });
    card.addEventListener("mouseleave", () => this.callbacks.clearPreview(itemId), {
      signal: this.signal,
    });
    card.addEventListener("focus", () => this.callbacks.preview(itemId), {
      signal: this.signal,
    });
    card.addEventListener("click", () => {
      // SpatialConversation owns clicks after this card moves into CSS3D.
      // Keeping this listener reader-only prevents one activation from being
      // handled twice while retaining the bounded legacy fallback.
      if (!this.callbacks.isFullSpatial())
        this.callbacks.toggleSelection(itemId);
    }, { signal: this.signal });
    return card;
  }

  setCardsHidden(hidden: boolean): void {
    for (const card of this.#cardById.values()) {
      card.hidden = hidden;
    }
  }

  renderInspector(interaction: SpatialRendererInteraction): void {
    this.#interaction = interaction;
    this.chrome.inspector.replaceChildren();
    if (!this.callbacks.isFullSpatial()) {
      this.chrome.inspector.hidden = true;
      this.updateCardStates();
      return;
    }
    const hoverActive = this.#interaction.hoveredPrimaryId !== undefined || this.#interaction.hoveredSatelliteId !== undefined;
    const primaryId = this.#interaction.hoveredPrimaryId ?? (hoverActive ? undefined : this.#interaction.selectedPrimaryId);
    const satelliteId = this.#interaction.hoveredSatelliteId ?? (hoverActive ? undefined : this.#interaction.selectedSatelliteId);
    const item = this.#projection.itemById.get(primaryId ?? "");
    const satellite = this.#projection.satelliteById.get(satelliteId ?? "");
    const recordTarget = this.#projection.domainRecordTargetById.get(satelliteId ?? "");
    this.chrome.inspector.hidden =
      item === undefined && satellite === undefined && recordTarget === undefined;
    if (item === undefined &&
      satellite === undefined &&
      recordTarget === undefined) {
      this.updateCardStates();
      return;
    }
    if (item !== undefined) {
      const state = this.#interaction.selectedPrimaryId === item.id ? "Locked selection" : "Preview";
      this.chrome.inspector.append(
        element(
          "p",
          "spatial-inspector__eyebrow",
          state
        ),
        element(
          "h4",
          "",
          item.title
        ),
        element(
          "p",
          "spatial-inspector__summary",
          item.summary
        ),
        facts(
          [
            ["Type", item.type],
            ["Role", item.role],
          ]
        )
      );
    } else if (satellite !== undefined) {
      const state = this.#interaction.selectedSatelliteId === satellite.braneId
        ? "Related session"
        : "Semantic preview";
      this.chrome.inspector.append(
        element(
          "p",
          "spatial-inspector__eyebrow",
          state
        ),
        element(
          "h4",
          "",
          satellite.title
        ),
        element(
          "p",
          "spatial-inspector__summary",
          satellite.summary
        ),
        facts(
          [
            ["Role", satellite.role],
            ["Session", satellite.sessionId],
            ["Provider", this.#projection.neighborhood?.providerPluginId ?? "Core"],
          ]
        )
      );
    } else if (recordTarget !== undefined) {
      const state = this.#interaction.selectedSatelliteId === recordTarget.id
        ? "Record selected"
        : "Record preview";
      this.chrome.inspector.append(
        element(
          "p",
          "spatial-inspector__eyebrow",
          state
        ),
        element(
          "h4",
          "",
          recordTarget.node.label
        ),
        element(
          "p",
          "spatial-inspector__summary",
          recordTarget.node.summary
        ),
        facts(
          [
            ["Type", recordTarget.typeLabel],
            ["Revision", String(recordTarget.node.revision)],
            [
              "Provider",
              this.#projection.domainRecordNeighborhood?.providerPluginId ?? "Core",
            ],
          ]
        )
      );
    }
    if (satelliteId && (satellite || recordTarget)) {
      this.chrome.inspector.append(this.callbacks.createFeedbackControls(satelliteId));
    }
    this.updateCardStates();
  }

  updateCardStates(interaction: SpatialRendererInteraction = this.#interaction): void {
    this.#interaction = interaction;
    for (const [itemId, card] of this.#cardById) {
      const selected = itemId === this.#interaction.selectedPrimaryId;
      const previewed = itemId === this.#interaction.hoveredPrimaryId;
      card.classList.toggle("spatial-card--selected", selected);
      card.classList.toggle("spatial-card--preview", previewed && !selected);
      card.setAttribute("aria-pressed", selected ? "true" : "false");
    }
    for (const [braneId, card] of this.#readerSemanticCardById) {
      card.dataset.spatialPreviewed = String(braneId === this.#interaction.hoveredSatelliteId);
    }
    for (const [identity, card] of this.#readerDomainRecordCardById) {
      card.dataset.spatialPreviewed = String(identity === this.#interaction.hoveredSatelliteId);
    }
    this.callbacks.syncRendererInteraction();
  }
}
