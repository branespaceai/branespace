import { describe, expect, test } from "vitest";
import { GRANT_PROFILE, GRANT_REVIEW } from "../../test-support/functionToolGrants";
import type { FunctionToolGrantRequirement } from "../contracts/functionToolGrants";
import { functionToolGrantReviewMatchesProfile as matches } from "./functionToolGrantReview";

describe("Profile permission readiness", () => {
  test("matches the saved tool-only selection and its requested allowance", () => {
    expect(matches(GRANT_REVIEW, GRANT_PROFILE, 16, 1800)).toBe(true);
    expect(matches(GRANT_REVIEW, GRANT_PROFILE, 8, 1800)).toBe(false);
    expect(matches(GRANT_REVIEW, { ...GRANT_PROFILE, revision: "changed" }, 16, 1800)).toBe(false);
  });

  test("retains native roles and Memory's own caller without accepting missing or substituted grants", () => {
    const profile = {
      ...GRANT_PROFILE,
      imageGenerationProviderId: "fixture.images",
      webSearchProviderId: "fixture.search",
      memoryMode: "bound" as const,
      memoryPluginId: "fixture.memory",
    };
    const roles = ["native_image_generation", "native_web_search", "memory_retention", "memory_embedding"] as const;
    const extra = roles.map((role, i): FunctionToolGrantRequirement => ({
      ...GRANT_REVIEW.requirements[0]!, role,
      grant: { ...GRANT_REVIEW.requirements[0]!.grant,
        callerPluginId: i < 2 ? profile.agentProviderPluginId : profile.memoryPluginId },
    }));
    const review = { ...GRANT_REVIEW, requirements: [...GRANT_REVIEW.requirements, ...extra] };
    expect(matches(review, profile, 16, 1800)).toBe(true);
    for (const altered of [
      extra.slice(0, -1), [...extra].reverse(), [...extra, extra[0]!],
      extra.map((item, i) => i < 2 ? item : { ...item, grant: { ...item.grant, callerPluginId: profile.agentProviderPluginId } }),
      extra.map((item) => ({ ...item, toolBindingId: "unselected" })),
    ]) {
      expect(matches({ ...review, requirements: [...GRANT_REVIEW.requirements, ...altered] }, profile, 16, 1800)).toBe(false);
    }
    expect(matches(review, { ...profile, memoryMode: "disabled" }, 16, 1800)).toBe(false);
    expect(matches(review, { ...profile, imageGenerationProviderId: null }, 16, 1800)).toBe(false);
  });
});
