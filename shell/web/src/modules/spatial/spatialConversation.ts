import * as THREE from "three";
import { OrbitControls } from "three/addons/controls/OrbitControls.js";
import {
  CSS3DObject,
  CSS3DRenderer,
} from "three/addons/renderers/CSS3DRenderer.js";
import type {
  DomAnchorItem,
  DomAnchorProvider,
  SpatialMessageAnchor,
  SpatialPrimarySeed,
} from "./domAnchorProvider";
import type { SpatialPrimaryDepthSurface } from "./primaryCardDepthField";

export type SpatialConversationMode = "reader" | "helix" | "sphere";

export interface SpatialConversationItem extends DomAnchorItem {
  readonly cardElement: HTMLElement;
  /** Shell-private identity for disposable cards outside the canonical ID lane. */
  readonly internalKey?: symbol;
  /** Relative full-spatial size. Reader-entry geometry remains exact. */
  readonly spatialScale?: number;
  /** False for Shell-derived source nodes that are not semantic anchors. */
  readonly semanticAnchor?: boolean;
  /** True only when the DOM card intentionally exposes a readable rear face. */
  readonly doubleSidedDepth?: boolean;
}

export interface SpatialConversationInteraction {
  readonly hoveredPrimaryId?: string;
  readonly selectedPrimaryId?: string;
  /** Whether canonical relation resolution has produced an active focus. */
  readonly focusActive?: boolean;
  /** Primary endpoints that remain prominent while relation focus is active. */
  readonly emphasizedPrimaryIds?: ReadonlySet<string>;
}

export interface SpatialConversationCallbacks {
  readonly onInvalidate: () => void;
  readonly onFocusedCardRemoved?: () => void;
  readonly onPrimaryHover?: (
    primaryId: string | undefined,
    internalKey?: symbol,
  ) => void;
  readonly onPrimaryFocus?: (primaryId: string, internalKey?: symbol) => void;
  readonly onPrimaryBlur?: (primaryId: string, internalKey?: symbol) => void;
  readonly onPrimarySelect?: (primaryId: string, internalKey?: symbol) => void;
}

interface SpatialConversationRecord {
  readonly key: string | symbol;
  item: SpatialConversationItem;
  readonly object: CSS3DObject;
  readonly originalParent: Node | null;
  readonly originalNextSibling: Node | null;
  readonly originalStyle: string;
  readonly originalHidden: HTMLElement["hidden"];
  readonly abort: AbortController;
  readonly positionVelocity: THREE.Vector3;
  readonly targetQuaternion: THREE.Quaternion;
  readonly scaleVelocity: THREE.Vector3;
  opacityVelocity: number;
  opacity: number;
  readonly targetPosition: THREE.Vector3;
  readonly targetScale: THREE.Vector3;
  targetOpacity: number;
}

export interface CriticalSpringScalar {
  readonly value: number;
  readonly velocity: number;
  readonly moving: boolean;
}

const LAYOUT_CENTER_Z = -9;
const HELIX_RADIUS_X = 4.65;
const HELIX_RADIUS_Z = 5.25;
const HELIX_ANGLE_STEP = 1.08;
const HELIX_VERTICAL_STEP = 0.74;
const SPHERE_RADIUS = 5.25;
const CARD_SPRING_FREQUENCY = 8.5;
const READER_ENTRY_CARD_SPRING_FREQUENCY = 5.8;
const CARD_ORIENTATION_FREQUENCY = 7.5;
const READER_ENTRY_ORIENTATION_FREQUENCY = 5.4;
const CAMERA_SPRING_FREQUENCY = 9.5;
const READER_ENTRY_CAMERA_SPRING_FREQUENCY = 6.2;
const CONTROL_DAMPING_FACTOR = 0.14;
const CONTROL_MIN_DISTANCE = 4.5;
const CONTROL_MAX_DISTANCE = 360;
const CONTROL_MIN_POLAR_ANGLE = 0.24;
const CONTROL_MAX_POLAR_ANGLE = Math.PI - CONTROL_MIN_POLAR_ANGLE;
const CONTROL_SETTLE_QUIET_FRAMES = 4;
const CONTROL_MIN_TARGET_RADIUS = 12;
const CONTROL_MAX_TARGET_RADIUS = 320;
const IDLE_ORBIT_DELAY_MS = 10_000;
const IDLE_ORBIT_SPEED = 0.5;
const SCENE_FIT_MARGIN = 1.16;
const SCENE_MIN_HALF_EXTENT = 2.6;
const FOCUS_MIN_DISTANCE = 5.5;
const FOCUS_MAX_DISTANCE = 12;
const FOCUS_FIT_MARGIN = 1.1;
const FOCUS_POINT_PADDING = 1.15;
const FOCUS_MIN_ZOOM = 0.04;
const POSITION_EPSILON = 0.0008;
const VELOCITY_EPSILON = 0.0015;
const OPACITY_EPSILON = 0.001;
const SPATIAL_OVERSCAN_PX = 180;
const ORIENTATION_EPSILON = 0.0008;
const RELATION_FOCUS_DIMMED_OPACITY = 0.16;

/**
 * Full-spatial CSS3D projection. It deliberately shares the exact camera used
 * by the semantic WebGL/WebGPU layer, so cards, sprites and relation edges
 * remain in one navigable coordinate system.
 */
export class SpatialConversation {
  readonly renderer = new CSS3DRenderer();
  readonly scene = new THREE.Scene();
  readonly controls: OrbitControls;

  readonly #records = new Map<string | symbol, SpatialConversationRecord>();
  readonly #seedById = new Map<string, SpatialPrimarySeed>();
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
  readonly #scratchNdc = new THREE.Vector3();
  readonly #scratchRight = new THREE.Vector3();
  readonly #scratchCameraPosition = new THREE.Vector3();
  readonly #scratchToCamera = new THREE.Vector3();
  readonly #scratchFacingNormal = new THREE.Vector3();
  readonly #reducedMotion: MediaQueryList | undefined;
  readonly #lifecycle = new AbortController();
  #externalSpatialLayout = new Map<string | symbol, THREE.Vector3>();
  #externalOutwardNormals = new Map<string | symbol, THREE.Vector3>();
  #externalFitPoints: readonly THREE.Vector3[] = [];
  #focusedPoints: readonly THREE.Vector3[] = [];
  #focusApproachDirection: THREE.Vector3 | undefined;
  #mode: SpatialConversationMode = "reader";
  #interaction: SpatialConversationInteraction = {};
  #cameraIntent: "home" | "focus" | "manual" = "home";
  #focusTransition = false;
  #controlsSettling = false;
  #readerEntryTransition = false;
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
    const desiredKeys = new Set(items.map(itemRecordKey));

    for (const [key, record] of this.#records) {
      if (desiredKeys.has(key)) continue;
      const activeElement = record.item.cardElement.ownerDocument.activeElement;
      if (
        activeElement !== null &&
        record.item.cardElement.contains(activeElement)
      ) {
        this.callbacks.onFocusedCardRemoved?.();
      }
      record.abort.abort();
      record.object.removeFromParent();
      record.item.cardElement.remove();
      this.#records.delete(key);
    }

    items.forEach((item, index) => {
      const key = itemRecordKey(item);
      const existing = this.#records.get(key);
      if (existing !== undefined) {
        existing.item = item;
        return;
      }

      const abort = new AbortController();
      const card = item.cardElement;
      const record: SpatialConversationRecord = {
        key,
        item,
        object: new CSS3DObject(card),
        originalParent: card.parentNode,
        originalNextSibling: card.nextSibling,
        originalStyle: card.getAttribute("style") ?? "",
        originalHidden: card.hidden,
        abort,
        positionVelocity: new THREE.Vector3(),
        targetQuaternion: new THREE.Quaternion(),
        scaleVelocity: new THREE.Vector3(),
        opacityVelocity: 0,
        opacity: 0,
        targetPosition: new THREE.Vector3(),
        targetScale: new THREE.Vector3(),
        targetOpacity: 0,
      };
      record.object.name = `spatial-primary:${item.id}`;
      prepareCard(card);
      const seedStart = this.#seedStart(item, index, items.length);
      record.object.position.copy(seedStart.position);
      record.object.scale.copy(seedStart.scale);
      record.opacity = seedStart.visible ? 1 : 0;
      card.style.opacity = String(record.opacity);
      card.hidden = this.#mode === "reader";
      card.addEventListener(
        "pointerdown",
        (event) => event.stopPropagation(),
        { signal: abort.signal },
      );
      card.addEventListener(
        "pointerenter",
        () => {
          if (this.#mode === "reader") return;
          if (item.internalKey === undefined) {
            this.callbacks.onPrimaryHover?.(item.id);
          } else {
            this.callbacks.onPrimaryHover?.(item.id, item.internalKey);
          }
        },
        { signal: abort.signal },
      );
      card.addEventListener(
        "pointerleave",
        () => {
          if (this.#mode === "reader") return;
          if (item.internalKey === undefined) {
            this.callbacks.onPrimaryHover?.(undefined);
          } else {
            this.callbacks.onPrimaryHover?.(undefined, item.internalKey);
          }
        },
        { signal: abort.signal },
      );
      card.addEventListener(
        "focus",
        () => {
          if (this.#mode === "reader") return;
          // Pointer clicks have their own selection path. Only keyboard-visible
          // focus mirrors hover so a clicked source cannot pin its connector.
          if (!card.matches(":focus-visible")) return;
          if (this.callbacks.onPrimaryFocus !== undefined) {
            this.callbacks.onPrimaryFocus(item.id, item.internalKey);
          } else {
            if (item.internalKey === undefined) {
              this.callbacks.onPrimaryHover?.(item.id);
            } else {
              this.callbacks.onPrimaryHover?.(item.id, item.internalKey);
            }
          }
        },
        { signal: abort.signal },
      );
      card.addEventListener(
        "blur",
        () => {
          if (this.#mode === "reader") return;
          if (this.callbacks.onPrimaryBlur !== undefined) {
            this.callbacks.onPrimaryBlur(item.id, item.internalKey);
          } else if (item.internalKey === undefined) {
            this.callbacks.onPrimaryHover?.(undefined);
          } else {
            this.callbacks.onPrimaryHover?.(undefined, item.internalKey);
          }
        },
        { signal: abort.signal },
      );
      card.addEventListener(
        "click",
        (event) => {
          if (this.#mode === "reader") return;
          event.stopPropagation();
          this.callbacks.onPrimarySelect?.(item.id, item.internalKey);
        },
        { signal: abort.signal },
      );
      this.scene.add(record.object);
      this.#records.set(key, record);
    });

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
    this.#seedById.clear();
    for (const seed of seeds) this.#seedById.set(seed.id, seed);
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
    const scale = this.#baseCardScale() * spatialScale;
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
      for (const record of this.#records.values()) {
        record.item.cardElement.hidden = true;
      }
    } else {
      if (wasReader) {
        this.#restoreReaderCamera(true);
      } else {
        this.#settleControlMomentum();
      }
      for (const [id, record] of this.#records) {
        record.item.cardElement.hidden = false;
        if (wasReader) {
          const start = this.#seedStart(
            record.item,
            [...this.#records.keys()].indexOf(id),
            this.#records.size,
          );
          record.object.position.copy(start.position);
          record.object.scale.copy(start.scale);
          this.camera.getWorldQuaternion(record.object.quaternion);
          record.positionVelocity.set(0, 0, 0);
          record.scaleVelocity.set(0, 0, 0);
          record.opacity = start.visible ? 1 : 0;
          record.opacityVelocity = 0;
          record.item.cardElement.style.opacity = String(record.opacity);
        }
      }
      this.#readerEntryTransition = wasReader;
      if (wasReader) this.#seedById.clear();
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
    const hoveredId = selectedId === undefined
      ? interaction.hoveredPrimaryId
      : undefined;
    for (const record of this.#records.values()) {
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
  ): void {
    this.#externalSpatialLayout = positions === undefined
      ? new Map()
      : new Map(
        [...positions].map(([id, position]) => [id, position.clone()]),
      );
    this.#externalFitPoints = fitPoints.map((point) => point.clone());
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
    const record = this.#records.get(primaryId);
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
    const distance = this.#focusDistance(record);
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
    // Fit in the selected source's approach plane rather than around one
    // world-space bounding sphere. The latter wastes most of the viewport on
    // the source-to-cluster depth gap even though that gap points toward the
    // camera. Every supplied point remains inside the perspective frustum.
    const right = this.camera.up.clone().cross(direction);
    if (right.lengthSq() <= Number.EPSILON) {
      right.set(1, 0, 0).cross(direction);
    }
    right.normalize();
    const up = direction.clone().cross(right).normalize();
    const pointOffsets = points.map((point) => point.clone().sub(center));
    const rawVerticalTangent = Math.tan(
      THREE.MathUtils.degToRad(this.camera.fov * 0.5),
    );
    const rawHorizontalTangent = rawVerticalTangent *
      Math.max(0.1, this.camera.aspect);
    const defaultVerticalTangent = rawVerticalTangent /
      this.#defaultCameraZoom;
    const defaultHorizontalTangent = rawHorizontalTangent /
      this.#defaultCameraZoom;
    let requiredDistance = FOCUS_MIN_DISTANCE;
    let minimumForwardOffset = Number.POSITIVE_INFINITY;
    for (const offset of pointOffsets) {
      const forwardOffset = offset.dot(direction);
      minimumForwardOffset = Math.min(minimumForwardOffset, forwardOffset);
      requiredDistance = Math.max(
        requiredDistance,
        forwardOffset +
          (FOCUS_FIT_MARGIN * Math.abs(offset.dot(right)) +
            FOCUS_POINT_PADDING) /
            Math.max(0.001, defaultHorizontalTangent),
        forwardOffset +
          (FOCUS_FIT_MARGIN * Math.abs(offset.dot(up)) +
            FOCUS_POINT_PADDING) /
            Math.max(0.001, defaultVerticalTangent),
        forwardOffset + this.camera.near + FOCUS_POINT_PADDING,
      );
    }
    const maximumDistance = Math.max(
      FOCUS_MIN_DISTANCE,
      Math.min(
        CONTROL_MAX_DISTANCE,
        this.camera.far + minimumForwardOffset - FOCUS_POINT_PADDING,
      ),
    );
    const distance = THREE.MathUtils.clamp(
      requiredDistance,
      FOCUS_MIN_DISTANCE,
      maximumDistance,
    );
    let zoom = this.#defaultCameraZoom;
    for (const offset of pointOffsets) {
      const availableDistance = Math.max(
        0.001,
        distance - offset.dot(direction) - this.camera.near,
      );
      const horizontalExtent =
        FOCUS_FIT_MARGIN * Math.abs(offset.dot(right)) + FOCUS_POINT_PADDING;
      const verticalExtent =
        FOCUS_FIT_MARGIN * Math.abs(offset.dot(up)) + FOCUS_POINT_PADDING;
      zoom = Math.min(
        zoom,
        availableDistance * rawHorizontalTangent /
          Math.max(0.001, horizontalExtent),
        availableDistance * rawVerticalTangent /
          Math.max(0.001, verticalExtent),
      );
    }
    zoom = THREE.MathUtils.clamp(
      zoom,
      FOCUS_MIN_ZOOM,
      this.#defaultCameraZoom,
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
    for (const record of this.#records.values()) {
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
    const anchors = new Map<string, SpatialMessageAnchor>();
    if (this.#mode === "reader") return anchors;
    const hostRect = this.host.getBoundingClientRect();
    // A freshly mounted CSS3D host can report a zero rectangle for one layout
    // turn. Falling back to the measured surface keeps full-spatial semantics
    // from disappearing during that otherwise harmless transition.
    const viewportRect = hostRect.width > 0 && hostRect.height > 0
      ? hostRect
      : this.controlsElement.getBoundingClientRect();

    for (const record of this.#records.values()) {
      if (record.item.semanticAnchor === false) continue;
      if (record.opacity < 0.025) continue;
      const rect = record.item.cardElement.getBoundingClientRect();
      if (
        rect.bottom < viewportRect.top - SPATIAL_OVERSCAN_PX ||
        rect.top > viewportRect.bottom + SPATIAL_OVERSCAN_PX ||
        rect.right < viewportRect.left - SPATIAL_OVERSCAN_PX ||
        rect.left > viewportRect.right + SPATIAL_OVERSCAN_PX
      ) {
        continue;
      }
      const projected = this.#scratchNdc
        .copy(record.object.position)
        .project(this.camera);
      if (projected.z < -1.2 || projected.z > 1.2) continue;

      const side: -1 | 1 = record.item.role === "user" ? -1 : 1;
      const centerWorld = record.object.position.clone();
      const right = this.#scratchRight
        .set(1, 0, 0)
        .applyQuaternion(record.object.quaternion)
        .normalize();
      const cardWidth = Math.max(1, record.item.cardElement.offsetWidth || 190);
      const halfWidth = cardWidth * record.object.scale.x * 0.5;
      const leftWorld = centerWorld.clone().addScaledVector(right, -halfWidth);
      const rightWorld = centerWorld.clone().addScaledVector(right, halfWidth);
      const visible = intersects(rect, viewportRect);
      anchors.set(record.item.id, {
        id: record.item.id,
        role: record.item.role,
        side,
        visible,
        overscanOnly: !visible,
        screenX: side < 0 ? rect.left : rect.right,
        screenY: rect.top + rect.height * 0.5,
        rect,
        readerRect: rect.width > 0 && rect.height > 0 ? rect : viewportRect,
        world: (side < 0 ? leftWorld : rightWorld).clone(),
        leftWorld,
        rightWorld,
        centerWorld,
      });
    }
    return anchors;
  }

  getDepthSurfaces(): readonly SpatialPrimaryDepthSurface[] {
    if (this.#mode === "reader") return [];
    const surfaces: SpatialPrimaryDepthSurface[] = [];
    for (const [key, record] of this.#records) {
      const card = record.item.cardElement;
      const bounds = card.getBoundingClientRect();
      const widthPixels = card.offsetWidth || bounds.width;
      const heightPixels = card.offsetHeight || bounds.height;
      record.object.updateMatrixWorld(true);
      surfaces.push({
        id: record.item.id,
        internalKey: typeof key === "symbol" ? key : undefined,
        matrixWorld: record.object.matrixWorld,
        widthPixels,
        heightPixels,
        visible: !card.hidden && record.opacity > 0.005,
        doubleSided: record.item.doubleSidedDepth === true,
      });
    }
    return surfaces;
  }

  /** Copies the current spring position without exposing renderer-owned state. */
  copyLivePosition(
    itemId: string | symbol,
    target: THREE.Vector3,
  ): boolean {
    const record = this.#records.get(itemId);
    if (record === undefined) return false;
    target.copy(record.object.position);
    return true;
  }

  hasPrimary(primaryId: string): boolean {
    return this.#records.get(primaryId)?.item.semanticAnchor !== false;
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
    for (const record of this.#records.values()) {
      record.abort.abort();
      record.object.removeFromParent();
      restoreCard(record);
    }
    this.#records.clear();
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
    const records = [...this.#records.values()];
    const count = Math.max(1, records.length);
    const cardScale = this.#baseCardScale();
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

  #baseCardScale(): number {
    const centerDepth = Math.max(
      0.1,
      this.#defaultCameraPosition.distanceTo(this.#defaultTarget),
    );
    const viewportHeight = Math.max(
      1,
      this.controlsElement.getBoundingClientRect().height ||
        this.#viewportHeight,
    );
    const verticalHalfFov = Math.atan(
      Math.tan(THREE.MathUtils.degToRad(this.camera.fov * 0.5)) /
        this.#defaultCameraZoom,
    );
    return 2 * centerDepth * Math.tan(verticalHalfFov) / viewportHeight * 0.82;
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

  #seedStart(
    item: SpatialConversationItem,
    index: number,
    count: number,
  ): { position: THREE.Vector3; scale: THREE.Vector3; visible: boolean } {
    const seed = item.semanticAnchor === false
      ? undefined
      : this.#seedById.get(item.id);
    const worldPerPixel = this.coordinates.worldPerPixelAtZ(
      this.coordinates.worldZ,
    );
    if (seed === undefined) {
      const hostRect = this.host.getBoundingClientRect();
      const progress = count <= 1 ? 0.5 : index / (count - 1);
      return {
        position: this.coordinates.screenToWorldAtZ(
          hostRect.left + hostRect.width * 0.5,
          THREE.MathUtils.lerp(hostRect.top + 32, hostRect.bottom - 64, progress),
          this.coordinates.worldZ,
        ),
        scale: new THREE.Vector3().setScalar(worldPerPixel),
        visible: false,
      };
    }
    const cardRect = item.cardElement.getBoundingClientRect();
    const cardWidth = item.cardElement.offsetWidth || cardRect.width ||
      seed.rect.width || 1;
    const cardHeight = item.cardElement.offsetHeight || cardRect.height ||
      seed.rect.height || 1;
    const scaleX = worldPerPixel * Math.max(1, seed.rect.width) / cardWidth;
    const scaleY = worldPerPixel * Math.max(1, seed.rect.height) / cardHeight;
    return {
      position: this.coordinates.screenToWorldAtZ(
        seed.rect.left + seed.rect.width * 0.5,
        seed.rect.top + seed.rect.height * 0.5,
        this.coordinates.worldZ,
      ),
      scale: new THREE.Vector3(scaleX, scaleY, Math.sqrt(scaleX * scaleY)),
      visible: seed.visible,
    };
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
    const records = [...this.#records.values()];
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
    const size = bounds.getSize(new THREE.Vector3());
    const center = bounds.getCenter(this.#homeTarget);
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

    const { vertical: verticalHalfFov, horizontal: horizontalHalfFov } =
      this.#cameraHalfFovs(this.#defaultCameraZoom);
    const halfWidth = Math.max(SCENE_MIN_HALF_EXTENT, size.x * 0.5 + cardRadius);
    const halfHeight = Math.max(SCENE_MIN_HALF_EXTENT, size.y * 0.5 + cardRadius);
    const frontOffset = size.z * 0.5 + cardRadius;
    const requiredDistance = frontOffset +
      SCENE_FIT_MARGIN * Math.max(
        halfWidth / Math.tan(horizontalHalfFov),
        halfHeight / Math.tan(verticalHalfFov),
      );
    const maximumDistance = Math.max(
      CONTROL_MIN_DISTANCE,
      Math.min(CONTROL_MAX_DISTANCE, this.camera.far - frontOffset - 1.8),
    );
    const distance = THREE.MathUtils.clamp(
      requiredDistance,
      CONTROL_MIN_DISTANCE,
      maximumDistance,
    );
    const availableProjectionDistance = Math.max(0.1, distance - frontOffset);
    const rawVerticalTangent = Math.tan(
      THREE.MathUtils.degToRad(this.camera.fov * 0.5),
    );
    this.#homeCameraZoom = THREE.MathUtils.clamp(
      Math.min(
        this.#defaultCameraZoom,
        rawVerticalTangent * Math.max(0.1, this.camera.aspect) *
          availableProjectionDistance /
          Math.max(0.1, SCENE_FIT_MARGIN * halfWidth),
        rawVerticalTangent * availableProjectionDistance /
          Math.max(0.1, SCENE_FIT_MARGIN * halfHeight),
      ),
      FOCUS_MIN_ZOOM,
      this.#defaultCameraZoom,
    );
    this.#homeCameraPosition
      .copy(center)
      .addScaledVector(this.#defaultViewDirection, distance);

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

  #focusDistance(record: SpatialConversationRecord): number {
    const rect = record.item.cardElement.getBoundingClientRect();
    const width = record.item.cardElement.offsetWidth || rect.width || 190;
    const height = record.item.cardElement.offsetHeight || rect.height || 100;
    const { vertical: verticalHalfFov, horizontal: horizontalHalfFov } =
      this.#cameraHalfFovs(this.#defaultCameraZoom);
    return THREE.MathUtils.clamp(
      FOCUS_FIT_MARGIN * Math.max(
        width * record.targetScale.x * 0.5 / Math.tan(horizontalHalfFov),
        height * record.targetScale.y * 0.5 / Math.tan(verticalHalfFov),
      ),
      FOCUS_MIN_DISTANCE,
      FOCUS_MAX_DISTANCE,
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

  #cameraHalfFovs(zoom: number): {
    readonly vertical: number;
    readonly horizontal: number;
  } {
    const vertical = Math.atan(
      Math.tan(THREE.MathUtils.degToRad(this.camera.fov * 0.5)) /
        Math.max(FOCUS_MIN_ZOOM, zoom),
    );
    return {
      vertical,
      horizontal: Math.atan(
        Math.tan(vertical) * Math.max(0.1, this.camera.aspect),
      ),
    };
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

export function stepCriticalScalar(
  value: number,
  velocity: number,
  target: number,
  angularFrequency: number,
  dt: number,
  immediate = false,
  valueEpsilon = POSITION_EPSILON,
): CriticalSpringScalar {
  if (immediate) return { value: target, velocity: 0, moving: false };
  const boundedDt = THREE.MathUtils.clamp(dt, 0, 0.05);
  const delta = value - target;
  if (Math.abs(delta) <= valueEpsilon && Math.abs(velocity) <= VELOCITY_EPSILON) {
    return { value: target, velocity: 0, moving: false };
  }
  const coefficient = velocity + angularFrequency * delta;
  const decay = Math.exp(-angularFrequency * boundedDt);
  const nextDelta = (delta + coefficient * boundedDt) * decay;
  const nextVelocity = (
    velocity - angularFrequency * coefficient * boundedDt
  ) * decay;
  return {
    value: target + nextDelta,
    velocity: nextVelocity,
    moving: true,
  };
}

export function stepCriticalVector(
  value: THREE.Vector3,
  velocity: THREE.Vector3,
  target: THREE.Vector3,
  angularFrequency: number,
  dt: number,
  immediate = false,
): boolean {
  const x = stepCriticalScalar(
    value.x,
    velocity.x,
    target.x,
    angularFrequency,
    dt,
    immediate,
  );
  const y = stepCriticalScalar(
    value.y,
    velocity.y,
    target.y,
    angularFrequency,
    dt,
    immediate,
  );
  const z = stepCriticalScalar(
    value.z,
    velocity.z,
    target.z,
    angularFrequency,
    dt,
    immediate,
  );
  value.set(x.value, y.value, z.value);
  velocity.set(x.velocity, y.velocity, z.velocity);
  return x.moving || y.moving || z.moving;
}

function itemRecordKey(item: SpatialConversationItem): string | symbol {
  return item.internalKey ?? item.id;
}

function helixTarget(
  index: number,
  count: number,
  role: DomAnchorItem["role"],
): THREE.Vector3 {
  const centered = index - (count - 1) * 0.5;
  const angle = index * HELIX_ANGLE_STEP + Math.PI * 0.5;
  const roleLane = role === "user" ? -0.48 : role === "assistant" ? 0.48 : 0;
  return new THREE.Vector3(
    Math.sin(angle) * HELIX_RADIUS_X + roleLane,
    centered * HELIX_VERTICAL_STEP,
    LAYOUT_CENTER_Z + Math.cos(angle) * HELIX_RADIUS_Z,
  );
}

function sphereTarget(
  index: number,
  count: number,
  role: DomAnchorItem["role"],
): THREE.Vector3 {
  const phi = Math.acos(-1 + (2 * index + 1) / count);
  const theta = Math.sqrt(count * Math.PI) * phi;
  const roleLane = role === "user" ? -0.32 : role === "assistant" ? 0.32 : 0;
  return new THREE.Vector3(
    Math.cos(theta) * Math.sin(phi) * SPHERE_RADIUS + roleLane,
    Math.sin(theta) * Math.sin(phi) * SPHERE_RADIUS,
    LAYOUT_CENTER_Z + Math.cos(phi) * SPHERE_RADIUS,
  );
}

export function outwardFacingQuaternion(
  position: THREE.Vector3,
  outwardNormal: THREE.Vector3,
  camera: THREE.PerspectiveCamera,
): THREE.Quaternion {
  const normal = outwardNormal.clone().normalize();
  const cameraPosition = new THREE.Vector3().setFromMatrixPosition(
    camera.matrixWorld,
  );
  const cameraQuaternion = new THREE.Quaternion().setFromRotationMatrix(
    camera.matrixWorld,
  );
  const cameraUp = new THREE.Vector3(0, 1, 0).applyQuaternion(
    cameraQuaternion,
  );
  const ray = position.clone().sub(cameraPosition);
  const verticalPlaneNormal = ray.clone().cross(cameraUp);
  let up = normal.clone().cross(verticalPlaneNormal);

  // Looking exactly along the camera's vertical axis, or along the tangent
  // normal, makes the two-plane intersection degenerate. Project screen-up
  // onto the tangent plane first, then fall back to camera-right if needed.
  if (up.lengthSq() < 1e-12) {
    up = cameraUp.clone().addScaledVector(
      normal,
      -cameraUp.dot(normal),
    );
  }
  if (up.lengthSq() < 1e-12) {
    const cameraRight = new THREE.Vector3(1, 0, 0).applyQuaternion(
      cameraQuaternion,
    );
    up = normal.clone().cross(cameraRight);
  }
  up.normalize();

  // The tangent plane admits two opposite local-up directions. Resolve that
  // ambiguity in screen space so DOM top remains above DOM bottom at every
  // orbit angle, including the lower pole and the rear hemisphere.
  const projectedPositive = position.clone().add(up).project(camera);
  const projectedNegative = position.clone().sub(up).project(camera);
  if (
    Number.isFinite(projectedPositive.y) &&
    Number.isFinite(projectedNegative.y) &&
    projectedPositive.y < projectedNegative.y
  ) {
    up.negate();
  }

  const right = up.clone().cross(normal).normalize();
  up.copy(normal).cross(right).normalize();
  return new THREE.Quaternion().setFromRotationMatrix(
    new THREE.Matrix4().makeBasis(right, up, normal),
  );
}

function stepDampedQuaternion(
  value: THREE.Quaternion,
  target: THREE.Quaternion,
  angularFrequency: number,
  dt: number,
  immediate: boolean,
): boolean {
  const angle = value.angleTo(target);
  if (immediate || angle <= ORIENTATION_EPSILON) {
    value.copy(target);
    return false;
  }
  const boundedDt = THREE.MathUtils.clamp(dt, 0, 0.05);
  value.slerp(target, 1 - Math.exp(-angularFrequency * boundedDt));
  return true;
}

function prepareCard(card: HTMLElement): void {
  Object.assign(card.style, {
    position: "absolute",
    top: "0",
    left: "0",
    pointerEvents: "auto",
    transformStyle: "preserve-3d",
    transition: "border-color 160ms ease, opacity 160ms ease",
  });
}

function restoreCard(record: SpatialConversationRecord): void {
  const card = record.item.cardElement;
  card.setAttribute("style", record.originalStyle);
  card.hidden = record.originalHidden;
  if (record.originalParent === null || !record.originalParent.isConnected) {
    card.remove();
    return;
  }
  if (record.originalNextSibling?.parentNode === record.originalParent) {
    record.originalParent.insertBefore(card, record.originalNextSibling);
  } else {
    record.originalParent.appendChild(card);
  }
}

function intersects(rect: DOMRect, bounds: DOMRect): boolean {
  return rect.bottom >= bounds.top &&
    rect.top <= bounds.bottom &&
    rect.right >= bounds.left &&
    rect.left <= bounds.right;
}
