import type { SpatialRelevanceScore } from "./spatial";

const IDENTIFIER = /^[a-z][a-z0-9_]*(?:\.[a-z][a-z0-9_]*)*$/;
const DIGEST = /^sha256:[0-9a-f]{64}$/;
const DECIMAL = /^-?(?:0|[1-9][0-9]*)(?:\.[0-9]*[1-9])?$/;
const COSINE = /^-?(?:0(?:\.[0-9]*[1-9])?|1)$/;
const REQUIRED = ["value", "rankingSpaceId", "rankingSpaceDigest", "scoreSemanticsId", "scoreSemanticsDigest"];

/** Validate the same-realm score seam without guessing semantics from provider identity. */
export function validSpatialRelevanceScore(value: unknown): value is SpatialRelevanceScore {
  if (value === null || typeof value !== "object" || Array.isArray(value)) return false;
  const score = value as Record<string, unknown>;
  return REQUIRED.every(key => Object.hasOwn(score, key)) &&
    Object.keys(score).every(key => REQUIRED.includes(key) || key === "metric") &&
    typeof score.value === "string" && score.value.length <= 64 && score.value === score.value.trim() &&
    DECIMAL.test(score.value) && score.value !== "-0" &&
    (score.metric === undefined || score.metric === "cosine_similarity") &&
    (score.metric !== "cosine_similarity" || COSINE.test(score.value)) &&
    identifier(score.rankingSpaceId) && identifier(score.scoreSemanticsId) &&
    digest(score.rankingSpaceDigest) && digest(score.scoreSemanticsDigest);
}

export function validSpatialRelevanceScores(value: unknown): value is readonly (SpatialRelevanceScore | null)[] | undefined {
  return value === undefined || (Array.isArray(value) && value.length >= 1 && value.length <= 64 &&
    value.every(score => score === null || validSpatialRelevanceScore(score)));
}

function identifier(value: unknown): value is string {
  return typeof value === "string" && value.length <= 255 && value === value.trim() && IDENTIFIER.test(value);
}

function digest(value: unknown): value is string {
  return typeof value === "string" && value.length === 71 && DIGEST.test(value);
}
