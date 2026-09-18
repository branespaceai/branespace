import type { SpatialSemanticNavigationTarget } from "../../../contracts/relevance/spatial";

export interface SpatialMediaTarget {
  readonly target: SpatialSemanticNavigationTarget;
  readonly sourceRevision?: number;
  readonly sourceWatermark?: number;
}

export interface SpatialMediaPreview {
  readonly versionId: string;
  readonly displayName: string;
  readonly mediaType: string;
  readonly contentSizeBytes: number;
  readonly url: string;
  readonly image: HTMLImageElement;
}

export interface SpatialMediaPreviewBatch {
  readonly previews: readonly SpatialMediaPreview[];
  readonly decodePoisoned: boolean;
}

