import { createDialogController, createIconElement } from "@brane-uikit";
import { type AgenticSpatialSurfaceV3 } from "../../../contracts/relevance/spatial";
import { ConversationRecoveryNotice } from "../../../host/indexing/conversationRecovery";
import { setUiTooltip } from "../../../host/ui/tooltipOverlay";
import type { SpatialRendererReadout } from "../scene/renderer/host/contracts";
import { button, element, loadingIndicator, particleSkeletons } from "./dom";
import { annunciatorLamps, masterCaution, type SpatialLamp } from "../instruments/annunciator";
import { semanticSourceNotice } from "./sourceNotice";
import {
  combinedSemanticFreshness,
  readerSemanticFallbackEligible,
  type SpatialViewProjection
} from "./projection";
const SPATIAL_PERSPECTIVE_LABEL = "Semantic 3D spatial perspective";
let readerSemanticLayerSequence = 0;
/** Owns the fixed view chrome and its live status announcements. */
export class SpatialChrome {
  #hasPresentedSemanticParticles = false;
  #particlesCollapsed = false;
  #fullSpatial = false;
  #disposed = false;
  #conversationId: string | undefined;
  readonly root = element("section", "spatial-enhancement");
  readonly atmosphere = element("div", "spatial-atmosphere");
  readonly toolbar = element("div", "spatial-toolbar");
  readonly heading = element("h3", "spatial-heading", SPATIAL_PERSPECTIVE_LABEL);
  readonly readerToggle = button("Show particles", "spatial-control spatial-reader-toggle");
  readonly mode = button("Enter spatial", "spatial-control spatial-control--primary");
  readonly #modeLabel = element("span", "spatial-control__label", "Enter spatial");
  readonly rendererLoading = loadingIndicator(
    "Checking 3D spatial mode availability…",
    "spatial-renderer-loading"
  );
  readonly semanticLoading = particleSkeletons();
  readonly relevanceLoading = loadingIndicator("Calculating relevance…", "spatial-relevance-loading");
  readonly layout = button("Layout: sphere", "spatial-control");
  readonly table = button("Table view", "spatial-control");
  readonly rotateLeft = button("Rotate left", "spatial-control spatial-control--icon");
  readonly rotateRight = button("Rotate right", "spatial-control spatial-control--icon");
  readonly zoomOut = button("Zoom out", "spatial-control spatial-control--icon");
  readonly zoomIn = button("Zoom in", "spatial-control spatial-control--icon");
  readonly relevancePermissions = button(
    "Open permissions",
    "spatial-control spatial-relevance-permissions"
  );
  readonly indexingSetup = button("Review indexing", "spatial-control spatial-indexing-setup");
  readonly sourcePlugins = button("Open plugins", "spatial-control spatial-source-plugins");
  readonly #localNotice: ConversationRecoveryNotice | undefined;
  readonly status: HTMLElement;
  readonly relatedStatusAnchor = element("div", "spatial-related-status-anchor");
  readonly field = element("div", "spatial-field");
  readonly readerSemanticLayer = element("div", "spatial-reader-semantic-layer");
  // Opened applications are not children of ranking-owned cards. This region
  // stays mounted while those cards are reordered, filtered or replaced.
  readonly readerContextualLayer = element("section", "spatial-reader-contextual-layer");
  readonly readerSemanticFooter = element("div", "spatial-reader-semantic-footer");
  readonly readerSemanticCount = element("span", "spatial-reader-semantic-count");
  readonly readerSemanticFilter = element("div", "spatial-reader-semantic-filter");
  readonly readerSemanticUnscored = element("p", "spatial-reader-semantic-unscored");
  readonly readerSemanticMore = button("", "br-icon-button spatial-reader-semantic-more");
  readonly readerSourceCoverage = element("p", "spatial-reader-source-coverage");
  readonly readerSourceRefresh = button("", "br-icon-button spatial-reader-source-refresh");
  readonly readerSemanticDetails = button("", "spatial-reader-semantic-details");
  readonly #readerCoverageLabel = element("span", "", "Incomplete");
  readonly #readerCountDetails = element("p");
  #readerDetailsDialog: ReturnType<typeof createDialogController> | undefined;
  readonly inspector = element("aside", "spatial-inspector");
  readonly readout = element("div", "spatial-readout");
  readonly hud = element("div", "spatial-hud");
  readonly #readoutNeedle = document.createElementNS("http://www.w3.org/2000/svg", "g");
  readonly #readoutAzimuth = element("span", "spatial-readout__value");
  readonly #readoutElevation = element("span", "spatial-readout__value");
  readonly #readoutDistance = element("span", "spatial-readout__value");
  readonly #readoutCounts = element("span", "spatial-readout__counts");
  readonly #annunciator = element("ul", "spatial-annunciator");
  readonly alternative = document.createElement("details");
  readonly alternativeSummary = element("summary", "spatial-alternative__summary");
  readonly alternativeLabel = element("span", "spatial-alternative__label", "Related");
  readonly alternativeCount = element("span", "spatial-alternative__count");
  readonly alternativeList = element("div", "spatial-alternative__list");
  readonly alternativeSourceCoverage = element("p", "spatial-reader-semantic-unscored");
  readonly alternativeSourceRefresh = button("Refresh related items", "spatial-control");
  readonly live = element("p", "spatial-live");

  constructor(
    private readonly container: HTMLElement,
    private readonly signal: AbortSignal,
    private readonly retry: (lane?: "conversations" | "records") => void,
    private readonly requestLayout: () => void,
    private readonly composer?: HTMLElement,
    private readonly recoveryNotice?: AgenticSpatialSurfaceV3["recoveryNotice"],
    private readonly sourceName?: (pluginId: string) => string | undefined,
  ) {
    this.#localNotice = recoveryNotice ? undefined : new ConversationRecoveryNotice();
    this.status = recoveryNotice?.element ?? this.#localNotice!.element;
    this.readerSourceRefresh.addEventListener("click", () => retry("records"), { signal });
    this.readerSemanticDetails.addEventListener("click", () => this.showReaderDetails(), { signal });
    this.alternativeSourceRefresh.addEventListener("click", () => retry("records"), { signal });
    this.readerToggle.addEventListener("click", () => {
      if (this.#disposed || this.#fullSpatial || !this.#hasPresentedSemanticParticles) return;
      this.#particlesCollapsed = !this.#particlesCollapsed;
      this.updateReaderVisibility();
      this.requestLayout();
    }, { signal });
  }

  dispose(): void {
    this.#disposed = true;
    this.#readerDetailsDialog?.dispose();
    this.alternative.remove();
    this.relatedReads?.dismiss();
    this.clearGenericFailures();
    this.relatedReads?.place();
    this.recoveryNotice?.updateRelatedContext("", false, []);
    this.relatedReads?.update("indexing", undefined);
    this.#localNotice?.dispose();
    if (this.recoveryNotice) {
      this.status.classList.add("spatial-status--composer");
      this.composer?.before(this.status);
    }
  }

  mount(): void {
    this.root.setAttribute("aria-label", "Spatial presentation enhancement");
    this.heading.tabIndex = -1;
    this.relevanceLoading.hidden = true;
    this.relevanceLoading.tabIndex = 0;
    this.relevanceLoading.querySelector(".ui-loading-indicator__label")!.classList.add("br-sr-only");
    setUiTooltip(this.relevanceLoading, "Calculating relevance…");
    this.mode.replaceChildren(createIconElement("orbit", "spatial-control__glyph"), this.#modeLabel);
    this.mode.setAttribute("aria-label", SPATIAL_PERSPECTIVE_LABEL);
    setUiTooltip(this.mode, "Enter spatial");
    this.layout.hidden = true;
    this.table.hidden = true;
    this.rotateLeft.hidden = true;
    this.rotateRight.hidden = true;
    this.zoomOut.hidden = true;
    this.zoomIn.hidden = true;
    this.relevancePermissions.hidden = true;
    this.relevancePermissions.dataset.variant = "primary";
    this.indexingSetup.hidden = true;
    this.indexingSetup.dataset.variant = "primary";
    this.sourcePlugins.hidden = true;
    this.sourcePlugins.dataset.variant = "primary";
    this.toolbar.append(
      this.heading,
      this.readerToggle,
      this.mode,
      this.rendererLoading,
      this.layout,
      this.table,
      this.rotateLeft,
      this.rotateRight,
      this.zoomOut,
      this.zoomIn,
      this.readerSemanticFilter,
      this.relevanceLoading
    );
    this.field.setAttribute("aria-label", "Semantic cards");
    this.readerSemanticLayer.setAttribute("aria-label", "Semantic neighborhood");
    this.readerSemanticLayer.id =
      `spatial-reader-semantic-layer-${++readerSemanticLayerSequence}`;
    this.field.id = `${this.readerSemanticLayer.id}-field`;
    this.readerToggle.setAttribute("aria-controls", this.field.id);
    this.updateReaderVisibility();
    this.readerSemanticLayer.setAttribute("role", "region");
    this.readerSemanticLayer.hidden = true;
    this.readerSemanticCount.setAttribute("role", "status");
    this.readerSemanticCount.setAttribute("aria-live", "polite");
    this.readerSemanticCount.setAttribute("aria-atomic", "true");
    this.readerSemanticCount.tabIndex = -1;
    this.readerSemanticMore.setAttribute("aria-controls", this.readerSemanticLayer.id);
    this.readerSemanticMore.append(createIconElement("chevron"));
    this.readerSourceRefresh.append(createIconElement("reset"));
    this.readerSourceRefresh.setAttribute("aria-label", "Refresh related items");
    setUiTooltip(this.readerSourceRefresh, "Refresh related items");
    for (const control of [this.readerSemanticMore, this.readerSourceRefresh, this.readerSemanticDetails]) {
      control.dataset.variant = "quiet";
      control.dataset.size = "small";
    }
    this.readerSemanticDetails.setAttribute("aria-label", "Related result details");
    this.readerSemanticDetails.setAttribute("aria-haspopup", "dialog");
    this.readerSemanticDetails.setAttribute("aria-expanded", "false");
    this.readerSemanticDetails.setAttribute("aria-controls", `${this.readerSemanticLayer.id}-details`);
    setUiTooltip(this.readerSemanticDetails, "Related result details");
    this.#readerCoverageLabel.hidden = true;
    this.readerSemanticDetails.append(createIconElement("info"), this.#readerCoverageLabel);
    this.readerSemanticUnscored.hidden = true;
    this.readerSourceCoverage.hidden = true;
    this.readerSourceRefresh.hidden = true;
    this.readerSemanticFilter.hidden = true;
    this.readerSemanticFooter.append(this.readerSemanticCount,
      this.readerSemanticDetails, this.readerSourceRefresh, this.readerSemanticMore);
    this.readerSemanticFooter.hidden = true;
    this.readerContextualLayer.setAttribute("aria-label", "Open related applications");
    this.readerContextualLayer.tabIndex = -1;
    this.readerContextualLayer.hidden = true;
    this.readerSemanticLayer.append(this.readerContextualLayer, this.readerSemanticFooter);
    this.field.append(this.readerSemanticLayer, this.semanticLoading);
    this.semanticLoading.hidden = true;
    this.status.hidden = true;
    this.inspector.hidden = true;
    this.inspector.setAttribute("aria-live", "polite");
    this.mountReadout();
    this.alternative.className = "spatial-alternative";
    this.alternative.hidden = true;
    this.alternativeSummary.tabIndex = 0;
    this.alternativeSummary.append(this.alternativeLabel, this.alternativeCount);
    this.alternativeSourceCoverage.hidden = true;
    this.alternativeSourceRefresh.hidden = true;
    this.alternative.append(this.alternativeSummary, this.alternativeSourceCoverage,
      this.alternativeSourceRefresh, this.alternativeList);
    this.live.setAttribute("aria-live", "polite");
    this.live.setAttribute("aria-atomic", "true");
    this.hud.prepend(this.readout);
    this.root.append(
      this.atmosphere,
      this.toolbar,
      this.hud,
      this.status,
      this.field,
      this.inspector,
      this.alternative,
      this.live
    );
    this.container.append(this.root);
    this.root.append(this.relatedStatusAnchor);
    this.placeRelatedStatus();
  }

  setReaderCount(label: string, detail: string): void {
    if (this.readerSemanticCount.textContent !== label) this.readerSemanticCount.textContent = label;
    if (this.readerSemanticCount.getAttribute("aria-label") !== detail)
      this.readerSemanticCount.setAttribute("aria-label", detail);
    if (this.#readerCountDetails.textContent !== detail) this.#readerCountDetails.textContent = detail;
  }

  /** Read-only details are mounted only when requested; opening never retries. */
  private showReaderDetails(): void {
    if (this.#disposed) return;
    if (!this.#readerDetailsDialog) {
      this.#readerDetailsDialog = createDialogController({
        id: `${this.readerSemanticLayer.id}-details`, title: "Related results", size: "small",
        closeLabel: "Close related result details",
        onCloseAutoFocus: () => {
          if (this.#disposed || this.#readerDetailsDialog?.open) return;
          const target = this.readerSemanticDetails.closest("[hidden], [inert], [aria-hidden='true']")
            ? this.#fullSpatial ? this.mode : this.readerToggle : this.readerSemanticDetails;
          if (target.isConnected && !target.closest("[hidden], [inert], [aria-hidden='true']"))
            target.focus({ preventScroll: true });
        },
      });
      this.#readerDetailsDialog.body.classList.add("spatial-reader-result-details");
      this.#readerDetailsDialog.body.append(this.#readerCountDetails, this.readerSemanticUnscored, this.readerSourceCoverage);
      this.#readerDetailsDialog.events.addEventListener("close", () => {
        this.readerSemanticDetails.setAttribute("aria-expanded", "false");
      }, { signal: this.signal });
      this.root.append(this.#readerDetailsDialog.host);
    }
    this.readerSemanticDetails.setAttribute("aria-expanded", "true");
    this.#readerDetailsDialog.show();
  }

  private get relatedReads() { return (this.recoveryNotice ?? this.#localNotice)?.relatedReads; }

  setModeLabel(label: string): void {
    this.#modeLabel.textContent = label;
    setUiTooltip(this.mode, label);
  }

  placeRelatedStatus(): void {
    if (this.#fullSpatial) {
      if (this.relatedStatusAnchor.parentElement !== this.root) this.root.append(this.relatedStatusAnchor);
    } else if (this.relatedStatusAnchor.previousElementSibling !== this.readerSemanticFilter) {
      this.readerSemanticFilter.after(this.relatedStatusAnchor);
    }
    this.relatedReads?.place(this.root.hidden ? undefined : this.relatedStatusAnchor);
  }

  updateStatus(
    projection: SpatialViewProjection,
    rendererState: "pending" | "reader-only" | "accelerated",
    fullSpatial: boolean,
    emptyConversation: boolean,
    messageProblem: ReturnType<NonNullable<AgenticSpatialSurfaceV3["getSemanticNeighborhoodProblem"]>>,
    canRetry: { conversations: boolean; records: boolean },
    conversationId?: string,
  ): void {
    if (this.#disposed || this.signal.aborted) return;
    if (this.#conversationId !== conversationId || emptyConversation) {
      this.#readerDetailsDialog?.close();
      this.relatedReads?.dismiss();
      this.clearGenericFailures();
    }
    this.#conversationId = conversationId;
    this.#fullSpatial = fullSpatial;
    // Use the declared composer anchor so notices participate in its layout,
    // including the centered reader and the narrower spatial reader column.
    const docked = !fullSpatial && !!this.composer?.parentElement;
    this.status.classList.toggle("spatial-status--composer", docked);
    if (docked) {
      if (this.status.nextElementSibling !== this.composer) this.composer!.before(this.status);
    } else if (this.status.parentElement !== this.root) {
      this.toolbar.after(this.status);
    }
    const projectionsAvailable = projection.itemProjectionAvailable && projection.neighborhoodProjectionAvailable;
    // Wait for real, current results once per conversation. Later refreshes must
    // not repeatedly move the reader and composer between layouts.
    if (emptyConversation) this.#hasPresentedSemanticParticles = false;
    else if (projectionsAvailable && readerSemanticFallbackEligible(projection, false)) {
      this.#hasPresentedSemanticParticles = true;
    }
    this.updateReaderVisibility();
    const freshness = combinedSemanticFreshness(projection);
    const updating = !emptyConversation && projectionsAvailable && freshness === "refreshing";
    // Initial discovery keeps the particle field collapsed. Once displayed,
    // retain the real text cards with their updating/stale label and fenced
    // controls; never replace them with another animated skeleton cycle.
    this.semanticLoading.hidden = true;
    if (updating) {
      this.root.setAttribute("aria-busy", "true");
    } else {
      this.root.removeAttribute("aria-busy");
    }
    this.status.dataset.semanticState = projectionsAvailable ? freshness : "unavailable";
    this.status.dataset.rendererState = rendererState;
    const recordProblem = projection.domainRecordRelevanceState;
    const sourceObservations = semanticSourceNotice(projection, this.sourceName, () => true);
    const sources = semanticSourceNotice(projection, this.sourceName, () => false);
    const pending = emptyConversation ? "" : sources.pending;
    const calculating = updating || pending !== "";
    const progressLabel = updating ? "Calculating relevance…" : "Waiting for related sources…";
    if (!calculating && this.relevanceLoading.contains(document.activeElement)) this.readerToggle.focus();
    this.relevanceLoading.hidden = !calculating || fullSpatial;
    this.relevanceLoading.querySelector(".ui-loading-indicator__label")!.textContent = progressLabel;
    setUiTooltip(this.relevanceLoading, progressLabel);
    this.root.dataset.sourcePending = String(pending !== "");
    this.placeRelatedStatus();
    for (const coverage of [this.readerSourceCoverage, this.alternativeSourceCoverage]) {
      if (coverage.textContent !== pending) coverage.textContent = pending;
      coverage.hidden = pending === "";
    }
    this.#readerCoverageLabel.hidden = pending === "";
    const detailsLabel = pending ? "Related result details: results incomplete" : "Related result details";
    this.readerSemanticDetails.setAttribute("aria-label", detailsLabel);
    setUiTooltip(this.readerSemanticDetails, detailsLabel);
    for (const refresh of [this.readerSourceRefresh, this.alternativeSourceRefresh]) {
      if (refresh === this.readerSourceRefresh && pending === "" && document.activeElement === refresh)
        this.readerSemanticDetails.focus({ preventScroll: true });
      refresh.hidden = pending === "";
      refresh.disabled = !canRetry.records || projection.domainRecordFreshness === "refreshing";
    }
    const sourceUnavailable = messageProblem === "source_unavailable";
    this.sourcePlugins.hidden = emptyConversation || !sourceUnavailable;
    const indexingNeedsAttention = messageProblem === "indexing_needs_attention" ||
      recordProblem === "indexing_needs_attention" || sources.indexingAttention;
    const generalPermissionNeeded = messageProblem === "permission_needed" ||
      recordProblem === "permission_needed";
    const permissionNeeded = generalPermissionNeeded || sources.permissions;
    this.relevancePermissions.hidden = emptyConversation || !(permissionNeeded || indexingNeedsAttention);
    this.relevancePermissions.dataset.permissionCategory = permissionNeeded ? "query" : "maintenance";
    const operationalAction = indexingNeedsAttention && !permissionNeeded;
    this.relevancePermissions.dataset.recoveryTarget = operationalAction ? "operational" : "permissions";
    this.relevancePermissions.textContent = operationalAction ? "Operational status" : "Open permissions";
    this.relevancePermissions.dataset.variant = operationalAction ? "secondary" : "primary";
    this.indexingSetup.hidden = emptyConversation || !(indexingNeedsAttention || sources.indexing);
    this.setAnnunciator(annunciatorLamps({
      relevancePending: pending !== "",
      indexingAttention: !emptyConversation && (indexingNeedsAttention || sources.indexing),
      permissionNeeded: !emptyConversation && permissionNeeded,
      sourceUnavailable: !emptyConversation && (sourceUnavailable || sourceObservations.failure),
      providerGrantMissing: (projection.providerBodies ?? []).some((body) => body.grantState !== "active"),
      turns: projection.turnFacts ?? [],
    }));
    this.toolbar.hidden = false;
    const recordFailure = recordProblem === "unavailable" && sourceObservations.message === "" &&
      sourceObservations.indexingMessage === "" &&
      sourceObservations.pending === "";
    const projectionFailure = !projectionsAvailable && !sourceUnavailable && !generalPermissionNeeded &&
      !indexingNeedsAttention;
    if (!this.recoveryNotice?.relatedReads) {
      this.relatedReads?.update("conversations", !emptyConversation && messageProblem === "unavailable" ? {
        message: "Related conversations could not be checked.",
        refreshing: projection.neighborhoodFreshness === "refreshing",
        ...(canRetry.conversations ? { retry: () => this.retry("conversations") } : {}),
      } : undefined);
    }
    this.relatedReads?.update("records", !emptyConversation && (recordFailure || sourceObservations.failure) ? {
      message: sourceObservations.failureMessage || "Related records could not be checked.",
      refreshing: projection.domainRecordFreshness === "refreshing",
      ...(canRetry.records ? { retry: () => this.retry("records") } : {}),
    } : undefined);
    this.relatedReads?.update("view", !emptyConversation && projectionFailure ? {
      message: "The related-item view could not be displayed.", refreshing: freshness === "refreshing",
    } : undefined);
    this.relatedReads?.update("indexing", !emptyConversation && (indexingNeedsAttention || sources.indexing) ? {
      message: [indexingNeedsAttention ? "Related-item indexing is unavailable. Operational status explains the cause and any recovery that needs your attention." : "", sources.indexingMessage].filter(Boolean).join(" "),
      refreshing: false,
      actions: operationalAction ? [this.relevancePermissions] : [this.indexingSetup],
    } : undefined);
    const message = !emptyConversation && generalPermissionNeeded
      ? "Allow access to your selected sources in Settings → Permissions to load related items." : "";
    const actions = [
      ...(!this.sourcePlugins.hidden ? [this.sourcePlugins] : []),
      ...(!this.relevancePermissions.hidden && !operationalAction ? [this.relevancePermissions] : []),
    ];
    (this.recoveryNotice ?? this.#localNotice)!.updateRelatedContext(
      emptyConversation ? "" : [
        sourceUnavailable ? "The source plugin for related conversations is unavailable. Review its installation and active release in Plugins." : "",
        message, sources.message,
      ].filter(Boolean).join(" "),
      false, actions,
    );
    this.requestLayout();
  }

  private updateReaderVisibility(): void {
    const expanded = this.#hasPresentedSemanticParticles && !this.#particlesCollapsed;
    const visible = this.#fullSpatial || expanded;
    if (!expanded || this.#fullSpatial) this.#readerDetailsDialog?.close();
    if (!visible && this.field.contains(document.activeElement)) this.readerToggle.focus();
    this.root.hidden = false;
    this.root.dataset.readerReady = String(expanded);
    this.root.dataset.particlesCollapsed = String(this.#particlesCollapsed);
    this.field.hidden = this.atmosphere.hidden = !visible;
    this.readerToggle.hidden = this.#fullSpatial;
    this.readerToggle.setAttribute("aria-expanded", String(expanded));
    this.readerToggle.setAttribute("aria-disabled", String(!this.#hasPresentedSemanticParticles));
    const label = expanded ? "Hide particles" : "Show particles";
    this.readerToggle.setAttribute("aria-label", label);
    setUiTooltip(this.readerToggle, this.#hasPresentedSemanticParticles ? label : "Particles appear automatically when relevant items are found");
    const direction = expanded ? "left" : "right";
    if (this.readerToggle.dataset.direction !== direction) {
      this.readerToggle.dataset.direction = direction;
      this.readerToggle.replaceChildren(createIconElement(direction));
    }
    this.placeRelatedStatus();
  }

  private clearGenericFailures(): void {
    this.relatedReads?.update("records", undefined);
    this.relatedReads?.update("view", undefined);
    if (!this.recoveryNotice?.relatedReads) this.relatedReads?.update("conversations", undefined);
  }

  /**
   * Camera bearing and scene counts as a compact instrument. It changes with
   * every orbit step, so it stays out of the accessibility tree; the counts
   * it shows are also exposed by the reader and the Related dock.
   */
  private mountReadout(): void {
    const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
    svg.setAttribute("class", "spatial-readout__compass");
    svg.setAttribute("viewBox", "-20 -20 40 40");
    svg.setAttribute("aria-hidden", "true");
    const ring = document.createElementNS("http://www.w3.org/2000/svg", "circle");
    ring.setAttribute("r", "16");
    ring.setAttribute("class", "spatial-readout__ring");
    const ticks = document.createElementNS("http://www.w3.org/2000/svg", "path");
    ticks.setAttribute("class", "spatial-readout__ticks");
    ticks.setAttribute("d", [0, 90, 180, 270].map((degrees) => {
      const radians = (degrees * Math.PI) / 180;
      const [sin, cos] = [Math.sin(radians), -Math.cos(radians)];
      return `M${(sin * 13).toFixed(2)} ${(cos * 13).toFixed(2)}L${(sin * 16).toFixed(2)} ${(cos * 16).toFixed(2)}`;
    }).join(""));
    const needle = document.createElementNS("http://www.w3.org/2000/svg", "path");
    needle.setAttribute("class", "spatial-readout__needle");
    needle.setAttribute("d", "M0 -14L3 0L0 4L-3 0Z");
    this.#readoutNeedle.append(needle);
    svg.append(ring, ticks, this.#readoutNeedle);
    const values = element("span", "spatial-readout__values");
    const labelled = (label: string, value: HTMLElement): HTMLElement => {
      const cell = element("span", "spatial-readout__cell");
      cell.append(element("span", "spatial-readout__label", label), value);
      return cell;
    };
    values.append(
      labelled("Az", this.#readoutAzimuth),
      labelled("El", this.#readoutElevation),
      labelled("R", this.#readoutDistance),
    );
    const body = element("span", "spatial-readout__body");
    body.append(values, this.#readoutCounts, this.#annunciator);
    this.readout.append(svg, body);
    this.readout.setAttribute("aria-hidden", "true");
    this.readout.hidden = true;
  }

  setReadout(readout: SpatialRendererReadout | undefined): void {
    if (this.#disposed || this.signal.aborted) return;
    if (readout === undefined) {
      this.readout.hidden = true;
      return;
    }
    const azimuth = ((Math.round(readout.azimuthDegrees) % 360) + 360) % 360;
    this.#readoutNeedle.setAttribute("transform", `rotate(${azimuth})`);
    this.#readoutAzimuth.textContent = `${String(azimuth).padStart(3, "0")}°`;
    const elevation = Math.round(readout.elevationDegrees);
    this.#readoutElevation.textContent = `${elevation < 0 ? "−" : "+"}${String(Math.abs(elevation)).padStart(2, "0")}°`;
    this.#readoutDistance.textContent = readout.distance.toFixed(1);
    const count = (value: number, noun: string): string =>
      `${value} ${noun}${value === 1 ? "" : "s"}`;
    this.#readoutCounts.textContent = [
      count(readout.messages, "message"),
      `${readout.related} related in view`,
      count(readout.sources.conversation, "conversation"),
      ...(readout.sources.module ? [count(readout.sources.module, "module")] : []),
      ...(readout.sources.source ? [count(readout.sources.source, "other source")] : []),
      ...(readout.indexing ? ["indexing"] : []),
    ].join(" · ");
    this.readout.hidden = false;
  }

  /**
   * The annunciator panel under the readout: one lamp per subsystem state
   * Core reports, and a master caution on the compass ring when any lamp
   * needs a person. It repeats the status notices, so it stays out of the
   * accessibility tree with the rest of the readout.
   */
  setAnnunciator(lamps: readonly SpatialLamp[]): void {
    if (this.#disposed || this.signal.aborted) return;
    const items = [...this.#annunciator.children] as HTMLElement[];
    lamps.forEach((lamp, index) => {
      let item = items[index];
      if (item === undefined) {
        item = element("li", "spatial-annunciator__lamp");
        this.#annunciator.append(item);
      }
      item.dataset.lamp = lamp.id;
      item.dataset.state = lamp.state;
      item.title = lamp.reason;
      if (item.textContent !== lamp.label) item.textContent = lamp.label;
    });
    for (const extra of items.slice(lamps.length)) extra.remove();
    this.readout.dataset.caution = String(masterCaution(lamps));
  }

  announce(message: string): void {
    this.live.textContent = "";
    queueMicrotask(() => {
      if (!this.signal.aborted) {
        this.live.textContent = message;
      }
    });
  }
}
