import * as THREE from "three";

export type DomAnchorRole = "user" | "assistant" | "neutral";

export interface DomAnchorItem {
  readonly id: string;
  readonly role: DomAnchorRole;
  readonly element: HTMLElement;
}

export interface SpatialPrimarySeed {
  readonly id: string;
  readonly role: DomAnchorRole;
  readonly rect: DOMRect;
  readonly readerRect: DOMRect;
  readonly visible: boolean;
}

export interface SpatialMessageAnchor {
  readonly id: string;
  readonly role: DomAnchorRole;
  readonly side: -1 | 1;
  readonly visible: boolean;
  readonly overscanOnly: boolean;
  readonly screenX: number;
  readonly screenY: number;
  readonly rect: DOMRect;
  readonly readerRect: DOMRect;
  readonly world: THREE.Vector3;
  readonly leftWorld: THREE.Vector3;
  readonly rightWorld: THREE.Vector3;
  readonly centerWorld: THREE.Vector3;
}

const READER_OVERSCAN_PX = 180;
const DIRECTION_EPSILON = 1e-6;

/**
 * Converts ordinary DOM conversation geometry into the shared Three.js
 * camera's coordinate system. It does not retain or invent semantic state.
 */
export class DomAnchorProvider {
  readonly #cameraForward = new THREE.Vector3();

  constructor(
    readonly camera: THREE.PerspectiveCamera,
    readonly canvas: HTMLCanvasElement,
    readonly worldZ = -5.3,
  ) {}

  createSeeds(
    items: readonly DomAnchorItem[],
    readerRoot: HTMLElement,
  ): readonly SpatialPrimarySeed[] {
    const readerRect = readerRoot.getBoundingClientRect();
    return items.map((item) => {
      const rect = item.element.getBoundingClientRect();
      return {
        id: item.id,
        role: item.role,
        rect,
        readerRect,
        visible: intersectsVertically(rect, readerRect),
      };
    });
  }

  createAnchors(
    items: readonly DomAnchorItem[],
    readerRoot: HTMLElement,
  ): ReadonlyMap<string, SpatialMessageAnchor> {
    const anchors = new Map<string, SpatialMessageAnchor>();
    const canvasRect = this.canvas.getBoundingClientRect();
    const readerRect = readerRoot.getBoundingClientRect();
    const overscanTop = readerRect.top - READER_OVERSCAN_PX;
    const overscanBottom = readerRect.bottom + READER_OVERSCAN_PX;

    for (const item of items) {
      const rect = item.element.getBoundingClientRect();
      if (rect.bottom < overscanTop || rect.top > overscanBottom) continue;

      const visible = intersectsVertically(rect, readerRect);
      const visibleTop = Math.max(rect.top, readerRect.top);
      const visibleBottom = Math.min(rect.bottom, readerRect.bottom);
      const screenY = visible
        ? (visibleTop + visibleBottom) * 0.5
        : clamp(rect.top + rect.height * 0.5, readerRect.top, readerRect.bottom);
      const side: -1 | 1 = item.role === "user" ? -1 : 1;
      const leftWorld = this.screenToWorldAtZ(
        rect.left,
        screenY,
        this.worldZ,
        canvasRect,
      );
      const rightWorld = this.screenToWorldAtZ(
        rect.right,
        screenY,
        this.worldZ,
        canvasRect,
      );
      const centerWorld = this.screenToWorldAtZ(
        rect.left + rect.width * 0.5,
        screenY,
        this.worldZ,
        canvasRect,
      );

      anchors.set(item.id, {
        id: item.id,
        role: item.role,
        side,
        visible,
        overscanOnly: !visible,
        screenX: side < 0 ? rect.left : rect.right,
        screenY,
        rect,
        readerRect,
        world: (side < 0 ? leftWorld : rightWorld).clone(),
        leftWorld,
        rightWorld,
        centerWorld,
      });
    }

    return anchors;
  }

  screenToWorldAtZ(
    screenX: number,
    screenY: number,
    worldZ: number,
    canvasRect = this.canvas.getBoundingClientRect(),
  ): THREE.Vector3 {
    const direction = this.unprojectDirection(screenX, screenY, canvasRect);
    if (Math.abs(direction.z) < DIRECTION_EPSILON) {
      return new THREE.Vector3(0, 0, worldZ);
    }
    const distance = (worldZ - this.camera.position.z) / direction.z;
    return this.camera.position.clone().addScaledVector(direction, distance);
  }

  screenToWorldAtCameraDepth(
    screenX: number,
    screenY: number,
    cameraDepth: number,
    canvasRect = this.canvas.getBoundingClientRect(),
  ): THREE.Vector3 {
    const direction = this.unprojectDirection(screenX, screenY, canvasRect);
    this.camera.getWorldDirection(this.#cameraForward).normalize();
    const denominator = direction.dot(this.#cameraForward);
    if (Math.abs(denominator) < DIRECTION_EPSILON) {
      return this.camera.position
        .clone()
        .addScaledVector(this.#cameraForward, cameraDepth);
    }
    return this.camera.position
      .clone()
      .addScaledVector(direction, cameraDepth / denominator);
  }

  worldPerPixelAtCameraDepth(cameraDepth: number): number {
    const rect = this.canvas.getBoundingClientRect();
    const x = rect.left + rect.width * 0.5;
    const y = rect.top + rect.height * 0.5;
    return this.screenToWorldAtCameraDepth(x, y, cameraDepth, rect).distanceTo(
      this.screenToWorldAtCameraDepth(x + 1, y, cameraDepth, rect),
    );
  }

  worldPerPixelAtZ(worldZ: number): number {
    const rect = this.canvas.getBoundingClientRect();
    const x = rect.left + rect.width * 0.5;
    const y = rect.top + rect.height * 0.5;
    return this.screenToWorldAtZ(x, y, worldZ, rect).distanceTo(
      this.screenToWorldAtZ(x + 1, y, worldZ, rect),
    );
  }

  #unprojectScratch = new THREE.Vector3();

  private unprojectDirection(
    screenX: number,
    screenY: number,
    canvasRect: DOMRect,
  ): THREE.Vector3 {
    return this.#unprojectScratch
      .set(
        ((screenX - canvasRect.left) / Math.max(1, canvasRect.width)) * 2 - 1,
        -((screenY - canvasRect.top) / Math.max(1, canvasRect.height)) * 2 + 1,
        0.5,
      )
      .unproject(this.camera)
      .sub(this.camera.position)
      .normalize()
      .clone();
  }
}

function intersectsVertically(rect: DOMRect, bounds: DOMRect): boolean {
  return rect.bottom >= bounds.top && rect.top <= bounds.bottom;
}

function clamp(value: number, minimum: number, maximum: number): number {
  return Math.min(maximum, Math.max(minimum, value));
}
