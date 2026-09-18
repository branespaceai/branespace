import type {
  SpatialSemanticItem,
  SpatialSemanticNeighborhoodNode
} from "../../../contracts/relevance/spatial";
import { SpatialPresentationMedia } from "../media/presentationMedia";
import type { SpatialViewProjection } from "./projection";

export function mediaForItem(media: SpatialPresentationMedia, item: SpatialSemanticItem) {
  return item.target === undefined ? [] : media.previewsFor(
    {
      target: item.target,
      sourceRevision: item.sourceRevision
    }
  );
}

export function filesForItem(media: SpatialPresentationMedia, item: SpatialSemanticItem) {
  return item.target === undefined ? [] : media.filesFor(
    {
      target: item.target,
      sourceRevision: item.sourceRevision
    }
  );
}

export function mediaForSatellite(
  media: SpatialPresentationMedia,
  projection: SpatialViewProjection,
  node: SpatialSemanticNeighborhoodNode
) {
  if (projection.neighborhood === null || projection.neighborhoodFreshness !== "current")
    return [];
  return media.previewsFor(
    {
      target: {
        sessionId: node.sessionId,
        turnId: node.turnId,
        messageBraneId: node.braneId
      },
      sourceWatermark: projection.neighborhood.sourceWatermark
    }
  );
}

export function filesForSatellite(
  media: SpatialPresentationMedia,
  projection: SpatialViewProjection,
  node: SpatialSemanticNeighborhoodNode
) {
  if (projection.neighborhood === null || projection.neighborhoodFreshness !== "current")
    return [];
  return media.filesFor(
    {
      target: {
        sessionId: node.sessionId,
        turnId: node.turnId,
        messageBraneId: node.braneId
      },
      sourceWatermark: projection.neighborhood.sourceWatermark
    }
  );
}
