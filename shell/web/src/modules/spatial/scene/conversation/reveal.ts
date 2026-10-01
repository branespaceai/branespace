import * as THREE from "three";
import type { SpatialConversationRecord } from "./cards";

/** Entering the scene from the reader: tiles bloom out of the core in reading order. */
const REVEAL_STAGGER_SECONDS = 0.045;
const REVEAL_FLASH_SECONDS = 0.32;
const REVEAL_START_SCALE = 0.2;
const REVEAL_START_TOWARD = 0.15;
/** The entry shot starts high and far; the camera spring dollies it in. */
const REVEAL_CAMERA_PULLBACK = 0.9;
const REVEAL_CAMERA_LIFT = 0.35;

export interface RevealSeed {
  readonly position: THREE.Vector3;
  readonly scale: THREE.Vector3;
  readonly visible: boolean;
}

/**
 * Places a tile for the entry transition. With a core it waits there, small
 * and unlit, for its turn in reading order; without one it starts from its
 * reader seed as before.
 */
export function startTileReveal(
  record: SpatialConversationRecord,
  seed: RevealSeed,
  core: THREE.Vector3 | undefined,
  target: THREE.Vector3 | undefined,
  index: number,
): void {
  record.revealFlashUntil = 0;
  delete record.item.cardElement.dataset.spatialReveal;
  if (core === undefined) {
    record.object.position.copy(seed.position);
    record.object.scale.copy(seed.scale);
    record.opacity = seed.visible ? 1 : 0;
    record.revealDelay = 0;
  } else {
    record.object.position.copy(core);
    if (target !== undefined) record.object.position.lerp(target, REVEAL_START_TOWARD);
    record.object.scale.copy(seed.scale).multiplyScalar(REVEAL_START_SCALE);
    record.opacity = 0;
    record.revealDelay = index * REVEAL_STAGGER_SECONDS;
    record.revealFlashUntil = -1;
  }
  record.item.cardElement.style.opacity = String(record.opacity);
}

/**
 * Advances one tile's reveal clock. Returns false while the tile still waits
 * its turn at the core; the flash flag marks the moment it starts out.
 */
export function tileMayMove(record: SpatialConversationRecord, elapsed: number): boolean {
  if (record.revealDelay > elapsed) return false;
  if (record.revealFlashUntil < 0) {
    record.revealFlashUntil = elapsed + REVEAL_FLASH_SECONDS;
    record.item.cardElement.dataset.spatialReveal = "flash";
  } else if (record.revealFlashUntil > 0 && elapsed >= record.revealFlashUntil) {
    record.revealFlashUntil = 0;
    delete record.item.cardElement.dataset.spatialReveal;
  }
  return true;
}

/** Settled or snapped: no tile keeps a flash flag behind. */
export function finishTileReveal(records: Iterable<SpatialConversationRecord>): void {
  for (const record of records) {
    record.revealFlashUntil = 0;
    delete record.item.cardElement.dataset.spatialReveal;
  }
}

/** The pulled-back, lifted camera pose the entry shot springs in from. */
export function revealCameraStart(
  camera: THREE.Camera,
  home: THREE.Vector3,
  center: THREE.Vector3,
  distance: number,
): void {
  const direction = home.clone().sub(center).normalize();
  camera.position
    .copy(home)
    .addScaledVector(direction, distance * REVEAL_CAMERA_PULLBACK)
    .add(new THREE.Vector3(0, distance * REVEAL_CAMERA_LIFT, 0));
}
