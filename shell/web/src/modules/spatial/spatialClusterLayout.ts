import * as THREE from "three";
import { compareOpaqueSpatialIds } from "./spatialIdentityOrder";

export type SpatialClusterMode = "helix" | "sphere";
export type SpatialTopologyMemberKind = "primary" | "satellite";
export type SpatialSourceKind = "conversation" | "module" | "source";

export interface SpatialClusterObject {
  readonly key: string;
  readonly id: string;
  readonly kind: SpatialTopologyMemberKind;
  readonly sourceId: string;
  readonly sourceTitle: string;
  readonly sourceKind?: SpatialSourceKind;
  /** Contract lane; scores are never compared across lanes. */
  readonly streamOrder?: number;
  /** Provider rank within one contract lane. */
  readonly rank?: number;
  /** Live full-spatial card bounds in world units, when DOM-backed. */
  readonly footprintWidth?: number;
  readonly footprintHeight?: number;
}

export interface SpatialSourcePlacement {
  readonly sourceId: string;
  readonly title: string;
  readonly kind: SpatialSourceKind;
  readonly position: THREE.Vector3;
  /** Outward surface normal used to orient the source card. */
  readonly normal: THREE.Vector3;
  /** Center of this source's outer, camera-facing brane plane. */
  readonly clusterCenter: THREE.Vector3;
  readonly clusterRadius: number;
  readonly count: number;
  readonly memberKeys: readonly string[];
  /** Entire central source topology plus this source's exact outer cluster. */
  readonly focusPoints: readonly THREE.Vector3[];
}

export interface SpatialClusterLayoutPlan {
  readonly positions: ReadonlyMap<string, THREE.Vector3>;
  readonly fitPoints: readonly THREE.Vector3[];
  readonly sources: readonly SpatialSourcePlacement[];
}

export interface SpatialClusterLayoutOptions {
  /** Measured source-card bounds used to keep the central geometry readable. */
  readonly sourceFootprintWidth?: number;
  readonly sourceFootprintHeight?: number;
}

const GOLDEN_ANGLE = Math.PI * (3 - Math.sqrt(5));
const LAYOUT_CENTER = new THREE.Vector3(0, 0, -9.5);
const SOURCE_SPHERE_RADIUS_BASE = 3.7;
const SOURCE_HELIX_RADIUS_BASE = 3.5;
const SOURCE_HELIX_VERTICAL_STEP = 1.65;
const SOURCE_HELIX_MAX_VERTICAL_SPAN = 30;
const OUTER_CLUSTER_GAP = 5.25;
const BRANE_COLUMN_GAP = 3.15;
const BRANE_ROW_GAP = 1.9;
const BRANE_FOOTPRINT_GUTTER = 0.5;
const DEFAULT_BRANE_WIDTH = BRANE_COLUMN_GAP - BRANE_FOOTPRINT_GUTTER;
const DEFAULT_BRANE_HEIGHT = BRANE_ROW_GAP - BRANE_FOOTPRINT_GUTTER;
const BRANE_BOUNDS_PADDING = 1.25;
const CLUSTER_SEPARATION_GAP = 0.75;
const CLUSTER_RADIAL_STEP = 0.5;
const MAX_CLUSTER_PLACEMENT_STEPS = 512;

/**
 * Builds a disposable source-to-brane projection. Sources occupy the inner
 * sphere or helix; every source's children occupy a separate tangent plane
 * farther along that source's normal. No domain type or content heuristic is
 * used: the caller supplies only generic source identity and presentation.
 */
export function buildSpatialClusterLayout(
  objects: readonly SpatialClusterObject[],
  mode: SpatialClusterMode,
  options: SpatialClusterLayoutOptions = {},
): SpatialClusterLayoutPlan {
  if (objects.length === 0) {
    return { positions: new Map(), fitPoints: [], sources: [] };
  }

  const bySource = new Map<string, SpatialClusterObject[]>();
  for (const object of objects) {
    const sourceId = object.sourceId;
    const members = bySource.get(sourceId) ?? [];
    members.push({ ...object, sourceId });
    bySource.set(sourceId, members);
  }

  const orderedSources = [...bySource]
    .map(([sourceId, members]) => ({
      sourceId,
      members: [...members].sort(compareObjects),
    }))
    .sort((left, right) =>
      compareOpaqueSpatialIds(left.sourceId, right.sourceId)
    );
  const minimumSourceDistance = sourceMinimumDistance(options);
  const sourceGeometry = mode === "sphere"
    ? sphereSourceGeometry(orderedSources.length, minimumSourceDistance)
    : helixSourceGeometry(orderedSources.length, minimumSourceDistance);
  const positions = new Map<string, THREE.Vector3>();
  const centralSourcePoints = sourceGeometry.map((source) =>
    source.position.clone()
  );
  const fitPoints: THREE.Vector3[] = centralSourcePoints.map((point) =>
    point.clone()
  );
  const sources: SpatialSourcePlacement[] = [];

  const preparedSources = orderedSources.map(
    ({ sourceId, members }, sourceIndex) => {
      const geometry = sourceGeometry[sourceIndex] ?? {
        position: LAYOUT_CENTER.clone(),
        normal: new THREE.Vector3(0, 0, 1),
      };
      const plane = branePlaneLayout(members, geometry.normal);
      const clusterRadius = plane.offsets.reduce(
        (radius, offset, memberIndex) => Math.max(
          radius,
          offset.length() + memberHalfDiagonal(members[memberIndex]!),
        ),
        0,
      );
      return { sourceId, members, geometry, plane, clusterRadius };
    },
  );
  const placedClusters: Array<{
    readonly center: THREE.Vector3;
    readonly radius: number;
  }> = [];

  preparedSources.forEach((prepared) => {
    const { sourceId, members, geometry, plane, clusterRadius } = prepared;
    const clusterCenter = collisionFreeClusterCenter(
      geometry,
      clusterRadius,
      placedClusters,
    );
    placedClusters.push({ center: clusterCenter, radius: clusterRadius });
    members.forEach((member, memberIndex) => {
      const position = clusterCenter.clone().add(
        plane.offsets[memberIndex] ?? new THREE.Vector3(),
      );
      positions.set(member.key, position);
    });

    const clusterFocusPoints = sourceFocusPoints(
      [],
      clusterCenter,
      geometry.normal,
      members,
      plane,
    );
    const focusPoints = [
      ...centralSourcePoints.map((point) => point.clone()),
      ...clusterFocusPoints,
    ];
    fitPoints.push(...clusterFocusPoints.map((point) => point.clone()));
    const representative = members[0]!;
    sources.push({
      sourceId,
      title: normalizedSourceTitle(representative.sourceTitle),
      kind: representative.sourceKind ?? "source",
      position: geometry.position.clone(),
      normal: geometry.normal.clone(),
      clusterCenter,
      clusterRadius,
      count: members.length,
      memberKeys: members.map((member) => member.key),
      focusPoints,
    });
  });

  return { positions, fitPoints, sources };
}

interface SourceGeometry {
  readonly position: THREE.Vector3;
  readonly normal: THREE.Vector3;
}

function sphereSourceGeometry(
  count: number,
  minimumDistance: number,
): SourceGeometry[] {
  if (count === 1) {
    return [{
      position: LAYOUT_CENTER.clone().add(new THREE.Vector3(
        0,
        0,
        SOURCE_SPHERE_RADIUS_BASE,
      )),
      normal: new THREE.Vector3(0, 0, 1),
    }];
  }
  const normals = Array.from({ length: count }, (_, index) => {
    // Fibonacci-sphere placement mirrors the official CSS3D sphere example:
    // the position itself defines the outward surface normal.
    const y = 1 - (2 * index + 1) / count;
    const radial = Math.sqrt(Math.max(0, 1 - y * y));
    const theta = index * GOLDEN_ANGLE + Math.PI * 0.5;
    return new THREE.Vector3(
      Math.cos(theta) * radial,
      y,
      Math.sin(theta) * radial,
    ).normalize();
  });
  let radius = SOURCE_SPHERE_RADIUS_BASE + Math.sqrt(count) * 0.34;
  for (let left = 0; left < normals.length; left += 1) {
    for (let right = left + 1; right < normals.length; right += 1) {
      radius = Math.max(
        radius,
        minimumDistance / Math.max(
          0.001,
          normals[left]!.distanceTo(normals[right]!),
        ),
      );
    }
  }
  return normals.map((normal) => {
    return {
      position: LAYOUT_CENTER.clone().addScaledVector(normal, radius),
      normal,
    };
  });
}

function helixSourceGeometry(
  count: number,
  minimumDistance: number,
): SourceGeometry[] {
  let radius = SOURCE_HELIX_RADIUS_BASE + Math.sqrt(count) * 0.28;
  const verticalStep = Math.min(
    SOURCE_HELIX_VERTICAL_STEP,
    SOURCE_HELIX_MAX_VERTICAL_SPAN / Math.max(1, count - 1),
  );
  const angles = Array.from(
    { length: count },
    (_, index) => Math.PI * 0.5 + index * GOLDEN_ANGLE,
  );
  for (let left = 0; left < count; left += 1) {
    for (let right = left + 1; right < count; right += 1) {
      const verticalDistance = (right - left) * verticalStep;
      if (verticalDistance >= minimumDistance) continue;
      const unitChord = Math.hypot(
        Math.cos(angles[left]!) - Math.cos(angles[right]!),
        Math.sin(angles[left]!) - Math.sin(angles[right]!),
      );
      radius = Math.max(
        radius,
        Math.sqrt(minimumDistance ** 2 - verticalDistance ** 2) /
          Math.max(0.001, unitChord),
      );
    }
  }
  return Array.from({ length: count }, (_, index) => {
    const centered = index - (count - 1) * 0.5;
    const theta = angles[index]!;
    // A helix source is tangent to its cylinder. Its normal is radial rather
    // than camera-facing, so orbiting exposes the real central geometry.
    const normal = new THREE.Vector3(
      Math.cos(theta),
      0,
      Math.sin(theta),
    ).normalize();
    return {
      position: LAYOUT_CENTER.clone()
        .addScaledVector(normal, radius)
        .add(new THREE.Vector3(0, centered * verticalStep, 0)),
      normal,
    };
  });
}

function sourceMinimumDistance(options: SpatialClusterLayoutOptions): number {
  const width = normalizedFootprint(options.sourceFootprintWidth, 0);
  const height = normalizedFootprint(options.sourceFootprintHeight, 0);
  return Math.hypot(width, height) + BRANE_FOOTPRINT_GUTTER;
}

interface BranePlaneLayout {
  readonly offsets: readonly THREE.Vector3[];
  readonly tangent: THREE.Vector3;
  readonly bitangent: THREE.Vector3;
}

function branePlaneLayout(
  members: readonly SpatialClusterObject[],
  normal: THREE.Vector3,
): BranePlaneLayout {
  const count = members.length;
  const reference = Math.abs(normal.y) > 0.86
    ? new THREE.Vector3(1, 0, 0)
    : new THREE.Vector3(0, 1, 0);
  const tangent = reference.clone().cross(normal).normalize();
  const bitangent = normal.clone().cross(tangent).normalize();
  if (count <= 0) return { offsets: [], tangent, bitangent };
  const columns = Math.max(1, Math.ceil(Math.sqrt(count * 1.35)));
  const rows = Math.ceil(count / columns);
  const rowHeights = Array.from({ length: rows }, (_, row) =>
    Math.max(
      ...members
        .slice(row * columns, Math.min(count, (row + 1) * columns))
        .map(memberHeight),
    )
  );
  const totalHeight = rowHeights.reduce((sum, height) => sum + height, 0) +
    Math.max(0, rows - 1) * BRANE_FOOTPRINT_GUTTER;
  const offsets: THREE.Vector3[] = [];
  let rowTop = totalHeight * 0.5;
  for (let row = 0; row < rows; row += 1) {
    const rowMembers = members.slice(
      row * columns,
      Math.min(count, (row + 1) * columns),
    );
    const widths = rowMembers.map(memberWidth);
    const totalWidth = widths.reduce((sum, width) => sum + width, 0) +
      Math.max(0, widths.length - 1) * BRANE_FOOTPRINT_GUTTER;
    const y = rowTop - rowHeights[row]! * 0.5;
    let left = -totalWidth * 0.5;
    widths.forEach((width) => {
      const x = left + width * 0.5;
      offsets.push(
        tangent.clone().multiplyScalar(x).addScaledVector(bitangent, y),
      );
      left += width + BRANE_FOOTPRINT_GUTTER;
    });
    rowTop -= rowHeights[row]! + BRANE_FOOTPRINT_GUTTER;
  }
  return { offsets, tangent, bitangent };
}

function memberWidth(member: SpatialClusterObject): number {
  return normalizedFootprint(member.footprintWidth, DEFAULT_BRANE_WIDTH);
}

function memberHeight(member: SpatialClusterObject): number {
  return normalizedFootprint(member.footprintHeight, DEFAULT_BRANE_HEIGHT);
}

function normalizedFootprint(
  value: number | undefined,
  fallback: number,
): number {
  return value !== undefined && Number.isFinite(value) && value > 0
    ? value
    : fallback;
}

function memberHalfDiagonal(member: SpatialClusterObject): number {
  return Math.hypot(memberWidth(member), memberHeight(member)) * 0.5;
}

function collisionFreeClusterCenter(
  geometry: SourceGeometry,
  radius: number,
  placed: readonly { readonly center: THREE.Vector3; readonly radius: number }[],
): THREE.Vector3 {
  let radialDistance = OUTER_CLUSTER_GAP + radius * 0.12;
  for (let step = 0; step < MAX_CLUSTER_PLACEMENT_STEPS; step += 1) {
    const center = geometry.position.clone().addScaledVector(
      geometry.normal,
      radialDistance,
    );
    let penetration = 0;
    for (const previous of placed) {
      penetration = Math.max(
        penetration,
        radius + previous.radius + CLUSTER_SEPARATION_GAP -
          center.distanceTo(previous.center),
      );
    }
    if (penetration <= 0) return center;
    radialDistance += Math.max(CLUSTER_RADIAL_STEP, penetration + 0.1);
  }
  // Bounded source admission makes this defensive path unreachable in normal
  // operation. It remains deterministic and preserves the source normal.
  return geometry.position.clone().addScaledVector(
    geometry.normal,
    radialDistance,
  );
}

function sourceFocusPoints(
  sourcePositions: readonly THREE.Vector3[],
  clusterCenter: THREE.Vector3,
  normal: THREE.Vector3,
  members: readonly SpatialClusterObject[],
  plane: BranePlaneLayout,
): THREE.Vector3[] {
  const points = [
    ...sourcePositions.map((position) => position.clone()),
    clusterCenter.clone(),
  ];
  for (const [index, offset] of plane.offsets.entries()) {
    const position = clusterCenter.clone().add(offset);
    points.push(position);
    const member = members[index];
    if (member !== undefined) {
      const halfWidth = memberWidth(member) * 0.5;
      const halfHeight = memberHeight(member) * 0.5;
      for (const x of [-halfWidth, halfWidth]) {
        for (const y of [-halfHeight, halfHeight]) {
          points.push(
            position.clone()
              .addScaledVector(plane.tangent, x)
              .addScaledVector(plane.bitangent, y),
          );
        }
      }
    }
  }
  points.push(
    clusterCenter.clone().addScaledVector(normal, BRANE_BOUNDS_PADDING),
    clusterCenter.clone().addScaledVector(normal, -BRANE_BOUNDS_PADDING),
  );
  return points;
}

function compareObjects(
  left: SpatialClusterObject,
  right: SpatialClusterObject,
): number {
  return (left.streamOrder ?? Number.MAX_SAFE_INTEGER) -
      (right.streamOrder ?? Number.MAX_SAFE_INTEGER) ||
    (left.rank ?? Number.MAX_SAFE_INTEGER) -
      (right.rank ?? Number.MAX_SAFE_INTEGER) ||
    compareOpaqueSpatialIds(left.key, right.key) ||
    compareOpaqueSpatialIds(left.id, right.id);
}

function normalizedSourceTitle(value: string): string {
  return value.trim() || "Data source";
}
