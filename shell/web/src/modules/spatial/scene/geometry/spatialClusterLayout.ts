import * as THREE from "three";
import { compareOpaqueSpatialIds } from "./spatialIdentityOrder";
import {
  retainedClusterCenters,
  retainedSourceGeometry,
  type SourceGeometry,
  type SpatialClusterMode,
} from "./spatialLandmarks";

export type { SpatialClusterMode } from "./spatialLandmarks";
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
  /** Bounds of this source's visible cards, or its beacon when none are placed. */
  readonly focusPoints: readonly THREE.Vector3[];
}

export interface SpatialClusterLayoutPlan {
  readonly positions: ReadonlyMap<string, THREE.Vector3>;
  /** Central source topology used for the default camera framing. */
  readonly fitPoints: readonly THREE.Vector3[];
  /** Presentation-only shell occupied by the real source nodes. */
  readonly sourceShell: {
    readonly center: THREE.Vector3;
    readonly radius: number;
  };
  readonly sources: readonly SpatialSourcePlacement[];
}

export interface SpatialClusterLayoutOptions {
  /** Measured source-card bounds used to keep the central geometry readable. */
  readonly sourceFootprintWidth?: number;
  readonly sourceFootprintHeight?: number;
  /** Last plan from this view and topology mode. */
  readonly previous?: SpatialClusterLayoutPlan;
  /** Where the renderer can place cards this frame. Source counts use all members. */
  readonly visibleMemberKeys?: ReadonlySet<string>;
  /** Stable selection order and slot count of the open source page. */
  readonly orderedMemberKeys?: readonly string[];
  readonly pageSize?: number;
}

const GOLDEN_ANGLE = Math.PI * (3 - Math.sqrt(5));
const SOURCE_AZIMUTH_OFFSET = Math.PI * 0.25;
const SOURCE_AZIMUTH_SAMPLES = 360;
const SOURCE_MIN_HOME_FACING = 0.25;
const SOURCE_MIN_HOME_RADIAL_CLEARANCE = 0.5;
// Keep source normals outside OrbitControls' polar dead zone so a focused
// child plane uses the same world-up basis as its billboard cards.
const SOURCE_MAX_ABSOLUTE_Y = Math.cos(0.3);
const LAYOUT_CENTER = new THREE.Vector3(0, 0, -9.5);
// Keep sparse, real source sets visually dense enough to read as one central
// topology. Pairwise footprint separation below still expands the shell when
// many sources need more room; this base is presentation, never cardinality.
const SOURCE_SPHERE_RADIUS_BASE = 3.2;
const SOURCE_SPHERE_RADIUS_PER_SQRT_SOURCE = 0.28;
const SOURCE_HELIX_RADIUS_BASE = 3.5;
const SOURCE_HELIX_VERTICAL_STEP = 1.65;
const SOURCE_HELIX_MAX_VERTICAL_SPAN = 30;
const OUTER_CLUSTER_GAP = 6;
const BRANE_COLUMN_GAP = 3.15;
const BRANE_ROW_GAP = 1.9;
const BRANE_FOOTPRINT_GUTTER = 0.5;
const DEFAULT_BRANE_WIDTH = BRANE_COLUMN_GAP - BRANE_FOOTPRINT_GUTTER;
const DEFAULT_BRANE_HEIGHT = BRANE_ROW_GAP - BRANE_FOOTPRINT_GUTTER;
const CLUSTER_SEPARATION_GAP = 0.75;
// Brane rows bow toward the viewer at their ends and step forward as they
// descend: a curved console rather than a flat wall. Tangent spacing is
// untouched, so billboarded cards never overlap when read along the normal.
const BRANE_ARC_MIN_RADIUS = 6;
const BRANE_ARC_RADIUS_PER_WIDTH = 1.2;
const BRANE_ROW_DEPTH_STEP = 0.35;
// The conversation being read sits where the home camera reads it: in front
// and a little below the source topology, so the globe stays the hero and the
// read cluster never becomes a wall across it. Among many sources it takes
// the Fibonacci slot nearest that elevation and the whole set turns so that
// slot faces the camera; alone, it takes this exact normal.
const PRIMARY_SOURCE_AZIMUTH = THREE.MathUtils.degToRad(25);
const PRIMARY_SOURCE_ELEVATION = THREE.MathUtils.degToRad(-15);
const PRIMARY_SOURCE_LATITUDE = Math.sin(PRIMARY_SOURCE_ELEVATION);
const PRIMARY_SOURCE_NORMAL = new THREE.Vector3(
  Math.sin(PRIMARY_SOURCE_AZIMUTH) * Math.cos(PRIMARY_SOURCE_ELEVATION),
  Math.sin(PRIMARY_SOURCE_ELEVATION),
  Math.cos(PRIMARY_SOURCE_AZIMUTH) * Math.cos(PRIMARY_SOURCE_ELEVATION),
).normalize();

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
    return {
      positions: new Map(),
      fitPoints: [],
      sourceShell: { center: LAYOUT_CENTER.clone(), radius: 0 },
      sources: [],
    };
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
  const primarySourceIndex = orderedSources.findIndex(({ members }) =>
    members.some((member) => member.kind === "primary")
  );
  const initialGeometry = () => mode === "sphere"
    ? sphereSourceGeometry(
      orderedSources.length,
      minimumSourceDistance,
      primarySourceIndex === -1 ? undefined : primarySourceIndex,
    )
    : helixSourceGeometry(orderedSources.length, minimumSourceDistance);
  const previousSources = new Map(options.previous?.sources.map((source) => [source.sourceId, source]));
  const sourceGeometry = retainedSourceGeometry(
    orderedSources.map(({ sourceId }) => sourceId), previousSources, initialGeometry,
    mode, LAYOUT_CENTER, minimumSourceDistance, orderedSources[primarySourceIndex]?.sourceId,
  );
  const positions = new Map<string, THREE.Vector3>();
  const centralSourcePoints = sourceGeometry.map(({ position }) =>
    position.clone()
  );
  const sourceRadius = sourceGeometry.reduce(
    (radius, source) => Math.max(
      radius,
      mode === "sphere"
        ? source.position.distanceTo(LAYOUT_CENTER)
        : Math.hypot(
          source.position.x - LAYOUT_CENTER.x,
          source.position.z - LAYOUT_CENTER.z,
        ),
    ),
    0,
  );
  // Sparse real samples do not bound the sphere they occupy. The six shell
  // extrema frame the intended volume without fabricating semantic objects.
  const fitPoints: THREE.Vector3[] = mode === "sphere"
    ? sphereShellExtrema(sourceRadius)
    : centralSourcePoints.map((point) => point.clone());
  const sources: SpatialSourcePlacement[] = [];

  const pageOrder = new Map(options.orderedMemberKeys?.map((key, index) => [key, index]));
  const preparedSources = orderedSources.map(({ sourceId, members: all }, index) => {
    const geometry = sourceGeometry[index]!;
    const members = options.visibleMemberKeys === undefined
      ? all
      : all.filter(({ key }) => options.visibleMemberKeys!.has(key));
    const onPage = members.length > 0 && pageOrder.has(members[0]!.key);
    if (onPage) members.sort((a, b) => pageOrder.get(a.key)! - pageOrder.get(b.key)!);
    const plane = onPage && options.pageSize !== undefined
      ? pagedBranePlane(members, geometry.normal, options.pageSize)
      : branePlaneLayout(members, geometry.normal);
    return { sourceId, all, members, geometry, plane, clusterRadius: plane.radius };
  });
  const previousCenters = retainedClusterCenters(
    preparedSources, previousSources, mode, LAYOUT_CENTER,
    sourceRadius + OUTER_CLUSTER_GAP, CLUSTER_SEPARATION_GAP,
  );
  const outerShellRadius = previousCenters === undefined ? clusterShellRadius(preparedSources, mode) : 0;

  preparedSources.forEach((prepared) => {
    const { sourceId, all, members, geometry, plane, clusterRadius } = prepared;
    const clusterCenter = previousCenters?.get(sourceId) ?? clusterCenterOnShell(
      geometry,
      outerShellRadius,
      mode,
    );
    members.forEach((member, memberIndex) => {
      const position = clusterCenter.clone().add(
        plane.offsets[memberIndex] ?? new THREE.Vector3(),
      );
      positions.set(member.key, position);
    });

    const focusPoints = members.length === 0
      ? [geometry.position.clone()]
      : sourceFocusPoints(clusterCenter, geometry.normal, members, plane);
    const representative = all[0]!;
    sources.push({
      sourceId,
      title: normalizedSourceTitle(representative.sourceTitle),
      kind: representative.sourceKind ?? "source",
      position: geometry.position.clone(),
      normal: geometry.normal.clone(),
      clusterCenter,
      clusterRadius,
      count: all.length,
      memberKeys: members.map((member) => member.key),
      focusPoints,
    });
  });

  return {
    positions,
    fitPoints,
    sourceShell: { center: LAYOUT_CENTER.clone(), radius: sourceRadius },
    sources,
  };
}

function sphereShellExtrema(radius: number): THREE.Vector3[] {
  return [
    new THREE.Vector3(radius, 0, 0),
    new THREE.Vector3(-radius, 0, 0),
    new THREE.Vector3(0, radius, 0),
    new THREE.Vector3(0, -radius, 0),
    new THREE.Vector3(0, 0, radius),
    new THREE.Vector3(0, 0, -radius),
  ].map((offset) => LAYOUT_CENTER.clone().add(offset));
}

function sphereSourceGeometry(
  count: number,
  minimumDistance: number,
  primaryIndex: number | undefined,
): SourceGeometry[] {
  if (count === 1) {
    const normal = primaryIndex === undefined
      ? new THREE.Vector3(
        Math.cos(SOURCE_AZIMUTH_OFFSET),
        0,
        Math.sin(SOURCE_AZIMUTH_OFFSET),
      ).normalize()
      : PRIMARY_SOURCE_NORMAL.clone();
    return [{
      position: LAYOUT_CENTER.clone().addScaledVector(
        normal,
        SOURCE_SPHERE_RADIUS_BASE,
      ),
      normal,
    }];
  }
  const latitudes = Array.from({ length: count }, (_, index) => {
    // Fibonacci-sphere placement mirrors the official CSS3D sphere example:
    // the position itself defines the outward surface normal.
    const y = SOURCE_MAX_ABSOLUTE_Y * (1 - (2 * index + 1) / count);
    return { y, radial: Math.sqrt(Math.max(0, 1 - y * y)) };
  });
  // Sources keep the Fibonacci set as a whole; the read conversation swaps
  // into the slot nearest its home elevation.
  const slotOf = Array.from({ length: count }, (_, index) => index);
  if (primaryIndex !== undefined) {
    let nearest = 0;
    latitudes.forEach(({ y }, index) => {
      if (
        Math.abs(y - PRIMARY_SOURCE_LATITUDE) <
          Math.abs(latitudes[nearest]!.y - PRIMARY_SOURCE_LATITUDE)
      ) {
        nearest = index;
      }
    });
    slotOf[primaryIndex] = nearest;
    slotOf[nearest] = primaryIndex;
  }
  const azimuthOffset = readableSphereAzimuth(
    latitudes,
    primaryIndex === undefined ? undefined : slotOf[primaryIndex],
  );
  const normals = slotOf.map((slot) => {
    // Start on the lateral axis. A camera-facing first normal puts the
    // usually-largest current-conversation cluster directly over the source
    // topology and makes the sphere read as a flat wall.
    const { y, radial } = latitudes[slot]!;
    const theta = slot * GOLDEN_ANGLE + azimuthOffset;
    return new THREE.Vector3(
      Math.cos(theta) * radial,
      y,
      Math.sin(theta) * radial,
    ).normalize();
  });
  let radius = SOURCE_SPHERE_RADIUS_BASE +
    Math.sqrt(count) * SOURCE_SPHERE_RADIUS_PER_SQRT_SOURCE;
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

/**
 * Rotates the whole Fibonacci set as one rigid geometry so sparse tangent
 * cards avoid both the home-view silhouette and the camera axis. Absolute Z
 * measures readable front/rear facing; the complementary lateral component
 * keeps a source and its radial outer cluster from collapsing over the globe
 * center. Pairwise distances, latitudes, radial normals, and source
 * cardinality remain unchanged.
 */
function readableSphereAzimuth(
  latitudes: readonly { readonly radial: number }[],
  primarySlot: number | undefined,
): number {
  let bestOffset = SOURCE_AZIMUTH_OFFSET;
  let bestClearanceScore = Number.NEGATIVE_INFINITY;
  let bestPrimaryFacing = Number.NEGATIVE_INFINITY;
  let bestPreferredDistance = Number.POSITIVE_INFINITY;
  // Front and rear source faces are intentionally equivalent, so the score
  // repeats after PI. Searching only that interval avoids an arbitrary
  // perspective-worse opposite tie, unless a read conversation must end up
  // in front: then the full turn is searched and its facing breaks ties.
  const span = primarySlot === undefined ? Math.PI : Math.PI * 2;
  const samples = primarySlot === undefined
    ? SOURCE_AZIMUTH_SAMPLES
    : SOURCE_AZIMUTH_SAMPLES * 2;
  for (let sample = 0; sample < samples; sample += 1) {
    const offset = sample / samples * span;
    const primaryFacing = primarySlot === undefined
      ? 0
      : Math.sin(primarySlot * GOLDEN_ANGLE + offset) *
        latitudes[primarySlot]!.radial;
    if (primarySlot !== undefined && primaryFacing <= 0) continue;
    const clearanceScore = latitudes.reduce(
      (minimum, { radial }, index) => Math.min(
        minimum,
        (() => {
          const z = Math.sin(index * GOLDEN_ANGLE + offset) * radial;
          const facing = Math.abs(z);
          const radialClearance = Math.sqrt(Math.max(0, 1 - z * z));
          return Math.min(
            facing / SOURCE_MIN_HOME_FACING,
            radialClearance / SOURCE_MIN_HOME_RADIAL_CLEARANCE,
          );
        })(),
      ),
      Number.POSITIVE_INFINITY,
    );
    const preferredDistance = circularAngleDistance(
      offset,
      SOURCE_AZIMUTH_OFFSET,
    );
    const clearanceTie = Math.abs(clearanceScore - bestClearanceScore) <= 1e-12;
    const facingTie = Math.abs(primaryFacing - bestPrimaryFacing) <= 1e-12;
    if (
      clearanceScore > bestClearanceScore + 1e-12 ||
      (clearanceTie && primaryFacing > bestPrimaryFacing + 1e-12) ||
      (clearanceTie && facingTie && preferredDistance < bestPreferredDistance)
    ) {
      bestOffset = offset;
      bestClearanceScore = clearanceScore;
      bestPrimaryFacing = primaryFacing;
      bestPreferredDistance = preferredDistance;
    }
  }
  return bestOffset;
}

function circularAngleDistance(left: number, right: number): number {
  const difference = Math.abs(left - right) % (Math.PI * 2);
  return Math.min(difference, Math.PI * 2 - difference);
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
    (_, index) => index * GOLDEN_ANGLE + SOURCE_AZIMUTH_OFFSET,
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
  readonly radius: number;
}

type CardFootprint = Pick<SpatialClusterObject, "footprintWidth" | "footprintHeight">;

/** A partially filled page reserves its remaining slots for arrivals. */
function pagedBranePlane(
  members: readonly SpatialClusterObject[],
  normal: THREE.Vector3,
  pageSize: number,
): BranePlaneLayout {
  const footprint = {
    footprintWidth: Math.max(...members.map(memberWidth)),
    footprintHeight: Math.max(...members.map(memberHeight)),
  };
  const plane = branePlaneLayout(
    Array<CardFootprint>(Math.max(pageSize, members.length)).fill(footprint),
    normal,
  );
  return { ...plane, offsets: plane.offsets.slice(0, members.length) };
}

/**
 * The in-plane frame of one source's brane plane. Child cards billboard with
 * world-up when this source is focused, so the cluster grid stays in that
 * exact camera plane and measured rectangles cannot rotate into one another
 * at high sphere latitudes. Callers that stack members on that plane must
 * use the same frame.
 */
export function branePlaneBasis(
  normal: THREE.Vector3,
): { readonly tangent: THREE.Vector3; readonly bitangent: THREE.Vector3 } {
  const tangent = new THREE.Vector3(0, 1, 0).cross(normal);
  if (tangent.lengthSq() <= Number.EPSILON) tangent.set(1, 0, 0);
  tangent.normalize();
  const bitangent = normal.clone().cross(tangent).normalize();
  return { tangent, bitangent };
}

function branePlaneLayout(
  members: readonly CardFootprint[],
  normal: THREE.Vector3,
): BranePlaneLayout {
  const count = members.length;
  const { tangent, bitangent } = branePlaneBasis(normal);
  if (count <= 0) return { offsets: [], tangent, bitangent, radius: 0 };
  let best: BranePlaneLayout | undefined;
  let bestBalance = Number.POSITIVE_INFINITY;
  for (let columns = 1; columns <= count; columns += 1) {
    const candidate = branePlaneCandidate(
      members,
      tangent,
      bitangent,
      normal,
      columns,
    );
    const balance = Math.abs(candidate.width - candidate.height);
    if (
      best === undefined ||
      candidate.radius < best.radius - 1e-9 ||
      (Math.abs(candidate.radius - best.radius) <= 1e-9 &&
        balance < bestBalance - 1e-9)
    ) {
      best = candidate;
      bestBalance = balance;
    }
  }
  return best!;
}

interface BranePlaneCandidate extends BranePlaneLayout {
  readonly width: number;
  readonly height: number;
}

function branePlaneCandidate(
  members: readonly CardFootprint[],
  tangent: THREE.Vector3,
  bitangent: THREE.Vector3,
  normal: THREE.Vector3,
  columns: number,
): BranePlaneCandidate {
  const count = members.length;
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
  const slots: { readonly x: number; readonly y: number; readonly row: number }[] = [];
  let totalWidth = 0;
  let rowTop = totalHeight * 0.5;
  for (let row = 0; row < rows; row += 1) {
    const rowMembers = members.slice(
      row * columns,
      Math.min(count, (row + 1) * columns),
    );
    const widths = rowMembers.map(memberWidth);
    const rowWidth = widths.reduce((sum, width) => sum + width, 0) +
      Math.max(0, widths.length - 1) * BRANE_FOOTPRINT_GUTTER;
    totalWidth = Math.max(totalWidth, rowWidth);
    const y = rowTop - rowHeights[row]! * 0.5;
    let left = -rowWidth * 0.5;
    widths.forEach((width) => {
      slots.push({ x: left + width * 0.5, y, row });
      left += width + BRANE_FOOTPRINT_GUTTER;
    });
    rowTop -= rowHeights[row]! + BRANE_FOOTPRINT_GUTTER;
  }
  const arcRadius = Math.max(
    BRANE_ARC_MIN_RADIUS,
    totalWidth * BRANE_ARC_RADIUS_PER_WIDTH,
  );
  const offsets = slots.map(({ x, y, row }) =>
    tangent.clone().multiplyScalar(x)
      .addScaledVector(bitangent, y)
      .addScaledVector(
        normal,
        arcRadius - Math.sqrt(Math.max(0, arcRadius * arcRadius - x * x)) +
          row * BRANE_ROW_DEPTH_STEP,
      )
  );
  const radius = offsets.reduce(
    (current, offset, memberIndex) => Math.max(
      current,
      offset.length() + memberHalfDiagonal(members[memberIndex]!),
    ),
    0,
  );
  return {
    offsets,
    tangent,
    bitangent,
    radius,
    width: totalWidth,
    height: totalHeight,
  };
}

function memberWidth(member: CardFootprint): number {
  return normalizedFootprint(member.footprintWidth, DEFAULT_BRANE_WIDTH);
}

function memberHeight(member: CardFootprint): number {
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

function memberHalfDiagonal(member: CardFootprint): number {
  return Math.hypot(memberWidth(member), memberHeight(member)) * 0.5;
}

function clusterShellRadius(
  sources: readonly {
    readonly geometry: SourceGeometry;
    readonly clusterRadius: number;
  }[],
  mode: SpatialClusterMode,
): number {
  const sourceRadius = sources.reduce(
    (radius, source) => Math.max(
      radius,
      mode === "sphere"
        ? source.geometry.position.distanceTo(LAYOUT_CENTER)
        : Math.hypot(
          source.geometry.position.x - LAYOUT_CENTER.x,
          source.geometry.position.z - LAYOUT_CENTER.z,
        ),
    ),
    0,
  );
  const maximumClusterRadius = sources.reduce(
    (maximum, source) => Math.max(maximum, source.clusterRadius),
    0,
  );
  // The nearest child card starts after the gap; placing only the cluster
  // center after it lets a large group cut back through the central sphere.
  let radius = sourceRadius + OUTER_CLUSTER_GAP + maximumClusterRadius;
  for (let left = 0; left < sources.length; left += 1) {
    for (let right = left + 1; right < sources.length; right += 1) {
      const leftSource = sources[left]!;
      const rightSource = sources[right]!;
      const requiredDistance = leftSource.clusterRadius +
        rightSource.clusterRadius + CLUSTER_SEPARATION_GAP;
      const normalDistance = leftSource.geometry.normal.distanceTo(
        rightSource.geometry.normal,
      );
      if (normalDistance <= Number.EPSILON) continue;
      if (mode === "sphere") {
        radius = Math.max(radius, requiredDistance / normalDistance);
        continue;
      }
      const verticalDistance = Math.abs(
        leftSource.geometry.position.y - rightSource.geometry.position.y,
      );
      const radialDistanceSquared = requiredDistance ** 2 -
        verticalDistance ** 2;
      if (radialDistanceSquared > 0) {
        radius = Math.max(
          radius,
          Math.sqrt(radialDistanceSquared) / normalDistance,
        );
      }
    }
  }
  return radius;
}

function clusterCenterOnShell(
  geometry: SourceGeometry,
  radius: number,
  mode: SpatialClusterMode,
): THREE.Vector3 {
  if (mode === "sphere") {
    return LAYOUT_CENTER.clone().addScaledVector(geometry.normal, radius);
  }
  return new THREE.Vector3(
    LAYOUT_CENTER.x + geometry.normal.x * radius,
    geometry.position.y,
    LAYOUT_CENTER.z + geometry.normal.z * radius,
  );
}

function sourceFocusPoints(
  clusterCenter: THREE.Vector3,
  normal: THREE.Vector3,
  members: readonly SpatialClusterObject[],
  plane: BranePlaneLayout,
): THREE.Vector3[] {
  // A partially filled last row can gain a card inside the same page bounds.
  // Measure in the board's axes so its apparent center stays put on oblique boards.
  const bounds = new THREE.Box3();
  const local = new THREE.Vector3();
  for (const [index, member] of members.entries()) {
    const offset = plane.offsets[index]!;
    const x = offset.dot(plane.tangent);
    const y = offset.dot(plane.bitangent);
    const z = offset.dot(normal);
    const halfWidth = memberWidth(member) / 2;
    const halfHeight = memberHeight(member) / 2;
    bounds.expandByPoint(local.set(x - halfWidth, y - halfHeight, z));
    bounds.expandByPoint(local.set(x + halfWidth, y + halfHeight, z));
  }
  const points: THREE.Vector3[] = [];
  for (const x of [bounds.min.x, bounds.max.x]) {
    for (const y of [bounds.min.y, bounds.max.y]) {
      for (const z of [bounds.min.z, bounds.max.z]) {
        points.push(
          clusterCenter.clone()
            .addScaledVector(plane.tangent, x)
            .addScaledVector(plane.bitangent, y)
            .addScaledVector(normal, z),
        );
      }
    }
  }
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
