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
import {
  buildSpatialClusterLayout,
  type SpatialClusterLayoutPlan,
  type SpatialSourceKind,
  type SpatialSourcePlacement,
} from "./spatialClusterLayout";
import {
  PrimaryCardDepthField,
  type SpatialPrimaryDepthPick,
} from "./primaryCardDepthField";
import { resolveSpatialPalette } from "./spatialPalette";

export type SpatialRendererBackend = "webgpu" | "webgl";
export type SpatialRendererMode = SpatialConversationMode;

/** One already-authorized, renderer-ready media preview. */
export interface SpatialRendererMedia {
  readonly identity: string;
  readonly displayName: string;
  readonly url: string;
}

/** Content-free metadata for a non-raster source-card file tile. */
export interface SpatialRendererFile {
  readonly identity: string;
  readonly displayName: string;
  readonly mediaType: string;
}

export interface SpatialRendererPrimary {
  readonly id: string;
  /** Canonical projection type used only to choose a presentation cluster. */
  readonly type?: string;
  readonly role: "user" | "assistant" | "neutral";
  readonly title: string;
  readonly summary: string;
  readonly createdAt?: string;
  /** Opaque owner of this disposable brane projection. */
  readonly sourceId?: string;
  readonly sourceTitle?: string;
  readonly sourceKind?: SpatialSourceKind;
  readonly media?: readonly SpatialRendererMedia[];
  readonly files?: readonly SpatialRendererFile[];
  /** The ordinary reader-mode DOM message used only as a position anchor. */
  readonly element: HTMLElement;
  /** The compact card projected into CSS3D in explicit spatial mode. */
  readonly cardElement: HTMLElement;
}

export interface SpatialRendererSatellite extends SemanticSatelliteInput {
  /** Opaque owner of this disposable brane projection. */
  readonly sourceId?: string;
  readonly sourceTitle?: string;
  readonly sourceKind?: SpatialSourceKind;
  readonly media?: readonly SpatialRendererMedia[];
  readonly files?: readonly SpatialRendererFile[];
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
  /** Returns keyboard focus to a stable, visible Shell control after card removal. */
  readonly onFocusedCardRemoved?: () => void;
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
  /** Clears renderer-owned source focus; returns whether one was active. */
  clearFocus(): boolean;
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

interface SpatialSourceCardMember {
  readonly summary: string;
  readonly media?: readonly SpatialRendererMedia[];
  readonly files?: readonly SpatialRendererFile[];
}

type SpatialSourceCardPreview =
  | (SpatialRendererMedia & { readonly kind: "image" })
  | (SpatialRendererFile & { readonly kind: "file" });

interface SpatialSourceCardPresentation {
  readonly kind: string;
  readonly title: string;
  readonly summary: string;
  readonly previews: readonly SpatialSourceCardPreview[];
}

const CAMERA_FOV = 48;
// CSS3D cards are not GPU-frustum clipped, while semantic meshes and lines are.
// This range covers the bounded source/brane topology without splitting those
// two projections at the former 120-unit plane.
const CAMERA_FAR = 1_600;
const MAX_PIXEL_RATIO = 2;
const MAX_FRAME_DELTA_SECONDS = 0.05;
const SOURCE_ITEM_PREFIX = "spatial-source:";
const PRIMARY_BRANE_SCALE = 0.58;
// Source nodes carry the 1:N topology, so keep them materially larger than a
// compact label while preserving their true tangent orientation on the shell.
const SOURCE_CARD_SCALE = 0.9;
const SOURCE_CARD_WIDTH_PX = 220;
const SOURCE_CARD_HEIGHT_PX = 192;
const MAX_SOURCE_CARD_PREVIEWS = 6;
const MAX_SOURCE_CARD_SUMMARY_CHARACTERS = 240;
const SOURCE_SHELL_CLICK_SLOP_PX = 5;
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
  const camera = new THREE.PerspectiveCamera(CAMERA_FOV, 1, 0.1, CAMERA_FAR);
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
  let hoveredConversationPick: SpatialPrimaryDepthPick | undefined;
  let hoveredSourceId: string | undefined;
  let focusedSourceId: string | undefined;
  let selectedSourceId: string | undefined;
  let pointerProbe:
    { readonly clientX: number; readonly clientY: number } | undefined;
  let sourceShellPointerDown:
    { readonly clientX: number; readonly clientY: number } | undefined;
  let topologyPlan: SpatialClusterLayoutPlan = {
    positions: new Map(),
    fitPoints: [],
    sourceShell: { center: new THREE.Vector3(), radius: 0 },
    sources: [],
  };
  let renderedSatelliteIds = new Set<string>();
  const sourceCardById = new Map<string, HTMLButtonElement>();
  const sourceInternalKeyById = new Map<string, symbol>();
  const sourceIdByInternalKey = new Map<symbol, string>();
  const sourceShellRaycaster = new THREE.Raycaster();
  const sourceShellPointer = new THREE.Vector2();
  const sourceShellSphere = new THREE.Sphere();
  const reducedMotion = window.matchMedia?.("(prefers-reduced-motion: reduce)");
  const abort = new AbortController();
  const sourceConnectorGeometry = new THREE.BufferGeometry();
  const sourceConnectorPositions = new THREE.Float32BufferAttribute(
    [0, 0, 0, 0, 0, 0],
    3,
  );
  sourceConnectorGeometry.setAttribute("position", sourceConnectorPositions);
  const sourceConnectorMaterial = new THREE.LineBasicMaterial({
    color: 0xffffff,
    // This is a transient interaction affordance. Cards must not make the
    // highlighted source-to-cluster connection look cut in half.
    depthTest: false,
    depthWrite: false,
    opacity: 0.94,
    transparent: true,
  });
  const sourceConnector = new THREE.Line(
    sourceConnectorGeometry,
    sourceConnectorMaterial,
  );
  sourceConnector.name = "spatial-source-connector";
  sourceConnector.renderOrder = 60;
  sourceConnector.frustumCulled = false;
  sourceConnector.visible = false;
  scene.add(sourceConnector);
  const sourceConnectorStart = new THREE.Vector3();
  const sourceConnectorEnd = new THREE.Vector3();
  const sourceConnectorMember = new THREE.Vector3();
  const sourceConnectorMemberDelta = new THREE.Vector3();
  const sourceConnectorClusterDelta = new THREE.Vector3();
  const topologyGuideGroup = new THREE.Group();
  topologyGuideGroup.name = "spatial-topology-guides";
  const sourceGlobeGeometry = new THREE.SphereGeometry(1, 28, 18);
  const sourceGlobeSurfaceMaterial = new THREE.MeshBasicMaterial({
    color: 0xffffff,
    depthTest: true,
    depthWrite: false,
    opacity: 0.025,
    side: THREE.DoubleSide,
    transparent: true,
  });
  const sourceGlobeSurface = new THREE.Mesh(
    sourceGlobeGeometry,
    sourceGlobeSurfaceMaterial,
  );
  sourceGlobeSurface.name = "spatial-source-globe-surface";
  sourceGlobeSurface.renderOrder = 1;
  sourceGlobeSurface.visible = false;
  const sourceGlobeScaffold = new THREE.IcosahedronGeometry(1, 2);
  const sourceGlobeWireGeometry = new THREE.WireframeGeometry(
    sourceGlobeScaffold,
  );
  sourceGlobeScaffold.dispose();
  const sourceGlobeWireMaterial = new THREE.LineBasicMaterial({
    color: 0xffffff,
    depthTest: true,
    depthWrite: false,
    opacity: 0.075,
    transparent: true,
  });
  const sourceGlobeWire = new THREE.LineSegments(
    sourceGlobeWireGeometry,
    sourceGlobeWireMaterial,
  );
  sourceGlobeWire.name = "spatial-source-globe-wire";
  sourceGlobeWire.renderOrder = 2;
  sourceGlobeWire.visible = false;
  const clusterGuideGeometry = createUnitCircleGeometry(56);
  const clusterGuideMaterial = new THREE.LineBasicMaterial({
    color: 0xffffff,
    depthTest: true,
    depthWrite: false,
    opacity: 0.16,
    transparent: true,
  });
  const clusterGuideActiveMaterial = new THREE.LineBasicMaterial({
    color: 0xffffff,
    depthTest: false,
    depthWrite: false,
    opacity: 0.7,
    transparent: true,
  });
  const clusterGuideBySourceId = new Map<string, THREE.LineLoop>();
  topologyGuideGroup.add(sourceGlobeSurface, sourceGlobeWire);
  scene.add(topologyGuideGroup);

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
      onPrimaryHover: handleConversationHover,
      onPrimaryFocus: handleConversationFocus,
      onPrimaryBlur: handleConversationBlur,
      onPrimarySelect: handleConversationSelect,
      onFocusedCardRemoved: callbacks.onFocusedCardRemoved,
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
    sourceConnectorMaterial.color.set(palette.emphasis);
    sourceGlobeSurfaceMaterial.color.set(palette.emphasis);
    sourceGlobeWireMaterial.color.set(palette.emphasis);
    clusterGuideMaterial.color.set(palette.neutral);
    clusterGuideActiveMaterial.color.set(palette.emphasis);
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

  function handleConversationHover(
    itemId: string | undefined,
    internalKey?: symbol,
  ): void {
    const sourceId = internalKey === undefined
      ? undefined
      : sourceIdByInternalKey.get(internalKey);
    if (sourceId === undefined) {
      if (internalKey === undefined) callbacks.onPrimaryHover?.(itemId);
      return;
    }
    if (itemId === undefined) {
      if (hoveredSourceId !== sourceId) return;
      hoveredSourceId = undefined;
      updateSourcePresentation();
      applyInteraction();
      invalidate();
      return;
    }
    hoveredSourceId = sourceId;
    updateSourcePresentation();
    applyInteraction();
    invalidate();
  }

  function updatePointerConversationPick(
    next: SpatialPrimaryDepthPick | undefined,
  ): boolean {
    if (
      next?.itemId === hoveredConversationPick?.itemId &&
      next?.internalKey === hoveredConversationPick?.internalKey
    ) return false;
    if (hoveredConversationPick !== undefined) {
      handleConversationHover(
        undefined,
        hoveredConversationPick.internalKey,
      );
    }
    hoveredConversationPick = next;
    if (next !== undefined) {
      handleConversationHover(next.itemId, next.internalKey);
    }
    return true;
  }

  function clearPointerHover(): void {
    updatePointerConversationPick(undefined);
    delete container.dataset.spatialPointerTarget;
    if (hoveredSatelliteId === undefined) return;
    hoveredSatelliteId = undefined;
    callbacks.onSatelliteHover?.(undefined);
  }

  function handleConversationSelect(itemId: string, internalKey?: symbol): void {
    const sourceId = internalKey === undefined
      ? undefined
      : sourceIdByInternalKey.get(internalKey);
    if (sourceId === undefined) {
      if (internalKey !== undefined) return;
      if (selectedSourceId !== undefined) {
        selectedSourceId = undefined;
        updateSourcePresentation();
        applyInteraction();
      }
      callbacks.onPrimarySelect?.(itemId);
      return;
    }
    const source = topologyPlan.sources.find(
      (candidate) => candidate.sourceId === sourceId,
    );
    if (source === undefined) return;
    selectedSourceId = sourceId;
    updateSourcePresentation();
    applyInteraction();
    conversation.focusPoints(source.focusPoints, source.normal);
    invalidate();
  }

  function handleConversationFocus(itemId: string, internalKey?: symbol): void {
    const sourceId = internalKey === undefined
      ? undefined
      : sourceIdByInternalKey.get(internalKey);
    if (sourceId === undefined) {
      if (internalKey === undefined) callbacks.onPrimaryHover?.(itemId);
      return;
    }
    focusedSourceId = sourceId;
    updateSourcePresentation();
    applyInteraction();
    const source = topologyPlan.sources.find(
      (candidate) => candidate.sourceId === sourceId,
    );
    if (source === undefined) return;
    conversation.focusPoints(source.focusPoints, source.normal);
    invalidate();
  }

  function handleConversationBlur(_itemId: string, internalKey?: symbol): void {
    const sourceId = internalKey === undefined
      ? undefined
      : sourceIdByInternalKey.get(internalKey);
    if (sourceId === undefined) {
      if (internalKey === undefined) callbacks.onPrimaryHover?.(undefined);
      return;
    }
    if (focusedSourceId !== sourceId) return;
    focusedSourceId = undefined;
    updateSourcePresentation();
    applyInteraction();
    const selectedSource = topologyPlan.sources.find(
      (candidate) => candidate.sourceId === selectedSourceId,
    );
    if (selectedSource === undefined) {
      conversation.clearFocus();
    } else {
      conversation.focusPoints(
        selectedSource.focusPoints,
        selectedSource.normal,
      );
    }
  }

  function updateSourcePresentation(): void {
    conversation.setIdleOrbitSuppressed(
      focusedSourceId !== undefined || selectedSourceId !== undefined,
    );
    for (const [sourceId, card] of sourceCardById) {
      card.classList.toggle(
        "spatial-source-card--selected",
        sourceId === selectedSourceId,
      );
      card.setAttribute(
        "aria-pressed",
        String(sourceId === selectedSourceId),
      );
    }
    updateTopologyGuides();
    updateSourceConnector();
  }

  function updateTopologyGuides(): void {
    const showSphere = mode === "sphere" && topologyPlan.sourceShell.radius > 0;
    for (const globe of [sourceGlobeSurface, sourceGlobeWire]) {
      globe.visible = showSphere;
      globe.position.copy(topologyPlan.sourceShell.center);
      globe.scale.setScalar(Math.max(0.001, topologyPlan.sourceShell.radius));
    }
    const retainedSourceIds = new Set(
      topologyPlan.sources.map(({ sourceId }) => sourceId),
    );
    for (const [sourceId, guide] of clusterGuideBySourceId) {
      if (retainedSourceIds.has(sourceId)) continue;
      guide.removeFromParent();
      clusterGuideBySourceId.delete(sourceId);
    }
    const activeSourceId = hoveredSourceId ?? focusedSourceId;
    for (const source of topologyPlan.sources) {
      let guide = clusterGuideBySourceId.get(source.sourceId);
      if (guide === undefined) {
        guide = new THREE.LineLoop(
          clusterGuideGeometry,
          clusterGuideMaterial,
        );
        guide.name = `spatial-cluster-guide:${source.sourceId}`;
        guide.renderOrder = 18;
        guide.frustumCulled = false;
        clusterGuideBySourceId.set(source.sourceId, guide);
        topologyGuideGroup.add(guide);
      }
      guide.visible = mode !== "reader";
      guide.position.copy(source.clusterCenter);
      guide.quaternion.setFromUnitVectors(
        new THREE.Vector3(0, 0, 1),
        source.normal,
      );
      guide.scale.setScalar(Math.max(1.25, source.clusterRadius + 0.7));
      guide.material = source.sourceId === activeSourceId
        ? clusterGuideActiveMaterial
        : clusterGuideMaterial;
    }
  }

  function updateSourceConnector(): void {
    // Selection persists camera focus, not visual wiring. Pointer hover and
    // keyboard focus are the only transient connector affordances.
    const activeSourceId = hoveredSourceId ?? focusedSourceId;
    const source = topologyPlan.sources.find(
      (candidate) => candidate.sourceId === activeSourceId,
    );
    if (mode === "reader" || source === undefined) {
      sourceConnector.visible = false;
      return;
    }
    sourceConnectorStart.copy(source.position);
    const sourceInternalKey = sourceInternalKeyById.get(source.sourceId);
    if (sourceInternalKey !== undefined) {
      conversation.copyLivePosition(sourceInternalKey, sourceConnectorStart);
    }
    sourceConnectorClusterDelta.set(0, 0, 0);
    let liveMemberCount = 0;
    for (const memberKey of source.memberKeys) {
      const target = topologyPlan.positions.get(memberKey);
      if (target === undefined) continue;
      const copied = memberKey.startsWith("primary:")
        ? conversation.copyLivePosition(
          memberKey.slice("primary:".length),
          sourceConnectorMember,
        )
        : memberKey.startsWith("satellite:") && particles.copyLivePosition(
          memberKey.slice("satellite:".length),
          sourceConnectorMember,
        );
      if (!copied) continue;
      sourceConnectorMemberDelta.copy(sourceConnectorMember).sub(target);
      sourceConnectorClusterDelta.add(sourceConnectorMemberDelta);
      liveMemberCount += 1;
    }
    sourceConnectorEnd.copy(source.clusterCenter);
    if (liveMemberCount > 0) {
      sourceConnectorEnd.addScaledVector(
        sourceConnectorClusterDelta,
        1 / liveMemberCount,
      );
    }
    sourceConnectorPositions.setXYZ(
      0,
      sourceConnectorStart.x,
      sourceConnectorStart.y,
      sourceConnectorStart.z,
    );
    sourceConnectorPositions.setXYZ(
      1,
      sourceConnectorEnd.x,
      sourceConnectorEnd.y,
      sourceConnectorEnd.z,
    );
    sourceConnectorPositions.needsUpdate = true;
    sourceConnectorMaterial.opacity = hoveredSourceId === source.sourceId
      ? 1
      : 0.9;
    sourceConnector.visible = true;
  }

  function clearSourceFocus(): boolean {
    const hadSourceFocus =
      hoveredSourceId !== undefined ||
      focusedSourceId !== undefined ||
      selectedSourceId !== undefined;
    if (!hadSourceFocus) return false;
    hoveredSourceId = undefined;
    focusedSourceId = undefined;
    selectedSourceId = undefined;
    updateSourcePresentation();
    applyInteraction();
    return true;
  }

  function returnToSourceOverview(): boolean {
    clearPointerHover();
    const clearedSourceFocus = clearSourceFocus();
    conversation.clearFocus();
    invalidate();
    return clearedSourceFocus;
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

  function buildCurrentTopology(): SpatialClusterLayoutPlan {
    const sourceFootprint = conversation.measureSpatialPixelFootprint(
      SOURCE_CARD_WIDTH_PX,
      SOURCE_CARD_HEIGHT_PX,
      SOURCE_CARD_SCALE,
    );
    const relationOrderBySatellite = new Map<
      string,
      { readonly streamOrder: number; readonly rank: number }
    >();
    for (const relation of projection.relations ?? []) {
      const candidate = {
        streamOrder: relation.streamOrder ?? Number.MAX_SAFE_INTEGER,
        rank: relation.rank ?? Number.MAX_SAFE_INTEGER,
      };
      const current = relationOrderBySatellite.get(relation.satelliteId);
      if (
        current === undefined ||
        candidate.streamOrder < current.streamOrder ||
        (candidate.streamOrder === current.streamOrder &&
          candidate.rank < current.rank)
      ) {
        relationOrderBySatellite.set(relation.satelliteId, candidate);
      }
    }
    const connectedSatelliteIds = new Set(
      [...relationOrderBySatellite.keys()].filter((satelliteId) =>
        renderedSatelliteIds.has(satelliteId)
      ),
    );
    return buildSpatialClusterLayout(
      [
        ...projection.primary.map((item, index) => {
          const footprint = conversation.measureSpatialFootprint({
            ...item,
            spatialScale: PRIMARY_BRANE_SCALE,
          });
          return {
            key: `primary:${item.id}`,
            id: item.id,
            kind: "primary" as const,
            sourceId: item.sourceId ?? "conversation:current",
            sourceTitle: item.sourceTitle ?? "Current conversation",
            sourceKind: item.sourceKind ?? "conversation",
            streamOrder: 0,
            rank: index + 1,
            footprintWidth: footprint.width,
            footprintHeight: footprint.height,
          };
        }),
        ...(projection.satellites ?? [])
          .filter((item) => connectedSatelliteIds.has(item.id))
          .map((item) => {
            const order = relationOrderBySatellite.get(item.id);
            return {
              key: `satellite:${item.id}`,
              id: item.id,
              kind: "satellite" as const,
              sourceId: item.sourceId ?? (
                item.sessionId === undefined
                  ? "source:related"
                  : `conversation:${item.sessionId}`
              ),
              sourceTitle: item.sourceTitle ?? (
                item.sessionId === undefined
                  ? "Related source"
                  : `Conversation ${compactSourceIdentity(item.sessionId)}`
              ),
              sourceKind: item.sourceKind ?? (
                item.sessionId === undefined ? "source" : "conversation"
              ),
              streamOrder: order?.streamOrder,
              rank: order?.rank,
            };
          }),
      ],
      mode === "sphere" ? "sphere" : "helix",
      {
        sourceFootprintWidth: sourceFootprint.width,
        sourceFootprintHeight: sourceFootprint.height,
      },
    );
  }

  function reconcileSourceCards(
    sources: readonly SpatialSourcePlacement[],
  ): readonly SpatialConversationItem[] {
    const retainedSourceIds = new Set(sources.map((source) => source.sourceId));
    for (const sourceId of sourceCardById.keys()) {
      if (retainedSourceIds.has(sourceId)) continue;
      sourceCardById.delete(sourceId);
      sourceInternalKeyById.delete(sourceId);
    }
    sourceIdByInternalKey.clear();
    const items: SpatialConversationItem[] = sources.map((source) => {
      let card = sourceCardById.get(source.sourceId);
      if (card === undefined) {
        card = createSourceCard();
        sourceCardById.set(source.sourceId, card);
      }
      updateSourceCard(
        card,
        source,
        sourceCardPresentation(source, projection),
      );
      let internalKey = sourceInternalKeyById.get(source.sourceId);
      if (internalKey === undefined) {
        internalKey = Symbol("spatial-source");
        sourceInternalKeyById.set(source.sourceId, internalKey);
      }
      const itemId = sourceItemIdentity(source.sourceId);
      sourceIdByInternalKey.set(internalKey, source.sourceId);
      return {
        id: itemId,
        internalKey,
        role: "neutral",
        element: card,
        cardElement: card,
        semanticAnchor: false,
        doubleSidedDepth: true,
        spatialScale: SOURCE_CARD_SCALE,
      };
    });
    return items;
  }

  function applySpatialLayout(
    plan: SpatialClusterLayoutPlan = buildCurrentTopology(),
  ): void {
    topologyPlan = plan;
    const retainedSourceIds = new Set(
      plan.sources.map((source) => source.sourceId),
    );
    if (
      hoveredSourceId !== undefined &&
      !retainedSourceIds.has(hoveredSourceId)
    ) {
      hoveredSourceId = undefined;
    }
    if (
      focusedSourceId !== undefined &&
      !retainedSourceIds.has(focusedSourceId)
    ) {
      focusedSourceId = undefined;
    }
    if (
      selectedSourceId !== undefined &&
      !retainedSourceIds.has(selectedSourceId)
    ) {
      selectedSourceId = undefined;
    }
    const satellitePositions = new Map<string, THREE.Vector3>();
    const conversationPositions = new Map<string | symbol, THREE.Vector3>();
    const outwardNormals = new Map<string | symbol, THREE.Vector3>();
    for (const item of projection.primary) {
      const position = plan.positions.get(`primary:${item.id}`);
      if (position !== undefined) {
        conversationPositions.set(item.id, position);
      }
    }
    for (const item of projection.satellites ?? []) {
      const position = plan.positions.get(`satellite:${item.id}`);
      if (position !== undefined) satellitePositions.set(item.id, position);
    }
    for (const source of plan.sources) {
      const internalKey = sourceInternalKeyById.get(source.sourceId);
      if (internalKey === undefined) continue;
      conversationPositions.set(internalKey, source.position);
      outwardNormals.set(internalKey, source.normal);
    }
    conversation.setSpatialLayout(
      conversationPositions,
      plan.fitPoints,
      outwardNormals,
    );
    particles.setSpatialLayout(satellitePositions);
    updateSourcePresentation();
  }

  function applyInteraction(): void {
    const activeSourceId = hoveredSourceId ?? focusedSourceId ?? selectedSourceId;
    const activeSource = topologyPlan.sources.find(
      (source) => source.sourceId === activeSourceId,
    );
    if (activeSource !== undefined) {
      const emphasizedPrimaryIds = new Set<string>();
      const emphasizedSatelliteIds = new Set<string>();
      for (const key of activeSource.memberKeys) {
        if (key.startsWith("primary:")) {
          emphasizedPrimaryIds.add(key.slice("primary:".length));
        } else if (key.startsWith("satellite:")) {
          emphasizedSatelliteIds.add(key.slice("satellite:".length));
        }
      }
      conversation.setInteraction({
        hoveredPrimaryId: interaction.hoveredPrimaryId,
        focusActive: true,
        emphasizedPrimaryIds,
      });
      particles.setInteraction({
        hoveredSatelliteId: interaction.hoveredSatelliteId,
        sourceFocusActive: true,
        emphasizedSatelliteIds,
      });
      return;
    }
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
    updateSourceConnector();
    renderer.render(scene, camera);
    const hoverChanged = pointerProbe === undefined
      ? false
      : reconcilePointerHover(pointerProbe.clientX, pointerProbe.clientY);
    drawing = false;

    if (
      hoverChanged ||
      (!immediate && (conversationMoving || particlesMoving || anchorsDirty))
    ) {
      invalidate();
    } else if (!conversationMoving && !particlesMoving) {
      lastFrameTime = undefined;
    }
  }

  function syncProjection(next: SpatialRendererProjection): void {
    if (disposed) return;
    const hadSourceCameraFocus =
      focusedSourceId !== undefined || selectedSourceId !== undefined;
    projection = normalizeProjection(next);
    const semanticStatus = particles.sync(
      projection.satellites ?? [],
      projection.relations ?? [],
    );
    renderedSatelliteIds = new Set(semanticStatus.renderedSatelliteIds);
    const plan = buildCurrentTopology();
    const primary: readonly SpatialConversationItem[] = projection.primary.map(
      (item) => ({
        ...item,
        spatialScale: PRIMARY_BRANE_SCALE,
      }),
    );
    const sourceItems = reconcileSourceCards(plan.sources);
    conversation.sync(
      [...primary, ...sourceItems],
      coordinates.createSeeds(primary, projection.readerRoot),
    );
    callbacks.onSemanticProjectionStatus?.(semanticStatus);
    applySpatialLayout(plan);
    applyInteraction();
    const focusedSource = plan.sources.find(
      ({ sourceId }) => sourceId === (focusedSourceId ?? selectedSourceId),
    );
    if (focusedSource !== undefined) {
      conversation.focusPoints(focusedSource.focusPoints, focusedSource.normal);
    } else if (hadSourceCameraFocus) {
      conversation.clearFocus();
    }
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
    pointerProbe = undefined;
    clearPointerHover();
    clearSourceFocus();
    mode = nextMode;
    conversation.setMode(nextMode);
    particles.setMode(nextMode);
    applySpatialLayout();
    applyInteraction();
    updateSourcePresentation();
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
    if (mode !== "reader") {
      const plan = buildCurrentTopology();
      applySpatialLayout(plan);
      const focusedSource = plan.sources.find(
        ({ sourceId }) => sourceId === (focusedSourceId ?? selectedSourceId),
      );
      if (focusedSource !== undefined) {
        conversation.focusPoints(
          focusedSource.focusPoints,
          focusedSource.normal,
        );
      }
    }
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

  function pickConversation(
    clientX: number,
    clientY: number,
  ): SpatialPrimaryDepthPick | undefined {
    if (mode === "reader") return undefined;
    return primaryDepth.pick(clientX, clientY, camera, canvas);
  }

  function pickSourceShell(clientX: number, clientY: number): boolean {
    if (
      mode !== "sphere" ||
      selectedSourceId === undefined ||
      topologyPlan.sourceShell.radius <= 0
    ) return false;
    const rect = canvas.getBoundingClientRect();
    if (rect.width <= 0 || rect.height <= 0) return false;
    sourceShellPointer.set(
      (clientX - rect.left) / rect.width * 2 - 1,
      -((clientY - rect.top) / rect.height * 2 - 1),
    );
    camera.updateWorldMatrix(true, false);
    sourceShellRaycaster.setFromCamera(sourceShellPointer, camera);
    sourceShellSphere.center.copy(topologyPlan.sourceShell.center);
    sourceShellSphere.radius = topologyPlan.sourceShell.radius;
    return sourceShellRaycaster.ray.intersectsSphere(sourceShellSphere);
  }

  function reconcilePointerHover(clientX: number, clientY: number): boolean {
    const nextSatellite = pick(clientX, clientY);
    if (nextSatellite !== undefined) {
      const conversationChanged = updatePointerConversationPick(undefined);
      container.dataset.spatialPointerTarget = "satellite";
      if (
        nextSatellite.satelliteId === hoveredSatelliteId &&
        nextSatellite.satelliteId === interaction.hoveredSatelliteId
      ) return conversationChanged;
      hoveredSatelliteId = nextSatellite.satelliteId;
      callbacks.onSatelliteHover?.(nextSatellite.satelliteId);
      return true;
    }
    delete container.dataset.spatialPointerTarget;
    let changed = false;
    if (hoveredSatelliteId !== undefined) {
      hoveredSatelliteId = undefined;
      callbacks.onSatelliteHover?.(undefined);
      changed = true;
    }
    return updatePointerConversationPick(
      pickConversation(clientX, clientY),
    ) || changed;
  }

  function movedPastSourceShellClickSlop(
    origin: { readonly clientX: number; readonly clientY: number },
    clientX: number,
    clientY: number,
  ): boolean {
    return Math.hypot(
      clientX - origin.clientX,
      clientY - origin.clientY,
    ) > SOURCE_SHELL_CLICK_SLOP_PX;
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
    pointerProbe = undefined;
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
      () => sourceConnector.removeFromParent(),
      () => sourceConnectorGeometry.dispose(),
      () => sourceConnectorMaterial.dispose(),
      () => topologyGuideGroup.removeFromParent(),
      () => sourceGlobeGeometry.dispose(),
      () => sourceGlobeSurfaceMaterial.dispose(),
      () => sourceGlobeWireGeometry.dispose(),
      () => sourceGlobeWireMaterial.dispose(),
      () => clusterGuideGeometry.dispose(),
      () => clusterGuideMaterial.dispose(),
      () => clusterGuideActiveMaterial.dispose(),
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
    delete container.dataset.spatialPointerTarget;
    canvas.remove();
    cssHost.remove();
    if (cleanupFailed) throw cleanupError;
  }

  container.addEventListener(
    "pointerdown",
    (event) => {
      sourceShellPointerDown = undefined;
      if (mode === "reader") return;
      const eventTarget = event.target instanceof Element ? event.target : undefined;
      const overlay = eventTarget?.closest(
        ".spatial-toolbar, .spatial-alternative",
      );
      if (overlay !== null && overlay !== undefined) return;
      // A semantic particle in front owns the interaction. Its picker already
      // rejects hits hidden behind these same exact card-depth planes. Keep
      // OrbitControls from converting the press into a scene rotation.
      if (pick(event.clientX, event.clientY) !== undefined) {
        event.preventDefault();
        event.stopImmediatePropagation();
        return;
      }
      const nativeCard = eventTarget?.closest(".spatial-card");
      if (nativeCard !== null && nativeCard !== undefined) return;
      const interactiveTarget = eventTarget?.closest(READER_INTERACTIVE_SELECTOR);
      if (interactiveTarget !== null && interactiveTarget !== undefined) return;
      if (pickConversation(event.clientX, event.clientY) === undefined) {
        if (pickSourceShell(event.clientX, event.clientY)) {
          // Do not suppress this press: OrbitControls must still be able to
          // turn the sphere. The matching click is accepted only if the
          // pointer stays within the bounded movement threshold.
          sourceShellPointerDown = {
            clientX: event.clientX,
            clientY: event.clientY,
          };
        }
        return;
      }
      // CSS3D card hit testing is renderer-owned; prevent OrbitControls from
      // treating a press on the projected card as the start of a scene drag.
      event.preventDefault();
      event.stopImmediatePropagation();
    },
    { capture: true, signal: abort.signal },
  );
  container.addEventListener(
    "pointermove",
    (event) => {
      if (
        sourceShellPointerDown !== undefined &&
        movedPastSourceShellClickSlop(
          sourceShellPointerDown,
          event.clientX,
          event.clientY,
        )
      ) sourceShellPointerDown = undefined;
      const eventTarget = event.target instanceof Element ? event.target : undefined;
      const overlay = eventTarget?.closest(
        ".spatial-toolbar, .spatial-alternative",
      );
      if (overlay !== null && overlay !== undefined) {
        pointerProbe = undefined;
        clearPointerHover();
        return;
      }
      pointerProbe = {
        clientX: event.clientX,
        clientY: event.clientY,
      };
      reconcilePointerHover(event.clientX, event.clientY);
    },
    { signal: abort.signal },
  );
  container.addEventListener(
    "pointerleave",
    () => {
      sourceShellPointerDown = undefined;
      pointerProbe = undefined;
      clearPointerHover();
    },
    { signal: abort.signal },
  );
  container.addEventListener(
    "pointercancel",
    () => {
      sourceShellPointerDown = undefined;
      pointerProbe = undefined;
      clearPointerHover();
    },
    { signal: abort.signal },
  );
  container.addEventListener(
    "click",
    (event) => {
      const sourceShellPress = sourceShellPointerDown;
      sourceShellPointerDown = undefined;
      if (event.detail === 0) return;
      const eventTarget = event.target instanceof Element ? event.target : undefined;
      const overlay = eventTarget?.closest(
        ".spatial-toolbar, .spatial-alternative",
      );
      if (overlay !== null && overlay !== undefined) return;
      const selected = pick(event.clientX, event.clientY);
      if (selected !== undefined) {
        event.preventDefault();
        event.stopPropagation();
        if (selectedSourceId !== undefined) {
          selectedSourceId = undefined;
          updateSourcePresentation();
          applyInteraction();
        }
        callbacks.onSatelliteSelect?.(selected);
        return;
      }
      const nativeCard = eventTarget?.closest(".spatial-card");
      if (nativeCard !== null && nativeCard !== undefined) return;
      const interactiveTarget = eventTarget?.closest(READER_INTERACTIVE_SELECTOR);
      if (interactiveTarget !== null && interactiveTarget !== undefined) return;
      const selectedConversation = pickConversation(
        event.clientX,
        event.clientY,
      );
      if (selectedConversation !== undefined) {
        event.preventDefault();
        event.stopPropagation();
        handleConversationSelect(
          selectedConversation.itemId,
          selectedConversation.internalKey,
        );
        return;
      }
      if (
        sourceShellPress === undefined ||
        movedPastSourceShellClickSlop(
          sourceShellPress,
          event.clientX,
          event.clientY,
        ) ||
        !pickSourceShell(event.clientX, event.clientY)
      ) return;
      event.preventDefault();
      event.stopPropagation();
      returnToSourceOverview();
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
      clearSourceFocus();
      if (conversation.hasPrimary(objectId)) return conversation.focus(objectId);
      const focus = particles.focusPosition(objectId);
      return focus === undefined ? false : conversation.focusPoint(focus);
    },
    clearFocus() {
      return returnToSourceOverview();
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

function sourceItemIdentity(sourceId: string): string {
  return `${SOURCE_ITEM_PREFIX}${sourceId}`;
}

function compactSourceIdentity(value: string): string {
  return value.length <= 10 ? value : `${value.slice(0, 8)}\u2026`;
}

function createSourceCard(): HTMLButtonElement {
  const card = document.createElement("button");
  card.type = "button";
  card.className = "spatial-card spatial-source-card";
  card.setAttribute("aria-pressed", "false");
  card.dataset.spatialFace = "front";
  card.append(sourceCardFace("front"), sourceCardFace("back"));
  return card;
}

function updateSourceCard(
  card: HTMLButtonElement,
  source: SpatialSourcePlacement,
  presentation: SpatialSourceCardPresentation,
): void {
  const count = `${source.count} ${source.count === 1 ? "brane" : "branes"}`;
  for (const part of card.querySelectorAll<HTMLElement>(
    ".spatial-source-card__kind",
  )) part.textContent = presentation.kind;
  for (const part of card.querySelectorAll<HTMLElement>(
    ".spatial-source-card__title",
  )) part.textContent = presentation.title;
  for (const part of card.querySelectorAll<HTMLElement>(
    ".spatial-source-card__summary",
  )) part.textContent = presentation.summary;
  for (const previews of card.querySelectorAll<HTMLElement>(
    ".spatial-source-card__media",
  )) renderSourceCardPreviews(previews, presentation.previews);
  card.dataset.spatialHasMedia = String(presentation.previews.length > 0);
  const previewLabel = sourceCardPreviewLabel(presentation.previews);
  const summaryLabel = presentation.summary === ""
    ? ""
    : `. ${presentation.summary}`;
  card.setAttribute(
    "aria-label",
    `Focus ${presentation.kind}: ${presentation.title}${summaryLabel}. ` +
      `${count}${previewLabel}.`,
  );
}

function sourceCardPreviewLabel(
  previews: readonly SpatialSourceCardPreview[],
): string {
  if (previews.length === 0) return "";
  const announced = previews.slice(0, 3).map((preview) => {
    const compact = preview.displayName.replace(/\s+/g, " ").trim();
    return compact.length <= 48 ? compact : `${compact.slice(0, 47)}…`;
  });
  const remainder = previews.length - announced.length;
  return ` and ${previews.length} ${
    previews.length === 1 ? "file preview" : "file previews"
  }: ${announced.join(", ")}${remainder > 0 ? `, and ${remainder} more` : ""}`;
}

function sourceCardFace(side: "front" | "back"): HTMLSpanElement {
  const face = document.createElement("span");
  face.className = `spatial-source-card__face spatial-source-card__face--${side}`;
  face.setAttribute("aria-hidden", "true");
  face.append(
    sourceCardPart("span", "spatial-source-card__kind"),
    sourceCardPart("strong", "spatial-source-card__title"),
    sourceCardPart("span", "spatial-source-card__summary"),
    sourceCardPart("span", "spatial-source-card__media"),
  );
  return face;
}

function sourceCardPresentation(
  source: SpatialSourcePlacement,
  projection: SpatialRendererProjection,
): SpatialSourceCardPresentation {
  const memberByKey = new Map<string, SpatialSourceCardMember>([
    ...projection.primary.map((item) => [
      `primary:${item.id}`,
      { summary: item.summary, media: item.media, files: item.files },
    ] as const),
    ...(projection.satellites ?? []).map((item) => [
      `satellite:${item.id}`,
      { summary: item.summary, media: item.media, files: item.files },
    ] as const),
  ]);
  const members = source.memberKeys.flatMap((key) => {
    const member = memberByKey.get(key);
    return member === undefined ? [] : [member];
  });
  return {
    kind: source.kind === "conversation"
      ? "Conversation"
      : source.kind === "module"
        ? "Module"
        : "Source",
    title: source.title,
    summary: sourceCardSummary(members),
    previews: sourceCardPreviews(members),
  };
}

function sourceCardSummary(
  members: readonly SpatialSourceCardMember[],
): string {
  const seen = new Set<string>();
  const candidates = members.flatMap((member, index) => {
    const summary = member.summary.replace(/\s+/g, " ").trim();
    const identity = summary.toLowerCase();
    if (summary === "" || seen.has(identity)) return [];
    seen.add(identity);
    return [{ summary, index }];
  }).sort((left, right) =>
    right.summary.length - left.summary.length || left.index - right.index
  );
  let result = "";
  for (const candidate of candidates.slice(0, 2)) {
    const next = result === ""
      ? candidate.summary
      : `${result} · ${candidate.summary}`;
    if (next.length > MAX_SOURCE_CARD_SUMMARY_CHARACTERS) {
      if (result !== "") break;
      return `${candidate.summary.slice(
        0,
        MAX_SOURCE_CARD_SUMMARY_CHARACTERS - 1,
      ).trimEnd()}…`;
    }
    result = next;
  }
  return result;
}

function sourceCardPreviews(
  members: readonly SpatialSourceCardMember[],
): readonly SpatialSourceCardPreview[] {
  const seen = new Set<string>();
  const previews: SpatialSourceCardPreview[] = [];
  // Use every already-resolved image first so a source with mixed artifacts
  // retains its visual identity, then fill remaining cells with file tiles.
  for (const member of members) {
    for (const preview of member.media ?? []) {
      if (seen.has(preview.identity)) continue;
      seen.add(preview.identity);
      previews.push({ ...preview, kind: "image" });
      if (previews.length === MAX_SOURCE_CARD_PREVIEWS) return previews;
    }
  }
  for (const member of members) {
    for (const file of member.files ?? []) {
      if (seen.has(file.identity)) continue;
      seen.add(file.identity);
      previews.push({ ...file, kind: "file" });
      if (previews.length === MAX_SOURCE_CARD_PREVIEWS) return previews;
    }
  }
  return previews;
}

function renderSourceCardPreviews(
  container: HTMLElement,
  previews: readonly SpatialSourceCardPreview[],
): void {
  container.replaceChildren(...previews.map((preview) => {
    if (preview.kind === "image") {
      const image = document.createElement("img");
      image.className = "spatial-source-card__thumbnail";
      image.src = preview.url;
      image.alt = "";
      image.draggable = false;
      image.setAttribute("aria-hidden", "true");
      return image;
    }
    const file = document.createElement("span");
    file.className = "spatial-source-card__file";
    file.setAttribute("aria-hidden", "true");
    file.textContent = spatialFileTypeLabel(
      preview.displayName,
      preview.mediaType,
    );
    return file;
  }));
}

function spatialFileTypeLabel(displayName: string, mediaType: string): string {
  const extension = displayName.match(/\.([a-z0-9]{1,8})$/i)?.[1];
  if (extension !== undefined) return extension.toUpperCase();
  const subtype = mediaType.split("/").at(1)?.split(/[;+]/, 1)[0]?.trim();
  return subtype === undefined || subtype === ""
    ? "FILE"
    : subtype.slice(0, 8).toUpperCase();
}

function sourceCardPart<K extends keyof HTMLElementTagNameMap>(
  tag: K,
  className: string,
): HTMLElementTagNameMap[K] {
  const part = document.createElement(tag);
  part.className = className;
  return part;
}

function createUnitCircleGeometry(segments: number): THREE.BufferGeometry {
  const count = Math.max(12, Math.floor(segments));
  return new THREE.BufferGeometry().setFromPoints(
    Array.from({ length: count }, (_, index) => {
      const angle = index / count * Math.PI * 2;
      return new THREE.Vector3(Math.cos(angle), Math.sin(angle), 0);
    }),
  );
}
