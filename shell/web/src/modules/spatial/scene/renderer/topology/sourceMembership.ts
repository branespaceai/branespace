import type { SpatialRendererProjection, SpatialRendererSatellite } from "../host/contracts";
import { compareOpaqueSpatialIds } from "../../geometry/spatialIdentityOrder";
import type { SpatialSourceKind } from "../../geometry/spatialClusterLayout";

export const SOURCE_PAGE_SIZE = 8;

export interface SourceMember {
  readonly key: string;
  readonly id: string;
  readonly kind: "primary" | "satellite";
  readonly title: string;
}

export function satelliteSource(item: SpatialRendererSatellite): string {
  return item.sourceId ?? (item.sessionId === undefined ? "source:related" : `conversation:${item.sessionId}`);
}

/** Only current edges to an admitted message can place a satellite in a source. */
export function sourceRelationOrder(projection: SpatialRendererProjection) {
  const anchors = new Set(projection.primary.map(item => item.id));
  const order = new Map<string, { streamOrder: number; rank: number }>();
  for (const edge of projection.relations ?? []) {
    if (!anchors.has(edge.anchorId)) continue;
    const streamOrder = edge.streamOrder ?? Number.MAX_SAFE_INTEGER;
    const rank = edge.rank ?? Number.MAX_SAFE_INTEGER;
    const previous = order.get(edge.satelliteId);
    if (!previous || streamOrder < previous.streamOrder || (streamOrder === previous.streamOrder && rank < previous.rank)) {
      order.set(edge.satelliteId, { streamOrder, rank });
    }
  }
  return order;
}

export function sourceMembers(projection: SpatialRendererProjection, sourceId: string) {
  const members = new Map<string, SourceMember & { streamOrder: number; rank: number }>();
  let title = "";
  let kind: SpatialSourceKind = "source";
  for (const [index, item] of projection.primary.entries()) {
    if ((item.sourceId ?? "conversation:current") !== sourceId) continue;
    kind = item.sourceKind ?? "conversation";
    title ||= item.sourceTitle?.trim() || "Current conversation";
    const key = `primary:${item.id}`;
    if (!members.has(key)) members.set(key, {
      key, id: item.id, kind: "primary", title: item.title || item.summary || "Message", streamOrder: 0, rank: index + 1,
    });
  }
  const order = sourceRelationOrder(projection);
  for (const item of projection.satellites ?? []) {
    const rank = order.get(item.id);
    if (satelliteSource(item) !== sourceId || !rank) continue;
    kind = item.sourceKind ?? (item.sessionId === undefined ? "source" : "conversation");
    title ||= item.sourceTitle?.trim() || (item.sessionId === undefined ? "Related source" : "Conversation");
    const key = `satellite:${item.id}`;
    if (!members.has(key)) members.set(key, {
      key, id: item.id, kind: "satellite", title: item.title || item.summary || "Related item", ...rank,
    });
  }
  return { title, kind, members: [...members.values()].sort((left, right) =>
    left.streamOrder - right.streamOrder || left.rank - right.rank || compareOpaqueSpatialIds(left.key, right.key)) };
}
