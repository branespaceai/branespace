import type { SpatialRendererProjection } from "./contracts";

/**
 * The renderer's own admission of a projection: duplicate identities are
 * dropped, a relation must join a kept message to a kept satellite, and the
 * turn and provider lists are bounded. Nothing is inferred or added.
 */
export function normalizeRendererProjection(
  projection: SpatialRendererProjection,
): SpatialRendererProjection {
  const primaryIds = new Set<string>();
  const primary = projection.primary.filter((item) => {
    if (primaryIds.has(item.id)) return false;
    primaryIds.add(item.id);
    return true;
  });
  const satelliteIds = new Set<string>();
  const satellites = (projection.satellites ?? []).filter((item) => {
    if (satelliteIds.has(item.id)) return false;
    satelliteIds.add(item.id);
    return true;
  });
  const relations = (projection.relations ?? []).filter((relation) =>
    primaryIds.has(relation.anchorId) && satelliteIds.has(relation.satelliteId)
  );
  return {
    sourcePage: projection.sourcePage,
    refreshingSourceKinds: projection.refreshingSourceKinds,
    readerRoot: projection.readerRoot,
    composerRoot: projection.composerRoot,
    primary,
    satellites,
    relations,
    turns: (projection.turns ?? []).slice(0, 64),
    bodies: (projection.bodies ?? []).slice(0, 8),
    indexing: projection.indexing,
  };
}
