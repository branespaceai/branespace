import { Vector3 } from "three";

export type SpatialClusterMode = "helix" | "sphere";

export interface SourceGeometry {
  readonly position: Vector3;
  readonly normal: Vector3;
}

interface SourceLandmark extends SourceGeometry {
  readonly clusterCenter: Vector3;
  readonly clusterRadius: number;
}

type PreviousSources = ReadonlyMap<string, SourceLandmark>;

function radiusFromCenter(point: Vector3, center: Vector3, mode: SpatialClusterMode): number {
  return mode === "sphere"
    ? point.distanceTo(center)
    : Math.hypot(point.x - center.x, point.z - center.z);
}

/** Retained source cards keep their bearings. A new card takes the clearest remaining direction. */
export function retainedSourceGeometry(
  sourceIds: readonly string[],
  previous: PreviousSources,
  initial: () => readonly SourceGeometry[],
  mode: SpatialClusterMode,
  center: Vector3,
  minimumDistance: number,
  primarySourceId?: string,
): readonly SourceGeometry[] {
  const slots = new Map<string, SourceGeometry>();
  for (const id of sourceIds) {
    const source = previous.get(id);
    if (source !== undefined) slots.set(id, source);
  }
  if (slots.size === 0) return initial();
  let radius = radiusFromCenter(slots.values().next().value!.position, center, mode);
  if (slots.size < sourceIds.length) {
    const candidates = initial().map((geometry, index) => {
      let clearance = Infinity;
      for (const used of slots.values()) {
        clearance = Math.min(clearance, geometry.normal.distanceToSquared(used.normal));
      }
      return { geometry, clearance, sourceId: sourceIds[index] };
    });
    const arrivals = sourceIds.filter((id) => !slots.has(id));
    arrivals.sort((a, b) => Number(b === primarySourceId) - Number(a === primarySourceId));
    for (const id of arrivals) {
      let best = 0;
      for (let i = 1; i < candidates.length; i++) {
        if (candidates[i]!.clearance > candidates[best]!.clearance) best = i;
      }
      if (mode === "sphere" && id === primarySourceId) {
        const home = candidates.findIndex((candidate) =>
          candidate.sourceId === id && candidate.clearance * radius ** 2 >= minimumDistance ** 2
        );
        if (home >= 0) best = home;
      }
      const chosen = candidates.splice(best, 1)[0]!.geometry;
      slots.set(id, chosen);
      for (const candidate of candidates) {
        candidate.clearance = Math.min(
          candidate.clearance, candidate.geometry.normal.distanceToSquared(chosen.normal),
        );
      }
    }
  }
  const ordered = sourceIds.map((id) => slots.get(id)!);
  for (let left = 0; left < ordered.length; left++) {
    for (let right = left + 1; right < ordered.length; right++) {
      const a = ordered[left]!;
      const b = ordered[right]!;
      const height = mode === "sphere" ? 0 : a.position.y - b.position.y;
      const radialGapSquared = minimumDistance ** 2 - height ** 2;
      if (radialGapSquared <= 0) continue;
      radius = Math.max(radius, Math.sqrt(radialGapSquared / a.normal.distanceToSquared(b.normal)));
    }
  }
  return ordered.map((slot) => {
    if (Math.abs(radius - radiusFromCenter(slot.position, center, mode)) < 1e-9) return slot;
    const position = center.clone().addScaledVector(slot.normal, radius);
    if (mode === "helix") position.y = slot.position.y;
    return { position, normal: slot.normal };
  });
}

interface Cluster {
  readonly sourceId: string;
  readonly geometry: SourceGeometry;
  readonly clusterRadius: number;
}

/** Move a group farther out only when its current position would overlap another group. */
export function retainedClusterCenters(
  clusters: readonly Cluster[],
  previous: PreviousSources,
  mode: SpatialClusterMode,
  center: Vector3,
  innerClearance: number,
  gap: number,
): ReadonlyMap<string, Vector3> | undefined {
  if (!clusters.some((cluster) => previous.has(cluster.sourceId))) return undefined;
  // Give unchanged landmarks their existing positions before placing growing or new groups.
  function priority(cluster: Cluster): number {
    const old = previous.get(cluster.sourceId);
    return old === undefined ? 2 : Number(cluster.clusterRadius > old.clusterRadius + 1e-9);
  }
  const placed: { center: Vector3; radius: number }[] = [];
  const centers = new Map<string, Vector3>();
  for (const cluster of [...clusters].sort((a, b) => priority(a) - priority(b))) {
    const { normal, position } = cluster.geometry;
    const origin = center.clone();
    if (mode === "helix") origin.y = position.y;
    const old = previous.get(cluster.sourceId)?.clusterCenter;
    let radius = Math.max(
      old === undefined ? 0 : radiusFromCenter(old, center, mode),
      innerClearance + cluster.clusterRadius,
    );
    // Each occupied sphere excludes one interval along this source's radial ray.
    const intervals: { start: number; end: number }[] = [];
    for (const other of placed) {
      const offset = other.center.clone().sub(origin);
      const along = offset.dot(normal);
      const perpendicularSquared = Math.max(0, offset.lengthSq() - along ** 2);
      const reachSquared = (other.radius + cluster.clusterRadius + gap) ** 2 - perpendicularSquared;
      if (reachSquared <= 0) continue;
      const reach = Math.sqrt(reachSquared);
      intervals.push({ start: along - reach, end: along + reach });
    }
    for (const { start, end } of intervals.sort((a, b) => a.start - b.start)) {
      if (radius <= start + 1e-9) break;
      radius = Math.max(radius, end);
    }
    const point = old !== undefined && Math.abs(radiusFromCenter(old, center, mode) - radius) < 1e-9
      ? old.clone()
      : origin.addScaledVector(normal, radius);
    centers.set(cluster.sourceId, point);
    placed.push({ center: point, radius: cluster.clusterRadius });
  }
  return centers;
}
