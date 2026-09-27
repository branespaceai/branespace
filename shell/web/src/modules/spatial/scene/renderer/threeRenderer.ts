import * as THREE from "three";
import { DomAnchorProvider } from "../geometry/domAnchorProvider";
import {
  readerContentColumnExclusion,
  type SemanticScreenRect,
} from "../semantics/readerSemanticLayout";
import {
  resolveSemanticRelationFocus,
} from "../semantics/semanticRelations";
import {
  SemanticParticleField,
} from "../semantics/semanticParticleField";
import {
  SpatialConversation,
} from "../conversation/spatialConversation";
import {
  type SpatialConversationItem,
} from "../conversation/contracts";
import type { SpatialClusterLayoutPlan } from "../geometry/spatialClusterLayout";
import { PrimaryCardDepthField, type SpatialPrimaryDepthPick } from "../geometry/primaryCardDepthField";
import { resolveSpatialPalette } from "../geometry/spatialPalette";
import type {
  SpatialRendererCallbacks,
  SpatialRendererProjection,
  SpatialRendererReadout,
  SpatialRendererInteraction,
  SpatialRendererMode,
  SpatialRendererPick,
  ThreeSpatialRenderer,
} from "./contracts";
import { createRenderer } from "./backend";
import { createScenePost } from "./scenePost";
import { createSpatialChronometer } from "./chronometer";
import { sceneFogFor } from "./sceneGeometry";
import { SpatialSourceCards, buildCurrentTopology, PRIMARY_BRANE_SCALE } from "./sourceCards";
import { createSpatialTopologyGuides } from "./topologyGuides";
import { trackSpatialPointerGesture } from "./pointerGesture";
import { createSpatialProviderBodies, providerModelKey } from "./providerBodies";
import { createSpatialProvenanceThreads } from "./provenanceThreads";
import { createSpatialRunGyroscopes } from "./runGyroscope";
import { createSpatialHudCallout } from "./hudCallout";

const CAMERA_FOV = 48;
// CSS3D cards are not GPU-frustum clipped, while semantic meshes and lines are.
// This range covers the bounded source/brane topology without splitting those
// two projections at the former 120-unit plane.
const CAMERA_FAR = 1_600;
const MAX_PIXEL_RATIO = 2;
const MAX_FRAME_DELTA_SECONDS = 0.05;
// The full scene never sits dead-still: when nothing else requests a frame,
// a bounded heartbeat keeps ambient motion alive at a modest rate. It pauses
// while the document or pane is hidden and never runs under reduced motion.
const HEARTBEAT_FRAME_MS = 1000 / 30;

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
  // Far light fades toward the skin's backdrop; the reader overlay stays clear.
  const fog = new THREE.FogExp2(0x000000, 0);
  const camera = new THREE.PerspectiveCamera(CAMERA_FOV, 1, 0.1, CAMERA_FAR);
  camera.position.set(0, 0, 4);
  camera.lookAt(0, 0, -9);
  camera.updateMatrixWorld();
  const post = await createScenePost(renderer, backend, scene, camera);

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
  let heartbeat: number | undefined;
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
  let lastReadout: SpatialRendererReadout | undefined;
  const readoutOffset = new THREE.Vector3();
  const sourceCards = new SpatialSourceCards();
  const sourceShellRaycaster = new THREE.Raycaster();
  const sourceShellPointer = new THREE.Vector2();
  const sourceShellSphere = new THREE.Sphere();
  const reducedMotion = window.matchMedia?.("(prefers-reduced-motion: reduce)");
  const abort = new AbortController();
  const rejectPointerClick = trackSpatialPointerGesture(container, () => mode !== "reader", abort.signal);
  const topologyGuides = createSpatialTopologyGuides(scene);
  const providerBodies = createSpatialProviderBodies(scene);
  const provenance = createSpatialProvenanceThreads(scene);
  const gyroscopes = createSpatialRunGyroscopes(scene);
  const hud = createSpatialHudCallout(scene);
  const chronometer = createSpatialChronometer(scene);
  // Live card positions and measured footprints for the data-bearing layers.
  const positionSources = {
    primaryPosition: (primaryId: string, target: THREE.Vector3): boolean =>
      conversation.copyLivePosition(primaryId, target),
    providerPosition: (
      providerId: string,
      modelId: string,
      target: THREE.Vector3,
    ): boolean => providerBodies.positionOf(providerId, modelId, target),
    primaryFootprint: (
      primaryId: string,
    ): { readonly width: number; readonly height: number } | undefined => {
      const item = projection.primary.find((candidate) => candidate.id === primaryId);
      return item === undefined
        ? undefined
        : conversation.measureSpatialFootprint({ ...item, spatialScale: PRIMARY_BRANE_SCALE });
    },
  };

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

  const heartbeatAllowed = (): boolean =>
    !disposed &&
    !accelerationLost &&
    mode !== "reader" &&
    reducedMotion?.matches !== true &&
    document.visibilityState === "visible" &&
    canvas.getClientRects().length > 0;

  const cancelHeartbeat = (): void => {
    if (heartbeat === undefined) return;
    window.clearTimeout(heartbeat);
    heartbeat = undefined;
  };

  const scheduleHeartbeat = (): void => {
    if (heartbeat !== undefined || frame !== undefined || !heartbeatAllowed()) return;
    heartbeat = window.setTimeout(() => {
      heartbeat = undefined;
      invalidate();
    }, HEARTBEAT_FRAME_MS);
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
    topologyGuides.setPalette(palette);
    providerBodies.setPalette(palette);
    provenance.setPalette(palette);
    gyroscopes.setPalette(palette);
    hud.setPalette(palette);
    chronometer.setPalette(palette);
    const sceneFog = sceneFogFor(palette.surface);
    fog.color.copy(sceneFog.color);
    fog.density = sceneFog.density;
    invalidate();
  };
  refreshSpatialPalette();
  const themeRoot = container.closest<HTMLElement>("[data-skin]") ?? container;
  const SpatialMutationObserver = container.ownerDocument.defaultView
    ?.MutationObserver;
  const paletteObserver = SpatialMutationObserver === undefined
    ? undefined
    : new SpatialMutationObserver(refreshSpatialPalette);
  if (paletteObserver !== undefined) {
    for (const target of new Set<HTMLElement>([themeRoot, container])) {
      paletteObserver.observe(target, {
        attributeFilter: ["class", "data-skin", "data-density", "style"],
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
      : sourceCards.sourceIdFor(internalKey);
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
      : sourceCards.sourceIdFor(internalKey);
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
      : sourceCards.sourceIdFor(internalKey);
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
      : sourceCards.sourceIdFor(internalKey);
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
    sourceCards.updateSelection(selectedSourceId);
    topologyGuides.updateLayout(
      topologyPlan, mode, hoveredSourceId, focusedSourceId,
    );
    topologyGuides.updateConnector(
      topologyPlan,
      mode,
      hoveredSourceId,
      focusedSourceId,
      sourceCards,
      conversation,
      particles,
    );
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

  function applySpatialLayout(
    plan: SpatialClusterLayoutPlan = buildCurrentTopology(projection, mode, renderedSatelliteIds, conversation),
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
      const internalKey = sourceCards.internalKeyFor(source.sourceId);
      if (internalKey === undefined) continue;
      conversationPositions.set(internalKey, source.position);
      outwardNormals.set(internalKey, source.normal);
    }
    // Bound providers and the read conversation's own cluster are part of the
    // home frame: egress distance and the console below the globe must be
    // visible on entry, not only after dollying out.
    providerBodies.updateLayout(plan, mode);
    chronometer.updateLayout(plan, mode);
    const readSource = plan.sources.find((source) =>
      source.memberKeys.some((key) => key.startsWith("primary:"))
    );
    conversation.setSpatialLayout(
      conversationPositions,
      [
        ...plan.fitPoints,
        ...providerBodies.fitPoints(),
        ...(readSource?.focusPoints ?? []),
      ],
      outwardNormals,
      plan.sourceShell.radius > 0 ? plan.sourceShell.center : undefined,
    );
    particles.setSpatialLayout(satellitePositions);
    updateSourcePresentation();
  }

  function applyInteraction(): void {
    const activeSourceId = hoveredSourceId ?? focusedSourceId ?? selectedSourceId;
    const activeSource = topologyPlan.sources.find(
      (source) => source.sourceId === activeSourceId,
    );
    provenance.setFocus(
      activeSource === undefined
        ? interaction.hoveredPrimaryId ?? interaction.selectedPrimaryId
        : undefined,
    );
    hud.setFocus(
      activeSource === undefined
        ? interaction.hoveredPrimaryId ?? interaction.selectedPrimaryId
        : undefined,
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
    // A provenance focus keeps the prompt/reply pair bright beside any
    // semantic focus so the thread never points at a dimmed card.
    const provenanceIds = provenance.emphasizedPrimaryIds();
    conversation.setInteraction({
      hoveredPrimaryId: interaction.hoveredPrimaryId,
      selectedPrimaryId: interaction.selectedPrimaryId,
      focusActive: relationFocus.active || provenanceIds.size > 0,
      emphasizedPrimaryIds: new Set([...relationFocus.primaryIds, ...provenanceIds]),
    });
    particles.setInteraction(interaction);
  }

  /**
   * Publishes the instrument readout when its rounded values change. Bearing
   * is the camera's position around the orbit pivot; counts are what this
   * frame really renders, never what the projection merely offered.
   */
  function publishReadout(): void {
    const onFrameReadout = callbacks.onFrameReadout;
    if (onFrameReadout === undefined) return;
    if (mode === "reader") {
      if (lastReadout === undefined) return;
      lastReadout = undefined;
      onFrameReadout(undefined);
      return;
    }
    readoutOffset.copy(camera.position).sub(conversation.controls.target);
    const level = Math.hypot(readoutOffset.x, readoutOffset.z);
    const next: SpatialRendererReadout = {
      azimuthDegrees: Math.round(THREE.MathUtils.radToDeg(Math.atan2(readoutOffset.x, readoutOffset.z))),
      elevationDegrees: Math.round(THREE.MathUtils.radToDeg(Math.atan2(readoutOffset.y, level))),
      distance: Math.round(readoutOffset.length() * 10) / 10,
      messages: projection.primary.length,
      related: renderedSatelliteIds.size,
      sources: topologyPlan.sources.filter((source) =>
        !source.memberKeys.some((key) => key.startsWith("primary:"))
      ).length,
    };
    if (
      lastReadout !== undefined &&
      lastReadout.azimuthDegrees === next.azimuthDegrees &&
      lastReadout.elevationDegrees === next.elevationDegrees &&
      lastReadout.distance === next.distance &&
      lastReadout.messages === next.messages &&
      lastReadout.related === next.related &&
      lastReadout.sources === next.sources
    ) {
      return;
    }
    lastReadout = next;
    onFrameReadout(next);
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
    // Ambient scene motion rides on frames other motion already requested and
    // stays still under reduced motion; it never keeps the loop alive itself.
    // A live run's gyroscope is the one exception: Core says work is
    // happening, so its rings keep the loop alive until the turn settles.
    const animate = mode !== "reader" && !immediate && reducedMotion?.matches !== true;
    topologyGuides.update(dt, camera, animate);
    providerBodies.update(dt, camera, animate);
    const gyroscopesMoving = gyroscopes.update(dt, camera, animate, positionSources);
    provenance.update(camera, positionSources);
    const hudMoving = hud.update(dt, camera, positionSources);
    chronometer.update(camera);
    topologyGuides.updateConnector(
      topologyPlan,
      mode,
      hoveredSourceId,
      focusedSourceId,
      sourceCards,
      conversation,
      particles,
    );
    if (post === undefined || mode === "reader") {
      renderer.render(scene, camera);
    } else {
      post.render();
    }
    const hoverChanged = pointerProbe === undefined
      ? false
      : reconcilePointerHover(pointerProbe.clientX, pointerProbe.clientY);
    publishReadout();
    drawing = false;

    if (
      hoverChanged ||
      (!immediate &&
        (conversationMoving || particlesMoving || anchorsDirty || gyroscopesMoving || hudMoving))
    ) {
      invalidate();
    } else if (!conversationMoving && !particlesMoving && !gyroscopesMoving && !hudMoving) {
      // A continuing heartbeat keeps measuring real deltas; a true stop resets.
      lastFrameTime = heartbeatAllowed() ? lastFrameTime : undefined;
    }
    if (frame === undefined) scheduleHeartbeat();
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
    const plan = buildCurrentTopology(projection, mode, renderedSatelliteIds, conversation);
    const primary: readonly SpatialConversationItem[] = projection.primary.map(
      (item) => ({
        ...item,
        spatialScale: PRIMARY_BRANE_SCALE,
      }),
    );
    const sourceItems = sourceCards.reconcile(plan.sources, projection);
    conversation.sync(
      [...primary, ...sourceItems],
      coordinates.createSeeds(primary, projection.readerRoot),
    );
    const liveProviders = new Set<string>();
    for (const turn of projection.turns ?? []) {
      if (
        turn.state === "queued" ||
        turn.state === "running" ||
        turn.state === "cancellation_requested"
      ) {
        liveProviders.add(providerModelKey(turn.modelProviderId, turn.modelId));
      }
    }
    providerBodies.sync(projection.bodies ?? []);
    providerBodies.setActiveProviders(liveProviders);
    gyroscopes.sync(projection.turns ?? [], projection.primary);
    hud.sync(projection.turns ?? [], projection.primary);
    chronometer.sync(projection.primary, projection.turns ?? []);
    provenance.sync(projection.turns ?? [], projection.primary);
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
    scene.fog = mode === "reader" ? null : fog;
    conversation.setMode(nextMode);
    particles.setMode(nextMode);
    gyroscopes.setMode(nextMode);
    hud.setMode(nextMode);
    chronometer.setMode(nextMode);
    provenance.setMode(nextMode);
    applySpatialLayout();
    applyInteraction();
    updateSourcePresentation();
    anchorsDirty = true;
    if (mode === "reader") {
      cancelHeartbeat();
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
      const plan = buildCurrentTopology(projection, mode, renderedSatelliteIds, conversation);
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
    cancelHeartbeat();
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
      () => topologyGuides.dispose(),
      () => providerBodies.dispose(),
      () => provenance.dispose(),
      () => gyroscopes.dispose(),
      () => hud.dispose(),
      () => chronometer.dispose(),
      () => post?.dispose(),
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
      if (rejectPointerClick(event)) {
        event.preventDefault();
        event.stopImmediatePropagation();
        return;
      }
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
  document.addEventListener(
    "visibilitychange",
    () => {
      if (document.visibilityState === "visible") scheduleHeartbeat();
      else cancelHeartbeat();
    },
    { signal: abort.signal },
  );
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
    turns: (projection.turns ?? []).slice(0, 64),
    bodies: (projection.bodies ?? []).slice(0, 8),
  };
}
