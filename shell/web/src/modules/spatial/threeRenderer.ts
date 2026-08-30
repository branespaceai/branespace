import * as THREE from "three";
import { DomAnchorProvider } from "./domAnchorProvider";
import {
  readerContentColumnExclusion,
  resolveSemanticRelationFocus,
  SemanticParticleField,
  type SemanticFieldInteraction,
  type SemanticFieldPick,
  type SemanticFieldProjectionStatus,
  type SemanticRelationInput,
  type SemanticSatelliteInput,
  type SemanticScreenRect,
} from "./semanticParticleField";
import {
  SpatialConversation,
  type SpatialConversationItem,
  type SpatialConversationMode,
} from "./spatialConversation";
import { buildSpatialClusterLayout } from "./spatialClusterLayout";
import { PrimaryCardDepthField } from "./primaryCardDepthField";
import { resolveSpatialPalette } from "./spatialPalette";

export type SpatialRendererBackend = "webgpu" | "webgl";
export type SpatialRendererMode = SpatialConversationMode;

export interface SpatialRendererPrimary {
  readonly id: string;
  /** Canonical projection type used only to choose a presentation cluster. */
  readonly type?: string;
  readonly role: "user" | "assistant" | "neutral";
  readonly title: string;
  readonly summary: string;
  readonly createdAt?: string;
  /** The ordinary reader-mode DOM message used only as a position anchor. */
  readonly element: HTMLElement;
  /** The compact card projected into CSS3D in explicit spatial mode. */
  readonly cardElement: HTMLElement;
}

export interface SpatialRendererSatellite extends SemanticSatelliteInput {
  /** Ordinary-reader semantic card used only as a transition origin. */
  readonly readerElement?: HTMLElement;
}

export interface SpatialRendererRelation extends SemanticRelationInput {}

export interface SpatialRendererProjection {
  readonly readerRoot: HTMLElement;
  readonly composerRoot: HTMLElement;
  readonly primary: readonly SpatialRendererPrimary[];
  /** Validated cross-session semantic neighbors rendered around primaries. */
  readonly satellites?: readonly SpatialRendererSatellite[];
  readonly relations?: readonly SpatialRendererRelation[];
}

export interface SpatialRendererInteraction extends SemanticFieldInteraction {
  readonly hoveredPrimaryId?: string;
  readonly selectedPrimaryId?: string;
}

export interface SpatialRendererPick extends SemanticFieldPick {}

export interface SpatialRendererCallbacks {
  readonly onPrimaryHover?: (primaryId: string | undefined) => void;
  readonly onPrimarySelect?: (primaryId: string) => void;
  readonly onSatelliteHover?: (satelliteId: string | undefined) => void;
  readonly onSatelliteSelect?: (pick: SpatialRendererPick) => void;
  /** Called once when the mounted WebGL context is irrecoverably lost. */
  readonly onAccelerationLost?: () => void;
  /** Reports semantic labels withheld from GPU projection. */
  readonly onSemanticProjectionStatus?: (
    status: SemanticFieldProjectionStatus,
  ) => void;
}

export interface ThreeSpatialRenderer {
  readonly backend: SpatialRendererBackend;
  syncProjection(projection: SpatialRendererProjection): void;
  /** Snapshot current reader geometry immediately before spatial entry. */
  captureReaderTransition(): void;
  setMode(mode: SpatialRendererMode): void;
  setInteraction(interaction: SpatialRendererInteraction): void;
  focus(objectId: string): boolean;
  clearFocus(): void;
  pick(clientX: number, clientY: number): SpatialRendererPick | undefined;
  /** Re-read reader DOM coordinates after scrolling or virtualized layout. */
  refreshAnchors(): void;
  resize(): void;
  /** Temporary adapter for the previous spatial toolbar during integration. */
  setTransform(rotationDegrees: number, zoom: number): void;
  dispose(): void;
}

interface RendererLike {
  readonly domElement: HTMLCanvasElement;
  setPixelRatio(value: number): void;
  setSize(width: number, height: number, updateStyle?: boolean): void;
  render(scene: THREE.Scene, camera: THREE.Camera): void;
  dispose(): void;
}

const CAMERA_FOV = 48;
const MAX_PIXEL_RATIO = 2;
const MAX_FRAME_DELTA_SECONDS = 0.05;
const READER_INTERACTIVE_SELECTOR =
  "a[href], button, input, select, textarea, summary, [role='button'], [role='link'], [contenteditable='true'], [tabindex]:not([tabindex='-1'])";

/**
 * Mounts one spatial renderer with a single PerspectiveCamera shared by the
 * GPU semantic field, CSS3D message cards, and OrbitControls.
 */
export async function mountThreeSpatialRenderer(
  container: HTMLElement,
  callbacks: SpatialRendererCallbacks = {},
): Promise<ThreeSpatialRenderer | undefined> {
  if (
    typeof window === "undefined" ||
    typeof navigator === "undefined" ||
    (typeof WebGLRenderingContext === "undefined" && !("gpu" in navigator))
  ) {
    return undefined;
  }

  const canvas = document.createElement("canvas");
  canvas.className = "spatial-three-canvas";
  canvas.setAttribute("aria-hidden", "true");
  container.prepend(canvas);

  const mounted = await createRenderer(canvas);
  if (mounted === undefined) {
    canvas.remove();
    return undefined;
  }
  const { renderer, backend } = mounted;
  const scene = new THREE.Scene();
  const camera = new THREE.PerspectiveCamera(CAMERA_FOV, 1, 0.1, 120);
  camera.position.set(0, 0, 4);
  camera.lookAt(0, 0, -9);
  camera.updateMatrixWorld();

  const cssHost = document.createElement("div");
  cssHost.className = "spatial-css3d-host";
  Object.assign(cssHost.style, {
    position: "absolute",
    inset: "0",
    overflow: "hidden",
    pointerEvents: "none",
  });
  canvas.after(cssHost);

  const coordinates = new DomAnchorProvider(camera, canvas);
  let disposed = false;
  let accelerationLost = false;
  let drawing = false;
  let frame: number | undefined;
  let lastFrameTime: number | undefined;
  let preserveReaderEntryFrame = false;
  let anchorsDirty = true;
  let projection: SpatialRendererProjection = {
    readerRoot: container,
    composerRoot: container,
    primary: [],
  };
  let interaction: SpatialRendererInteraction = {};
  let mode: SpatialRendererMode = "reader";
  let hoveredSatelliteId: string | undefined;
  const reducedMotion = window.matchMedia?.("(prefers-reduced-motion: reduce)");
  const abort = new AbortController();

  const invalidate = (): void => {
    if (disposed) return;
    if (drawing) return;
    if (reducedMotion?.matches === true) {
      draw(performance.now(), true);
    } else if (frame === undefined) {
      frame = requestAnimationFrame((time) => draw(time, false));
    }
  };

  const drawReaderImmediately = (): void => {
    if (disposed || mode !== "reader") return;
    if (frame !== undefined) {
      cancelAnimationFrame(frame);
      frame = undefined;
    }
    draw(performance.now(), true);
  };

  const conversation = new SpatialConversation(
    cssHost,
    camera,
    container,
    coordinates,
    {
      onInvalidate: invalidate,
      onPrimaryHover: callbacks.onPrimaryHover,
      onPrimarySelect: callbacks.onPrimarySelect,
    },
  );
  const particles = new SemanticParticleField(
    scene,
    camera,
    canvas,
    coordinates,
  );
  // The accessible DOM semantic layer is the canonical ordinary-reader
  // projection. GPU semantic meshes remain available in full spatial mode.
  particles.setReaderProjectionEnabled(false);
  const primaryDepth = new PrimaryCardDepthField(scene);
  let paletteKey = "";
  const refreshSpatialPalette = (): void => {
    const palette = resolveSpatialPalette(container);
    if (palette.key === paletteKey) return;
    paletteKey = palette.key;
    particles.setPalette(palette);
    invalidate();
  };
  refreshSpatialPalette();
  const themeRoot = container.closest<HTMLElement>("[data-theme]") ?? container;
  const SpatialMutationObserver = container.ownerDocument.defaultView
    ?.MutationObserver;
  const paletteObserver = SpatialMutationObserver === undefined
    ? undefined
    : new SpatialMutationObserver(refreshSpatialPalette);
  if (paletteObserver !== undefined) {
    for (const target of new Set<HTMLElement>([themeRoot, container])) {
      paletteObserver.observe(target, {
        attributeFilter: ["class", "data-theme", "style"],
        attributes: true,
      });
    }
  }
  function currentAnchors() {
    return mode === "reader"
      ? coordinates.createAnchors(projection.primary, projection.readerRoot)
      : conversation.getAnchors();
  }

  function currentReaderExclusions(): readonly SemanticScreenRect[] {
    if (mode !== "reader") return [];
    const composerRect = projection.composerRoot.getBoundingClientRect();
    const contentColumn = readerContentColumnExclusion(
      projection.readerRoot.getBoundingClientRect(),
      [
        composerRect,
        ...projection.primary.map((item) =>
          item.element.getBoundingClientRect()
        ),
      ],
    );
    const exclusions: SemanticScreenRect[] = [composerRect];
    if (contentColumn !== undefined) exclusions.push(contentColumn);
    for (const control of projection.readerRoot.querySelectorAll<HTMLElement>(
      READER_INTERACTIVE_SELECTOR,
    )) {
      exclusions.push(control.getBoundingClientRect());
    }
    return exclusions.filter((rect) => rect.width > 0 && rect.height > 0);
  }

  function applySpatialLayout(): void {
    const plan = buildSpatialClusterLayout(
      [
        ...projection.primary.map((item) => ({
          key: `primary:${item.id}`,
          id: item.id,
          type: item.type,
          kind: "primary" as const,
          role: item.role,
        })),
        ...(projection.satellites ?? []).map((item) => ({
          key: `satellite:${item.id}`,
          id: item.id,
          type: item.type,
          kind: "satellite" as const,
          role: item.role,
        })),
      ],
      mode === "sphere" ? "sphere" : "helix",
    );
    const primaryPositions = new Map<string, THREE.Vector3>();
    const satellitePositions = new Map<string, THREE.Vector3>();
    for (const item of projection.primary) {
      const position = plan.positions.get(`primary:${item.id}`);
      if (position !== undefined) primaryPositions.set(item.id, position);
    }
    for (const item of projection.satellites ?? []) {
      const position = plan.positions.get(`satellite:${item.id}`);
      if (position !== undefined) satellitePositions.set(item.id, position);
    }
    conversation.setSpatialLayout(primaryPositions, plan.fitPoints);
    particles.setSpatialLayout(satellitePositions);
  }

  function applyInteraction(): void {
    const relationFocus = resolveSemanticRelationFocus(
      projection.relations ?? [],
      interaction,
    );
    conversation.setInteraction({
      hoveredPrimaryId: interaction.hoveredPrimaryId,
      selectedPrimaryId: interaction.selectedPrimaryId,
      focusActive: relationFocus.active,
      emphasizedPrimaryIds: relationFocus.primaryIds,
    });
    particles.setInteraction(interaction);
  }

  function draw(time: number, immediate: boolean): void {
    if (disposed || drawing) return;
    frame = undefined;
    drawing = true;
    const seedFrame = !immediate && preserveReaderEntryFrame;
    preserveReaderEntryFrame = false;
    const dt = immediate
      ? MAX_FRAME_DELTA_SECONDS
      : seedFrame
        ? 0
        : lastFrameTime === undefined
          ? 1 / 60
          : Math.min(
            MAX_FRAME_DELTA_SECONDS,
            Math.max(0, (time - lastFrameTime) / 1000),
          );
    lastFrameTime = time;

    const conversationMoving = conversation.update(dt, immediate);
    conversation.render();
    primaryDepth.sync(conversation.getDepthSurfaces());
    particles.setAnchors(currentAnchors(), currentReaderExclusions());
    anchorsDirty = false;
    const particlesMoving = particles.update(dt, immediate);
    renderer.render(scene, camera);
    drawing = false;

    if (!immediate && (conversationMoving || particlesMoving || anchorsDirty)) {
      invalidate();
    } else if (!conversationMoving && !particlesMoving) {
      lastFrameTime = undefined;
    }
  }

  function syncProjection(next: SpatialRendererProjection): void {
    if (disposed) return;
    projection = normalizeProjection(next);
    const primary: readonly SpatialConversationItem[] = projection.primary;
    conversation.sync(
      primary,
      coordinates.createSeeds(primary, projection.readerRoot),
    );
    const semanticStatus = particles.sync(
      projection.satellites ?? [],
      projection.relations ?? [],
    );
    callbacks.onSemanticProjectionStatus?.(semanticStatus);
    applySpatialLayout();
    applyInteraction();
    anchorsDirty = true;
    if (mode === "reader") {
      drawReaderImmediately();
    } else {
      invalidate();
    }
  }

  function captureReaderTransition(): void {
    if (disposed || mode !== "reader") return;
    conversation.setReaderSeeds(
      coordinates.createSeeds(projection.primary, projection.readerRoot),
    );
    const satelliteSources = (projection.satellites ?? []).flatMap((item) =>
      item.readerElement === undefined
        ? []
        : [{
          id: item.id,
          role: item.role ?? ("neutral" as const),
          element: item.readerElement,
        }]
    );
    particles.setReaderEntrySeeds(
      coordinates.createSeeds(satelliteSources, container),
    );
  }

  function setMode(nextMode: SpatialRendererMode): void {
    if (disposed || mode === nextMode) return;
    preserveReaderEntryFrame = mode === "reader" && nextMode !== "reader";
    mode = nextMode;
    conversation.setMode(nextMode);
    particles.setMode(nextMode);
    applySpatialLayout();
    applyInteraction();
    anchorsDirty = true;
    if (mode === "reader") {
      drawReaderImmediately();
    } else {
      invalidate();
    }
  }

  function setInteraction(next: SpatialRendererInteraction): void {
    if (disposed) return;
    interaction = { ...next };
    applyInteraction();
    invalidate();
  }

  function resize(): void {
    if (disposed) return;
    const rect = container.getBoundingClientRect();
    const width = Math.max(1, rect.width);
    const height = Math.max(1, rect.height);
    renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, MAX_PIXEL_RATIO));
    renderer.setSize(width, height, false);
    camera.aspect = width / height;
    camera.updateProjectionMatrix();
    camera.updateMatrixWorld();
    conversation.resize(width, height);
    anchorsDirty = true;
    if (mode === "reader") {
      drawReaderImmediately();
    } else {
      invalidate();
    }
  }

  function pick(clientX: number, clientY: number): SpatialRendererPick | undefined {
    if (mode === "reader") return undefined;
    return particles.pick(clientX, clientY, primaryDepth.occluders());
  }

  const onWebGLContextLost = (event: Event): void => {
    if (disposed || accelerationLost) return;
    event.preventDefault();
    accelerationLost = true;
    try {
      disposeRenderer();
    } finally {
      callbacks.onAccelerationLost?.();
    }
  };

  function disposeRenderer(): void {
    if (disposed) return;
    disposed = true;
    abort.abort();
    if (backend === "webgl") {
      canvas.removeEventListener("webglcontextlost", onWebGLContextLost);
    }
    paletteObserver?.disconnect();
    if (frame !== undefined) {
      cancelAnimationFrame(frame);
      frame = undefined;
    }
    let cleanupFailed = false;
    let cleanupError: unknown;
    for (const cleanup of [
      () => primaryDepth.dispose(),
      () => particles.dispose(),
      () => conversation.dispose(),
      () => renderer.dispose(),
    ]) {
      try {
        cleanup();
      } catch (error) {
        if (!cleanupFailed) {
          cleanupFailed = true;
          cleanupError = error;
        }
      }
    }
    canvas.remove();
    cssHost.remove();
    if (cleanupFailed) throw cleanupError;
  }

  container.addEventListener(
    "pointermove",
    (event) => {
      const nextHoveredId = pick(event.clientX, event.clientY)?.satelliteId;
      if (nextHoveredId === hoveredSatelliteId) return;
      hoveredSatelliteId = nextHoveredId;
      callbacks.onSatelliteHover?.(nextHoveredId);
    },
    { signal: abort.signal },
  );
  container.addEventListener(
    "pointerleave",
    () => {
      if (hoveredSatelliteId === undefined) return;
      hoveredSatelliteId = undefined;
      callbacks.onSatelliteHover?.(undefined);
    },
    { signal: abort.signal },
  );
  container.addEventListener(
    "click",
    (event) => {
      const selected = pick(event.clientX, event.clientY);
      if (selected === undefined) return;
      // The GPU canvas is pointer-transparent so CSS3D cards remain native DOM
      // controls. Capture a semantic card that is genuinely in front before
      // the underlying CSS card can consume the click.
      event.preventDefault();
      event.stopPropagation();
      callbacks.onSatelliteSelect?.(selected);
    },
    { capture: true, signal: abort.signal },
  );
  reducedMotion?.addEventListener?.("change", invalidate, {
    signal: abort.signal,
  });
  if (backend === "webgl") {
    canvas.addEventListener("webglcontextlost", onWebGLContextLost);
  }

  resize();
  return {
    backend,
    syncProjection,
    captureReaderTransition,
    setMode,
    setInteraction,
    focus(objectId) {
      if (conversation.hasPrimary(objectId)) return conversation.focus(objectId);
      const focus = particles.focusPosition(objectId);
      return focus === undefined ? false : conversation.focusPoint(focus);
    },
    clearFocus() {
      conversation.clearFocus();
    },
    pick,
    refreshAnchors() {
      anchorsDirty = true;
      if (mode === "reader") {
        drawReaderImmediately();
      } else {
        invalidate();
      }
    },
    resize,
    setTransform(rotationDegrees, zoom) {
      conversation.setExternalTransform(rotationDegrees, zoom);
      invalidate();
    },
    dispose: disposeRenderer,
  };
}

async function createRenderer(
  canvas: HTMLCanvasElement,
): Promise<
  | { readonly renderer: RendererLike; readonly backend: SpatialRendererBackend }
  | undefined
> {
  if ("gpu" in navigator) {
    try {
      const { WebGPURenderer } = await import("three/webgpu");
      const candidate = new WebGPURenderer({ canvas, antialias: true, alpha: true });
      await candidate.init();
      return {
        renderer: candidate as unknown as RendererLike,
        backend: "webgpu",
      };
    } catch {
      // A failed WebGPU initialization is an expected capability fallback.
    }
  }
  if (typeof WebGLRenderingContext === "undefined") return undefined;
  try {
    return {
      renderer: new THREE.WebGLRenderer({ canvas, antialias: true, alpha: true }),
      backend: "webgl",
    };
  } catch {
    return undefined;
  }
}

function normalizeProjection(
  projection: SpatialRendererProjection,
): SpatialRendererProjection {
  const primaryIds = new Set<string>();
  const primary = projection.primary.filter((item) => {
    if (primaryIds.has(item.id)) return false;
    primaryIds.add(item.id);
    return true;
  });
  const satelliteIds = new Set<string>();
  const satellites = (projection.satellites ?? []).filter((item) => {
    if (satelliteIds.has(item.id)) return false;
    satelliteIds.add(item.id);
    return true;
  });
  const relations = (projection.relations ?? []).filter((relation) =>
    primaryIds.has(relation.anchorId) && satelliteIds.has(relation.satelliteId)
  );
  return {
    readerRoot: projection.readerRoot,
    composerRoot: projection.composerRoot,
    primary,
    satellites,
    relations,
  };
}
