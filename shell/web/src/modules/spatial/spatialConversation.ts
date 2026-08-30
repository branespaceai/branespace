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
  readonly onPrimaryHover?: (primaryId: string | undefined) => void;
  readonly onPrimarySelect?: (primaryId: string) => void;
}

interface SpatialConversationRecord {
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
const CONTROL_MAX_DISTANCE = 72;
const CONTROL_MIN_POLAR_ANGLE = 0.24;
const CONTROL_MAX_POLAR_ANGLE = Math.PI - CONTROL_MIN_POLAR_ANGLE;
const CONTROL_SETTLE_QUIET_FRAMES = 4;
const CONTROL_MIN_TARGET_RADIUS = 12;
const CONTROL_MAX_TARGET_RADIUS = 48;
const SCENE_FIT_MARGIN = 1.16;
const SCENE_MIN_HALF_EXTENT = 2.6;
const FOCUS_MIN_DISTANCE = 5.5;
const FOCUS_MAX_DISTANCE = 12;
const FOCUS_FIT_MARGIN = 1.34;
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

  readonly #records = new Map<string, SpatialConversationRecord>();
  readonly #seedById = new Map<string, SpatialPrimarySeed>();
  readonly #defaultCameraPosition = new THREE.Vector3();
  readonly #defaultCameraQuaternion = new THREE.Quaternion();
  readonly #defaultTarget = new THREE.Vector3();
  readonly #defaultViewDirection = new THREE.Vector3();
  readonly #homeCameraPosition = new THREE.Vector3();
  readonly #homeTarget = new THREE.Vector3();
  readonly #cameraTarget = new THREE.Vector3();
  readonly #cameraTargetVelocity = new THREE.Vector3();
  readonly #cameraPositionTarget = new THREE.Vector3();
  readonly #cameraPositionVelocity = new THREE.Vector3();
  readonly #scratchNdc = new THREE.Vector3();
  readonly #scratchRight = new THREE.Vector3();
  readonly #reducedMotion: MediaQueryList | undefined;
  #externalSpatialLayout = new Map<string, THREE.Vector3>();
  #externalFitPoints: readonly THREE.Vector3[] = [];
  #mode: SpatialConversationMode = "reader";
  #interaction: SpatialConversationInteraction = {};
  #cameraIntent: "home" | "focus" | "manual" = "home";
  #focusTransition = false;
  #controlsSettling = false;
  #readerEntryTransition = false;
  #controlsQuietFrames = 0;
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
    this.#defaultTarget.copy(this.controls.target);
    this.#defaultViewDirection
      .copy(this.#defaultCameraPosition)
      .sub(this.#defaultTarget)
      .normalize();
    this.#homeCameraPosition.copy(this.#defaultCameraPosition);
    this.#homeTarget.copy(this.#defaultTarget);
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
  }

  get mode(): SpatialConversationMode {
    return this.#mode;
  }

  sync(
    items: readonly SpatialConversationItem[],
    seeds: readonly SpatialPrimarySeed[],
  ): void {
    this.setReaderSeeds(seeds);
    const desiredIds = new Set(items.map((item) => item.id));

    for (const [id, record] of this.#records) {
      if (desiredIds.has(id)) continue;
      record.abort.abort();
      record.object.removeFromParent();
      record.item.cardElement.remove();
      this.#records.delete(id);
    }

    items.forEach((item, index) => {
      const existing = this.#records.get(item.id);
      if (existing !== undefined) {
        existing.item = item;
        return;
      }

      const abort = new AbortController();
      const card = item.cardElement;
      const record: SpatialConversationRecord = {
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
        "pointerenter",
        () => {
          if (this.#mode === "reader") return;
          this.callbacks.onPrimaryHover?.(item.id);
        },
        { signal: abort.signal },
      );
      card.addEventListener(
        "pointerleave",
        () => {
          if (this.#mode === "reader") return;
          this.callbacks.onPrimaryHover?.(undefined);
        },
        { signal: abort.signal },
      );
      card.addEventListener(
        "click",
        (event) => {
          if (this.#mode === "reader") return;
          event.stopPropagation();
          this.callbacks.onPrimarySelect?.(item.id);
        },
        { signal: abort.signal },
      );
      this.scene.add(record.object);
      this.#records.set(item.id, record);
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

  setMode(mode: SpatialConversationMode): void {
    if (this.#mode === mode) return;
    const wasReader = this.#mode === "reader";
    this.#mode = mode;
    this.#focusTransition = false;
    this.controls.enabled = mode !== "reader";
    this.host.hidden = mode === "reader";
    this.host.setAttribute("aria-hidden", String(mode === "reader"));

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
    this.callbacks.onInvalidate();
  }

  setInteraction(interaction: SpatialConversationInteraction): void {
    this.#interaction = interaction;
    const selectedId = interaction.selectedPrimaryId;
    const hoveredId = selectedId === undefined
      ? interaction.hoveredPrimaryId
      : undefined;
    for (const [id, record] of this.#records) {
      record.item.cardElement.classList.toggle(
        "spatial-card--preview",
        id === hoveredId,
      );
      record.item.cardElement.classList.toggle(
        "spatial-card--selected",
        id === selectedId,
      );
      record.targetOpacity = this.#targetOpacityFor(id);
    }
    this.callbacks.onInvalidate();
  }

  /**
   * Supplies disposable presentation coordinates for full-spatial modes.
   * Missing primary IDs retain the built-in helix/sphere placement. Inputs are
   * cloned so a shared layout plan remains caller-owned.
   */
  setSpatialLayout(
    positions: ReadonlyMap<string, THREE.Vector3> | undefined,
    fitPoints: readonly THREE.Vector3[] = [],
  ): void {
    this.#externalSpatialLayout = positions === undefined
      ? new Map()
      : new Map(
        [...positions].map(([id, position]) => [id, position.clone()]),
      );
    this.#externalFitPoints = fitPoints.map((point) => point.clone());
    this.#applyLayout();
    if (this.#mode !== "reader" && this.#cameraIntent === "home") {
      this.#fitScene(false);
    }
    this.callbacks.onInvalidate();
  }

  focus(primaryId: string): boolean {
    const record = this.#records.get(primaryId);
    if (record === undefined || this.#mode === "reader") return false;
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
    this.callbacks.onInvalidate();
    return true;
  }

  focusPoint(point: THREE.Vector3): boolean {
    if (this.#mode === "reader") return false;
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
    this.callbacks.onInvalidate();
    return true;
  }

  clearFocus(): void {
    if (this.#mode === "reader") return;
    this.#settleControlMomentum();
    this.#fitScene(false);
    this.callbacks.onInvalidate();
  }

  setExternalTransform(rotationDegrees: number, zoom: number): void {
    if (this.#mode === "reader") return;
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
      if (!moving) this.#focusTransition = false;
    }

    const controlsChanged = this.#updateControls(immediate);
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
        cameraFacingQuaternion(record.object.position, this.camera.position),
      );
      moving = stepDampedQuaternion(
        record.object.quaternion,
        record.targetQuaternion,
        orientationFrequency,
        dt,
        immediate,
      ) || moving;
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

    for (const [id, record] of this.#records) {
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
      anchors.set(id, {
        id,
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
    for (const [id, record] of this.#records) {
      const card = record.item.cardElement;
      const bounds = card.getBoundingClientRect();
      const widthPixels = card.offsetWidth || bounds.width;
      const heightPixels = card.offsetHeight || bounds.height;
      record.object.updateMatrixWorld(true);
      surfaces.push({
        id,
        matrixWorld: record.object.matrixWorld,
        widthPixels,
        heightPixels,
        visible: !card.hidden && record.opacity > 0.005,
      });
    }
    return surfaces;
  }

  hasPrimary(primaryId: string): boolean {
    return this.#records.has(primaryId);
  }

  dispose(): void {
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
    this.#cameraIntent = "manual";
    this.#focusTransition = false;
    this.#controlsSettling = false;
    this.#controlsQuietFrames = 0;
    this.#cameraTargetVelocity.set(0, 0, 0);
    this.#cameraPositionVelocity.set(0, 0, 0);
  };

  #onControlsEnd = (): void => {
    this.#controlsSettling = this.controls.enableDamping;
    this.#controlsQuietFrames = 0;
    if (this.#controlsSettling) this.callbacks.onInvalidate();
  };

  #onMotionPreferenceChange = (): void => {
    this.#applyMotionPreference();
    if (!this.controls.enableDamping) this.controls.update();
    this.#controlsSettling = false;
    this.#controlsQuietFrames = 0;
    this.callbacks.onInvalidate();
  };

  #applyLayout(): void {
    const records = [...this.#records.values()];
    const count = Math.max(1, records.length);
    const centerDepth = Math.max(
      0.1,
      this.#defaultCameraPosition.distanceTo(this.#defaultTarget),
    );
    const cardScale = this.coordinates.worldPerPixelAtCameraDepth(centerDepth) * 0.82;
    records.forEach((record, index) => {
      const target = this.#externalSpatialLayout.get(record.item.id) ?? (
        this.#mode === "sphere"
          ? sphereTarget(index, count, record.item.role)
          : helixTarget(index, count, record.item.role)
      );
      record.targetPosition.copy(target);
      record.targetQuaternion.copy(
        cameraFacingQuaternion(target, this.camera.position),
      );
      record.targetScale.setScalar(cardScale);
      record.targetOpacity = this.#targetOpacityFor(record.item.id);
    });
  }

  #targetOpacityFor(primaryId: string): number {
    if (this.#interaction.focusActive === true) {
      return this.#interaction.emphasizedPrimaryIds?.has(primaryId) === true
        ? 1
        : RELATION_FOCUS_DIMMED_OPACITY;
    }
    const selectedId = this.#interaction.selectedPrimaryId;
    return selectedId === undefined || selectedId === primaryId ? 1 : 0.34;
  }

  #seedStart(
    item: SpatialConversationItem,
    index: number,
    count: number,
  ): { position: THREE.Vector3; scale: THREE.Vector3; visible: boolean } {
    const seed = this.#seedById.get(item.id);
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

  #beginCameraTransition(
    target: THREE.Vector3,
    position: THREE.Vector3,
    intent: "home" | "focus" | "manual",
    immediate: boolean,
  ): void {
    this.#cameraIntent = intent;
    this.#cameraTarget.copy(target);
    this.#cameraPositionTarget.copy(position);
    this.#cameraTargetVelocity.set(0, 0, 0);
    this.#cameraPositionVelocity.set(0, 0, 0);
    this.#controlsSettling = false;
    this.#controlsQuietFrames = 0;
    if (immediate) {
      this.camera.position.copy(position);
      this.controls.target.copy(target);
      this.#updateControls(true);
      this.#focusTransition = false;
    } else {
      this.#focusTransition = true;
    }
  }

  #fitScene(immediate: boolean): void {
    const records = [...this.#records.values()];
    const fitPoints = [
      ...records.map((record) => record.targetPosition),
      ...this.#externalFitPoints,
    ];
    if (fitPoints.length === 0) {
      this.#homeTarget.copy(this.#defaultTarget);
      this.#homeCameraPosition.copy(this.#defaultCameraPosition);
      this.controls.cursor?.copy(this.#homeTarget);
      this.controls.maxTargetRadius = CONTROL_MIN_TARGET_RADIUS;
      this.#beginCameraTransition(
        this.#homeTarget,
        this.#homeCameraPosition,
        "home",
        immediate,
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

    const verticalHalfFov = THREE.MathUtils.degToRad(
      this.camera.getEffectiveFOV() * 0.5,
    );
    const horizontalHalfFov = Math.atan(
      Math.tan(verticalHalfFov) * Math.max(0.1, this.camera.aspect),
    );
    const halfWidth = Math.max(SCENE_MIN_HALF_EXTENT, size.x * 0.5 + cardRadius);
    const halfHeight = Math.max(SCENE_MIN_HALF_EXTENT, size.y * 0.5 + cardRadius);
    const frontOffset = size.z * 0.5 + cardRadius;
    const distance = THREE.MathUtils.clamp(
      frontOffset + SCENE_FIT_MARGIN * Math.max(
        halfWidth / Math.tan(horizontalHalfFov),
        halfHeight / Math.tan(verticalHalfFov),
      ),
      CONTROL_MIN_DISTANCE,
      CONTROL_MAX_DISTANCE,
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
    );
  }

  #focusDistance(record: SpatialConversationRecord): number {
    const rect = record.item.cardElement.getBoundingClientRect();
    const width = record.item.cardElement.offsetWidth || rect.width || 190;
    const height = record.item.cardElement.offsetHeight || rect.height || 100;
    const verticalHalfFov = THREE.MathUtils.degToRad(
      this.camera.getEffectiveFOV() * 0.5,
    );
    const horizontalHalfFov = Math.atan(
      Math.tan(verticalHalfFov) * Math.max(0.1, this.camera.aspect),
    );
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
    this.#controlsSettling = false;
    this.#controlsQuietFrames = 0;
    if (immediate) {
      this.camera.position.copy(this.#defaultCameraPosition);
      this.camera.quaternion.copy(this.#defaultCameraQuaternion);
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

  #updateControls(immediate: boolean): boolean {
    if (!immediate || !this.controls.enableDamping) {
      return this.controls.update();
    }
    this.controls.enableDamping = false;
    try {
      return this.controls.update();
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

export function cameraFacingQuaternion(
  position: THREE.Vector3,
  cameraPosition: THREE.Vector3,
): THREE.Quaternion {
  const object = new THREE.Object3D();
  object.position.copy(position);
  object.up.set(0, 1, 0);
  object.lookAt(cameraPosition);
  return object.quaternion.clone();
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
