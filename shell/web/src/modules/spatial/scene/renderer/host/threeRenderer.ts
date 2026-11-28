import * as THREE from "three";
import { DomAnchorProvider } from "../../geometry/domAnchorProvider";
import type { SemanticScreenRect } from "../../semantics/readerSemanticLayout";
import {
  resolveSemanticRelationFocus,
} from "../../semantics/semanticRelations";
import {
  SemanticParticleField,
} from "../../semantics/semanticParticleField";
import {
  SpatialConversation,
} from "../../conversation/spatialConversation";
import {
  type SpatialConversationItem,
} from "../../conversation/contracts";
import { SpatialNavigationFrames } from "../../conversation/navigationFrames";
import type { SpatialClusterLayoutPlan } from "../../geometry/spatialClusterLayout";
import { PrimaryCardDepthField, type SpatialPrimaryDepthPick } from "../../geometry/primaryCardDepthField";
import { resolveSpatialPalette } from "../../geometry/spatialPalette";
import type {
  SpatialRendererCallbacks,
  SpatialRendererProjection,
  SpatialRendererInstrument,
  SpatialRendererInteraction,
  SpatialRendererMode,
  SpatialRendererPick,
  ThreeSpatialRenderer,
} from "./contracts";
import { createRenderer } from "./backend";
import { createScenePost } from "../optics/scenePost";
import { trackSpatialPointerGesture } from "../input/pointerGesture";
import type { SpatialHudTarget } from "../callouts/hudCallout";
import { SpatialPointerInput } from "../input/pointerInput";
import { instrumentFontReady } from "../callouts/telemetryTexture";
import { FrameScheduler } from "../loop/frameScheduler";
import { retainedSourceId, spatialLayoutMaps } from "../topology/spatialLayout";
import { emphasizedSourceMembers, sourceForMember } from "../topology/sourceMembership";
import { calloutViewport } from "./viewport";
import { normalizeRendererProjection } from "./projection";
import { readerExclusions } from "./readerExclusions";
import { ReadoutPublisher } from "../optics/readout";
import {
  MAX_FOCUS_REGIONS,
  SceneFocusTracker,
  focusCandidatesFor,
  relatedFocusTargets,
  type SceneFocusSources,
  type SceneFocusTarget,
} from "../optics/sceneFocus";
import { sceneFogFor, sceneLensFor } from "../layers/sceneGeometry";
import { SceneLayers } from "../layers/sceneLayers";
import { SpatialLayoutHistory, SpatialSourceCards, buildCurrentTopology, PRIMARY_BRANE_SCALE } from "../topology/sourceCards";

const CAMERA_FOV = 48;
// CSS3D cards are not GPU-frustum clipped, while semantic meshes and lines are.
// This range covers the bounded source/brane topology without splitting those
// two projections at the former 120-unit plane.
const CAMERA_FAR = 1_600;
const MAX_PIXEL_RATIO = 2;
const MAX_FRAME_DELTA_SECONDS = 0.05;

/**
 * Mounts one spatial renderer with a single PerspectiveCamera shared by the
 * GPU semantic field, CSS3D message cards, and OrbitControls.
 */
export async function mountThreeSpatialRenderer(
  container: HTMLElement,
  callbacks: SpatialRendererCallbacks = {},
): Promise<ThreeSpatialRenderer | undefined> {
  // The instrument face should be there for the first plates; a slow load
  // is not worth holding the scene for.
  const fontWait = instrumentFontReady();
  if (fontWait !== undefined) await fontWait;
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
  scene.name = "spatial-scene";
  // Conditional HUD furniture is composited after the optics, so it stays
  // crisp whatever the focus does to the scene behind it.
  const overlay = new THREE.Scene();
  overlay.name = "spatial-overlay";
  // Far light fades toward the skin's backdrop; the reader overlay stays clear.
  const fog = new THREE.FogExp2(0x000000, 0);
  const camera = new THREE.PerspectiveCamera(CAMERA_FOV, 1, 0.1, CAMERA_FAR);
  camera.position.set(0, 0, 4);
  camera.lookAt(0, 0, -9);
  camera.updateMatrixWorld();
  const post = await createScenePost(renderer, backend, scene, overlay, camera);
  // The optics are an enhancement: if the pipeline ever fails, the scene
  // keeps rendering directly rather than freezing on a dead frame.
  let activePost = post;
  // Active routes are navigation cues. Keep their whole length as sharp as
  // their endpoints, including when a failed optics pipeline falls back to the world pass.
  const routeLayer = new THREE.Group();
  routeLayer.name = "spatial-active-routes";
  (activePost ? overlay : scene).add(routeLayer);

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
  let resting = false;
  let lastFrameTime: number | undefined;
  let preserveReaderEntryFrame = false;
  let anchorsDirty = true;
  let projection: SpatialRendererProjection = {
    readerRoot: container,
    composerRoot: container,
    primary: [],
  };
  let interaction: SpatialRendererInteraction = {};
  let instrument: SpatialRendererInstrument | undefined;
  let mode: SpatialRendererMode = "reader";
  let hoveredSourceId: string | undefined;
  let focusedSourceId: string | undefined;
  let selectedSourceId: string | undefined;
  let returningKeyboardFocus = false;
  let topologyPlan: SpatialClusterLayoutPlan = {
    positions: new Map(),
    fitPoints: [],
    sourceShell: { center: new THREE.Vector3(), radius: 0 },
    sources: [],
  };
  let renderedSatelliteIds = new Set<string>();
  const layoutHistory = new SpatialLayoutHistory();
  let visibleCounts = { messages: 0, sources: { conversation: 0, module: 0, source: 0 } };
  const readout = new ReadoutPublisher();
  const sourceCards = new SpatialSourceCards();
  const sourceShellRaycaster = new THREE.Raycaster();
  const sourceShellPointer = new THREE.Vector2();
  const sourceShellSphere = new THREE.Sphere();
  const reducedMotion = window.matchMedia?.("(prefers-reduced-motion: reduce)");
  const abort = new AbortController();
  const rejectPointerClick = trackSpatialPointerGesture(container, () => mode !== "reader", abort.signal);
  const layers = new SceneLayers(scene, overlay, routeLayer);
  const focusTracker = new SceneFocusTracker();
  // Live card positions and measured footprints for the data-bearing layers.
  const positionSources = {
    primaryPosition: (primaryId: string, target: THREE.Vector3): boolean =>
      conversation.copyLivePosition(primaryId, target),
    providerPosition: (
      providerId: string,
      modelId: string,
      target: THREE.Vector3,
    ): boolean => layers.providerBodies.positionOf(providerId, modelId, target),
    primaryFootprint: (
      primaryId: string,
    ): { readonly width: number; readonly height: number } | undefined => {
      const item = projection.primary.find((candidate) => candidate.id === primaryId);
      return item === undefined
        ? undefined
        : conversation.measureSpatialFootprint({ ...item, spatialScale: PRIMARY_BRANE_SCALE });
    },
    satellitePosition: (satelliteId: string, target: THREE.Vector3): boolean =>
      particles.copyLivePosition(satelliteId, target),
    sourcePosition: (sourceId: string, target: THREE.Vector3): boolean => {
      const key = sourceCards.internalKeyFor(sourceId);
      return key !== undefined && conversation.copyLivePosition(key, target);
    },
    satelliteFootprint: (
      satelliteId: string,
    ): { readonly width: number; readonly height: number } | undefined =>
      particles.liveFootprint(satelliteId),
  };
  const focusSources: SceneFocusSources = {
    position: (target, out) => target.kind === "satellite"
      ? particles.copyLivePosition(target.id, out)
      : conversation.copyLivePosition(target.id, out),
    footprint: (target) => target.kind === "satellite"
      ? particles.liveFootprint(target.id)
      : positionSources.primaryFootprint(target.id),
  };

  // The scene draws on demand, heartbeats for ambient motion while someone
  // is there, and rests after long silence; the idle orbit rests with it.
  const scheduler = new FrameScheduler({
    container,
    canvas,
    reducedMotion,
    signal: abort.signal,
    isReader: () => mode === "reader",
    ambientAllowed: () => !disposed && !accelerationLost && mode !== "reader",
    draw: (time, immediate) => draw(time, immediate),
    onRest: (next) => {
      resting = next;
      syncIdleOrbit();
    },
  });
  const invalidate = (): void => scheduler.invalidate();

  const drawReaderImmediately = (): void => {
    if (disposed || mode !== "reader") return;
    scheduler.drawNow();
  };

  /** The orbit idles only for a present viewer with no source framed and no view in hand. */
  function syncIdleOrbit(): void {
    conversation.setIdleOrbitSuppressed(
      resting ||
        navigation.inspecting ||
        focusedSourceId !== undefined ||
        selectedSourceId !== undefined ||
        instrument !== undefined,
    );
  }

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
  const navigation = new SpatialNavigationFrames(conversation);
  const particles = new SemanticParticleField(
    scene,
    camera,
    canvas,
    coordinates,
    routeLayer,
  );
  // The accessible DOM semantic layer is the canonical ordinary-reader
  // projection. GPU semantic meshes remain available in full spatial mode.
  particles.setReaderProjectionEnabled(false);
  const primaryDepth = new PrimaryCardDepthField(scene);
  // Registered after the gesture tracker and OrbitControls, before any frame.
  function selectSatellite(selected: SpatialRendererPick): void {
    callbacks.onSatelliteSelect?.(selected);
  }
  const calloutPointer = new THREE.Vector2();
  const pointer = new SpatialPointerInput({
    container,
    signal: abort.signal,
    isReader: () => mode === "reader",
    pickSatellite: pick,
    pickConversation,
    pickSourceShell,
    rejectClick: rejectPointerClick,
    hoveredSatellite: () => interaction.hoveredSatelliteId,
    onSatelliteHover: (satelliteId) => callbacks.onSatelliteHover?.(satelliteId),
    onSatelliteSelect: selectSatellite,
    onConversationHover: handleConversationHover,
    onConversationSelect: handleConversationSelect,
    pickCallout: (clientX, clientY) => {
      if (mode === "reader") return undefined;
      const ndc = pointerNdc(clientX, clientY, calloutPointer);
      return ndc === undefined ? undefined : layers.callouts.pick(ndc, camera);
    },
    calloutsVisible: () => layers.callouts.visible(),
    onCalloutHover: (index) => {
      layers.callouts.setHovered(index);
      invalidate();
    },
    // A plate stands for its brane: picking it is picking the brane.
    onCalloutSelect: (picked) => {
      if ("page" in picked) {
        layers.callouts.nextPage();
        invalidate();
      } else if (picked.target.kind === "primary") handleConversationSelect(picked.target.id);
      else if (picked.anchorId !== undefined) {
        selectSatellite({ satelliteId: picked.target.id, anchorId: picked.anchorId });
      }
    },
    returnToSourceOverview: () => {
      if (navigation.inspecting) callbacks.onDismissSelection?.();
      else returnToSourceOverview();
    },
  });
  let paletteKey = "";
  const refreshSpatialPalette = (): void => {
    const palette = resolveSpatialPalette(container);
    if (palette.key === paletteKey) return;
    paletteKey = palette.key;
    particles.setPalette(palette);
    layers.setPalette(palette);
    activePost?.setLens(sceneLensFor(palette.surface));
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

  function handleConversationSelect(itemId: string, internalKey?: symbol): void {
    const sourceId = internalKey === undefined
      ? undefined
      : sourceCards.sourceIdFor(internalKey);
    if (sourceId === undefined) {
      if (internalKey !== undefined) return;
      callbacks.onPrimarySelect?.(itemId);
      return;
    }
    const source = topologyPlan.sources.find(
      (candidate) => candidate.sourceId === sourceId,
    );
    if (source === undefined) return;
    if (navigation.inspecting) callbacks.onDismissSelection?.();
    navigation.enterSource();
    selectedSourceId = sourceId;
    updateSourcePresentation();
    applyInteraction();
    conversation.focusPoints(source.focusPoints, source.normal);
    callbacks.onSourceFocus?.(sourceId);
    invalidate();
  }

  function handleConversationFocus(itemId: string, internalKey?: symbol): void {
    if (returningKeyboardFocus) return;
    const sourceId = internalKey === undefined
      ? undefined
      : sourceCards.sourceIdFor(internalKey);
    if (sourceId === undefined) {
      if (internalKey === undefined) callbacks.onPrimaryHover?.(itemId);
      return;
    }
    if (navigation.inspecting) return;
    navigation.enterSource();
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
    if (navigation.inspecting) return;
    if (selectedSource === undefined) {
      navigation.leaveSource();
    } else if (sourceId !== selectedSourceId) {
      conversation.focusPoints(
        selectedSource.focusPoints,
        selectedSource.normal,
      );
    }
  }

  function hoverRoute(next: SpatialRendererInteraction): string | undefined {
    if (hoveredSourceId !== undefined) return hoveredSourceId;
    const key = next.hoveredSatelliteId !== undefined ? `satellite:${next.hoveredSatelliteId}`
      : next.hoveredPrimaryId !== undefined ? `primary:${next.hoveredPrimaryId}` : undefined;
    return sourceForMember(topologyPlan.sources, key) ?? focusedSourceId;
  }

  function updateSourcePresentation(): void {
    syncIdleOrbit();
    const pinnedRouteId = sourceForMember(topologyPlan.sources, navigation.memberKey) ?? selectedSourceId;
    const hoverRouteId = hoverRoute(interaction);
    sourceCards.updateSelection(selectedSourceId, pinnedRouteId, hoverRouteId);
    layers.topologyGuides.setRoutes(topologyPlan.sources, hoverRouteId, pinnedRouteId);
    layers.topologyGuides.updateConnector(topologyPlan, sourceCards, conversation, particles);
  }

  function clearSourceFocus(): boolean {
    const hadSourceFocus =
      hoveredSourceId !== undefined ||
      focusedSourceId !== undefined ||
      selectedSourceId !== undefined;
    if (!hadSourceFocus) return false;
    hoveredSourceId = undefined;
    focusedSourceId = undefined;
    const published = selectedSourceId !== undefined;
    selectedSourceId = undefined;
    if (published) callbacks.onSourceFocus?.(undefined);
    updateSourcePresentation();
    applyInteraction();
    return true;
  }

  function returnToSourceOverview(): boolean {
    pointer.reset();
    if (navigation.leaveMember()) {
      updateSourcePresentation();
      applyInteraction();
      refreshSourceFrame();
      invalidate();
      return true;
    }
    const sourceControl = selectedSourceId;
    const clearedSourceFocus = clearSourceFocus();
    if (clearedSourceFocus) navigation.leaveSource();
    if (sourceControl !== undefined) {
      returningKeyboardFocus = true;
      try { sourceCards.focusControl(sourceControl); }
      finally { returningKeyboardFocus = false; }
    }
    invalidate();
    return clearedSourceFocus;
  }

  function refreshSourceFrame(pageChanged = false): void {
    if (navigation.inspecting) return;
    const source = topologyPlan.sources.find(({ sourceId }) => sourceId === (focusedSourceId ?? selectedSourceId));
    if (source !== undefined) {
      if (pageChanged) conversation.focusPoints(source.focusPoints, source.normal);
      else conversation.refreshSourceFrame(source.focusPoints, source.normal);
    }
  }

  function currentAnchors() {
    return mode === "reader"
      ? coordinates.createAnchors(projection.primary, projection.readerRoot)
      : conversation.getAnchors();
  }

  function currentReaderExclusions(): readonly SemanticScreenRect[] {
    return mode === "reader" ? readerExclusions(projection) : [];
  }

  function currentTopology(): SpatialClusterLayoutPlan {
    return buildCurrentTopology(projection, mode, renderedSatelliteIds, conversation,
      layoutHistory.previous(projection.readerRoot, mode));
  }

  function applySpatialLayout(plan: SpatialClusterLayoutPlan = currentTopology()): void {
    layoutHistory.accept(projection, mode, plan);
    topologyPlan = plan;
    hoveredSourceId = retainedSourceId(plan, hoveredSourceId);
    focusedSourceId = retainedSourceId(plan, focusedSourceId);
    if (!(projection.sourcePage?.refreshing && selectedSourceId === projection.sourcePage.sourceId)) {
      selectedSourceId = retainedSourceId(plan, selectedSourceId);
    }
    const maps = spatialLayoutMaps(plan, projection, (id) => sourceCards.internalKeyFor(id));
    // Bound providers and the read conversation's own cluster are part of the
    // home frame: egress distance and the console below the globe must be
    // visible on entry, not only after dollying out.
    layers.updateLayout(plan, mode);
    layers.topologyGuides.updateLayout(plan, mode);
    conversation.setSpatialLayout(
      maps.conversationPositions,
      [...plan.fitPoints, ...layers.fitPoints(), ...(maps.readSource?.focusPoints ?? [])],
      maps.outwardNormals,
      plan.sourceShell.radius > 0 ? plan.sourceShell.center : undefined,
    );
    particles.setSpatialLayout(maps.satellitePositions);
    updateSourcePresentation();
  }

  function applyInteraction(): void {
    const activeSourceId = !navigation.inspecting
      ? hoveredSourceId ?? focusedSourceId ?? selectedSourceId : undefined;
    const activeSource = topologyPlan.sources.find(
      (source) => source.sourceId === activeSourceId,
    );
    layers.provenance.setFocus(
      activeSource === undefined
        ? interaction.hoveredPrimaryId ?? interaction.selectedPrimaryId
        : undefined,
    );
    layers.provenance.setSatelliteFocus(
      activeSource === undefined && interaction.hoveredSatelliteId !== undefined
        ? projection.satellites?.find((satellite) => satellite.id === interaction.hoveredSatelliteId)
        : undefined,
    );
    // The bracket follows the hovered, else selected, card; the telemetry
    // plate and the related-brane callouts follow hover only, because the
    // inspector owns a selection.
    const hovered: SpatialHudTarget | undefined = interaction.hoveredSatelliteId !== undefined
      ? { kind: "satellite", id: interaction.hoveredSatelliteId }
      : interaction.hoveredPrimaryId !== undefined
        ? { kind: "primary", id: interaction.hoveredPrimaryId }
        : undefined;
    layers.hud.setFocus(
      activeSource === undefined
        ? {
          reticlePrimaryId: interaction.hoveredPrimaryId ?? interaction.selectedPrimaryId,
          plate: hovered,
        }
        : undefined,
    );
    layers.callouts.setFocus(activeSource === undefined ? hovered : undefined);
    if (activeSource !== undefined) {
      const { emphasizedPrimaryIds, emphasizedSatelliteIds } = emphasizedSourceMembers(
        topologyPlan.sources, [activeSource.sourceId, selectedSourceId, hoverRoute(interaction)],
      );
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
    const provenanceIds = layers.provenance.emphasizedPrimaryIds();
    conversation.setInteraction({
      hoveredPrimaryId: interaction.hoveredPrimaryId,
      selectedPrimaryId: interaction.selectedPrimaryId,
      focusActive: relationFocus.active || provenanceIds.size > 0,
      emphasizedPrimaryIds: new Set([...relationFocus.primaryIds, ...provenanceIds]),
    });
    particles.setInteraction({ ...interaction, instrumentSatelliteId: instrument?.satelliteId });
  }

  function frameTable(): void {
    if (disposed || mode === "reader") return;
    conversation.frameTable(reducedMotion?.matches === true);
    invalidate();
  }

  function setInstrument(next: SpatialRendererInstrument | undefined): void {
    if (disposed) return;
    instrument = next;
    layers.instrumentTether.setInstrument(next, canvas);
    applyInteraction();
    syncIdleOrbit();
    invalidate();
  }

  function publishReadout(): void {
    if (callbacks.onFrameReadout === undefined) return;
    readout.publish(
      callbacks.onFrameReadout,
      mode === "reader" ? undefined : {
        camera,
        pivot: conversation.controls.target,
        ...visibleCounts,
        related: renderedSatelliteIds.size,
        indexing: projection.indexing?.pending === true,
      },
    );
  }

  /** What stays sharp beside the focus: its relations, and a message's provenance pair. */
  function relatedFocusTargetsFor(focus: SceneFocusTarget): readonly SceneFocusTarget[] {
    const related = relatedFocusTargets(projection.relations ?? [], focus, MAX_FOCUS_REGIONS - 1);
    if (focus.kind === "primary") {
      for (const id of layers.provenance.emphasizedPrimaryIds()) {
        if (id !== focus.id) related.push({ kind: "primary", id });
      }
    }
    return related;
  }

  /** Rack focus follows the tracker; the optics and the cards apply the same islands. */
  function updateRackFocus(dt: number, immediate: boolean): boolean {
    const focus = focusTracker.track(
      camera,
      mode === "reader"
        ? []
        : focusCandidatesFor({ ...interaction, instrumentSatelliteId: instrument?.satelliteId }),
      relatedFocusTargetsFor,
      focusSources,
      dt,
      immediate,
      mode === "reader" ? undefined : interaction.selectedSatelliteId,
    );
    activePost?.setFocus(focus.regions, focus.strength);
    conversation.applyFocusBlur(focus.regions, focus.strength);
    return focus.moving;
  }

  function draw(time: number, immediate: boolean): void {
    if (disposed || scheduler.drawing) return;
    scheduler.beginFrame();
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
    const layersMoving = layers.update(
      dt,
      camera,
      animate,
      positionSources,
      canvas.clientHeight || canvas.height,
      mode !== "reader" && (interaction.hoveredPrimaryId !== undefined ||
        interaction.hoveredSatelliteId !== undefined || layers.callouts.visible())
        ? calloutViewport(container) : undefined,
    );
    const focusMoving = updateRackFocus(dt, immediate);
    layers.topologyGuides.updateConnector(topologyPlan, sourceCards, conversation, particles);
    let renderedDirectly = activePost === undefined || mode === "reader";
    if (!renderedDirectly) {
      try {
        activePost!.render();
      } catch (error) {
        console.warn("Spatial scene optics failed; rendering the scene directly.", error);
        activePost = undefined;
        scene.add(routeLayer);
        (renderer as { setRenderTarget?: (target: null) => void }).setRenderTarget?.(null);
        renderedDirectly = true;
      }
    }
    if (renderedDirectly) {
      renderer.render(scene, camera);
      // The optics composite the overlay themselves. Without them only WebGL
      // can add it as a second render: WebGPU discards its resolved
      // multisampled canvas attachment, so a load pass there loses the frame.
      if (mode !== "reader" && backend === "webgl") {
        renderer.autoClear = false;
        try {
          renderer.render(overlay, camera);
        } finally {
          renderer.autoClear = true;
        }
      }
    }
    const probe = pointer.probe;
    const hoverChanged = probe === undefined
      ? false
      : pointer.reconcile(probe.clientX, probe.clientY);
    publishReadout();
    const moving = conversationMoving || particlesMoving || layersMoving || focusMoving;
    const again = hoverChanged || (!immediate && (moving || anchorsDirty));
    if (!again && !moving) {
      // A continuing heartbeat keeps measuring real deltas; a true stop resets.
      lastFrameTime = scheduler.heartbeatAllowed() ? lastFrameTime : undefined;
    }
    scheduler.frameDone(again);
  }

  function syncProjection(next: SpatialRendererProjection): void {
    if (disposed) return;
    const previousPage = projection.sourcePage;
    const previouslySelected = selectedSourceId;
    const hadSourceCameraFocus =
      focusedSourceId !== undefined || selectedSourceId !== undefined;
    projection = normalizeRendererProjection(next);
    const keys = projection.sourcePage && new Set(projection.sourcePage.memberKeys);
    const satellites = projection.satellites ?? [];
    const semanticStatus = particles.sync(
      keys ? satellites.filter(item => keys.has(`satellite:${item.id}`)) : satellites,
      projection.relations ?? [],
      keys !== undefined,
    );
    renderedSatelliteIds = new Set(semanticStatus.renderedSatelliteIds);
    const plan = currentTopology();
    const visiblePrimary = keys ? projection.primary.filter(item => keys.has(`primary:${item.id}`)) : projection.primary;
    const sources = { conversation: 0, module: 0, source: 0 };
    for (const source of plan.sources) sources[source.kind]++;
    visibleCounts = { messages: visiblePrimary.length, sources };
    const primary: readonly SpatialConversationItem[] = visiblePrimary.map(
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
    layers.sync(projection);
    callbacks.onSemanticProjectionStatus?.(semanticStatus);
    applySpatialLayout(plan);
    applyInteraction();
    if (!projection.sourcePage?.refreshing && navigation.reconcileMember(plan, projection.refreshingSourceKinds) === "removed") {
      returnToSourceOverview();
    }
    if (hadSourceCameraFocus && focusedSourceId === undefined && selectedSourceId === undefined) {
      navigation.leaveSource();
      if (previouslySelected !== undefined) callbacks.onSourceFocus?.(undefined);
    } else if (!projection.sourcePage?.refreshing) {
      const page = projection.sourcePage;
      refreshSourceFrame(page !== undefined && (page.sourceId !== previousPage?.sourceId || page.pageIndex !== previousPage?.pageIndex));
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
    pointer.reset();
    navigation.reset();
    clearSourceFocus();
    mode = nextMode;
    scene.fog = mode === "reader" ? null : fog;
    conversation.setMode(nextMode);
    particles.setMode(nextMode);
    layers.setMode(nextMode);
    applySpatialLayout();
    applyInteraction();
    updateSourcePresentation();
    anchorsDirty = true;
    if (mode === "reader") {
      scheduler.cancelHeartbeat();
      drawReaderImmediately();
    } else {
      // Entering the scene is activity: a resting scene wakes for it.
      scheduler.noteActivity();
      invalidate();
    }
  }

  function setInteraction(next: SpatialRendererInteraction): void {
    if (disposed) return;
    const hoverChanged = next.hoveredPrimaryId !== interaction.hoveredPrimaryId ||
      next.hoveredSatelliteId !== interaction.hoveredSatelliteId;
    const moveRoute = mode !== "reader" && hoverChanged && hoverRoute(next) !== hoverRoute(interaction);
    interaction = { ...next };
    if (moveRoute) updateSourcePresentation();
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
      const plan = currentTopology();
      applySpatialLayout(plan);
      refreshSourceFrame();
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

  /** The pointer in normalized device coordinates, or undefined off a laid-out canvas. */
  function pointerNdc(clientX: number, clientY: number, out: THREE.Vector2): THREE.Vector2 | undefined {
    const rect = canvas.getBoundingClientRect();
    if (rect.width <= 0 || rect.height <= 0) return undefined;
    return out.set(
      (clientX - rect.left) / rect.width * 2 - 1,
      -((clientY - rect.top) / rect.height * 2 - 1),
    );
  }

  function pickSourceShell(clientX: number, clientY: number): boolean {
    if (
      mode !== "sphere" ||
      selectedSourceId === undefined ||
      topologyPlan.sourceShell.radius <= 0
    ) return false;
    if (pointerNdc(clientX, clientY, sourceShellPointer) === undefined) return false;
    camera.updateWorldMatrix(true, false);
    sourceShellRaycaster.setFromCamera(sourceShellPointer, camera);
    sourceShellSphere.center.copy(topologyPlan.sourceShell.center);
    sourceShellSphere.radius = topologyPlan.sourceShell.radius;
    return sourceShellRaycaster.ray.intersectsSphere(sourceShellSphere);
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
    pointer.clearProbe();
    abort.abort();
    if (backend === "webgl") {
      canvas.removeEventListener("webglcontextlost", onWebGLContextLost);
    }
    paletteObserver?.disconnect();
    scheduler.dispose();
    let cleanupFailed = false;
    let cleanupError: unknown;
    for (const cleanup of [
      () => primaryDepth.dispose(),
      () => particles.dispose(),
      () => conversation.dispose(),
      ...layers.cleanups(),
      () => routeLayer.removeFromParent(),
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
    setInstrument,
    frameTable,
    focus(objectId) {
      if (mode === "reader") return false;
      const primary = conversation.hasPrimary(objectId);
      const point = primary ? undefined : particles.focusPosition(objectId);
      if (!primary && point === undefined) return false;
      const key = `${primary ? "primary" : "satellite"}:${objectId}`;
      navigation.enterMember(key, topologyPlan.positions.get(key),
        primary ? undefined : topologyPlan.sources.find(source => source.memberKeys.includes(key))?.kind);
      updateSourcePresentation();
      applyInteraction();
      return primary ? conversation.focus(objectId) : conversation.focusPoint(point!);
    },
    clearFocus(memberOnly = false) {
      if (memberOnly && !navigation.inspecting) return false;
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
