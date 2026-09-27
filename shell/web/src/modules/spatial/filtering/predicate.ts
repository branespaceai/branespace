import type { SpatialRelevanceScore } from "../../../contracts/relevance/spatial";
import { validSpatialRelevanceScore } from "../../../contracts/relevance/scoreValidation";

interface ScoredRelation {
  readonly relevanceScores?: readonly (SpatialRelevanceScore | null)[];
}

/** Unknown evidence is retained; a display filter must not fabricate a score. */
export function hasCompleteCosineScores(relation: ScoredRelation): boolean {
  const scores = relation.relevanceScores;
  return !!scores?.length && scores.every(score =>
    validSpatialRelevanceScore(score) && score.metric === "cosine_similarity");
}

/** Independent per-contribution cutoff; never fuses or reorders provider scores. */
export function meetsCosineThreshold(relation: ScoredRelation, minimum: number): boolean {
  if (!hasCompleteCosineScores(relation)) return true;
  const cutoff = BigInt(minimum.toFixed(2).replace(".", ""));
  return relation.relevanceScores!.some(score => {
    const value = score!.value;
    const decimals = value.includes(".") ? value.length - value.indexOf(".") - 1 : 0;
    // Compare canonical decimal coefficients exactly at the slider's hundredth
    // precision; Number() can round a score just below 0.64 up to the boundary.
    return BigInt(value.replace(".", "")) * 100n >= cutoff * (10n ** BigInt(decimals));
  });
}
