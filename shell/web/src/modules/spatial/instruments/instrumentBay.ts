import { domainRecordTargetIdentity } from "../records/neighborhoodPages";

const FULL_SCENE_CLASS = "spatial-enhancement--full";
const ARTICLE_SELECTOR = "article.contextual-view";
const EXPANDED_CLASS = "contextual-view--expanded";
/** The host's collapsed state: the app is gone and only a preview remains. */
const COMPACT_CLASS = "contextual-view--compact";
export type SpatialInstrumentState = "tile" | "projected";

/**
 * Interactive views in the full scene rest as instrument tiles in a bay
 * along the bottom edge and come up one at a time when reached for. The
 * articles are the host's own: the bay only tags them with a state the
 * scene's stylesheet dresses, so the sandboxed frame never moves in the DOM
 * and the host's controls keep their meaning. Outside the full scene the bay
 * leaves every article untouched.
 */
export class SpatialInstrumentBay {
  #full = false;
  #projected: HTMLElement | undefined;
  /** Whether the projected view was already collapsed when it came up. */
  #projectedCompact = false;
  readonly #modes: MutationObserver | undefined;
  readonly #articles: MutationObserver | undefined;

  constructor(
    private readonly root: HTMLElement,
    private readonly layer: HTMLElement,
    signal: AbortSignal,
    private readonly options: {
      /** The view in hand changed: the article, or none. */
      readonly onProjectedChange?: (article: HTMLElement | undefined) => void;
    } = {},
  ) {
    const Observer = root.ownerDocument.defaultView?.MutationObserver;
    this.#modes = Observer === undefined ? undefined : new Observer(() => this.syncMode());
    this.#modes?.observe(root, { attributes: true, attributeFilter: ["class"] });
    this.#articles = Observer === undefined ? undefined : new Observer(() => this.syncArticles());
    this.#articles?.observe(layer, {
      childList: true,
      subtree: true,
      attributes: true,
      attributeFilter: ["class", "hidden"],
    });
    layer.addEventListener("click", (event) => this.onClick(event), { capture: true, signal });
    window.addEventListener("keydown", (event) => this.onKeyDown(event), { capture: true, signal });
    signal.addEventListener("abort", () => {
      this.#modes?.disconnect();
      this.#articles?.disconnect();
      this.clear();
    }, { once: true });
    this.syncMode();
  }

  /** The view in hand, if one is projected. */
  get projected(): HTMLElement | undefined {
    return this.#projected;
  }

  /** The record particle a view stands for, from the facts the host stamped on it. */
  static identityOf(article: HTMLElement): string | undefined {
    const { recordTypeId, recordId, recordRevision } = article.dataset;
    if (!recordTypeId || !recordId || !recordRevision) return undefined;
    const revision = Number(recordRevision);
    return Number.isFinite(revision)
      ? domainRecordTargetIdentity(recordTypeId, recordId, revision)
      : undefined;
  }

  /** Brings one view up; any other goes back to its tile. */
  project(article: HTMLElement): void {
    if (!this.#full || this.#projected === article) return;
    if (this.#projected !== undefined) this.#projected.dataset.spatialInstrument = "tile";
    article.dataset.spatialInstrument = "projected";
    this.#projected = article;
    this.#projectedCompact = article.classList.contains(COMPACT_CLASS);
    article.querySelector<HTMLElement>("button")?.focus({ preventScroll: true });
    this.options.onProjectedChange?.(article);
  }

  /** Folds the view in hand back into its tile. */
  fold(): void {
    if (this.#projected === undefined) return;
    this.#projected.dataset.spatialInstrument = "tile";
    this.#projected = undefined;
    this.options.onProjectedChange?.(undefined);
  }

  private articles(): HTMLElement[] {
    return [...this.layer.querySelectorAll<HTMLElement>(ARTICLE_SELECTOR)];
  }

  private syncMode(): void {
    const full = this.root.classList.contains(FULL_SCENE_CLASS);
    if (full === this.#full) return;
    this.#full = full;
    if (full) this.syncArticles();
    else this.clear();
  }

  private syncArticles(): void {
    if (!this.#full) return;
    const projected = this.#projected;
    if (projected !== undefined) {
      if (!projected.isConnected) {
        this.#projected = undefined;
        this.options.onProjectedChange?.(undefined);
      } else if (projected.hidden) {
        this.fold();
      } else {
        // The host's Close collapses a tool result into a preview rather
        // than removing it: that is the moment to put the view away.
        const compact = projected.classList.contains(COMPACT_CLASS);
        if (compact && !this.#projectedCompact) this.fold();
        else this.#projectedCompact = compact;
      }
    }
    for (const article of this.articles()) {
      if (article.dataset.spatialInstrument === undefined) article.dataset.spatialInstrument = "tile";
    }
  }

  private clear(): void {
    const hadProjected = this.#projected !== undefined;
    this.#projected = undefined;
    for (const article of this.articles()) delete article.dataset.spatialInstrument;
    if (hadProjected) this.options.onProjectedChange?.(undefined);
  }

  private onClick(event: MouseEvent): void {
    if (!this.#full || !(event.target instanceof Element)) return;
    const article = event.target.closest<HTMLElement>(ARTICLE_SELECTOR);
    if (article === null || !this.layer.contains(article)) return;
    if (article.dataset.spatialInstrument === "tile") {
      event.preventDefault();
      event.stopPropagation();
      this.project(article);
      return;
    }
    // A projected view folds by its header, buttons aside; every other
    // click is the host's or the app's.
    if (
      article === this.#projected &&
      event.target.closest(".contextual-view__header") !== null &&
      event.target.closest("button") === null
    ) {
      event.preventDefault();
      event.stopPropagation();
      this.fold();
    }
  }

  private onKeyDown(event: KeyboardEvent): void {
    if (event.key !== "Escape" || this.#projected === undefined) return;
    if (event.target instanceof HTMLIFrameElement) return;
    // The host's own full-screen expansion folds first, on its own Escape.
    if (this.#projected.classList.contains(EXPANDED_CLASS)) return;
    event.preventDefault();
    event.stopImmediatePropagation();
    this.fold();
  }
}
