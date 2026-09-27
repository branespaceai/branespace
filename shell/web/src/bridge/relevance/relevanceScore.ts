import type { SpatialRelevanceScore } from "../../contracts/relevance/spatial";
import { validSpatialRelevanceScore } from "../../contracts/relevance/scoreValidation";

const FIELDS = ["value", "ranking_space_id", "ranking_space_digest", "score_semantics_id", "score_semantics_digest"];

/** Optional raw score metadata is not a normalized or fused ranking score. */
export function parseRelevanceScore(
  value: unknown,
  provider?: { readonly rankingSpaceId: string; readonly rankingSpaceDigest: string },
): SpatialRelevanceScore | undefined {
  if (value === undefined || value === null) return undefined;
  if (typeof value !== "object" || Array.isArray(value)) throw new TypeError("Relevance score is invalid.");
  const record = value as Record<string, unknown>;
  if (FIELDS.some(key => !Object.hasOwn(record, key)) ||
    Object.keys(record).some(key => !FIELDS.includes(key) && key !== "metric")) {
    throw new TypeError("Relevance score shape is invalid.");
  }
  const result = {
    value: record.value,
    ...(record.metric == null ? {} : { metric: record.metric }),
    rankingSpaceId: record.ranking_space_id,
    rankingSpaceDigest: record.ranking_space_digest,
    scoreSemanticsId: record.score_semantics_id,
    scoreSemanticsDigest: record.score_semantics_digest,
  };
  if (!validSpatialRelevanceScore(result)) throw new TypeError("Relevance score is invalid.");
  if (provider !== undefined && (result.rankingSpaceId !== provider.rankingSpaceId ||
    result.rankingSpaceDigest !== provider.rankingSpaceDigest)) {
    throw new TypeError("Relevance score ranking space is inconsistent.");
  }
  return Object.freeze(result);
}
