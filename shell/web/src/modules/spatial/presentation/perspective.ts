import { type AgenticSpatialSurfaceV3, type SpatialSemanticItem } from "../../../contracts/relevance/spatial";
import { mountThreeSpatialRenderer } from "../scene/renderer/host/threeRenderer";
import type { SpatialRendererInteraction, SpatialRendererProjection, ThreeSpatialRenderer,
  SpatialRendererInstrument,
} from "../scene/renderer/host/contracts";
import { SpatialChrome } from "./chrome";
import { clamp, restoreAttribute } from "./dom";
interface PerspectiveInteractions {
  readonly satelliteExists: (id: string) => boolean;
  readonly clearPrimaryHover: () => void;
  readonly preview: (id: string) => void;
  readonly selectPrimary: (id: string) => Promise<void>;
  readonly previewSatellite: (id: string | undefined) => void;
  readonly selectSatellite: (id: string) => Promise<void>;
  readonly clearHover: () => void;
  readonly hasSelection: () => boolean;
  readonly clearSelection: () => void;
  readonly primaryItems: () => readonly SpatialSemanticItem[];
  readonly primaryCard: (id: string) => HTMLButtonElement | undefined;
  readonly setCardsHidden: (hidden: boolean) => void;
  readonly renderInspector: () => void;
  readonly updateStatus: () => void;
  readonly scheduleLayout: () => void;
  readonly hideReaderSemanticFallback: () => void;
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
/** Owns renderer setup/teardown and reversible reader-to-spatial mode custody. */
export class SpatialPerspective {
  #layoutMode: SpatialLayout = "sphere";
  #fullSpatial = false;
  #readerRestore: ReaderRestoreState | undefined;
  #rotation = 0;
  #zoom = 1;
  #dragPointer: number | undefined;
  #dragX = 0;
  #disposed = false;
  #threeRenderer: ThreeSpatialRenderer | undefined;
  #rendererSettled = false;
  #accelerationLost = false;
  #gpuOmittedSemanticIds = new Set<string>();
  #projection: SpatialRendererProjection | undefined;
  #interaction: SpatialRendererInteraction = {};
  #instrument: SpatialRendererInstrument | undefined;
  readonly #reducedMotion = typeof window === "undefined" ? undefined : window.matchMedia?.(
    "(prefers-reduced-motion: reduce)"
  );
  readonly #onReducedMotionChange = () => this.handleReducedMotionChange();

  constructor(
    private readonly chrome: SpatialChrome,
    private readonly surface: Pick<AgenticSpatialSurfaceV3, "readerRoot" | "composerRoot">,
    private readonly callbacks: PerspectiveInteractions
  ) { }

  get fullSpatial(): boolean { return this.#fullSpatial; }

  get accelerated(): boolean { return this.#threeRenderer !== undefined; }

  get state(): "pending" | "reader-only" | "accelerated" {
    return !this.#rendererSettled ? "pending" : this.#threeRenderer === undefined ? "reader-only" : "accelerated";
  }

  mount(signal: AbortSignal): void {
    this.updateModeControl(false);
    void mountThreeSpatialRenderer(this.chrome.field, {
      onPrimaryHover: (primaryId) => {
        if (primaryId === undefined) {
          this.callbacks.clearPrimaryHover();
          return;
        }
        this.callbacks.preview(primaryId);
      },
      onPrimarySelect: (primaryId) => this.callbacks.selectPrimary(primaryId),
      onSatelliteHover: (satelliteId) => this.callbacks.previewSatellite(satelliteId),
      onSatelliteSelect: ({ satelliteId }) => this.callbacks.selectSatellite(satelliteId),
      onFocusedCardRemoved: () => {
        if (!this.#disposed)
          this.chrome.mode.focus({ preventScroll: true });
      },
      onAccelerationLost: () => this.handleAccelerationLoss(),
      onFrameReadout: (readout) => this.chrome.setReadout(readout),
      onSemanticProjectionStatus: ({ omittedSatelliteIds }) => {
        if (this.#disposed)
          return;
        this.#gpuOmittedSemanticIds = new Set(
          omittedSatelliteIds.filter(
            (id) => this.callbacks.satelliteExists(id)
          )
        );
        if (this.#fullSpatial && this.#gpuOmittedSemanticIds.size > 0) {
          this.exitFullSpatial(false);
          this.chrome.announce(
            "Full spatial mode closed because labeled semantic projection became unavailable. Reader semantic artifacts remain available."
          );
        }
        this.updateModeControl(this.#fullSpatial);
        this.callbacks.updateStatus();
        this.callbacks.scheduleLayout();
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
        this.callbacks.updateStatus();
        this.callbacks.scheduleLayout();
        return;
      }
      this.#threeRenderer = renderer;
      if (this.#projection !== undefined)
        this.syncProjection(this.#projection);
      renderer?.setMode(this.#fullSpatial ? this.#layoutMode : "reader");
      this.#threeRenderer?.setInteraction(this.#interaction);
      if (this.#instrument !== undefined) this.#threeRenderer?.setInstrument(this.#instrument);
      this.updateFieldTransform();
      if (renderer !== undefined && this.#fullSpatial) {
        this.chrome.rotateLeft.hidden = true;
        this.chrome.rotateRight.hidden = true;
        this.chrome.zoomOut.hidden = true;
        this.chrome.zoomIn.hidden = true;
      }
      this.updateModeControl(this.#fullSpatial);
      this.callbacks.updateStatus();
      this.callbacks.scheduleLayout();
    }, () => {
      if (this.#disposed)
        return;
      this.#rendererSettled = true;
      this.#threeRenderer = undefined;
      this.#gpuOmittedSemanticIds.clear();
      this.chrome.field
        .querySelectorAll(".spatial-three-canvas, .spatial-css3d-host")
        .forEach((element) => element.remove());
      this.updateModeControl(false);
      this.callbacks.updateStatus();
      this.callbacks.scheduleLayout();
    });
    this.chrome.mode.addEventListener("click", () => this.toggleMode(), { signal });
    this.chrome.layout.addEventListener("click", () => this.toggleLayout(), { signal });
    this.chrome.table.addEventListener("click", () => this.frameTable(), { signal });
    this.chrome.rotateLeft.addEventListener("click", () => this.rotateBy(-18), { signal });
    this.chrome.rotateRight.addEventListener("click", () => this.rotateBy(18), { signal });
    this.chrome.zoomOut.addEventListener("click", () => this.zoomBy(-0.1), { signal });
    this.chrome.zoomIn.addEventListener("click", () => this.zoomBy(0.1), { signal });
    this.chrome.field.addEventListener(
      "wheel",
      (event) => this.onWheel(event),
      {
        signal,
        passive: false
      }
    );
    this.chrome.field.addEventListener(
      "pointerdown",
      (event) => this.onPointerDown(event),
      { signal }
    );
    this.chrome.field.addEventListener(
      "pointermove",
      (event) => this.onPointerMove(event),
      { signal }
    );
    this.chrome.field.addEventListener("pointerup", (event) => this.onPointerUp(event), { signal });
    window.addEventListener("keydown", (event) => this.onWindowKeyDown(event), { signal });
    this.#reducedMotion?.addEventListener?.("change", this.#onReducedMotionChange);
  }

  syncProjection(projection: SpatialRendererProjection): void {
    this.#projection = projection;
    this.#threeRenderer?.syncProjection(projection);
    this.#threeRenderer?.setMode(this.#fullSpatial ? this.#layoutMode : "reader");
  }

  syncInteraction(interaction: SpatialRendererInteraction): void {
    this.#interaction = interaction;
    this.#threeRenderer?.setInteraction(interaction);
  }

  /** The interactive view in hand, so the scene attaches to its particle. */
  setInstrument(instrument: SpatialRendererInstrument | undefined): void {
    this.#instrument = instrument;
    this.#threeRenderer?.setInstrument(instrument);
  }

  focus(id: string): void { this.#threeRenderer?.focus(id); }

  clearFocus(): void { this.#threeRenderer?.clearFocus(); }

  refreshAnchors(): void { this.#threeRenderer?.refreshAnchors(); }

  layout(): void {
    if (this.#threeRenderer !== undefined) {
      this.#threeRenderer.resize();
      this.#threeRenderer.refreshAnchors();
    } else if (this.#fullSpatial) {
      this.layoutFullSpatial();
    }
    this.updateFieldTransform();
  }

  dispose(): void {
    if (this.#disposed)
      return;
    this.#disposed = true;
    this.exitFullSpatial(false);
    this.#reducedMotion?.removeEventListener?.("change", this.#onReducedMotionChange);
    this.#threeRenderer?.dispose();
    this.#threeRenderer = undefined;
    this.#projection = undefined;
  }

  toggleMode(): void {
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
      this.callbacks.updateStatus();
      this.chrome.announce(
        "Full spatial mode is unavailable while reduced motion is requested. The linear reader remains operable."
      );
      return;
    }
    const renderer = this.#threeRenderer;
    if (renderer === undefined) {
      this.updateModeControl(false);
      this.callbacks.updateStatus();
      this.chrome.announce(
        "3D spatial mode is unavailable because WebGL or WebGPU acceleration is unavailable. Reader semantic artifacts remain available."
      );
      return;
    }
    if (this.#gpuOmittedSemanticIds.size > 0) {
      this.updateModeControl(false);
      this.callbacks.updateStatus();
      this.chrome.announce(
        "3D spatial mode is unavailable because labeled semantic projection could not initialize. Reader semantic artifacts remain available."
      );
      return;
    }
    const focused = document.activeElement instanceof HTMLElement ? document.activeElement : null;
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
    this.chrome.root.classList.add("spatial-enhancement--full");
    // The full scene owns a different viewport from the reader grid. Resize
    // synchronously while the measured reader elements still exist so both
    // layers begin in one coordinate system on the first animation frame.
    renderer.resize();
    this.callbacks.hideReaderSemanticFallback();
    this.surface.readerRoot.hidden = true;
    this.surface.readerRoot.inert = true;
    this.surface.readerRoot.setAttribute("aria-hidden", "true");
    this.surface.composerRoot.hidden = true;
    this.surface.composerRoot.inert = true;
    this.surface.composerRoot.setAttribute("aria-hidden", "true");
    // The scene opens with nothing lit: a preview the reader still held
    // under the pointer must not arrive as a hovered particle. A selection
    // is a deliberate act and stays.
    this.callbacks.clearHover();
    renderer.setMode(this.#layoutMode);
    this.callbacks.setCardsHidden(false);
    this.callbacks.renderInspector();
    this.updateModeControl(true);
    this.chrome.layout.hidden = false;
    this.chrome.table.hidden = false;
    this.chrome.rotateLeft.hidden = true;
    this.chrome.rotateRight.hidden = true;
    this.chrome.zoomOut.hidden = true;
    this.chrome.zoomIn.hidden = true;
    this.chrome.announce(`Full spatial ${this.#layoutMode} layout active.`);
    this.callbacks.updateStatus();
    this.callbacks.scheduleLayout();
    queueMicrotask(() => this.chrome.heading.focus());
  }

  exitFullSpatial(restoreFocus: boolean): void {
    if (!this.#fullSpatial) {
      return;
    }
    this.#fullSpatial = false;
    const restore = this.#readerRestore;
    this.#readerRestore = undefined;
    if (restore !== undefined) {
      restoreAttribute(this.surface.readerRoot, "hidden", restore.readerHidden);
      this.surface.readerRoot.inert = restore.readerInert;
      restoreAttribute(this.surface.readerRoot, "aria-hidden", restore.readerAriaHidden);
      restoreAttribute(this.surface.composerRoot, "hidden", restore.composerHidden);
      this.surface.composerRoot.inert = restore.composerInert;
      restoreAttribute(this.surface.composerRoot, "aria-hidden", restore.composerAriaHidden);
    }
    this.chrome.root.classList.remove("spatial-enhancement--full");
    this.#threeRenderer?.setMode("reader");
    this.callbacks.setCardsHidden(true);
    this.callbacks.clearHover();
    this.callbacks.renderInspector();
    this.updateModeControl(false);
    this.chrome.layout.hidden = true;
    this.chrome.table.hidden = true;
    this.chrome.rotateLeft.hidden = true;
    this.chrome.rotateRight.hidden = true;
    this.chrome.zoomOut.hidden = true;
    this.chrome.zoomIn.hidden = true;
    this.chrome.announce("DOM reader restored.");
    this.callbacks.updateStatus();
    this.callbacks.scheduleLayout();
    if (restoreFocus) {
      queueMicrotask(() => {
        if (restore?.focused?.isConnected === true) {
          restore.focused.focus();
        } else {
          this.chrome.mode.focus();
        }
      });
    }
  }

  private toggleLayout(): void {
    this.#layoutMode = this.#layoutMode === "helix" ? "sphere" : "helix";
    this.chrome.layout.textContent = `Layout: ${this.#layoutMode}`;
    if (this.#fullSpatial) {
      this.#threeRenderer?.setMode(this.#layoutMode);
    }
    this.chrome.announce(`${this.#layoutMode} layout active.`);
    this.callbacks.scheduleLayout();
  }

  updateModeControl(fullSpatial: boolean): void {
    const rendererPending = !fullSpatial &&
      !this.#rendererSettled &&
      this.#reducedMotion?.matches !== true;
    this.chrome.rendererLoading.hidden = !rendererPending;
    this.chrome.toolbar.setAttribute("aria-busy", String(rendererPending));
    if (!fullSpatial && this.#reducedMotion?.matches === true) {
      this.chrome.mode.textContent = "Spatial unavailable";
      this.chrome.mode.setAttribute("aria-pressed", "false");
      this.chrome.mode.setAttribute(
        "aria-description",
        "Unavailable because reduced motion is requested; the linear reader remains available."
      );
      this.chrome.mode.disabled = true;
      return;
    }
    if (!fullSpatial && !this.#rendererSettled) {
      this.chrome.mode.textContent = "Checking spatial";
      this.chrome.mode.setAttribute("aria-pressed", "false");
      this.chrome.mode.setAttribute(
        "aria-description",
        "Checking WebGL or WebGPU acceleration availability."
      );
      this.chrome.mode.disabled = true;
      return;
    }
    if (!fullSpatial && this.#threeRenderer === undefined) {
      this.chrome.mode.textContent = "Spatial unavailable";
      this.chrome.mode.setAttribute("aria-pressed", "false");
      this.chrome.mode.setAttribute(
        "aria-description",
        "Unavailable because WebGL or WebGPU acceleration is unavailable; reader semantic artifacts remain available."
      );
      this.chrome.mode.disabled = true;
      return;
    }
    if (!fullSpatial && this.#gpuOmittedSemanticIds.size > 0) {
      this.chrome.mode.textContent = "Spatial unavailable";
      this.chrome.mode.setAttribute("aria-pressed", "false");
      this.chrome.mode.setAttribute(
        "aria-description",
        "Unavailable because labeled semantic projection could not initialize; reader semantic artifacts remain available."
      );
      this.chrome.mode.disabled = true;
      return;
    }
    const label = fullSpatial ? "Exit spatial" : "Enter spatial";
    this.chrome.mode.textContent = label;
    this.chrome.mode.setAttribute("aria-pressed", fullSpatial ? "true" : "false");
    this.chrome.mode.removeAttribute("aria-description");
    this.chrome.mode.disabled = false;
  }

  private handleReducedMotionChange(): void {
    if (this.#disposed)
      return;
    if (this.#reducedMotion?.matches !== true) {
      this.updateModeControl(this.#fullSpatial);
      this.callbacks.updateStatus();
      return;
    }
    if (!this.#fullSpatial) {
      this.updateModeControl(false);
      this.callbacks.updateStatus();
      return;
    }
    this.exitFullSpatial(true);
    this.chrome.announce("Reduced motion requested. The linear reader and composer were restored.");
  }

  private handleAccelerationLoss(): void {
    if (this.#disposed || this.#accelerationLost)
      return;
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
      this.callbacks.updateStatus();
      this.callbacks.scheduleLayout();
    }
    this.chrome.announce(
      "WebGL acceleration was lost. The linear reader and composer remain operable."
    );
  }

  private layoutFullSpatial(): void {
    const count = Math.max(1, this.callbacks.primaryItems().length);
    this.callbacks.primaryItems().forEach((item, index) => {
      const card = this.callbacks.primaryCard(item.id);
      if (card === undefined) {
        return;
      }
      const position = this.#layoutMode === "helix"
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
    this.callbacks.scheduleLayout();
    this.chrome.announce(`Spatial field rotated ${degrees < 0 ? "left" : "right"}.`);
  }

  private zoomBy(delta: number): void {
    this.#zoom = clamp(this.#zoom + delta, 0.7, 1.35);
    if (this.#threeRenderer === undefined) {
      this.updateFieldTransform();
    } else {
      this.#threeRenderer.setTransform(this.#rotation, this.#zoom);
    }
    this.chrome.announce(`Spatial zoom ${Math.round(this.#zoom * 100)} percent.`);
  }

  private updateFieldTransform(): void {
    this.chrome.field.style.setProperty(
      "--spatial-zoom",
      String(
        this.#threeRenderer === undefined && this.#fullSpatial ? this.#zoom : 1
      )
    );
  }

  private onWheel(event: WheelEvent): void {
    if (this.#threeRenderer !== undefined ||
      !this.#fullSpatial ||
      !this.isVisible()) {
      return;
    }
    event.preventDefault();
    this.zoomBy(event.deltaY > 0 ? -0.05 : 0.05);
  }

  private onPointerDown(event: PointerEvent): void {
    if (this.#threeRenderer !== undefined ||
      !this.#fullSpatial ||
      event.target !== this.chrome.field) {
      return;
    }
    this.#dragPointer = event.pointerId;
    this.#dragX = event.clientX;
    this.chrome.field.setPointerCapture?.(event.pointerId);
  }

  private onPointerMove(event: PointerEvent): void {
    if (this.#threeRenderer !== undefined ||
      this.#dragPointer !== event.pointerId) {
      return;
    }
    const delta = event.clientX - this.#dragX;
    this.#dragX = event.clientX;
    this.#rotation += delta * 0.24;
    this.updateFieldTransform();
    this.callbacks.scheduleLayout();
  }

  private onPointerUp(event: PointerEvent): void {
    if (this.#threeRenderer !== undefined ||
      this.#dragPointer !== event.pointerId) {
      return;
    }
    this.#dragPointer = undefined;
    this.chrome.field.releasePointerCapture?.(event.pointerId);
  }

  private onWindowKeyDown(event: KeyboardEvent): void {
    if (!this.isVisible()) {
      return;
    }
    if (this.#fullSpatial && this.onTargetingKey(event)) {
      return;
    }
    if (event.key !== "Escape") {
      return;
    }
    if (!this.#fullSpatial && this.chrome.alternative.open) {
      event.preventDefault();
      this.chrome.alternative.open = false;
      this.chrome.alternativeSummary.focus();
      return;
    }
    if (!this.#fullSpatial) {
      return;
    }
    event.preventDefault();
    if (this.#threeRenderer?.clearFocus() === true) {
      this.chrome.announce("Spatial source focus cleared.");
      return;
    }
    if (this.callbacks.hasSelection()) {
      this.callbacks.clearSelection();
    } else {
      this.exitFullSpatial(true);
    }
  }

  /**
   * Targeting keys in the full scene: the arrows walk the bracket reticle
   * across the related particles in their ranked order, Enter opens the
   * targeted one and Escape lets it go. Typing fields and modifier chords
   * are left alone, and the walk previews exactly as a hover would.
   */
  private onTargetingKey(event: KeyboardEvent): boolean {
    if (event.altKey || event.ctrlKey || event.metaKey || isEditable(event.target)) {
      return false;
    }
    const satellites = this.#projection?.satellites ?? [];
    const targeted = this.#interaction.hoveredSatelliteId;
    if (event.key === "ArrowRight" || event.key === "ArrowLeft") {
      if (satellites.length === 0) {
        return false;
      }
      const step = event.key === "ArrowRight" ? 1 : -1;
      const current = targeted ?? this.#interaction.selectedSatelliteId;
      const index = current === undefined ? -1 : satellites.findIndex((satellite) => satellite.id === current);
      const nextIndex = (index + step + satellites.length * 2) % satellites.length;
      const next = satellites[nextIndex]!;
      event.preventDefault();
      this.callbacks.previewSatellite(next.id);
      this.chrome.announce(`Target ${nextIndex + 1} of ${satellites.length}: ${next.title}.`);
      return true;
    }
    if (event.key === "t" || event.key === "T") {
      event.preventDefault();
      this.frameTable();
      return true;
    }
    if (event.key === "Enter" && targeted !== undefined) {
      event.preventDefault();
      void this.callbacks.selectSatellite(targeted);
      return true;
    }
    if (event.key === "Escape" && targeted !== undefined) {
      event.preventDefault();
      this.callbacks.previewSatellite(undefined);
      this.chrome.announce("Target released.");
      return true;
    }
    return false;
  }

  private frameTable(): void {
    if (!this.#fullSpatial) return;
    this.#threeRenderer?.frameTable();
    this.chrome.announce("Table view.");
  }

  private isVisible(): boolean {
    const pane = this.chrome.root.closest<HTMLElement>(".workspace-pane");
    return pane?.hidden !== true && this.chrome.root.isConnected;
  }
}

function isEditable(target: EventTarget | null): boolean {
  return target instanceof HTMLElement &&
    (target.isContentEditable || /^(?:INPUT|TEXTAREA|SELECT)$/u.test(target.tagName));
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
  const angle = index * Math.PI * (3 - Math.sqrt(5)) + degreesToRadians(rotationDegrees);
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
