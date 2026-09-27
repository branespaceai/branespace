import * as THREE from "three";
import { OrbitControls } from "three/addons/controls/OrbitControls.js";
import { CSS3DRenderer } from "three/addons/renderers/CSS3DRenderer.js";
import type {
  DomAnchorProvider,
  SpatialMessageAnchor,
  SpatialPrimarySeed,
} from "../geometry/domAnchorProvider";
import type { SpatialPrimaryDepthSurface } from "../geometry/primaryCardDepthField";
import { SpatialConversationCards, type SpatialConversationRecord } from "./cards";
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
} from "./framing";
import {
  helixTarget,
  sphereTarget,
  outwardFacingQuaternion,
  stepCriticalScalar,
  stepCriticalVector,
  stepDampedQuaternion,
  LAYOUT_CENTER_Z,
  POSITION_EPSILON,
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
const IDLE_ORBIT_SPEED = 0.5;
// The home view looks slightly down onto the topology: rings read in
// perspective and the read conversation's console sits below the globe.
const HOME_VIEW_ELEVATION = 0.18;
const OPACITY_EPSILON = 0.001;
const RELATION_FOCUS_DIMMED_OPACITY = 0.16;
// The entry shot: the camera starts high and far and dollies into the home
// frame while tiles bloom outward from the topology's core, one after the
// other, each with a brief flash as it materializes.
const REVEAL_CAMERA_PULLBACK = 0.9;
const REVEAL_CAMERA_LIFT = 0.35;
const REVEAL_STAGGER_SECONDS = 0.045;
const REVEAL_FLASH_SECONDS = 0.32;
const REVEAL_START_SCALE = 0.2;
const REVEAL_START_TOWARD = 0.15;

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
  readonly #cameraTarget = new THREE.Vector3();
  readonly #cameraTargetVelocity = new THREE.Vector3();
  readonly #cameraPositionTarget = new THREE.Vector3();
  readonly #cameraPositionVelocity = new THREE.Vector3();
  #cameraZoomTarget: number;
  #cameraZoomVelocity = 0;
  readonly #scratchCameraPosition = new THREE.Vector3();
  readonly #scratchToCamera = new THREE.Vector3();
  readonly #scratchFacingNormal = new THREE.Vector3();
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
  #readerEntryTransition = false;
  #entryElapsed = 0;
  #revealPosePending = false;
  #controlsQuietFrames = 0;
  #idleOrbitTimer: number | undefined;
  #idleOrbitSuppressed = false;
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
    this.controls.autoRotate = false;
    this.controls.autoRotateSpeed = IDLE_ORBIT_SPEED;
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
    this.#cameraZoomTarget = this.camera.zoom;
    this.#defaultTarget.copy(this.controls.target);
    this.#defaultViewDirection
      .copy(this.#defaultCameraPosition)
      .sub(this.#defaultTarget)
      .normalize();
    this.#homeCameraPosition.copy(this.#defaultCameraPosition);
    this.#homeTarget.copy(this.#defaultTarget);
    this.#homeCameraZoom = this.#defaultCameraZoom;
    this.#cameraPositionTarget.copy(this.camera.position);
    this.#cameraTarget.copy(this.controls.target);

    this.#reducedMotion = typeof window === "undefined"
      ? undefined
      : window.matchMedia?.("(prefers-reduced-motion: reduce)");
    this.#applyMotionPreference();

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
          record.revealFlashUntil = 0;
          delete record.item.cardElement.dataset.spatialReveal;
          if (core === undefined) {
            record.object.position.copy(start.position);
            record.object.scale.copy(start.scale);
            record.opacity = start.visible ? 1 : 0;
            record.revealDelay = 0;
          } else {
            // Materialize from the core, in reading order.
            const target = this.#externalSpatialLayout.get(record.key);
            record.object.position.copy(core);
            if (target !== undefined) record.object.position.lerp(target, REVEAL_START_TOWARD);
            record.object.scale.copy(start.scale).multiplyScalar(REVEAL_START_SCALE);
            record.opacity = 0;
            record.revealDelay = index * REVEAL_STAGGER_SECONDS;
            record.revealFlashUntil = -1;
          }
          record.item.cardElement.style.opacity = String(record.opacity);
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
    this.#restartIdleOrbit();
    this.callbacks.onInvalidate();
  }

  /** Prevents ambient orbit while a selected source and its outer cluster are framed. */
  setIdleOrbitSuppressed(suppressed: boolean): void {
    if (this.#idleOrbitSuppressed === suppressed) return;
    this.#idleOrbitSuppressed = suppressed;
    this.#restartIdleOrbit();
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
      record.targetOpacity = this.#targetOpacityFor(record);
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
    this.#restartIdleOrbit();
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
    this.#restartIdleOrbit();
    this.callbacks.onInvalidate();
    return true;
  }

  /** Frames the central source topology and one selected outer brane cluster. */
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
    this.#restartIdleOrbit();
    this.callbacks.onInvalidate();
    return true;
  }

  clearFocus(): void {
    if (this.#mode === "reader") return;
    this.#clearFocusedPoints();
    this.#settleControlMomentum();
    this.#fitScene(false);
    this.#restartIdleOrbit();
    this.callbacks.onInvalidate();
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
    this.#restartIdleOrbit();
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
      moving = stepCriticalVector(
        this.controls.target,
        this.#cameraTargetVelocity,
        this.#cameraTarget,
        cameraFrequency,
        dt,
        immediate,
      ) || moving;
      moving = stepCriticalVector(
        this.camera.position,
        this.#cameraPositionVelocity,
        this.#cameraPositionTarget,
        cameraFrequency,
        dt,
        immediate,
      ) || moving;
      const zoom = stepCriticalScalar(
        this.camera.zoom,
        this.#cameraZoomVelocity,
        this.#cameraZoomTarget,
        cameraFrequency,
        dt,
        immediate,
        POSITION_EPSILON,
      );
      this.#cameraZoomVelocity = zoom.velocity;
      if (zoom.value !== this.camera.zoom) {
        this.camera.zoom = zoom.value;
        this.camera.updateProjectionMatrix();
      }
      moving = zoom.moving || moving;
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
      if (this.#readerEntryTransition && !immediate) {
        // A tile waits its turn at the core, then flashes as it starts out.
        if (record.revealDelay > this.#entryElapsed) {
          moving = true;
          this.#updateTangentFace(record, record.object.position);
          continue;
        }
        if (record.revealFlashUntil < 0) {
          record.revealFlashUntil = this.#entryElapsed + REVEAL_FLASH_SECONDS;
          record.item.cardElement.dataset.spatialReveal = "flash";
        } else if (
          record.revealFlashUntil > 0 &&
          this.#entryElapsed >= record.revealFlashUntil
        ) {
          record.revealFlashUntil = 0;
          delete record.item.cardElement.dataset.spatialReveal;
        }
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
        this.#targetQuaternionFor(record.key, record.object.position),
      );
      moving = stepDampedQuaternion(
        record.object.quaternion,
        record.targetQuaternion,
        orientationFrequency,
        dt,
        immediate,
      ) || moving;
      this.#updateTangentFace(record, record.object.position);
    }
    if (this.#readerEntryTransition && (immediate || !moving)) {
      this.#readerEntryTransition = false;
      for (const record of this.#cards.records.values()) {
        record.revealFlashUntil = 0;
        delete record.item.cardElement.dataset.spatialReveal;
      }
    }
    return moving;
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
    this.#clearIdleOrbit();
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
    this.#restartIdleOrbit();
    this.#clearFocusedPoints();
    this.#cameraIntent = "manual";
    this.#focusTransition = false;
    this.#controlsSettling = false;
    this.#controlsQuietFrames = 0;
    this.#cameraTargetVelocity.set(0, 0, 0);
    this.#cameraPositionVelocity.set(0, 0, 0);
    this.#cameraZoomTarget = this.camera.zoom;
    this.#cameraZoomVelocity = 0;
  };

  #onControlsEnd = (): void => {
    this.#controlsSettling = this.controls.enableDamping;
    this.#controlsQuietFrames = 0;
    if (this.#controlsSettling) this.callbacks.onInvalidate();
    this.#restartIdleOrbit();
  };

  #onUserActivity = (): void => {
    this.#restartIdleOrbit();
  };

  #onMotionPreferenceChange = (): void => {
    this.#applyMotionPreference();
    this.#restartIdleOrbit();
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
        this.#targetQuaternionFor(record.key, target),
      );
      record.targetScale.setScalar(cardScale * (record.item.spatialScale ?? 1));
      record.targetOpacity = this.#targetOpacityFor(record);
    });
  }

  #targetOpacityFor(record: SpatialConversationRecord): number {
    if (record.item.semanticAnchor === false) return 1;
    const primaryId = record.item.id;
    if (this.#interaction.focusActive === true) {
      return this.#interaction.emphasizedPrimaryIds?.has(primaryId) === true
        ? 1
        : RELATION_FOCUS_DIMMED_OPACITY;
    }
    const selectedId = this.#interaction.selectedPrimaryId;
    return selectedId === undefined || selectedId === primaryId ? 1 : 0.34;
  }

  #targetQuaternionFor(
    itemId: string | symbol,
    position: THREE.Vector3,
  ): THREE.Quaternion {
    const outwardNormal = this.#externalOutwardNormals.get(itemId);
    return outwardNormal === undefined
      // A billboard shares the camera's orientation. Pointing every card at
      // the camera position independently introduces toe-in/roll across a
      // wide cluster and can rotate measured rectangles into one another.
      ? this.camera.getWorldQuaternion(new THREE.Quaternion())
      : outwardFacingQuaternion(position, outwardNormal, this.camera);
  }

  #updateTangentFace(
    record: SpatialConversationRecord,
    position: THREE.Vector3,
  ): void {
    const outwardNormal = this.#externalOutwardNormals.get(record.key);
    if (outwardNormal === undefined) {
      if (record.item.cardElement.dataset.spatialFace !== undefined) {
        delete record.item.cardElement.dataset.spatialFace;
      }
      return;
    }
    this.#scratchCameraPosition.setFromMatrixPosition(this.camera.matrixWorld);
    this.#scratchToCamera.copy(this.#scratchCameraPosition).sub(position);
    this.#scratchFacingNormal.set(0, 0, 1).applyQuaternion(
      record.object.quaternion,
    );
    const face = this.#scratchFacingNormal.dot(this.#scratchToCamera) >= 0
      ? "front"
      : "back";
    if (record.item.cardElement.dataset.spatialFace !== face) {
      record.item.cardElement.dataset.spatialFace = face;
    }
  }

  #applyMotionPreference(): void {
    this.controls.enableDamping = this.#reducedMotion?.matches !== true;
  }

  #clearIdleOrbit(): void {
    if (this.#idleOrbitTimer !== undefined) {
      window.clearTimeout(this.#idleOrbitTimer);
      this.#idleOrbitTimer = undefined;
    }
    this.controls.autoRotate = false;
  }

  #restartIdleOrbit(): void {
    const wasRotating = this.controls.autoRotate;
    this.#clearIdleOrbit();
    if (
      this.#disposed ||
      this.#mode === "reader" ||
      this.#idleOrbitSuppressed ||
      this.#reducedMotion?.matches === true
    ) {
      if (wasRotating) this.callbacks.onInvalidate();
      return;
    }
    this.#idleOrbitTimer = window.setTimeout(() => {
      this.#idleOrbitTimer = undefined;
      if (
        this.#disposed ||
        this.#mode === "reader" ||
        this.#idleOrbitSuppressed ||
        this.#reducedMotion?.matches === true
      ) return;
      this.controls.autoRotate = true;
      this.callbacks.onInvalidate();
    }, IDLE_ORBIT_DELAY_MS);
    if (wasRotating) this.callbacks.onInvalidate();
  }

  #beginCameraTransition(
    target: THREE.Vector3,
    position: THREE.Vector3,
    intent: "home" | "focus" | "manual",
    immediate: boolean,
    zoom = this.#defaultCameraZoom,
  ): void {
    this.#cameraIntent = intent;
    this.#cameraTarget.copy(target);
    this.#cameraPositionTarget.copy(position);
    this.#cameraTargetVelocity.set(0, 0, 0);
    this.#cameraPositionVelocity.set(0, 0, 0);
    this.#cameraZoomTarget = zoom;
    this.#cameraZoomVelocity = 0;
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
      : new THREE.Vector3(
        2 * Math.max(center.x - bounds.min.x, bounds.max.x - center.x),
        2 * Math.max(center.y - bounds.min.y, bounds.max.y - center.y),
        2 * Math.max(center.z - bounds.min.z, bounds.max.z - center.z),
      );
    let cardRadius = 0;
    for (const record of records) {
      const rect = record.item.cardElement.getBoundingClientRect();
      const width = record.item.cardElement.offsetWidth || rect.width || 190;
      const height = record.item.cardElement.offsetHeight || rect.height || 100;
      cardRadius = Math.max(
        cardRadius,
        Math.hypot(
          width * record.targetScale.x,
          height * record.targetScale.y,
        ) * 0.5,
      );
    }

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
      const direction = this.#homeCameraPosition.clone().sub(center).normalize();
      this.camera.position
        .copy(this.#homeCameraPosition)
        .addScaledVector(direction, distance * REVEAL_CAMERA_PULLBACK)
        .add(new THREE.Vector3(0, distance * REVEAL_CAMERA_LIFT, 0));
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
    this.#cameraTarget.copy(this.#defaultTarget);
    this.#cameraPositionTarget.copy(this.#defaultCameraPosition);
    this.#cameraTargetVelocity.set(0, 0, 0);
    this.#cameraPositionVelocity.set(0, 0, 0);
    this.#cameraZoomTarget = this.#defaultCameraZoom;
    this.#cameraZoomVelocity = 0;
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
