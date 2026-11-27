import {
  type AgenticSpatialSurfaceV3,
  type SpatialSemanticFilePreview,
  type SpatialSemanticNeighborhoodNode
} from "../../../contracts/relevance/spatial";
import { SpatialPresentationMedia } from "../media/presentationMedia";
import type { SpatialMediaPreview } from "../media/types";
import type { SpatialRendererFile, SpatialRendererMedia, SpatialRendererPrimary, SpatialRendererProjection, SpatialRendererProviderBody, SpatialRendererRelation, SpatialRendererSatellite, SpatialRendererTurn } from "../scene/renderer/host/contracts";
import { domainRecordTargetIdentity } from "../records/neighborhoodPages";
import { spatialHeadline } from "../text/spatialText";
import { semanticSourceNotice } from "./sourceNotice";
import { SpatialCards } from "./cards";
import { compactSemanticIdentity } from "./dom";
import { filesForItem, filesForSatellite, mediaForItem, mediaForSatellite } from "./media";
import type { SpatialViewProjection } from "./projection";

export function rendererProjection(
  view: SpatialViewProjection,
  surface: AgenticSpatialSurfaceV3,
  cards: SpatialCards,
  media: SpatialPresentationMedia,
  conversationName?: (sessionId: string) => string | undefined,
): SpatialRendererProjection {
  const primary: SpatialRendererPrimary[] = [];
  const primaryIdByBraneId = new Map<string, string>();
  const semanticFocus = surface.getSemanticFocus?.();
  const currentSessionId = semanticFocus?.sessionId ??
    view.neighborhood?.focusSessionId ??
    view.domainRecordNeighborhood?.focusSessionId ??
    `view:${surface.viewId}`;
  const currentSourceTitle = semanticFocus?.sourceTitle ??
    "Current conversation";
  for (const item of view.items) {
    const card = cards.primary.get(item.id);
    if (card === undefined) {
      continue;
    }
    primary.push({
      id: item.id,
      type: item.type,
      role: item.role,
      title: item.title,
      summary: item.summary,
      createdAt: item.createdAt,
      braneId: item.braneId,
      turnId: item.target?.turnId,
      sourceId: `conversation:${item.target?.sessionId ?? currentSessionId}`,
      sourceTitle: currentSourceTitle,
      sourceKind: "conversation",
      media: spatialRendererMedia(mediaForItem(media, item)),
      files: spatialRendererFiles(filesForItem(media, item)),
      element: item.element,
      cardElement: card,
    });
    if (item.braneId !== undefined) {
      primaryIdByBraneId.set(item.braneId, item.id);
    }
  }
  // Retain an invalidated projection only in the explicitly stale Related
  // list. Semantic particles are eligible presentation targets only while
  // the exact Core projection is current.
  const satelliteCandidates: SpatialRendererSatellite[] = [];
  if (view.neighborhoodFreshness === "current") {
    satelliteCandidates.push(...[...view.satelliteById.values()].map((node) => ({
      ...spatialSatelliteMedia(mediaForSatellite(media, view, node)),
      id: node.braneId,
      type: node.role === "user" ? "Related question" : "Related response",
      title: spatialHeadline(node.title, node.summary).lead,
      summary: spatialHeadline(node.title, node.summary).rest,
      role: node.role,
      accent: accentForRole(node.role),
      sessionId: node.sessionId,
      sourceId: `conversation:${node.sessionId}`,
      sourceTitle: conversationName?.(node.sessionId)?.trim() || `Conversation ${compactSemanticIdentity(node.sessionId)}`,
      sourceKind: "conversation" as const,
      media: spatialRendererMedia(mediaForSatellite(media, view, node)),
      files: spatialRendererFiles(filesForSatellite(media, view, node)),
      readerElement: cards.messages.get(node.braneId),
    })));
  }
  if (view.domainRecordFreshness === "current") {
    satelliteCandidates.push(...[...view.domainRecordTargetById.values()].map((target) => ({
      id: target.id,
      type: target.typeLabel,
      title: target.node.label,
      summary: target.node.summary,
      role: "neutral" as const,
      accent: accentForRole("neutral"),
      sourceId: `module:${target.declaringPluginId}`,
      sourceTitle: target.sourceTitle,
      sourceKind: "module" as const,
      readerElement: cards.records.get(target.id),
    })));
  }
  const relations: SpatialRendererRelation[] = [];
  for (const edge of view.neighborhoodFreshness === "current"
    ? (view.neighborhood?.edges ?? [])
    : []) {
    const sourcePrimary = primaryIdByBraneId.get(edge.sourceBraneId);
    if (sourcePrimary !== undefined &&
      view.satelliteById.has(edge.targetBraneId)) {
      relations.push({
        anchorId: sourcePrimary,
        satelliteId: edge.targetBraneId,
        similarity: edge.score,
        rank: edge.rank,
        streamOrder: 0,
      });
    }
  }
  if (view.domainRecordFreshness === "current") {
    for (const edge of view.domainRecordNeighborhood?.edges ?? []) {
      const sourcePrimary = primaryIdByBraneId.get(edge.sourceBraneId);
      const targetIdentity = domainRecordTargetIdentity(
        edge.targetRecordTypeId,
        edge.targetRecordId,
        edge.targetRevision
      );
      if (sourcePrimary !== undefined &&
        view.domainRecordTargetById.has(targetIdentity)) {
        relations.push({
          anchorId: sourcePrimary,
          satelliteId: targetIdentity,
          similarity: edge.score,
          rank: edge.rank,
          streamOrder: 1,
        });
      }
    }
  }
  const connectedSatelliteIds = new Set(relations.map((relation) => relation.satelliteId));
  const satellites = satelliteCandidates.filter(
    (satellite) => connectedSatelliteIds.has(satellite.id)
  );
  const turns: SpatialRendererTurn[] = (view.turnFacts ?? []).map((fact) => ({ ...fact }));
  const bodies: SpatialRendererProviderBody[] = (view.providerBodies ?? []).map((body) => ({ ...body }));
  const projection: SpatialRendererProjection = {
    readerRoot: surface.readerRoot,
    composerRoot: surface.composerRoot,
    primary,
    satellites,
    relations,
    turns,
    bodies,
    refreshingSourceKinds: [
      ...(view.neighborhoodFreshness === "refreshing" ? ["conversation" as const] : []),
      ...(view.domainRecordFreshness === "refreshing" ? ["module" as const] : []),
    ],
    // Core's own word on whether relevance work is still pending here.
    indexing: { pending: semanticSourceNotice(view, undefined, () => false).pending !== "" },
  };
  return projection;
}

export function spatialSatelliteMedia(
  media: readonly SpatialMediaPreview[]
): Pick<SpatialRendererSatellite, "thumbnail" | "thumbnailIdentity"> {
  const preview = media[0];
  return preview === undefined
    ? {}
    : {
      thumbnail: preview.image,
      thumbnailIdentity: preview.versionId,
    };
}

export function spatialRendererMedia(
  media: readonly SpatialMediaPreview[]
): readonly SpatialRendererMedia[] {
  return media.map((preview) => ({
    identity: preview.versionId,
    displayName: preview.displayName,
    url: preview.url,
  }));
}

export function spatialRendererFiles(
  files: readonly SpatialSemanticFilePreview[]
): readonly SpatialRendererFile[] {
  return files.map((file) => ({
    identity: file.versionId,
    displayName: file.displayName,
    mediaType: file.mediaType,
  }));
}

export function accentForRole(role: SpatialSemanticNeighborhoodNode["role"]): string {
  if (role === "user") {
    return "#d5ccec";
  }
  if (role === "assistant") {
    return "#b1d1bc";
  }
  return "#9a9ca9";
}
