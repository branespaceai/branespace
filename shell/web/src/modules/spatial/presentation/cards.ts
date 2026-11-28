import { createIconElement } from "@brane-uikit";
import type {
  SpatialSemanticNeighborhoodFreshness,
  SpatialSemanticArtifactPreviewQuery,
  SpatialAcquiredFilePreviewQuery,
} from "../../../contracts/relevance/spatial";
import { setUiTooltip } from "../../../host/ui/tooltipOverlay";
import { createParticleMenu, createParticleResizeGrip, createParticleSizeMenu, type ParticleMenuAction,
  type ParticleSize } from "../../../host/ui/particleMenu";
import { SpatialPresentationMedia } from "../media/presentationMedia";
import type { SpatialRendererInteraction } from "../scene/renderer/host/contracts";
import { SpatialChrome } from "./chrome";
import { semanticSourceNotice } from "./sourceNotice";
import { SpatialInspector, type SpatialInspectorActions } from "./inspector";
import {
  button,
  compactSemanticIdentity,
  element,
  formatSpatialTime,
  renderSpatialArtifactStrip,
  renderSpatialMediaStrip,
  requireCardPart,
  requireElementPart,
  semanticCardDetails,
  semanticProviderLabel,
  setSemanticCardDetail,
  spatialAgeLabel,
  spatialCardAccessibleLabel,
  splitSpatialLead,
  spatialCardShape,
  spatialHeadline,
} from "./dom";
import { filesForItem, filesForSatellite, mediaForItem, mediaForSatellite } from "./media";
import {
  combinedSemanticFreshness,
  readerSemanticFallbackVisible,
  type DomainRecordSpatialTarget,
  type SpatialViewProjection
} from "./projection";
import { MAX_SUMMARY_LENGTH } from "../workspace/validation";
import { floorCosineHundredths } from "../filtering/predicate";

/** Longer than the refresh animation, so the mark outlives it. */
const REFRESH_FLASH_MS = 600;
interface CardInteractions {
  readonly onLayoutChanged: () => void;
  readonly isFullSpatial: () => boolean;
  readonly isAccelerated: () => boolean;
  readonly createFeedbackControls: (identity: string, deferInspection?: boolean) => HTMLElement;
  readonly previewSatellite: (identity: string | undefined) => void;
  readonly selectSatellite: (identity: string) => Promise<void>;
  /** The explicit jump to a related message's own conversation. */
  readonly openSatellite: (identity: string) => Promise<void>;
  /** The explicit jump from the scene to a current message in the reader. */
  readonly openPrimary: (identity: string) => Promise<void>;
  /** Leaves the focused item and restores its parent frame. */
  readonly clearSelection: () => void;
  readonly restoreSourceFocus?: () => boolean;
  /** Shows one exact artifact in the conversation's own file preview dialog. */
  readonly previewArtifact: (query: SpatialSemanticArtifactPreviewQuery) => Promise<boolean>;
  readonly previewAcquiredFile?: (query: SpatialAcquiredFilePreviewQuery) => Promise<boolean>;
  readonly interactiveCardsFor?: SpatialInspectorActions["interactiveCardsFor"];
  readonly onInstrumentChange?: SpatialInspectorActions["onInstrumentChange"];
  readonly selectDomainRecord: (identity: string, trigger?: HTMLElement) => Promise<void>;
  readonly supportsInteractiveRecord: (identity: string) => boolean;
  readonly recordViewFor?: (record: DomainRecordSpatialTarget) => { article?: HTMLElement } | undefined;
  readonly openInteractiveRecord: (identity: string, trigger?: HTMLElement, stillSelected?: () => boolean) => Promise<void>;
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
  readonly #menus = new Map<HTMLElement, Pick<ReturnType<typeof createParticleMenu>, "update" | "dispose">>();
  #projection!: SpatialViewProjection;
  #interaction: SpatialRendererInteraction = {};
  readonly #inspector: SpatialInspector;
  /** When each reader card was written or updated, and its relevance, for its ellipsis menu. */
  readonly #readerNotes = new WeakMap<HTMLElement, {
    readonly time?: { readonly value: string; readonly verb: "Written" | "Updated" };
    readonly relevance?: string;
  }>();

  constructor(
    private readonly chrome: SpatialChrome,
    private readonly media: SpatialPresentationMedia,
    private readonly signal: AbortSignal,
    private readonly callbacks: CardInteractions
  ) {
    this.#inspector = new SpatialInspector(chrome.inspector, chrome.mode, callbacks.createFeedbackControls, signal, {
      forItem: (item) => mediaForItem(this.media, item),
      forSatellite: (projection, node) => mediaForSatellite(this.media, projection, node),
      filesForItem: (item) => filesForItem(this.media, item),
      filesForSatellite: (projection, node) => filesForSatellite(this.media, projection, node),
    }, {
      openPrimary: (item) => void callbacks.openPrimary(item.id),
      openSatellite: (node) => void callbacks.openSatellite(node.braneId),
      recordViewFor: callbacks.recordViewFor,
      openInteractiveRecord: callbacks.openInteractiveRecord,
      onDismiss: () => callbacks.clearSelection(),
      restoreSourceFocus: callbacks.restoreSourceFocus,
      previewArtifact: (query) => void callbacks.previewArtifact(query),
      previewAcquiredFile: callbacks.previewAcquiredFile,
      interactiveCardsFor: callbacks.interactiveCardsFor,
      onInstrumentChange: callbacks.onInstrumentChange,
    });
  }

  get primary(): ReadonlyMap<string, HTMLButtonElement> { return this.#cardById; }

  get messages(): ReadonlyMap<string, HTMLElement> { return this.#readerSemanticCardById; }

  get records(): ReadonlyMap<string, HTMLElement> { return this.#readerDomainRecordCardById; }

  refreshVisibleFeedback(fullSpatial: boolean): void {
    for (const card of [...this.messages.values(), ...this.records.values()]) {
      if (fullSpatial || !card.closest("[hidden]"))
        card.querySelector(".spatial-feedback")?.dispatchEvent(new Event("feedbackrefresh"));
    }
  }

  dispose(): void {
    this.#inspector.dispose();
    for (const menu of this.#menus.values()) menu.dispose();
    this.#menus.clear();
    for (const map of [this.#cardById, this.#readerSemanticCardById, this.#readerDomainRecordCardById, this.#relatedButtonById, this.#relatedDomainRecordButtonById])
      map.clear();
  }

  /** A tile flickers once as a projection update rebuilds its words; the mark clears itself. */
  private flashRefresh(card: HTMLElement): void {
    card.dataset.spatialRefresh = "flash";
    window.setTimeout(() => {
      if (card.dataset.spatialRefresh === "flash") delete card.dataset.spatialRefresh;
    }, REFRESH_FLASH_MS);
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
    const pairRoleByBrane = pairRolesByBrane(this.#projection);
    this.#projection.items.forEach((item, index) => {
      let card = this.#cardById.get(item.id);
      const rebuilt = card !== undefined;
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
      if (card.dataset.spatialRole !== item.role) {
        card.dataset.spatialRole = item.role;
        const strip = requireCardPart(card, ".spatial-card__strip");
        strip.querySelector(".spatial-card__glyph")?.remove();
        strip.prepend(createIconElement(roleGlyph(item.role), "spatial-card__glyph"));
      }
      requireCardPart(
        card,
        ".spatial-card__ordinal"
      ).textContent = String(
        index + 1
      ).padStart(
        2,
        "0"
      );
      // The tile leads with the first phrase of the message itself; the role
      // is carried by glyph and color, and stays in the accessible name.
      const shape = spatialCardShape(item.summary, media.length);
      const split = splitSpatialLead(item.summary);
      card.dataset.spatialShape = shape;
      const pairRole = item.braneId === undefined ? undefined : pairRoleByBrane.get(item.braneId);
      if (pairRole === undefined) delete card.dataset.spatialPair;
      else card.dataset.spatialPair = pairRole;
      const lead = shape === "strip" ? item.summary.replace(/\s+/gu, " ").trim() : split.lead;
      const summary = shape === "strip" ? "" : split.rest;
      const leadPart = requireCardPart(card, ".spatial-card__lead");
      const summaryPart = requireCardPart(card, ".spatial-card__summary");
      if (rebuilt && (leadPart.textContent !== lead || summaryPart.textContent !== summary)) {
        this.flashRefresh(card);
      }
      leadPart.textContent = lead;
      summaryPart.textContent = summary;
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
        // The dock and the scene preview the same particle from either side.
        for (const type of ["mouseenter", "focus"] as const) {
          alternative.addEventListener(
            type,
            () => this.callbacks.previewSatellite(node.braneId),
            { signal: this.signal },
          );
        }
        for (const type of ["mouseleave", "blur"] as const) {
          alternative.addEventListener(
            type,
            () => this.callbacks.previewSatellite(undefined),
            { signal: this.signal },
          );
        }
        this.#relatedButtonById.set(node.braneId, alternative);
      }
      requireElementPart(alternative, "strong").textContent =
        spatialHeadline(node.title, node.summary, 56).lead || node.title;
      requireElementPart(alternative, "span").textContent =
        `${node.role === "user" ? "Question" : node.role === "assistant" ? "Response" : "Item"} · ${compactSemanticIdentity(node.sessionId)}`;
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
      this.disposeMenu(card);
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
        card.hidden = true;
        const open = button("", "spatial-reader-semantic-card__open");
        open.dataset.variant = "quiet";
        const interactive = button("Interactive view", "spatial-reader-domain-record-card__interactive");
        interactive.dataset.variant = "quiet";
        interactive.addEventListener("click", (event) => {
          event.stopPropagation();
          void this.callbacks.openInteractiveRecord(target.id, interactive);
        }, { signal: this.signal });
        card.append(this.readerHeader(card, () => this.#projection.domainRecordTargetById.get(target.id)?.node.label ?? target.node.label,
          () => [
            { id: "open", label: "Open record", icon: "layers", run: trigger => void this.callbacks.selectDomainRecord(target.id, trigger) },
            ...(this.callbacks.supportsInteractiveRecord(target.id) ? [{ id: "interactive", label: "Open interactive view", icon: "grid" as const,
              run: (trigger: HTMLButtonElement) => void this.callbacks.openInteractiveRecord(target.id, trigger) }] : []),
          ]), open, interactive, this.callbacks.createFeedbackControls(target.id, true));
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
          element("span", "spatial-reader-semantic-card__state"),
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
          event => {
            if (event.target instanceof Element && event.target.closest(".particle-menu, .particle-size")) return;
            void this.callbacks.selectDomainRecord(target.id, card);
          },
          {
            signal: this.signal
          }
        );
        this.#readerDomainRecordCardById.set(target.id, card);
        this.chrome.readerSemanticLayer.insertBefore(card, this.chrome.readerSemanticFooter);
      }
      card.dataset.spatialDomainRecordId = target.node.recordId;
      card.dataset.spatialDomainRecordTypeId = target.node.recordTypeId;
      card.dataset.spatialRole = "neutral";
      this.updateReaderCardFreshness(card, this.#projection.domainRecordFreshness);
      requireElementPart(card, ".spatial-reader-semantic-card__kind").textContent = target.typeLabel;
      this.#menus.get(card)?.update();
      const interactive = requireElementPart(card, ".spatial-reader-domain-record-card__interactive") as HTMLButtonElement;
      interactive.hidden = !this.callbacks.supportsInteractiveRecord(target.id);
      interactive.disabled = this.#projection.domainRecordFreshness !== "current";
      interactive.setAttribute("aria-label", `Open interactive view: ${target.node.label}`);
      requireElementPart(
        card,
        ".spatial-reader-semantic-card__type"
      ).replaceChildren(createIconElement("layers"));
      requireElementPart(
        card,
        ".spatial-reader-semantic-card__title"
      ).textContent = target.node.label;
      requireElementPart(
        card,
        ".spatial-reader-semantic-card__summary"
      ).textContent = target.node.summary;
      requireElementPart(card, ".spatial-reader-semantic-card__summary").hidden =
        !target.node.summary.trim() || target.node.summary.trim() === target.node.label.trim();
      this.noteReaderTime(card, target.node.updatedAt, "Updated");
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
        ".spatial-reader-semantic-card__open"
      )?.setAttribute(
        "aria-label",
        card.getAttribute(
          "aria-label"
        ) ?? "Open record"
      );
      setUiTooltip(requireElementPart(card, ".spatial-reader-semantic-card__open"),
        `${target.typeLabel} · Revision ${target.node.revision} · ${provider}`);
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
        this.disposeMenu(card);
        card.remove();
        this.#readerSemanticCardById.delete(braneId);
      }
    }
    for (const node of this.#projection.satelliteById.values()) {
      let card = this.#readerSemanticCardById.get(node.braneId);
      if (card === undefined) {
        card = element("article", "spatial-reader-semantic-card");
        card.tabIndex = -1;
        card.hidden = true;
        const open = button("", "spatial-reader-semantic-card__open");
        open.dataset.variant = "quiet";
        const media = element("div", "spatial-reader-semantic-card__media");
        media.addEventListener("click", event => {
          const trigger = event.target instanceof Element
            ? event.target.closest<HTMLButtonElement>(".spatial-reader-semantic-card__artifact") : null;
          if (!trigger || !trigger.dataset.versionId) return;
          event.stopPropagation();
          this.previewMessageArtifact(node.braneId, trigger.dataset.versionId, trigger);
        }, { signal: this.signal });
        card.append(this.readerHeader(card, () => this.#projection.satelliteById.get(node.braneId)?.title ?? node.title,
          () => this.messageActions(node.braneId)), media, open, this.callbacks.createFeedbackControls(node.braneId, true));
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
          element("span", "spatial-reader-semantic-card__state"),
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
          if (event.target instanceof Element && event.target.closest(".particle-menu, .particle-size")) return;
          if (event.key !== "Escape")
            return;
          event.preventDefault();
          event.stopPropagation();
          this.setReaderClusterExpanded();
          this.callbacks.previewSatellite(undefined);
        }, { signal: this.signal });
        open.addEventListener(
          "click",
          () => {
            void this.callbacks.selectSatellite(node.braneId);
          },
          {
            signal: this.signal
          }
        );
        this.#readerSemanticCardById.set(node.braneId, card);
        this.chrome.readerSemanticLayer.insertBefore(card, this.chrome.readerSemanticFooter);
      }
      card.dataset.spatialBraneId = node.braneId;
      card.dataset.spatialSessionId = node.sessionId;
      card.dataset.spatialTurnId = node.turnId;
      card.dataset.spatialRole = node.role;
      this.updateReaderCardFreshness(card, this.#projection.neighborhoodFreshness);
      requireElementPart(card, ".spatial-reader-semantic-card__kind").textContent =
        node.role === "user" ? "User message" : node.role === "assistant" ? "Assistant message" : "Message";
      this.#menus.get(card)?.update();
      card.setAttribute("aria-label", `Open related session: ${node.title}`);
      requireElementPart(
        card,
        ".spatial-reader-semantic-card__type"
      ).replaceChildren(createIconElement(node.role === "user" ? "message" : "spark"));
      // The lead may run on to its sentence or clause end rather than stop mid-phrase.
      const headline = spatialHeadline(node.title, node.summary, 96, 160);
      // A full-length excerpt was cut by Core mid-text; show that the message continues.
      // Count code points, as Core's slice and the contract validation do.
      const continues = Array.from(node.summary).length >= MAX_SUMMARY_LENGTH ? "…" : "";
      requireElementPart(card, ".spatial-reader-semantic-card__title").textContent =
        headline.rest ? headline.lead : headline.lead + continues;
      requireElementPart(card, ".spatial-reader-semantic-card__summary").textContent =
        headline.rest && headline.rest + continues;
      requireElementPart(card, ".spatial-reader-semantic-card__summary").hidden = !headline.rest;
      this.noteReaderTime(card, node.createdAt, "Written");
      const media = mediaForSatellite(this.media, this.#projection, node);
      renderSpatialArtifactStrip(
        requireElementPart(
          card,
          ".spatial-reader-semantic-card__media"
        ),
        filesForSatellite(this.media, this.#projection, node),
        media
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
      const open = requireElementPart(card, ".spatial-reader-semantic-card__open");
      open.setAttribute("aria-label", card.getAttribute("aria-label")!);
      setUiTooltip(open, `${node.role === "user" ? "User message" : "Assistant message"}` +
        ` · Conversation ${compactSemanticIdentity(node.sessionId)} · ${provider}`);
    }
    this.chrome.readerSemanticLayer.dataset.projectionState =
      this.#projection.neighborhoodFreshness;
    if (!readerSemanticFallbackVisible(this.#projection, this.callbacks.isFullSpatial())) {
      this.chrome.readerSemanticLayer.hidden = true;
    }
  }

  private readerHeader(card: HTMLElement, title: () => string, actions: () => readonly ParticleMenuAction[]): HTMLElement {
    const header = element("header", "spatial-reader-semantic-card__header");
    const size = createParticleSizeMenu({ owner: card, title, onLayoutChanged: this.callbacks.onLayoutChanged,
      defaultSize: () => readerDefaultSize(card) });
    // How long ago and how relevant stay out of the card face, in a quiet line of its menu.
    const menu = createParticleMenu({ owner: card, label: () => `Particle options: ${title()}`, actions,
      available: () => !this.callbacks.isFullSpatial() && !card.inert, size, note: () => this.readerNote(card) });
    const grip = createParticleResizeGrip({ owner: card, current: size.current, apply: size.apply,
      columns: () => readerGridColumns(card) });
    header.append(element("span", "spatial-reader-semantic-card__kind"), size.element, menu.element, grip.element);
    this.#menus.set(card, { update: () => { size.update(); menu.update(); },
      dispose: () => { grip.dispose(); size.dispose(); menu.dispose(); } });
    return header;
  }

  private disposeMenu(card: HTMLElement): void {
    this.#menus.get(card)?.dispose();
    this.#menus.delete(card);
  }

  private messageActions(identity: string): readonly ParticleMenuAction[] {
    const node = this.#projection.satelliteById.get(identity);
    if (!node || this.#projection.neighborhoodFreshness !== "current" || !this.#projection.neighborhood) return [];
    return [
      { id: "open", label: "Open conversation", icon: "message", run: () => void this.callbacks.openSatellite(identity) },
      ...filesForSatellite(this.media, this.#projection, node)
        .map(file => ({ id: file.versionId, label: `Preview ${file.displayName}`, icon: "eye" as const,
          run: (trigger: HTMLButtonElement) => this.previewMessageArtifact(identity, file.versionId, trigger) })),
    ];
  }

  private previewMessageArtifact(identity: string, versionId: string, trigger: HTMLElement): void {
    const node = this.#projection.satelliteById.get(identity);
    if (!node || this.#projection.neighborhoodFreshness !== "current" || !this.#projection.neighborhood ||
      !filesForSatellite(this.media, this.#projection, node).some(file => file.versionId === versionId)) return;
    void this.callbacks.previewArtifact({
      target: { sessionId: node.sessionId, turnId: node.turnId, messageBraneId: node.braneId },
      sourceWatermark: this.#projection.neighborhood.sourceWatermark, versionId, trigger, signal: this.signal,
      fallbackFocus: () => {
        const card = this.#readerSemanticCardById.get(identity);
        if (card?.dataset.spatialSessionId !== node.sessionId || card.dataset.spatialTurnId !== node.turnId) return undefined;
        return Array.from(card.querySelectorAll<HTMLButtonElement>("button[data-version-id]"))
          .find(button => button.dataset.versionId === versionId);
      },
    });
  }

  private updateReaderCardFreshness(card: HTMLElement, freshness: SpatialSemanticNeighborhoodFreshness): void {
    card.inert = freshness !== "current";
    card.dataset.projectionState = freshness;
    const state = requireElementPart(card, ".spatial-reader-semantic-card__state");
    state.hidden = freshness === "current";
    state.textContent = freshness === "refreshing" ? "Updating…" : "Stale · actions paused";
  }

  private updateRelatedControl(): void {
    const relatedCount = this.#projection.satelliteById.size + this.#projection.domainRecordTargetById.size;
    this.chrome.root.dataset.relatedEmpty = String(relatedCount === 0);
    this.chrome.alternativeList.hidden = relatedCount === 0;
    // Retain pending coverage during its explicit refresh without announcing
    // an old generic failure from this disclosure owner.
    const pending = semanticSourceNotice(this.#projection, undefined, () => false).pending !== "";
    this.chrome.alternative.hidden = relatedCount === 0 && !pending;
    if (this.chrome.alternative.hidden) {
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
        ? pending ? "Related · incomplete" : "Related"
        : freshness === "refreshing"
          ? "Related · updating"
          : "Related · stale";
    this.chrome.alternativeSummary.setAttribute("aria-label", freshness === "current"
      ? `Related ${relatedKind}${relatedCount === 1 ? "" : "s"}, ${relatedCount}${pending ? "; some sources not checked yet" : ""}`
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

  /** Keeps a card's strongest declared cosine score for its menu; nothing without one. */
  setReaderRelevance(card: HTMLElement, score: string | undefined): void {
    this.#readerNotes.set(card, { ...this.#readerNotes.get(card), relevance: score });
  }

  private noteReaderTime(card: HTMLElement, value: string, verb: "Written" | "Updated"): void {
    this.#readerNotes.set(card, { ...this.#readerNotes.get(card), time: { value, verb } });
  }

  /**
   * "Written 7 days ago · Relevance 0.96", worked out as the menu opens so the age is current.
   * The score is rounded down, so a card stays visible at the relevance cutoff its score reads.
   */
  private readerNote(card: HTMLElement): string | undefined {
    const note = this.#readerNotes.get(card);
    const age = note?.time && spatialAgeLabel(note.time.value);
    const parts = [
      age && note?.time ? `${note.time.verb} ${age}` : undefined,
      note?.relevance === undefined ? undefined : `Relevance ${floorCosineHundredths(note.relevance)}`,
    ].filter((part): part is string => part !== undefined);
    return parts.length > 0 ? parts.join(" · ") : undefined;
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
    const strip = element("span", "spatial-card__strip");
    strip.append(
      element("span", "spatial-card__ordinal"),
      element("span", "spatial-card__time"),
    );
    card.append(
      strip,
      element("span", "spatial-card__media"),
      element("span", "spatial-card__lead"),
      element("span", "spatial-card__summary"),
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
    this.#inspector.render(this.#projection, interaction, this.callbacks.isFullSpatial());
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
    for (const [braneId, alternative] of this.#relatedButtonById) {
      alternative.dataset.spatialPreviewed = String(braneId === this.#interaction.hoveredSatelliteId);
    }
    for (const [identity, card] of this.#readerDomainRecordCardById) {
      card.dataset.spatialPreviewed = String(identity === this.#interaction.hoveredSatelliteId);
    }
    this.callbacks.syncRendererInteraction();
  }
}

/** A card without a chosen size follows the reader's density switch. */
function readerDefaultSize(card: HTMLElement): ParticleSize {
  return card.closest('[data-reader-layout="grid"][data-reader-density="compact"]') ? "compact" : "regular";
}

/** Columns of the reader grid around a card, from the template the reader layout writes. */
function readerGridColumns(card: HTMLElement): number {
  const columns = /repeat\((\d+)/u.exec(card.parentElement?.style.gridTemplateColumns ?? "");
  return columns ? Number(columns[1]) : 1;
}

function roleGlyph(role: "user" | "assistant" | "neutral"): "message" | "spark" | "info" {
  return role === "user" ? "message" : role === "assistant" ? "spark" : "info";
}

/** A prompt docks onto the reply Core produced for it; both must be rendered. */
function pairRolesByBrane(projection: SpatialViewProjection): ReadonlyMap<string, "prompt" | "reply"> {
  const rendered = new Set(projection.items.flatMap((item) => item.braneId === undefined ? [] : [item.braneId]));
  const roles = new Map<string, "prompt" | "reply">();
  for (const turn of projection.turnFacts ?? []) {
    if (
      turn.outputMessageBraneId === null ||
      !rendered.has(turn.submittedMessageBraneId) ||
      !rendered.has(turn.outputMessageBraneId) ||
      roles.has(turn.submittedMessageBraneId) ||
      roles.has(turn.outputMessageBraneId)
    ) continue;
    roles.set(turn.submittedMessageBraneId, "prompt");
    roles.set(turn.outputMessageBraneId, "reply");
  }
  return roles;
}
