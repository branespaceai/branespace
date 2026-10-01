import * as THREE from "three";
import type { SpatialConversationRecord } from "./cards";

export const CONTROL_MIN_DISTANCE = 4.5;
export const CONTROL_MAX_DISTANCE = 360;
export const CONTROL_MIN_TARGET_RADIUS = 12;
export const CONTROL_MAX_TARGET_RADIUS = 320;
const SCENE_FIT_MARGIN = 1.16;
const SCENE_MIN_HALF_EXTENT = 2.6;
export const FOCUS_MIN_DISTANCE = 5.5;
export const FOCUS_MAX_DISTANCE = 12;
const FOCUS_FIT_MARGIN = 1.1;
const FOCUS_POINT_PADDING = 1.15;
const FOCUS_MIN_ZOOM = 0.04;

export function focusPointsFrame(
  points: readonly THREE.Vector3[],
  center: THREE.Vector3,
  direction: THREE.Vector3,
  camera: THREE.PerspectiveCamera,
  defaultCameraZoom: number,
): { readonly distance: number; readonly zoom: number } {
  // Fit in the selected source's approach plane rather than around one
  // world-space bounding sphere. The latter wastes most of the viewport on
  // the source-to-cluster depth gap even though that gap points toward the
  // camera. Every supplied point remains inside the perspective frustum.
  const right = camera.up.clone().cross(direction);
  if (right.lengthSq() <= Number.EPSILON) {
    right.set(1, 0, 0).cross(direction);
  }
  right.normalize();
  const up = direction.clone().cross(right).normalize();
  const pointOffsets = points.map((point) => point.clone().sub(center));
  const rawVerticalTangent = Math.tan(
    THREE.MathUtils.degToRad(camera.fov * 0.5),
  );
  const rawHorizontalTangent = rawVerticalTangent *
    Math.max(0.1, camera.aspect);
  const defaultVerticalTangent = rawVerticalTangent /
    defaultCameraZoom;
  const defaultHorizontalTangent = rawHorizontalTangent /
    defaultCameraZoom;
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
      forwardOffset + camera.near + FOCUS_POINT_PADDING,
    );
  }
  const maximumDistance = Math.max(
    FOCUS_MIN_DISTANCE,
    Math.min(
      CONTROL_MAX_DISTANCE,
      camera.far + minimumForwardOffset - FOCUS_POINT_PADDING,
    ),
  );
  const distance = THREE.MathUtils.clamp(
    requiredDistance,
    FOCUS_MIN_DISTANCE,
    maximumDistance,
  );
  let zoom = defaultCameraZoom;
  for (const offset of pointOffsets) {
    const availableDistance = Math.max(
      0.001,
      distance - offset.dot(direction) - camera.near,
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
    defaultCameraZoom,
  );
  return { distance, zoom };
}

export function homeFrame(
  size: THREE.Vector3,
  cardRadius: number,
  camera: THREE.PerspectiveCamera,
  defaultCameraZoom: number,
): { readonly distance: number; readonly zoom: number } {
  const { vertical: verticalHalfFov, horizontal: horizontalHalfFov } =
    cameraHalfFovs(camera, defaultCameraZoom);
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
    Math.min(CONTROL_MAX_DISTANCE, camera.far - frontOffset - 1.8),
  );
  const distance = THREE.MathUtils.clamp(
    requiredDistance,
    CONTROL_MIN_DISTANCE,
    maximumDistance,
  );
  const availableProjectionDistance = Math.max(0.1, distance - frontOffset);
  const rawVerticalTangent = Math.tan(
    THREE.MathUtils.degToRad(camera.fov * 0.5),
  );
  const zoom = THREE.MathUtils.clamp(
    Math.min(
      defaultCameraZoom,
      rawVerticalTangent * Math.max(0.1, camera.aspect) *
        availableProjectionDistance /
        Math.max(0.1, SCENE_FIT_MARGIN * halfWidth),
      rawVerticalTangent * availableProjectionDistance /
        Math.max(0.1, SCENE_FIT_MARGIN * halfHeight),
    ),
    FOCUS_MIN_ZOOM,
    defaultCameraZoom,
  );
  return { distance, zoom };
}

export function cameraHalfFovs(camera: THREE.PerspectiveCamera, zoom: number): {
  readonly vertical: number;
  readonly horizontal: number;
} {
  const vertical = Math.atan(
    Math.tan(THREE.MathUtils.degToRad(camera.fov * 0.5)) /
      Math.max(FOCUS_MIN_ZOOM, zoom),
  );
  return {
    vertical,
    horizontal: Math.atan(
      Math.tan(vertical) * Math.max(0.1, camera.aspect),
    ),
  };
}

export function baseCardScale(
  defaultCameraPosition: THREE.Vector3,
  defaultTarget: THREE.Vector3,
  controlsElement: HTMLElement,
  measuredViewportHeight: number,
  camera: THREE.PerspectiveCamera,
  defaultCameraZoom: number,
): number {
  const centerDepth = Math.max(
    0.1,
    defaultCameraPosition.distanceTo(defaultTarget),
  );
  const viewportHeight = Math.max(
    1,
    controlsElement.getBoundingClientRect().height ||
      measuredViewportHeight,
  );
  const verticalHalfFov = Math.atan(
    Math.tan(THREE.MathUtils.degToRad(camera.fov * 0.5)) /
      defaultCameraZoom,
  );
  return 2 * centerDepth * Math.tan(verticalHalfFov) / viewportHeight * 0.82;
}

export function recordFocusDistance(
  record: SpatialConversationRecord,
  camera: THREE.PerspectiveCamera,
  defaultCameraZoom: number,
): number {
  const rect = record.item.cardElement.getBoundingClientRect();
  const width = record.item.cardElement.offsetWidth || rect.width || 190;
  const height = record.item.cardElement.offsetHeight || rect.height || 100;
  const { vertical: verticalHalfFov, horizontal: horizontalHalfFov } =
    cameraHalfFovs(camera, defaultCameraZoom);
  return THREE.MathUtils.clamp(
    FOCUS_FIT_MARGIN * Math.max(
      width * record.targetScale.x * 0.5 / Math.tan(horizontalHalfFov),
      height * record.targetScale.y * 0.5 / Math.tan(verticalHalfFov),
    ),
    FOCUS_MIN_DISTANCE,
    FOCUS_MAX_DISTANCE,
  );
}

/**
 * Extent of `bounds` mirrored around `center`, so an off-center topology
 * pulls the camera back rather than moving the orbit pivot.
 */
export function symmetricExtent(
  bounds: THREE.Box3,
  center: THREE.Vector3,
  target = new THREE.Vector3(),
): THREE.Vector3 {
  return target.set(
    2 * Math.max(center.x - bounds.min.x, bounds.max.x - center.x),
    2 * Math.max(center.y - bounds.min.y, bounds.max.y - center.y),
    2 * Math.max(center.z - bounds.min.z, bounds.max.z - center.z),
  );
}

/** Half-diagonal of the largest card as laid out, in world units. */
export function largestCardRadius(records: Iterable<SpatialConversationRecord>): number {
  let radius = 0;
  for (const record of records) {
    const rect = record.item.cardElement.getBoundingClientRect();
    const width = record.item.cardElement.offsetWidth || rect.width || 190;
    const height = record.item.cardElement.offsetHeight || rect.height || 100;
    radius = Math.max(
      radius,
      Math.hypot(width * record.targetScale.x, height * record.targetScale.y) * 0.5,
    );
  }
  return radius;
}
