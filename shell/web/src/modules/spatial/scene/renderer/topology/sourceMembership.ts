import type { SpatialRendererPrimary, SpatialRendererProjection, SpatialRendererSatellite } from "../host/contracts";
import { compareOpaqueSpatialIds } from "../../geometry/spatialIdentityOrder";
import type { SpatialSourceKind, SpatialSourcePlacement } from "../../geometry/spatialClusterLayout";
import { plainSpatialText, spatialHeadline } from "../../../text/spatialText";

export const SOURCE_PAGE_SIZE = 8;

export function sourceForMember(sources: readonly SpatialSourcePlacement[], key: string | undefined) {
  return key === undefined ? undefined : sources.find(source => source.memberKeys.includes(key))?.sourceId;
}

export function emphasizedSourceMembers(
  sources: readonly SpatialSourcePlacement[],
  sourceIds: readonly (string | undefined)[],
) {
  const emphasizedPrimaryIds = new Set<string>();
  const emphasizedSatelliteIds = new Set<string>();
  for (const source of sources) {
    if (!sourceIds.includes(source.sourceId)) continue;
    for (const key of source.memberKeys) {
      if (key.startsWith("primary:")) emphasizedPrimaryIds.add(key.slice("primary:".length));
      else if (key.startsWith("satellite:")) emphasizedSatelliteIds.add(key.slice("satellite:".length));
    }
  }
  return { emphasizedPrimaryIds, emphasizedSatelliteIds };
}

export interface SourceMember {
  readonly key: string;
  readonly id: string;
  readonly kind: "primary" | "satellite";
  readonly title: string;
  readonly summary: string;
  readonly speaker?: "You" | "Assistant";
}

function navigationText(item: SpatialRendererPrimary | SpatialRendererSatellite, fallback: string) {
  const speaker = item.role === "user" ? "You" as const : item.role === "assistant" ? "Assistant" as const : undefined;
  // A related chat message can carry its conversation's title. The panel already displays that title.
  const sourceLabel = speaker && item.sourceTitle === item.title && item.summary.trim() !== "";
  const { lead, rest } = spatialHeadline(sourceLabel ? "" : item.title, item.summary, 96, 160);
  const file = item.files?.[0]?.displayName ?? item.media?.[0]?.displayName;
  return { title: lead || plainSpatialText(file ?? "") || fallback, summary: rest, speaker };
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
      key, id: item.id, kind: "primary", ...navigationText(item, "Message"), streamOrder: 0, rank: index + 1,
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
      key, id: item.id, kind: "satellite", ...navigationText(item, "Related item"), ...rank,
    });
  }
  return { title, kind, members: [...members.values()].sort((left, right) =>
    left.streamOrder - right.streamOrder || left.rank - right.rank || compareOpaqueSpatialIds(left.key, right.key)) };
}
