// @vitest-environment node
import { describe, expect, test } from "vitest";
import { validSpatialRelevanceScore, validSpatialRelevanceScores } from "./scoreValidation";

const score = {
  value: "0.64", metric: "cosine_similarity", rankingSpaceId: "example.space.v1",
  rankingSpaceDigest: `sha256:${"a".repeat(64)}`, scoreSemanticsId: "example.score.v1",
  scoreSemanticsDigest: `sha256:${"b".repeat(64)}`,
};

describe("spatial score metadata contract", () => {
  test.each(["-1", "-0.9", "0", "0.64", "1"])("accepts exact bounded cosine %s", value => {
    expect(validSpatialRelevanceScore({ ...score, value })).toBe(true);
  });
  test.each(["-1.0000000000000001", "1.0000000000000001", "1.1", "-0", "0.640", ".64", "1e-2", "NaN", "0.64\n", "1".repeat(65)])(
    "rejects noncanonical or out-of-range cosine %s", value => {
      expect(validSpatialRelevanceScore({ ...score, value })).toBe(false);
    },
  );
  test("does not classify an unqualified score and preserves unknown contributions", () => {
    const { metric: _metric, ...unqualified } = score;
    expect(validSpatialRelevanceScore({ ...unqualified, value: "1000" })).toBe(true);
    expect(validSpatialRelevanceScores([score, null, unqualified])).toBe(true);
    expect(validSpatialRelevanceScores(undefined)).toBe(true);
    expect(validSpatialRelevanceScores([])).toBe(false);
    expect(validSpatialRelevanceScores(Array.from({ length: 65 }, () => score))).toBe(false);
  });
  test.each([
    { metric: "cosine" }, { metric: null }, { value: 0.64 }, { rankingSpaceId: "Invalid space" },
    { rankingSpaceDigest: "sha256:a" }, { scoreSemanticsId: undefined }, { scoreSemanticsDigest: "invalid" },
    { rankingSpaceId: "x\n" }, { scoreSemanticsId: "x".repeat(256) }, { unknown: true },
  ])("rejects invalid score meaning %j", change => {
    expect(validSpatialRelevanceScore({ ...score, ...change })).toBe(false);
  });
});
