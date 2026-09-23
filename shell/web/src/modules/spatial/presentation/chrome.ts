import { type AgenticSpatialSurfaceV3 } from "../../../contracts/relevance/spatial";
import { feedbackNotice } from "../../../host/ui/feedbackNotice";
import { setUiTooltip } from "../../../host/ui/tooltipOverlay";
import { button, element, loadingIndicator, particleSkeletons } from "./dom";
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
  readonly root = element("section", "spatial-enhancement");
  readonly atmosphere = element("div", "spatial-atmosphere");
  readonly toolbar = element("div", "spatial-toolbar");
  readonly heading = element("h3", "spatial-heading", SPATIAL_PERSPECTIVE_LABEL);
  readonly mode = button("Enter spatial", "spatial-control spatial-control--primary");
  readonly rendererLoading = loadingIndicator(
    "Checking 3D spatial mode availability…",
    "spatial-renderer-loading"
  );
  readonly semanticLoading = particleSkeletons();
  readonly layout = button("Layout: sphere", "spatial-control");
  readonly rotateLeft = button("Rotate left", "spatial-control spatial-control--icon");
  readonly rotateRight = button("Rotate right", "spatial-control spatial-control--icon");
  readonly zoomOut = button("Zoom out", "spatial-control spatial-control--icon");
  readonly zoomIn = button("Zoom in", "spatial-control spatial-control--icon");
  readonly relevancePermissions = button(
    "Open permissions",
    "spatial-control spatial-relevance-permissions"
  );
  readonly indexingSetup = button("Review indexing", "spatial-control spatial-indexing-setup");
  readonly status = element("div", "spatial-status");
  readonly field = element("div", "spatial-field");
  readonly readerSemanticLayer = element("div", "spatial-reader-semantic-layer");
  readonly readerSemanticFooter = element("div", "spatial-reader-semantic-footer");
  readonly readerSemanticCount = element("span", "spatial-reader-semantic-count");
  readonly readerSemanticMore = button("Show more related objects", "spatial-reader-semantic-more");
  readonly inspector = element("aside", "spatial-inspector");
  readonly alternative = document.createElement("details");
  readonly alternativeSummary = element("summary", "spatial-alternative__summary");
  readonly alternativeLabel = element("span", "spatial-alternative__label", "Related");
  readonly alternativeCount = element("span", "spatial-alternative__count");
  readonly alternativeList = element("div", "spatial-alternative__list");
  readonly live = element("p", "spatial-live");

  constructor(
    private readonly container: HTMLElement,
    private readonly signal: AbortSignal,
    private readonly retry: () => void,
    private readonly requestLayout: () => void,
    private readonly composer?: HTMLElement
  ) { }

  mount(): void {
    this.root.setAttribute("aria-label", "Spatial presentation enhancement");
    this.heading.tabIndex = -1;
    this.mode.setAttribute("aria-label", SPATIAL_PERSPECTIVE_LABEL);
    setUiTooltip(this.mode, SPATIAL_PERSPECTIVE_LABEL);
    this.layout.hidden = true;
    this.rotateLeft.hidden = true;
    this.rotateRight.hidden = true;
    this.zoomOut.hidden = true;
    this.zoomIn.hidden = true;
    this.relevancePermissions.hidden = true;
    this.relevancePermissions.dataset.variant = "primary";
    this.indexingSetup.hidden = true;
    this.indexingSetup.dataset.variant = "primary";
    this.toolbar.append(
      this.heading,
      this.mode,
      this.rendererLoading,
      this.layout,
      this.rotateLeft,
      this.rotateRight,
      this.zoomOut,
      this.zoomIn
    );
    this.field.setAttribute("aria-label", "Semantic cards");
    this.readerSemanticLayer.setAttribute("aria-label", "Semantic neighborhood");
    this.readerSemanticLayer.id =
      `spatial-reader-semantic-layer-${++readerSemanticLayerSequence}`;
    this.readerSemanticLayer.setAttribute("role", "region");
    this.readerSemanticLayer.hidden = true;
    this.readerSemanticCount.setAttribute("role", "status");
    this.readerSemanticCount.setAttribute("aria-live", "polite");
    this.readerSemanticCount.setAttribute("aria-atomic", "true");
    this.readerSemanticMore.setAttribute("aria-controls", this.readerSemanticLayer.id);
    this.readerSemanticFooter.append(this.readerSemanticCount, this.readerSemanticMore);
    this.readerSemanticFooter.hidden = true;
    this.readerSemanticLayer.append(this.readerSemanticFooter);
    this.field.append(this.readerSemanticLayer, this.semanticLoading);
    this.semanticLoading.hidden = true;
    this.status.hidden = true;
    this.inspector.hidden = true;
    this.inspector.setAttribute("aria-live", "polite");
    this.alternative.className = "spatial-alternative";
    this.alternative.hidden = true;
    this.alternativeSummary.tabIndex = 0;
    this.alternativeSummary.append(this.alternativeLabel, this.alternativeCount);
    this.alternative.append(this.alternativeSummary, this.alternativeList);
    this.live.setAttribute("aria-live", "polite");
    this.live.setAttribute("aria-atomic", "true");
    this.root.append(
      this.atmosphere,
      this.toolbar,
      this.status,
      this.field,
      this.inspector,
      this.alternative,
      this.live
    );
    this.container.append(this.root);
  }

  updateStatus(
    projection: SpatialViewProjection,
    rendererState: "pending" | "reader-only" | "accelerated",
    fullSpatial: boolean,
    emptyConversation: boolean,
    messageProblem: ReturnType<NonNullable<AgenticSpatialSurfaceV3["getSemanticNeighborhoodProblem"]>>,
    canRetry: boolean
  ): void {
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
    this.root.hidden = emptyConversation;
    this.root.dataset.readerReady = String(this.#hasPresentedSemanticParticles);
    this.field.hidden = !this.#hasPresentedSemanticParticles;
    this.atmosphere.hidden = !this.#hasPresentedSemanticParticles;
    this.mode.hidden = !this.#hasPresentedSemanticParticles;
    const freshness = combinedSemanticFreshness(projection);
    const updating = !emptyConversation && projectionsAvailable && freshness === "refreshing";
    // Keep usable results visible when another source is loading. With no
    // usable cards, the placeholders occupy the actual particles field.
    this.semanticLoading.hidden = !this.#hasPresentedSemanticParticles || !updating || readerSemanticFallbackEligible(
      projection,
      fullSpatial
    );
    if (updating) {
      this.root.setAttribute("aria-busy", "true");
    } else {
      this.root.removeAttribute("aria-busy");
    }
    this.status.dataset.semanticState = projectionsAvailable ? freshness : "unavailable";
    this.status.dataset.rendererState = rendererState;
    if (projection.neighborhoodFreshness === "refreshing" && messageProblem !== "indexing_needs_attention")
      messageProblem = undefined;
    const recordProblem = projection.domainRecordFreshness === "refreshing" &&
      projection.domainRecordRelevanceState !== "indexing_needs_attention"
      ? "idle"
      : projection.domainRecordRelevanceState;
    const indexingNeedsAttention = messageProblem === "indexing_needs_attention" ||
      recordProblem === "indexing_needs_attention";
    const permissionNeeded = messageProblem === "permission_needed" ||
      recordProblem === "permission_needed";
    this.relevancePermissions.hidden = emptyConversation || (updating && !indexingNeedsAttention) || !(permissionNeeded || indexingNeedsAttention);
    this.relevancePermissions.dataset.permissionCategory = permissionNeeded ? "query" : "maintenance";
    this.relevancePermissions.dataset.recoveryTarget = indexingNeedsAttention ? "operational" : "permissions";
    this.relevancePermissions.textContent = indexingNeedsAttention ? "Operational status" : "Open permissions";
    this.relevancePermissions.dataset.variant = indexingNeedsAttention ? "secondary" : "primary";
    this.indexingSetup.hidden = emptyConversation || !indexingNeedsAttention;
    this.toolbar.hidden = !this.#hasPresentedSemanticParticles;
    const failure = !projectionsAvailable || messageProblem === "unavailable" ||
      recordProblem === "unavailable";
    const unavailableSources = [
      ...(messageProblem === "unavailable" ? ["Related conversations"] : []),
      ...(recordProblem === "unavailable" ? ["Related records"] : []),
    ];
    const message = emptyConversation || (updating && !indexingNeedsAttention)
      ? ""
      : indexingNeedsAttention
        ? "Semantic indexing needs attention. You can continue chatting. Review indexing to see the current status and next step."
        : failure
          ? unavailableSources.length > 0
            ? `${unavailableSources.join(" and ")} could not be checked.`
            : "The related-item view could not be displayed."
          : permissionNeeded
            ? "Allow access to your selected sources in Settings → Permissions to load related items."
            : "";
    // Reuse the conversation notice, and avoid re-announcing it on every
    // render. Freshness and graphics fallback alone are never warnings.
    if ((this.status.querySelector(".agentic-notice__message")?.textContent ?? "") !== message) {
      this.status.replaceChildren();
      if (message !== "") {
        const notice = feedbackNotice(message, failure && !indexingNeedsAttention ? "error" : "warning");
        const content = element("div", "spatial-status__content");
        const messageElement = notice.querySelector<HTMLElement>(".agentic-notice__message")!;
        if (indexingNeedsAttention) {
          messageElement.classList.add("spatial-recovery-limitation");
          messageElement.setAttribute("role", "status");
        }
        content.append(messageElement, element("div", "spatial-status__actions"));
        notice.append(content);
        this.status.append(notice);
        if (failure && !indexingNeedsAttention &&
          canRetry) {
          const retry = button("Try again", "spatial-control spatial-retrieval-retry");
          retry.addEventListener("click", () => {
            this.retry();
          }, { signal: this.signal });
          this.status.querySelector(".spatial-status__actions")!.append(retry);
        }
      }
    }
    const actions = this.status.querySelector(".spatial-status__actions");
    if (!this.indexingSetup.hidden && actions && this.indexingSetup.parentElement !== actions) {
      actions.prepend(this.indexingSetup);
    }
    if (!this.relevancePermissions.hidden && actions && this.relevancePermissions.parentElement !== actions) {
      actions.append(this.relevancePermissions);
    }
    this.status.hidden = message === "";
    this.requestLayout();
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
