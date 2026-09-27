import { describe, expect, test } from "vitest";
import type { SpatialRelevanceScore } from "../../../contracts/relevance/spatial";
import { hasCompleteCosineScores, meetsCosineThreshold } from "./predicate";

const score = (value: string): SpatialRelevanceScore => ({
  value, metric: "cosine_similarity", rankingSpaceId: "test.space",
  rankingSpaceDigest: `sha256:${"a".repeat(64)}`, scoreSemanticsId: "test.cosine",
  scoreSemanticsDigest: `sha256:${"b".repeat(64)}`,
});

describe("cosine display cutoff", () => {
  test("uses inclusive raw cosine boundaries, including negative values", () => {
    expect(meetsCosineThreshold({ relevanceScores: [score("0.639")] }, 0.64)).toBe(false);
    expect(meetsCosineThreshold({ relevanceScores: [score("0.64")] }, 0.64)).toBe(true);
    expect(meetsCosineThreshold({ relevanceScores: [score("0.639999999999999999999")] }, 0.64)).toBe(false);
    expect(meetsCosineThreshold({ relevanceScores: [score("-0.640000000000000000001")] }, -0.64)).toBe(false);
    expect(meetsCosineThreshold({ relevanceScores: [score("1")] }, 1)).toBe(true);
    expect(meetsCosineThreshold({ relevanceScores: [score("-1")] }, -1)).toBe(true);
    expect(meetsCosineThreshold({ relevanceScores: [score("-0.5")] }, 0)).toBe(false);
  });

  test("keeps missing, opaque and partially unscored evidence visible", () => {
    for (const relation of [{}, { relevanceScores: [] }, { relevanceScores: [null] },
      { relevanceScores: [{ ...score("0.1"), metric: undefined }] },
      { relevanceScores: [score("0.1"), null] }]) {
      expect(hasCompleteCosineScores(relation)).toBe(false);
      expect(meetsCosineThreshold(relation, 0.64)).toBe(true);
    }
  });

  test("retains a target if any qualified contribution passes, without averaging", () => {
    const relation = { relevanceScores: [score("0.1"), score("0.7")] };
    expect(hasCompleteCosineScores(relation)).toBe(true);
    expect(meetsCosineThreshold(relation, 0.64)).toBe(true);
    expect(meetsCosineThreshold(relation, 0.71)).toBe(false);
  });
});
