import type {
  Disposable,
  ExtensionMountContext,
  FrontendContributionModule,
  FrontendModuleRuntime,
} from "../../composition/contracts";
import {
  AGENTIC_SPATIAL_EXTENSION_TARGET,
  type AgenticSpatialSurfaceV1,
  type SpatialSemanticItem,
} from "../../contracts/spatial";
import "./spatial.css";
import {
  mountThreeSpatialRenderer,
  type ThreeSpatialRenderer,
} from "./threeRenderer";

const MAX_SPATIAL_ITEMS = 64;
const MAX_IDENTITY_LENGTH = 255;
const MAX_TITLE_LENGTH = 160;
const MAX_SUMMARY_LENGTH = 280;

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
  readonly #inspector = element("aside", "spatial-inspector");
  readonly #alternative = document.createElement("details");
  readonly #alternativeList = element("div", "spatial-alternative__list");
  readonly #live = element("p", "spatial-live");
  readonly #abort = new AbortController();
  readonly #surfaceSubscription: Disposable;
  readonly #itemById = new Map<string, SpatialSemanticItem>();
  readonly #cardById = new Map<string, HTMLButtonElement>();
  #items: readonly SpatialSemanticItem[] = [];
  #layoutMode: SpatialLayout = "helix";
  #fullSpatial = false;
  #selectedId: string | undefined;
  #hoveredId: string | undefined;
  #readerRestore: ReaderRestoreState | undefined;
  #layoutFrame: number | undefined;
  #resizeObserver: ResizeObserver | undefined;
  #rotation = 0;
  #zoom = 1;
  #dragPointer: number | undefined;
  #dragX = 0;
  #disposed = false;
  #threeRenderer: ThreeSpatialRenderer | undefined;

  constructor(
    readonly container: HTMLElement,
    readonly surface: AgenticSpatialSurfaceV1,
    readonly context: ExtensionMountContext<AgenticSpatialSurfaceV1>,
  ) {
    this.#surfaceSubscription = surface.subscribe(() => this.refresh());
  }

  mount(): void {
    if (this.context.abortSignal.aborted) {
      this.dispose();
      return;
    }
    this.#root.setAttribute("aria-label", "Spatial presentation enhancement");
    this.#heading.tabIndex = -1;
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
    this.#field.setAttribute("aria-label", "Semantic satellites");
    this.#inspector.hidden = true;
    this.#inspector.setAttribute("aria-live", "polite");
    this.#alternative.className = "spatial-alternative";
    const alternativeSummary = element(
      "summary",
      "spatial-alternative__summary",
      "Browse semantic objects",
    );
    this.#alternative.append(alternativeSummary, this.#alternativeList);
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
    void mountThreeSpatialRenderer(this.#field).then((renderer) => {
      if (this.#disposed) {
        renderer?.dispose();
        return;
      }
      this.#threeRenderer = renderer;
      renderer?.setItems(this.#items, this.#layoutMode);
      this.updateStatus();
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
    this.surface.readerRoot.addEventListener("scroll", () => this.scheduleLayout(), {
      signal,
      passive: true,
    });
    window.addEventListener("resize", () => this.scheduleLayout(), {
      signal,
      passive: true,
    });
    window.addEventListener("keydown", (event) => this.onWindowKeyDown(event), {
      signal,
    });
    this.context.abortSignal.addEventListener("abort", () => this.dispose(), {
      once: true,
      signal,
    });
    if (typeof ResizeObserver !== "undefined") {
      this.#resizeObserver = new ResizeObserver(() => this.scheduleLayout());
      this.#resizeObserver.observe(this.#root);
      this.#resizeObserver.observe(this.surface.readerRoot);
    }
    this.refresh();
  }

  dispose(): void {
    if (this.#disposed) {
      return;
    }
    this.#disposed = true;
    this.exitFullSpatial(false);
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
    this.#root.remove();
  }

  private refresh(): void {
    if (this.#disposed) {
      return;
    }
    let items: readonly SpatialSemanticItem[];
    try {
      items = validateItems(this.surface.getItems());
    } catch {
      items = [];
      this.#status.textContent = "Semantic projection unavailable";
    }
    this.#items = items;
    this.#threeRenderer?.setItems(items, this.#layoutMode);
    this.#itemById.clear();
    for (const item of items) {
      this.#itemById.set(item.id, item);
    }
    if (this.#selectedId !== undefined && !this.#itemById.has(this.#selectedId)) {
      this.#selectedId = undefined;
    }
    if (this.#hoveredId !== undefined && !this.#itemById.has(this.#hoveredId)) {
      this.#hoveredId = undefined;
    }
    this.rebuildCards();
    this.renderInspector();
    this.updateStatus();
    this.scheduleLayout();
  }

  private rebuildCards(): void {
    this.#cardById.clear();
    this.#field.replaceChildren();
    this.#alternativeList.replaceChildren();
    for (const item of this.#items) {
      const card = button("", "spatial-satellite");
      card.dataset.spatialItemId = item.id;
      const title = element("strong", "spatial-satellite__title", item.title);
      const summary = element("span", "spatial-satellite__summary", item.summary);
      const kind = element("small", "spatial-satellite__type", item.type);
      card.append(kind, title, summary);
      card.addEventListener("mouseenter", () => this.preview(item.id), {
        signal: this.#abort.signal,
      });
      card.addEventListener("mouseleave", () => this.clearPreview(item.id), {
        signal: this.#abort.signal,
      });
      card.addEventListener("focus", () => this.preview(item.id), {
        signal: this.#abort.signal,
      });
      card.addEventListener("click", () => this.toggleSelection(item.id), {
        signal: this.#abort.signal,
      });
      this.#field.append(card);
      this.#cardById.set(item.id, card);

      const alternative = button("", "spatial-alternative__item");
      alternative.append(
        element("strong", "", item.title),
        element("span", "", item.summary),
      );
      alternative.addEventListener("click", () => {
        this.toggleSelection(item.id);
        if (!this.#fullSpatial) {
          item.element.scrollIntoView({ block: "center", behavior: motionBehavior() });
          item.element.focus({ preventScroll: true });
        }
      }, { signal: this.#abort.signal });
      this.#alternativeList.append(alternative);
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
    this.surface.readerRoot.hidden = true;
    this.surface.readerRoot.inert = true;
    this.surface.readerRoot.setAttribute("aria-hidden", "true");
    this.surface.composerRoot.hidden = true;
    this.surface.composerRoot.inert = true;
    this.surface.composerRoot.setAttribute("aria-hidden", "true");
    this.#root.classList.add("spatial-enhancement--full");
    this.#mode.textContent = "Exit spatial";
    this.#layout.hidden = false;
    this.#rotateLeft.hidden = false;
    this.#rotateRight.hidden = false;
    this.#zoomOut.hidden = false;
    this.#zoomIn.hidden = false;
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
    this.#mode.textContent = "Enter spatial";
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
    this.#threeRenderer?.setItems(this.#items, this.#layoutMode);
    this.announce(`${this.#layoutMode} layout active.`);
    this.scheduleLayout();
  }

  private preview(itemId: string): void {
    this.#hoveredId = itemId;
    this.renderInspector();
  }

  private clearPreview(itemId: string): void {
    if (this.#hoveredId === itemId) {
      this.#hoveredId = undefined;
      this.renderInspector();
    }
  }

  private toggleSelection(itemId: string): void {
    this.#selectedId = this.#selectedId === itemId ? undefined : itemId;
    this.renderInspector();
    this.updateCardStates();
    const item = this.#itemById.get(itemId);
    this.announce(
      this.#selectedId === undefined
        ? "Spatial selection cleared."
        : `${item?.title ?? "Semantic object"} selected.`,
    );
  }

  private clearSelection(): void {
    if (this.#selectedId === undefined) {
      return;
    }
    this.#selectedId = undefined;
    this.renderInspector();
    this.updateCardStates();
    this.announce("Spatial selection cleared.");
  }

  private renderInspector(): void {
    const item = this.#itemById.get(this.#selectedId ?? this.#hoveredId ?? "");
    this.#inspector.replaceChildren();
    this.#inspector.hidden = item === undefined;
    if (item === undefined) {
      this.updateCardStates();
      return;
    }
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
    this.updateCardStates();
  }

  private updateCardStates(): void {
    for (const [itemId, card] of this.#cardById) {
      const selected = itemId === this.#selectedId;
      const previewed = itemId === this.#hoveredId;
      card.classList.toggle("spatial-satellite--selected", selected);
      card.classList.toggle("spatial-satellite--preview", previewed && !selected);
      card.setAttribute("aria-pressed", selected ? "true" : "false");
    }
  }

  private updateStatus(): void {
    const mode = this.#fullSpatial
      ? `Full spatial · ${this.#layoutMode}`
      : "DOM reader · semantic satellites";
    const renderer = this.#threeRenderer?.backend ?? "accessible DOM fallback";
    this.#status.textContent = `${mode} · ${this.#items.length} object${this.#items.length === 1 ? "" : "s"} · ${renderer}`;
  }

  private scheduleLayout(): void {
    if (this.#disposed || this.#layoutFrame !== undefined) {
      return;
    }
    this.#layoutFrame = requestFrame(() => {
      this.#layoutFrame = undefined;
      this.layoutCards();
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

  private layoutReaderSatellites(): void {
    const rootRect = this.#root.getBoundingClientRect();
    this.#items.forEach((item, index) => {
      const card = this.#cardById.get(item.id);
      if (card === undefined) {
        return;
      }
      const anchor = item.element.getBoundingClientRect();
      const side = item.role === "user" ? "left" : item.role === "assistant" ? "right" : index % 2 === 0 ? "left" : "right";
      const y = clamp(
        anchor.top + anchor.height * 0.5 - rootRect.top,
        150,
        Math.max(150, rootRect.height - 80),
      );
      card.style.setProperty("--spatial-x", side === "left" ? "8%" : "92%");
      card.style.setProperty("--spatial-y", `${y}px`);
      card.style.setProperty("--spatial-scale", "0.82");
      card.style.setProperty("--spatial-depth", String(index + 1));
    });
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
          ? helixPosition(index, count)
          : spherePosition(index, count);
      card.style.setProperty("--spatial-x", `${position.x}%`);
      card.style.setProperty("--spatial-y", `${position.y}%`);
      card.style.setProperty("--spatial-scale", String(position.scale));
      card.style.setProperty("--spatial-depth", String(position.depth));
    });
  }

  private rotateBy(degrees: number): void {
    this.#rotation += degrees;
    this.updateFieldTransform();
    this.announce(`Spatial field rotated ${degrees < 0 ? "left" : "right"}.`);
  }

  private zoomBy(delta: number): void {
    this.#zoom = clamp(this.#zoom + delta, 0.7, 1.35);
    this.updateFieldTransform();
    this.announce(`Spatial zoom ${Math.round(this.#zoom * 100)} percent.`);
  }

  private updateFieldTransform(): void {
    this.#field.style.setProperty("--spatial-rotation", `${this.#rotation}deg`);
    this.#field.style.setProperty("--spatial-zoom", String(this.#zoom));
    this.#threeRenderer?.setTransform(this.#rotation, this.#zoom);
  }

  private onWheel(event: WheelEvent): void {
    if (!this.#fullSpatial || !this.isVisible()) {
      return;
    }
    event.preventDefault();
    this.zoomBy(event.deltaY > 0 ? -0.05 : 0.05);
  }

  private onPointerDown(event: PointerEvent): void {
    if (!this.#fullSpatial || event.target !== this.#field) {
      return;
    }
    this.#dragPointer = event.pointerId;
    this.#dragX = event.clientX;
    this.#field.setPointerCapture?.(event.pointerId);
  }

  private onPointerMove(event: PointerEvent): void {
    if (this.#dragPointer !== event.pointerId) {
      return;
    }
    const delta = event.clientX - this.#dragX;
    this.#dragX = event.clientX;
    this.#rotation += delta * 0.24;
    this.updateFieldTransform();
  }

  private onPointerUp(event: PointerEvent): void {
    if (this.#dragPointer !== event.pointerId) {
      return;
    }
    this.#dragPointer = undefined;
    this.#field.releasePointerCapture?.(event.pointerId);
  }

  private onWindowKeyDown(event: KeyboardEvent): void {
    if (!this.#fullSpatial || event.key !== "Escape" || !this.isVisible()) {
      return;
    }
    event.preventDefault();
    if (this.#selectedId !== undefined) {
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
      !boundedString(item.type, 1, MAX_IDENTITY_LENGTH) ||
      (item.role !== "user" && item.role !== "assistant" && item.role !== "neutral") ||
      !boundedString(item.title, 1, MAX_TITLE_LENGTH) ||
      !boundedString(item.summary, 0, MAX_SUMMARY_LENGTH) ||
      !(item.element instanceof HTMLElement)
    ) {
      throw new TypeError("Spatial semantic item is invalid.");
    }
    ids.add(item.id);
    return item;
  });
}

function boundedString(value: unknown, minimum: number, maximum: number): value is string {
  return (
    typeof value === "string" &&
    value.length >= minimum &&
    value.length <= maximum &&
    !value.includes("\0")
  );
}

function helixPosition(index: number, count: number) {
  const angle = index * 1.18 - Math.PI / 2;
  const progress = count === 1 ? 0.5 : index / (count - 1);
  const depth = Math.round((Math.sin(angle) + 1) * 50) + 1;
  return {
    x: 50 + Math.cos(angle) * 32,
    y: 14 + progress * 72,
    scale: 0.78 + ((Math.sin(angle) + 1) / 2) * 0.3,
    depth,
  };
}

function spherePosition(index: number, count: number) {
  const y = 1 - (2 * (index + 0.5)) / count;
  const radius = Math.sqrt(Math.max(0, 1 - y * y));
  const angle = index * Math.PI * (3 - Math.sqrt(5));
  const z = radius * Math.sin(angle);
  return {
    x: 50 + radius * Math.cos(angle) * 36,
    y: 50 + y * 36,
    scale: 0.75 + ((z + 1) / 2) * 0.32,
    depth: Math.round((z + 1) * 50) + 1,
  };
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

function motionBehavior(): ScrollBehavior {
  return window.matchMedia?.("(prefers-reduced-motion: reduce)").matches
    ? "auto"
    : "smooth";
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
