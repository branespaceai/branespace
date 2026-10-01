import type * as THREE from "three";
import type {
  SpatialClusterLayoutPlan,
  SpatialSourcePlacement,
} from "../../geometry/spatialClusterLayout";

/** Where a topology plan puts every rendered brane and source card. */
export interface SpatialLayoutMaps {
  readonly satellitePositions: Map<string, THREE.Vector3>;
  readonly conversationPositions: Map<string | symbol, THREE.Vector3>;
  readonly outwardNormals: Map<string | symbol, THREE.Vector3>;
  /** The source whose members are the read conversation's own messages. */
  readonly readSource: SpatialSourcePlacement | undefined;
}

/**
 * Splits a plan's positions by the layer that moves them: satellites for
 * the particle field, primaries and source cards for the conversation, with
 * the outward normal each source card faces. A brane the plan does not
 * place is left to its layer's own fallback.
 */
export function spatialLayoutMaps(
  plan: SpatialClusterLayoutPlan,
  projection: {
    readonly primary: readonly { readonly id: string }[];
    readonly satellites?: readonly { readonly id: string }[];
  },
  internalKeyFor: (sourceId: string) => symbol | undefined,
): SpatialLayoutMaps {
  const satellitePositions = new Map<string, THREE.Vector3>();
  const conversationPositions = new Map<string | symbol, THREE.Vector3>();
  const outwardNormals = new Map<string | symbol, THREE.Vector3>();
  for (const item of projection.primary) {
    const position = plan.positions.get(`primary:${item.id}`);
    if (position !== undefined) conversationPositions.set(item.id, position);
  }
  for (const item of projection.satellites ?? []) {
    const position = plan.positions.get(`satellite:${item.id}`);
    if (position !== undefined) satellitePositions.set(item.id, position);
  }
  for (const source of plan.sources) {
    const internalKey = internalKeyFor(source.sourceId);
    if (internalKey === undefined) continue;
    conversationPositions.set(internalKey, source.position);
    outwardNormals.set(internalKey, source.normal);
  }
  const readSource = plan.sources.find((source) =>
    source.memberKeys.some((key) => key.startsWith("primary:"))
  );
  return { satellitePositions, conversationPositions, outwardNormals, readSource };
}

/** A source id survives a new plan only while the plan still holds that source. */
export function retainedSourceId(
  plan: SpatialClusterLayoutPlan,
  sourceId: string | undefined,
): string | undefined {
  return sourceId !== undefined && plan.sources.some((source) => source.sourceId === sourceId)
    ? sourceId
    : undefined;
}
