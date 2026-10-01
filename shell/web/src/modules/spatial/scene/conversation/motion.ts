import * as THREE from "three";
import type { DomAnchorItem } from "../geometry/domAnchorProvider";

export interface CriticalSpringScalar {
  readonly value: number;
  readonly velocity: number;
  readonly moving: boolean;
}

export const LAYOUT_CENTER_Z = -9;
const HELIX_RADIUS_X = 4.65;
const HELIX_RADIUS_Z = 5.25;
const HELIX_ANGLE_STEP = 1.08;
const HELIX_VERTICAL_STEP = 0.74;
const SPHERE_RADIUS = 5.25;
export const POSITION_EPSILON = 0.0008;
const VELOCITY_EPSILON = 0.0015;
const ORIENTATION_EPSILON = 0.0008;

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

export function helixTarget(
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

export function sphereTarget(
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

export function stepDampedQuaternion(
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

/** A card that is not the focus dims to this while a relation focus is active. */
export const RELATION_FOCUS_DIMMED_OPACITY = 0.16;

/**
 * How bright a card rests: full for its own focus or emphasis, dimmed while
 * another relation focus is active, faded while another card is selected.
 */
export function cardTargetOpacity(
  record: { readonly item: { readonly id: string; readonly semanticAnchor?: boolean } },
  interaction: {
    readonly focusActive?: boolean;
    readonly emphasizedPrimaryIds?: ReadonlySet<string>;
    readonly selectedPrimaryId?: string;
  },
): number {
  if (record.item.semanticAnchor === false) return 1;
  const primaryId = record.item.id;
  if (interaction.focusActive === true) {
    return interaction.emphasizedPrimaryIds?.has(primaryId) === true
      ? 1
      : RELATION_FOCUS_DIMMED_OPACITY;
  }
  const selectedId = interaction.selectedPrimaryId;
  return selectedId === undefined || selectedId === primaryId ? 1 : 0.34;
}

/**
 * How a card faces: a billboard shares the camera's orientation, because
 * pointing every card at the camera position independently introduces
 * toe-in and roll across a wide cluster; a card with an outward normal
 * faces along it.
 */
export function cardTargetQuaternion(
  itemId: string | symbol,
  position: THREE.Vector3,
  outwardNormals: ReadonlyMap<string | symbol, THREE.Vector3>,
  camera: THREE.PerspectiveCamera,
): THREE.Quaternion {
  const outwardNormal = outwardNormals.get(itemId);
  return outwardNormal === undefined
    ? camera.getWorldQuaternion(new THREE.Quaternion())
    : outwardFacingQuaternion(position, outwardNormal, camera);
}

const TANGENT_CAMERA_POSITION = new THREE.Vector3();
const TANGENT_TO_CAMERA = new THREE.Vector3();
const TANGENT_FACING_NORMAL = new THREE.Vector3();

/** Marks which face of an outward-facing card the camera sees, for its styling. */
export function updateTangentFace(
  record: {
    readonly key: string | symbol;
    readonly item: { readonly cardElement: HTMLElement };
    readonly object: { readonly quaternion: THREE.Quaternion };
  },
  position: THREE.Vector3,
  outwardNormals: ReadonlyMap<string | symbol, THREE.Vector3>,
  camera: THREE.Camera,
): void {
  const outwardNormal = outwardNormals.get(record.key);
  if (outwardNormal === undefined) {
    if (record.item.cardElement.dataset.spatialFace !== undefined) {
      delete record.item.cardElement.dataset.spatialFace;
    }
    return;
  }
  TANGENT_CAMERA_POSITION.setFromMatrixPosition(camera.matrixWorld);
  TANGENT_TO_CAMERA.copy(TANGENT_CAMERA_POSITION).sub(position);
  TANGENT_FACING_NORMAL.set(0, 0, 1).applyQuaternion(record.object.quaternion);
  const face = TANGENT_FACING_NORMAL.dot(TANGENT_TO_CAMERA) >= 0 ? "front" : "back";
  if (record.item.cardElement.dataset.spatialFace !== face) {
    record.item.cardElement.dataset.spatialFace = face;
  }
}
