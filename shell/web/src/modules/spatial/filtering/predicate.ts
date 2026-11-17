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

/** Orders two canonical decimals exactly; Number() ties scores that differ past 17 digits. */
function compareDecimals(a: string, b: string): number {
  const places = (value: string) => value.includes(".") ? value.length - value.indexOf(".") - 1 : 0;
  const scale = Math.max(places(a), places(b));
  const coefficient = (value: string) => BigInt(value.replace(".", "")) * 10n ** BigInt(scale - places(value));
  const difference = coefficient(a) - coefficient(b);
  return difference > 0n ? 1 : difference < 0n ? -1 : 0;
}

/** The strongest declared cosine contribution's own decimal; none without complete cosine evidence. */
export function bestCosineScore(relation: ScoredRelation): string | undefined {
  if (!hasCompleteCosineScores(relation)) return undefined;
  return relation.relevanceScores!.reduce((best, score) =>
    compareDecimals(score!.value, best!.value) > 0 ? score : best)!.value;
}

/**
 * Each target's strongest declared cosine score over every relation that reaches it, so a
 * card placed by one relation and kept visible by a stronger one states the stronger score.
 */
export function strongestCosineScores(
  relations: readonly { readonly satelliteId: string; readonly edge: ScoredRelation }[],
): ReadonlyMap<string, string> {
  const strongest = new Map<string, string>();
  for (const { satelliteId, edge } of relations) {
    const score = bestCosineScore(edge);
    const current = strongest.get(satelliteId);
    if (score !== undefined && (current === undefined || compareDecimals(score, current) > 0))
      strongest.set(satelliteId, score);
  }
  return strongest;
}

/**
 * A cosine decimal shown to two places, rounded down exactly, so a card that reads
 * 0.64 always passes a 0.64 cutoff and a card hidden at it never reads 0.64.
 */
export function floorCosineHundredths(value: string): string {
  const negative = value.startsWith("-");
  const [whole = "0", fraction = ""] = value.replace(/^[-+]/u, "").split(".");
  let hundredths = BigInt(whole + `${fraction}00`.slice(0, 2));
  if (negative && /[1-9]/u.test(fraction.slice(2))) hundredths += 1n;
  const digits = hundredths.toString().padStart(3, "0");
  const shown = `${digits.slice(0, -2)}.${digits.slice(-2)}`;
  return negative && hundredths !== 0n ? `-${shown}` : shown;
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
