// @vitest-environment node
import { describe, expect, test } from "vitest";
import type { SpatialRelevanceScore } from "../../../contracts/relevance/spatial";
import { bestCosineScore, floorCosineHundredths, hasCompleteCosineScores, meetsCosineThreshold, strongestCosineScores }
  from "./predicate";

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

  test("shows the strongest declared cosine score, and none without complete cosine evidence", () => {
    expect(bestCosineScore({ relevanceScores: [score("0.71"), score("0.83")] })).toBe("0.83");
    expect(bestCosineScore({ relevanceScores: [score("-0.13")] })).toBe("-0.13");
    for (const relation of [{}, { relevanceScores: [] }, { relevanceScores: [score("0.9"), null] },
      { relevanceScores: [{ ...score("0.9"), metric: undefined }] }]) {
      expect(bestCosineScore(relation)).toBeUndefined();
    }
  });

  test("shows a score to two places rounded down, so the label agrees with the cutoff", () => {
    for (const [value, shown] of [["0.83", "0.83"], ["0.6499", "0.64"], ["0.645", "0.64"], ["0.5", "0.50"],
      ["1", "1.00"], ["-0.13", "-0.13"], ["-0.645", "-0.65"], ["-0.001", "-0.01"], ["0.001", "0.00"], ["-0", "0.00"]]) {
      expect(floorCosineHundredths(value!)).toBe(shown);
    }
    // A card that reads 0.64 passes a 0.64 cutoff; one hidden at 0.65 never reads 0.65.
    expect(meetsCosineThreshold({ relevanceScores: [score("0.6499")] }, 0.64)).toBe(true);
    expect(meetsCosineThreshold({ relevanceScores: [score("0.6499")] }, 0.65)).toBe(false);
  });

  test("compares scores exactly, and states each target's strongest score over all its relations", () => {
    // Equal as doubles, different as decimals: the larger one wins, so a card the 0.64 cutoff
    // admits never reads 0.63.
    for (const pair of [["0.6399999999999999999", "0.64"], ["0.64", "0.6399999999999999999"]]) {
      expect(bestCosineScore({ relevanceScores: pair.map(score) })).toBe("0.64");
    }
    expect(bestCosineScore({ relevanceScores: [score("-0.5"), score("-0.25")] })).toBe("-0.25");
    const strongest = strongestCosineScores([
      { satelliteId: "a", edge: { relevanceScores: [score("0.7")] } },
      { satelliteId: "a", edge: { relevanceScores: [score("0.9")] } },
      { satelliteId: "a", edge: {} },
      { satelliteId: "b", edge: { relevanceScores: [score("0.64")] } },
      { satelliteId: "b", edge: { relevanceScores: [score("0.6399999999999999999")] } },
      { satelliteId: "c", edge: {} },
    ]);
    expect([...strongest]).toEqual([["a", "0.9"], ["b", "0.64"]]);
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
