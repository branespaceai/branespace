import * as THREE from "three";
import { OrbitControls } from "three/addons/controls/OrbitControls.js";
import type { SceneFocusRegion } from "../renderer/optics/sceneFocus";
import { CSS3DRenderer } from "three/addons/renderers/CSS3DRenderer.js";
import type {
  DomAnchorProvider,
  SpatialMessageAnchor,
  SpatialPrimarySeed,
} from "../geometry/domAnchorProvider";
import type { SpatialPrimaryDepthSurface } from "../geometry/primaryCardDepthField";
import { SpatialConversationCards } from "./cards";
import { CameraSpring } from "./cameraSpring";
import { CardFocusBlur } from "./focusBlur";
import { IdleOrbit } from "./idleOrbit";
import { finishTileReveal, revealCameraStart, startTileReveal, tileMayMove } from "./reveal";
import type {
  SpatialConversationCallbacks,
  SpatialConversationInteraction,
  SpatialConversationItem,
  SpatialConversationMode,
} from "./contracts";
import {
  baseCardScale,
  focusPointsFrame,
  homeFrame,
  recordFocusDistance,
  CONTROL_MIN_DISTANCE,
  CONTROL_MAX_DISTANCE,
  CONTROL_MIN_TARGET_RADIUS,
  CONTROL_MAX_TARGET_RADIUS,
  FOCUS_MIN_DISTANCE,
  FOCUS_MAX_DISTANCE,
  largestCardRadius,
  symmetricExtent,
} from "./framing";
import {
  helixTarget,
  sphereTarget,
  stepCriticalScalar,
  stepCriticalVector,
  stepDampedQuaternion,
  LAYOUT_CENTER_Z,
  cardTargetOpacity,
  cardTargetQuaternion,
  updateTangentFace,
} from "./motion";

const CARD_SPRING_FREQUENCY = 8.5;
const READER_ENTRY_CARD_SPRING_FREQUENCY = 5.8;
const CARD_ORIENTATION_FREQUENCY = 7.5;
const READER_ENTRY_ORIENTATION_FREQUENCY = 5.4;
const CAMERA_SPRING_FREQUENCY = 9.5;
const READER_ENTRY_CAMERA_SPRING_FREQUENCY = 6.2;
const CONTROL_DAMPING_FACTOR = 0.14;
const CONTROL_MIN_POLAR_ANGLE = 0.24;
const CONTROL_MAX_POLAR_ANGLE = Math.PI - CONTROL_MIN_POLAR_ANGLE;
const CONTROL_SETTLE_QUIET_FRAMES = 4;
const IDLE_ORBIT_DELAY_MS = 10_000;
/** The table view looks down at this elevation above the pivot. */
const TABLE_ELEVATION_DEGREES = 58;
const IDLE_ORBIT_SPEED = 0.5;
// The home view looks slightly down onto the topology: rings read in
// perspective and the read conversation's console sits below the globe.
const HOME_VIEW_ELEVATION = 0.18;
const OPACITY_EPSILON = 0.001;
// The entry shot: the camera starts high and far and dollies into the home
// frame while tiles bloom outward from the topology's core, one after the
// other, each with a brief flash as it materializes.

/**
 * Full-spatial CSS3D projection. It deliberately shares the exact camera used
 * by the semantic WebGL/WebGPU layer, so cards, sprites and relation edges
 * remain in one navigable coordinate system.
 */
export class SpatialConversation {
  readonly renderer = new CSS3DRenderer();
  readonly scene = new THREE.Scene();
  readonly controls: OrbitControls;

  readonly #cards: SpatialConversationCards;
  readonly #defaultCameraPosition = new THREE.Vector3();
  readonly #defaultCameraQuaternion = new THREE.Quaternion();
  readonly #defaultCameraZoom: number;
  readonly #defaultTarget = new THREE.Vector3();
  readonly #defaultViewDirection = new THREE.Vector3();
  readonly #homeCameraPosition = new THREE.Vector3();
  readonly #homeTarget = new THREE.Vector3();
  #homeCameraZoom: number;
  readonly #cameraSpring: CameraSpring;
  readonly #reducedMotion: MediaQueryList | undefined;
  readonly #lifecycle = new AbortController();
  #externalSpatialLayout = new Map<string | symbol, THREE.Vector3>();
  #externalOutwardNormals = new Map<string | symbol, THREE.Vector3>();
  #externalHomeTarget: THREE.Vector3 | undefined;
  #externalFitPoints: readonly THREE.Vector3[] = [];
  #focusedPoints: readonly THREE.Vector3[] = [];
  #focusApproachDirection: THREE.Vector3 | undefined;
  #mode: SpatialConversationMode = "reader";
  #interaction: SpatialConversationInteraction = {};
  #cameraIntent: "home" | "focus" | "manual" = "home";
  #focusTransition = false;
  #controlsSettling = false;
  readonly #focusBlur = new CardFocusBlur();
  #readerEntryTransition = false;
  #entryElapsed = 0;
  #revealPosePending = false;
  #controlsQuietFrames = 0;
  readonly #idleOrbit: IdleOrbit;
  #disposed = false;
  #viewportWidth = 1;
  #viewportHeight = 1;

  constructor(
    readonly host: HTMLDivElement,
    readonly camera: THREE.PerspectiveCamera,
    readonly controlsElement: HTMLElement,
    readonly coordinates: DomAnchorProvider,
    readonly callbacks: SpatialConversationCallbacks,
  ) {
    this.#cards = new SpatialConversationCards(
      this.scene, this.host, this.coordinates,
      this.callbacks, () => this.#mode === "reader",
    );
    this.renderer.domElement.className = "spatial-css3d-layer";
    Object.assign(this.renderer.domElement.style, {
      position: "absolute",
      inset: "0",
      overflow: "hidden",
      pointerEvents: "none",
    });
    this.host.replaceChildren(this.renderer.domElement);
    this.host.hidden = true;
    this.host.setAttribute("aria-hidden", "true");

    this.controls = new OrbitControls(this.camera, controlsElement);
    this.controls.enabled = false;
    this.controls.enableDamping = true;
    this.controls.dampingFactor = CONTROL_DAMPING_FACTOR;
    this.controls.enablePan = true;
    this.controls.screenSpacePanning = true;
    this.controls.enableRotate = true;
    this.controls.enableZoom = true;
    this.controls.rotateSpeed = 0.72;
    this.controls.panSpeed = 0.84;
    this.controls.zoomSpeed = 0.9;
    this.controls.zoomToCursor = true;
    this.controls.minDistance = CONTROL_MIN_DISTANCE;
    this.controls.maxDistance = CONTROL_MAX_DISTANCE;
    this.controls.minPolarAngle = CONTROL_MIN_POLAR_ANGLE;
    this.controls.maxPolarAngle = CONTROL_MAX_POLAR_ANGLE;
    this.controls.minTargetRadius = 0;
    this.controls.maxTargetRadius = CONTROL_MIN_TARGET_RADIUS;
    this.controls.mouseButtons = {
      LEFT: THREE.MOUSE.ROTATE,
      MIDDLE: THREE.MOUSE.DOLLY,
      RIGHT: THREE.MOUSE.PAN,
    };
    this.controls.touches = {
      ONE: THREE.TOUCH.ROTATE,
      TWO: THREE.TOUCH.DOLLY_PAN,
    };
    this.controls.cursorStyle = "grab";
    this.controls.target.set(0, 0, LAYOUT_CENTER_Z);
    this.controls.update();

    this.#defaultCameraPosition.copy(this.camera.position);
    this.#defaultCameraQuaternion.copy(this.camera.quaternion);
    this.#defaultCameraZoom = this.camera.zoom;
    this.#defaultTarget.copy(this.controls.target);
    this.#defaultViewDirection
      .copy(this.#defaultCameraPosition)
      .sub(this.#defaultTarget)
      .normalize();
    this.#homeCameraPosition.copy(this.#defaultCameraPosition);
    this.#homeTarget.copy(this.#defaultTarget);
    this.#homeCameraZoom = this.#defaultCameraZoom;
    this.#cameraSpring = new CameraSpring(this.camera, this.controls.target);

    this.#reducedMotion = typeof window === "undefined"
      ? undefined
      : window.matchMedia?.("(prefers-reduced-motion: reduce)");
    this.#applyMotionPreference();
    this.#idleOrbit = new IdleOrbit(this.controls, {
      delayMs: IDLE_ORBIT_DELAY_MS,
      speed: IDLE_ORBIT_SPEED,
      reducedMotion: this.#reducedMotion,
      allowed: () => !this.#disposed && this.#mode !== "reader",
      onInvalidate: this.callbacks.onInvalidate,
    });

    this.controls.addEventListener("change", this.callbacks.onInvalidate);
    this.controls.addEventListener("start", this.#onControlsStart);
    this.controls.addEventListener("end", this.#onControlsEnd);
    this.#reducedMotion?.addEventListener?.("change", this.#onMotionPreferenceChange);
    for (const type of [
      "pointerdown",
      "pointermove",
      "pointerup",
      "pointercancel",
      "wheel",
    ] as const) {
      this.controlsElement.addEventListener(type, this.#onUserActivity, {
        capture: true,
        passive: true,
        signal: this.#lifecycle.signal,
      });
    }
    this.controlsElement.addEventListener("keydown", this.#onUserActivity, {
      capture: true,
      signal: this.#lifecycle.signal,
    });
  }

  get mode(): SpatialConversationMode {
    return this.#mode;
  }

  sync(
    items: readonly SpatialConversationItem[],
    seeds: readonly SpatialPrimarySeed[],
  ): void {
    this.setReaderSeeds(seeds);
    this.#cards.sync(items);

    this.#applyLayout();
    if (this.#mode !== "reader" && this.#cameraIntent === "home") {
      this.#fitScene(false);
    }
    this.setInteraction(this.#interaction);
    this.callbacks.onInvalidate();
  }

  /**
   * Replaces the disposable reader geometry used by the next spatial entry.
   * The Shell calls this immediately before it changes layout so a scroll or
   * resize since the last projection sync cannot leave the morph using stale
   * DOM coordinates.
   */
  setReaderSeeds(seeds: readonly SpatialPrimarySeed[]): void {
    this.#cards.setReaderSeeds(seeds);
  }

  /** Measures one DOM-backed card exactly as it will be scaled in 3D. */
  measureSpatialFootprint(item: SpatialConversationItem): {
    readonly width: number;
    readonly height: number;
  } {
    const rect = item.cardElement.getBoundingClientRect();
    const width = item.cardElement.offsetWidth || rect.width || 190;
    const height = item.cardElement.offsetHeight || rect.height || 100;
    return this.measureSpatialPixelFootprint(
      width,
      height,
      item.spatialScale ?? 1,
    );
  }

  measureSpatialPixelFootprint(
    widthPixels: number,
    heightPixels: number,
    spatialScale = 1,
  ): { readonly width: number; readonly height: number } {
    const scale = baseCardScale(
      this.#defaultCameraPosition, this.#defaultTarget, this.controlsElement,
      this.#viewportHeight, this.camera, this.#defaultCameraZoom,
    ) * spatialScale;
    return {
      width: Math.max(0, widthPixels) * scale,
      height: Math.max(0, heightPixels) * scale,
    };
  }

  setMode(mode: SpatialConversationMode): void {
    if (this.#mode === mode) return;
    const wasReader = this.#mode === "reader";
    this.#mode = mode;
    this.#focusTransition = false;
    this.controls.enabled = mode !== "reader";
    this.host.hidden = mode === "reader";
    this.host.setAttribute("aria-hidden", String(mode === "reader"));
    const pointerEvents = mode === "reader" ? "none" : "auto";
    this.#setPointerEvents(pointerEvents);

    if (mode === "reader") {
      this.#readerEntryTransition = false;
      this.#cameraIntent = "home";
      this.#restoreReaderCamera(true);
      for (const record of this.#cards.records.values()) {
        record.item.cardElement.hidden = true;
      }
    } else {
      if (wasReader) {
        this.#restoreReaderCamera(true);
      } else {
        this.#settleControlMomentum();
      }
      const core = this.#externalHomeTarget;
      let index = 0;
      for (const record of this.#cards.records.values()) {
        record.item.cardElement.hidden = false;
        if (wasReader) {
          const start = this.#cards.seedStart(
            record.item,
            index,
            this.#cards.records.size,
          );
          this.camera.getWorldQuaternion(record.object.quaternion);
          record.positionVelocity.set(0, 0, 0);
          record.scaleVelocity.set(0, 0, 0);
          record.opacityVelocity = 0;
          // Materialize from the core, in reading order.
          startTileReveal(
            record, start, core, this.#externalSpatialLayout.get(record.key), index,
          );
        }
        index += 1;
      }
      this.#readerEntryTransition = wasReader;
      this.#entryElapsed = 0;
      this.#revealPosePending = wasReader && core !== undefined;
      if (wasReader) this.#cards.setReaderSeeds([]);
      this.#applyLayout();
      this.#cameraIntent = "home";
      this.#fitScene(false);
    }
    this.#idleOrbit.restart();
    this.callbacks.onInvalidate();
  }

  /** Prevents ambient orbit while a selected source and its outer cluster are framed. */
  setIdleOrbitSuppressed(suppressed: boolean): void {
    this.#idleOrbit.setSuppressed(suppressed);
  }

  #setPointerEvents(value: "none" | "auto"): void {
    this.host.style.pointerEvents = value;
    this.renderer.domElement.style.pointerEvents = value;
    // CSS3DRenderer inserts a view wrapper with pointer-events:none and a
    // transformed camera wrapper below it. Both sit between the projected DOM
    // cards and this public root, so they must follow the active mode too.
    const viewElement = this.renderer.domElement.firstElementChild;
    const cameraElement = viewElement?.firstElementChild;
    for (const element of [viewElement, cameraElement]) {
      if (element instanceof HTMLElement) element.style.pointerEvents = value;
    }
  }

  setInteraction(interaction: SpatialConversationInteraction): void {
    this.#interaction = interaction;
    const selectedId = interaction.selectedPrimaryId;
    const hoveredId = interaction.hoveredPrimaryId;
    for (const record of this.#cards.records.values()) {
      const primaryId = record.item.id;
      const isPrimary = record.item.semanticAnchor !== false;
      record.item.cardElement.classList.toggle(
        "spatial-card--preview",
        isPrimary && primaryId === hoveredId,
      );
      record.item.cardElement.classList.toggle(
        "spatial-card--selected",
        isPrimary && primaryId === selectedId,
      );
      record.targetOpacity = cardTargetOpacity(record, this.#interaction);
    }
    this.callbacks.onInvalidate();
  }

  /**
   * Supplies disposable presentation coordinates for full-spatial modes.
   * Missing primary IDs retain the built-in helix/sphere placement. Inputs are
   * cloned so a shared layout plan remains caller-owned.
   */
  setSpatialLayout(
    positions: ReadonlyMap<string | symbol, THREE.Vector3> | undefined,
    fitPoints: readonly THREE.Vector3[] = [],
    outwardNormals:
      ReadonlyMap<string | symbol, THREE.Vector3> | undefined = undefined,
    homeTarget: THREE.Vector3 | undefined = undefined,
  ): void {
    this.#externalSpatialLayout = positions === undefined
      ? new Map()
      : new Map(
        [...positions].map(([id, position]) => [id, position.clone()]),
      );
    this.#externalFitPoints = fitPoints.map((point) => point.clone());
    this.#externalHomeTarget = homeTarget?.clone();
    this.#externalOutwardNormals = outwardNormals === undefined
      ? new Map()
      : new Map(
        [...outwardNormals].map(([id, normal]) => [
          id,
          normal.clone().normalize(),
        ]),
      );
    this.#applyLayout();
    if (this.#mode !== "reader" && this.#cameraIntent === "home") {
      this.#fitScene(false);
    }
    this.callbacks.onInvalidate();
  }

  focus(primaryId: string): boolean {
    const record = this.#cards.records.get(primaryId);
    if (
      record === undefined ||
      record.item.semanticAnchor === false ||
      this.#mode === "reader"
    ) return false;
    this.#clearFocusedPoints();
    this.#settleControlMomentum();
    const direction = this.camera.position.clone().sub(record.object.position);
    if (direction.lengthSq() <= Number.EPSILON) {
      direction.copy(this.#defaultViewDirection);
    } else {
      direction.normalize();
    }
    const distance = recordFocusDistance(record, this.camera, this.#defaultCameraZoom);
    this.#beginCameraTransition(
      record.targetPosition,
      record.targetPosition.clone().addScaledVector(direction, distance),
      "focus",
      false,
    );
    this.#idleOrbit.restart();
    this.callbacks.onInvalidate();
    return true;
  }

  focusPoint(point: THREE.Vector3): boolean {
    if (this.#mode === "reader") return false;
    this.#clearFocusedPoints();
    this.#settleControlMomentum();
    const direction = this.camera.position.clone().sub(this.controls.target);
    if (direction.lengthSq() <= Number.EPSILON) {
      direction.copy(this.#defaultViewDirection);
    } else {
      direction.normalize();
    }
    const distance = THREE.MathUtils.clamp(
      this.camera.position.distanceTo(this.controls.target),
      FOCUS_MIN_DISTANCE,
      FOCUS_MAX_DISTANCE,
    );
    this.#beginCameraTransition(
      point,
      point.clone().addScaledVector(direction, distance),
      "focus",
      false,
    );
    this.#idleOrbit.restart();
    this.callbacks.onInvalidate();
    return true;
  }

  /** Frames the visible cards on the current source page from their reading direction. */
  focusPoints(
    points: readonly THREE.Vector3[],
    approachDirection?: THREE.Vector3,
  ): boolean {
    if (this.#mode === "reader" || points.length === 0) return false;
    this.#settleControlMomentum();
    const bounds = new THREE.Box3().setFromPoints([...points]);
    const sphere = bounds.getBoundingSphere(new THREE.Sphere());
    const center = sphere.center;
    const direction = approachDirection?.clone() ??
      this.camera.position.clone().sub(this.controls.target);
    if (direction.lengthSq() <= Number.EPSILON) {
      direction.copy(this.#defaultViewDirection);
    } else {
      direction.normalize();
    }
    this.#focusedPoints = points.map((point) => point.clone());
    this.#focusApproachDirection = direction.clone();
    const { distance, zoom } = focusPointsFrame(
      points, center, direction, this.camera, this.#defaultCameraZoom,
    );
    // OrbitControls constrains its target around `cursor`. Source clusters can
    // live far outside the home topology, so move that constraint origin with
    // the programmatic focus instead of letting it clamp the transition.
    this.controls.cursor?.copy(center);
    this.controls.maxTargetRadius = THREE.MathUtils.clamp(
      sphere.radius * 1.4,
      CONTROL_MIN_TARGET_RADIUS,
      CONTROL_MAX_TARGET_RADIUS,
    );
    this.#beginCameraTransition(
      center,
      center.clone().addScaledVector(direction, distance),
      "focus",
      false,
      zoom,
    );
    this.#idleOrbit.restart();
    this.callbacks.onInvalidate();
    return true;
  }

  clearFocus(): void {
    if (this.#mode === "reader") return;
    this.#clearFocusedPoints();
    this.#settleControlMomentum();
    this.#fitScene(false);
    this.#idleOrbit.restart();
    this.callbacks.onInvalidate();
  }

  /** Restores the orbit the reader left, including a pan, a dolly or a flight in progress. */
  captureCameraFrame(): () => void {
    const target = (this.#focusTransition ? this.#cameraSpring.target : this.controls.target).clone();
    const position = (this.#focusTransition ? this.#cameraSpring.position : this.camera.position).clone();
    const zoom = this.#focusTransition ? this.#cameraSpring.zoom : this.camera.zoom;
    const intent = this.#cameraIntent;
    const cursor = this.controls.cursor?.clone();
    const radius = this.controls.maxTargetRadius;
    const points = this.#focusedPoints;
    const direction = this.#focusApproachDirection;
    const aspect = this.camera.aspect;
    return () => {
      this.#settleControlMomentum();
      if (aspect !== this.camera.aspect && intent !== "manual") {
        if (points.length > 0) {
          this.focusPoints(points, direction);
          return;
        }
        if (intent === "home") {
          this.clearFocus();
          return;
        }
      }
      this.#focusedPoints = points;
      this.#focusApproachDirection = direction;
      if (cursor !== undefined) this.controls.cursor.copy(cursor);
      this.controls.maxTargetRadius = radius;
      this.#beginCameraTransition(target, position, intent, false, zoom);
      this.#idleOrbit.restart();
      this.callbacks.onInvalidate();
    };
  }

  translateFocus(delta: THREE.Vector3): void {
    this.camera.position.add(delta);
    this.controls.target.add(delta);
    this.controls.cursor?.add(delta);
    this.#cameraSpring.target.add(delta);
    this.#cameraSpring.position.add(delta);
    this.callbacks.onInvalidate();
  }

  /** Refresh a fitted source only when its geometry moved. A manual orbit owns its pose. */
  refreshSourceFrame(points: readonly THREE.Vector3[], direction: THREE.Vector3): void {
    if (this.#cameraIntent !== "focus" || this.#focusedPoints.length === 0) return;
    if (this.#focusApproachDirection !== undefined && this.#focusApproachDirection.distanceToSquared(direction) < 1e-12) {
      if (points.length === this.#focusedPoints.length &&
        points.every((point, i) => point.distanceToSquared(this.#focusedPoints[i]!) < 1e-12)) return;
      if (this.#cameraSpring.contains(points, this.camera)) {
        this.#focusedPoints = points.map(point => point.clone());
        return;
      }
    }
    this.focusPoints(points, direction);
  }

  setExternalTransform(rotationDegrees: number, zoom: number): void {
    if (this.#mode === "reader") return;
    this.#clearFocusedPoints();
    this.#settleControlMomentum();
    const angle = THREE.MathUtils.degToRad(rotationDegrees);
    const distance = THREE.MathUtils.clamp(12 / Math.max(0.25, zoom), 4.5, 26);
    this.#beginCameraTransition(
      this.#homeTarget,
      new THREE.Vector3(
        this.#homeTarget.x + Math.sin(angle) * distance,
        this.#homeTarget.y + distance * 0.08,
        this.#homeTarget.z + Math.cos(angle) * distance,
      ),
      "manual",
      false,
    );
    this.#idleOrbit.restart();
    this.callbacks.onInvalidate();
  }

  update(dt: number, immediate = false): boolean {
    if (this.#mode === "reader") return false;
    let moving = false;
    const cameraFrequency = this.#readerEntryTransition
      ? READER_ENTRY_CAMERA_SPRING_FREQUENCY
      : CAMERA_SPRING_FREQUENCY;
    const cardFrequency = this.#readerEntryTransition
      ? READER_ENTRY_CARD_SPRING_FREQUENCY
      : CARD_SPRING_FREQUENCY;
    const orientationFrequency = this.#readerEntryTransition
      ? READER_ENTRY_ORIENTATION_FREQUENCY
      : CARD_ORIENTATION_FREQUENCY;

    if (this.#focusTransition) {
      moving = this.#cameraSpring.step(
        this.camera, this.controls.target, cameraFrequency, dt, immediate,
      ) || moving;
      if (!moving) this.#focusTransition = false;
    }

    const controlsChanged = this.#updateControls(immediate, dt);
    if (immediate) {
      this.#controlsSettling = false;
      this.#controlsQuietFrames = 0;
      moving = controlsChanged || moving;
    } else if (this.#controlsSettling) {
      this.#controlsQuietFrames = controlsChanged
        ? 0
        : this.#controlsQuietFrames + 1;
      if (this.#controlsQuietFrames >= CONTROL_SETTLE_QUIET_FRAMES) {
        this.#controlsSettling = false;
        this.#controlsQuietFrames = 0;
        moving = this.#updateControls(true) || moving;
      } else {
        moving = true;
      }
    } else {
      moving = controlsChanged || moving;
    }
    // OrbitControls mutates the camera before card orientation is resolved.
    // Keep the world/view matrices current once for the whole record pass so
    // tangent cards can derive a stable, screen-readable local up direction.
    this.camera.updateWorldMatrix(true, false);
    if (this.#readerEntryTransition && !immediate) this.#entryElapsed += dt;
    for (const record of this.#cards.records.values()) {
      // A tile waits its turn at the core, then flashes as it starts out.
      if (
        this.#readerEntryTransition && !immediate &&
        !tileMayMove(record, this.#entryElapsed)
      ) {
        moving = true;
        updateTangentFace(record, record.object.position, this.#externalOutwardNormals, this.camera);
        continue;
      }
      moving = stepCriticalVector(
        record.object.position,
        record.positionVelocity,
        record.targetPosition,
        cardFrequency,
        dt,
        immediate,
      ) || moving;
      moving = stepCriticalVector(
        record.object.scale,
        record.scaleVelocity,
        record.targetScale,
        cardFrequency,
        dt,
        immediate,
      ) || moving;
      const opacity = stepCriticalScalar(
        record.opacity,
        record.opacityVelocity,
        record.targetOpacity,
        cardFrequency,
        dt,
        immediate,
        OPACITY_EPSILON,
      );
      record.opacity = opacity.value;
      record.opacityVelocity = opacity.velocity;
      record.item.cardElement.style.opacity = String(
        THREE.MathUtils.clamp(record.opacity, 0, 1),
      );
      moving = opacity.moving || moving;
      record.targetQuaternion.copy(
        cardTargetQuaternion(record.key, record.object.position, this.#externalOutwardNormals, this.camera),
      );
      moving = stepDampedQuaternion(
        record.object.quaternion,
        record.targetQuaternion,
        orientationFrequency,
        dt,
        immediate,
      ) || moving;
      updateTangentFace(record, record.object.position, this.#externalOutwardNormals, this.camera);
    }
    if (this.#readerEntryTransition && (immediate || !moving)) {
      this.#readerEntryTransition = false;
      finishTileReveal(this.#cards.records.values());
    }
    return moving;
  }

  /** Rack focus for the CSS3D cards, matching the GPU frame's soft periphery. */
  applyFocusBlur(regions: readonly SceneFocusRegion[], strength: number): void {
    this.#focusBlur.apply(
      this.#cards.records.values(), this.camera, regions, strength, this.#mode !== "reader",
    );
  }

  render(): void {
    if (this.#mode !== "reader") {
      this.renderer.render(this.scene, this.camera);
    }
  }

  resize(width: number, height: number): void {
    this.renderer.setSize(width, height);
    const viewportChanged = width !== this.#viewportWidth || height !== this.#viewportHeight;
    this.#viewportWidth = width;
    this.#viewportHeight = height;
    if (this.#mode !== "reader") {
      this.#applyLayout();
      if (viewportChanged && this.#cameraIntent === "home") {
        this.#fitScene(false);
      } else if (
        viewportChanged &&
        this.#cameraIntent === "focus" &&
        this.#focusedPoints.length > 0
      ) {
        this.focusPoints(this.#focusedPoints, this.#focusApproachDirection);
      }
    }
  }

  getAnchors(): ReadonlyMap<string, SpatialMessageAnchor> {
    if (this.#mode === "reader") return new Map();
    const hostRect = this.host.getBoundingClientRect();
    // A freshly mounted CSS3D host can report a zero rectangle for one layout
    // turn. Falling back to the measured surface keeps full-spatial semantics
    // from disappearing during that otherwise harmless transition.
    const viewportRect = hostRect.width > 0 && hostRect.height > 0
      ? hostRect
      : this.controlsElement.getBoundingClientRect();

    return this.#cards.getAnchors(this.camera, viewportRect);
  }

  getDepthSurfaces(): readonly SpatialPrimaryDepthSurface[] {
    return this.#mode === "reader" ? [] : this.#cards.getDepthSurfaces();
  }

  /** Copies the current spring position without exposing renderer-owned state. */
  copyLivePosition(
    itemId: string | symbol,
    target: THREE.Vector3,
  ): boolean {
    const record = this.#cards.records.get(itemId);
    if (record === undefined) return false;
    target.copy(record.object.position);
    return true;
  }

  hasPrimary(primaryId: string): boolean {
    const record = this.#cards.records.get(primaryId);
    return record !== undefined && record.item.semanticAnchor !== false;
  }

  dispose(): void {
    this.#disposed = true;
    this.#lifecycle.abort();
    this.#idleOrbit.clear();
    this.controls.removeEventListener("change", this.callbacks.onInvalidate);
    this.controls.removeEventListener("start", this.#onControlsStart);
    this.controls.removeEventListener("end", this.#onControlsEnd);
    this.#reducedMotion?.removeEventListener?.(
      "change",
      this.#onMotionPreferenceChange,
    );
    this.controls.dispose();
    this.#cards.dispose();
    this.renderer.domElement.remove();
    this.host.remove();
  }

  #onControlsStart = (): void => {
    this.#idleOrbit.restart();
    this.#clearFocusedPoints();
    this.#cameraIntent = "manual";
    this.#focusTransition = false;
    this.#controlsSettling = false;
    this.#controlsQuietFrames = 0;
    this.#cameraSpring.release(this.camera);
  };

  #onControlsEnd = (): void => {
    this.#controlsSettling = this.controls.enableDamping;
    this.#controlsQuietFrames = 0;
    if (this.#controlsSettling) this.callbacks.onInvalidate();
    this.#idleOrbit.restart();
  };

  #onUserActivity = (): void => {
    this.#idleOrbit.restart();
  };

  #onMotionPreferenceChange = (): void => {
    this.#applyMotionPreference();
    this.#idleOrbit.restart();
    if (!this.controls.enableDamping) this.controls.update();
    this.#controlsSettling = false;
    this.#controlsQuietFrames = 0;
    this.callbacks.onInvalidate();
  };

  #applyLayout(): void {
    this.camera.updateWorldMatrix(true, false);
    const records = [...this.#cards.records.values()];
    const count = Math.max(1, records.length);
    const cardScale = baseCardScale(
      this.#defaultCameraPosition, this.#defaultTarget, this.controlsElement,
      this.#viewportHeight, this.camera, this.#defaultCameraZoom,
    );
    records.forEach((record, index) => {
      const target = this.#externalSpatialLayout.get(record.key) ?? (
        this.#mode === "sphere"
          ? sphereTarget(index, count, record.item.role)
          : helixTarget(index, count, record.item.role)
      );
      record.targetPosition.copy(target);
      record.targetQuaternion.copy(
        cardTargetQuaternion(record.key, target, this.#externalOutwardNormals, this.camera),
      );
      record.targetScale.setScalar(cardScale * (record.item.spatialScale ?? 1));
      record.targetOpacity = cardTargetOpacity(record, this.#interaction);
    });
  }

  #applyMotionPreference(): void {
    this.controls.enableDamping = this.#reducedMotion?.matches !== true;
  }

  #beginCameraTransition(
    target: THREE.Vector3,
    position: THREE.Vector3,
    intent: "home" | "focus" | "manual",
    immediate: boolean,
    zoom = this.#defaultCameraZoom,
  ): void {
    this.#cameraIntent = intent;
    this.#cameraSpring.aim(target, position, zoom);
    this.#controlsSettling = false;
    this.#controlsQuietFrames = 0;
    if (immediate) {
      this.camera.position.copy(position);
      this.camera.zoom = zoom;
      this.camera.updateProjectionMatrix();
      this.controls.target.copy(target);
      this.#updateControls(true);
      this.#focusTransition = false;
    } else {
      this.#focusTransition = true;
    }
  }

  /**
   * The table framing: high above the pivot looking down over the grid, at
   * the home distance, keeping the current bearing so the globe rises from
   * the console the way a war table does.
   */
  frameTable(immediate = false): void {
    if (this.#mode === "reader") return;
    const target = this.#homeTarget;
    const offset = this.camera.position.clone().sub(target);
    const azimuth = Math.atan2(offset.x, offset.z);
    const distance = Math.max(this.#homeCameraPosition.distanceTo(target), 1);
    const elevation = THREE.MathUtils.degToRad(TABLE_ELEVATION_DEGREES);
    const position = new THREE.Vector3(
      Math.sin(azimuth) * Math.cos(elevation),
      Math.sin(elevation),
      Math.cos(azimuth) * Math.cos(elevation),
    ).multiplyScalar(distance).add(target);
    this.#clearFocusedPoints();
    this.#beginCameraTransition(target, position, "manual", immediate, this.#homeCameraZoom);
    this.#idleOrbit.restart();
  }

  #fitScene(immediate: boolean): void {
    this.#clearFocusedPoints();
    const records = [...this.#cards.records.values()];
    // An external topology owns its home frame explicitly. Folding every
    // outer brane back into this set lets one large source cluster recenter and
    // flatten the inner source geometry. Built-in layouts still fit records.
    const fitPoints = this.#externalFitPoints.length > 0
      ? this.#externalFitPoints.map((point) => point.clone())
      : records.map((record) => record.targetPosition);
    if (fitPoints.length === 0) {
      this.#homeTarget.copy(this.#defaultTarget);
      this.#homeCameraPosition.copy(this.#defaultCameraPosition);
      this.#homeCameraZoom = this.#defaultCameraZoom;
      this.controls.cursor?.copy(this.#homeTarget);
      this.controls.maxTargetRadius = CONTROL_MIN_TARGET_RADIUS;
      this.#beginCameraTransition(
        this.#homeTarget,
        this.#homeCameraPosition,
        "home",
        immediate,
        this.#homeCameraZoom,
      );
      return;
    }

    const bounds = new THREE.Box3().setFromPoints(fitPoints);
    // An external topology orbits around its own center: frame the farthest
    // extent on each side of it, so an off-center console pulls the camera
    // back rather than dragging the pivot away from the globe.
    const center = this.#externalHomeTarget === undefined
      ? bounds.getCenter(this.#homeTarget)
      : this.#homeTarget.copy(this.#externalHomeTarget);
    const size = this.#externalHomeTarget === undefined
      ? bounds.getSize(new THREE.Vector3())
      : symmetricExtent(bounds, center);
    const cardRadius = largestCardRadius(records);

    const { distance, zoom } = homeFrame(
      size, cardRadius, this.camera, this.#defaultCameraZoom,
    );
    this.#homeCameraZoom = zoom;
    this.#homeCameraPosition
      .copy(center)
      .addScaledVector(
        this.#defaultViewDirection.clone()
          .setY(this.#defaultViewDirection.y + HOME_VIEW_ELEVATION)
          .normalize(),
        distance,
      );

    if (!immediate && this.#revealPosePending) {
      // The entry shot starts high and far; the spring below dollies it in.
      this.#revealPosePending = false;
      revealCameraStart(this.camera, this.#homeCameraPosition, center, distance);
      this.controls.target.copy(center);
    }
    const layoutRadius = Math.max(size.length() * 0.5 + cardRadius, 1);
    this.controls.cursor?.copy(center);
    this.controls.maxTargetRadius = THREE.MathUtils.clamp(
      layoutRadius * 1.4,
      CONTROL_MIN_TARGET_RADIUS,
      CONTROL_MAX_TARGET_RADIUS,
    );
    this.#beginCameraTransition(
      this.#homeTarget,
      this.#homeCameraPosition,
      "home",
      immediate,
      this.#homeCameraZoom,
    );
  }

  #restoreReaderCamera(immediate: boolean): void {
    this.#cameraSpring.aim(
      this.#defaultTarget, this.#defaultCameraPosition, this.#defaultCameraZoom,
    );
    this.#controlsSettling = false;
    this.#controlsQuietFrames = 0;
    if (immediate) {
      this.camera.position.copy(this.#defaultCameraPosition);
      this.camera.quaternion.copy(this.#defaultCameraQuaternion);
      this.camera.zoom = this.#defaultCameraZoom;
      this.camera.updateProjectionMatrix();
      this.controls.target.copy(this.#defaultTarget);
      this.#updateControls(true);
      this.#focusTransition = false;
    } else {
      this.#focusTransition = true;
    }
  }

  #settleControlMomentum(): void {
    if (this.controls.enableDamping) this.#updateControls(true);
    this.#controlsSettling = false;
    this.#controlsQuietFrames = 0;
  }

  #clearFocusedPoints(): void {
    this.#focusedPoints = [];
    this.#focusApproachDirection = undefined;
  }

  #updateControls(immediate: boolean, dt = 0): boolean {
    if (!immediate || !this.controls.enableDamping) {
      return this.controls.update(immediate ? 0 : dt);
    }
    this.controls.enableDamping = false;
    try {
      return this.controls.update(0);
    } finally {
      this.#applyMotionPreference();
    }
  }
}
