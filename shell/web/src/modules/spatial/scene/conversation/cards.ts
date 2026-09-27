import * as THREE from "three";
import { CSS3DObject } from "three/addons/renderers/CSS3DRenderer.js";
import type { DomAnchorProvider, SpatialMessageAnchor, SpatialPrimarySeed } from "../geometry/domAnchorProvider";
import type { SpatialPrimaryDepthSurface } from "../geometry/primaryCardDepthField";
import type { SpatialConversationCallbacks, SpatialConversationItem } from "./contracts";

export interface SpatialConversationRecord {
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
  /** Seconds after scene entry before this tile starts to materialize. */
  revealDelay: number;
  /** Entry clock at which this tile's materialization flash ends; -1 = not started. */
  revealFlashUntil: number;
}

const SPATIAL_OVERSCAN_PX = 180;

/** Owns CSS3D card identity, DOM custody, and event lifetimes. */
export class SpatialConversationCards {
  readonly #seedById = new Map<string, SpatialPrimarySeed>();
  readonly #records = new Map<string | symbol, SpatialConversationRecord>();
  readonly #scratchNdc = new THREE.Vector3();
  readonly #scratchRight = new THREE.Vector3();

  constructor(
    readonly scene: THREE.Scene,
    readonly host: HTMLDivElement,
    readonly coordinates: DomAnchorProvider,
    readonly callbacks: SpatialConversationCallbacks,
    readonly isReader: () => boolean,
  ) {}

  get records(): ReadonlyMap<string | symbol, SpatialConversationRecord> {
    return this.#records;
  }

  setReaderSeeds(seeds: readonly SpatialPrimarySeed[]): void {
    this.#seedById.clear();
    for (const seed of seeds) this.#seedById.set(seed.id, seed);
  }

  seedStart(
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

  sync(
    items: readonly SpatialConversationItem[],
  ): void {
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
        revealDelay: 0,
        revealFlashUntil: 0,
      };
      record.object.name = `spatial-primary:${item.id}`;
      prepareCard(card);
      const seedStart = this.seedStart(item, index, items.length);
      record.object.position.copy(seedStart.position);
      record.object.scale.copy(seedStart.scale);
      record.opacity = seedStart.visible ? 1 : 0;
      card.style.opacity = String(record.opacity);
      card.hidden = this.isReader();
      card.addEventListener(
        "pointerdown",
        (event) => event.stopPropagation(),
        { signal: abort.signal },
      );
      card.addEventListener(
        "pointerenter",
        () => {
          if (this.isReader()) return;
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
          if (this.isReader()) return;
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
          if (this.isReader()) return;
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
          if (this.isReader()) return;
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
          if (this.isReader()) return;
          event.stopPropagation();
          this.callbacks.onPrimarySelect?.(item.id, item.internalKey);
        },
        { signal: abort.signal },
      );
      this.scene.add(record.object);
      this.#records.set(key, record);
    });

  }

  getAnchors(
    camera: THREE.PerspectiveCamera,
    viewportRect: DOMRect,
  ): ReadonlyMap<string, SpatialMessageAnchor> {
    const anchors = new Map<string, SpatialMessageAnchor>();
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
        .project(camera);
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

  dispose(): void {
    for (const record of this.#records.values()) {
      record.abort.abort();
      record.object.removeFromParent();
      restoreCard(record);
    }
    this.#records.clear();
  }
}

function itemRecordKey(item: SpatialConversationItem): string | symbol {
  return item.internalKey ?? item.id;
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
