// @vitest-environment node
import { describe, expect, test } from "vitest";
import { GRANT_PROFILE, GRANT_REVIEW } from "../../test-support/functionToolGrants";
import type { FunctionToolGrantRequirement } from "../contracts/functionTools/functionToolGrants";
import {
  CONTEXTUAL_FUNCTION_TOOLS,
  INSTRUCTION_CONTEXT_FUNCTION_TOOLS,
  UNIFIED_FUNCTION_TOOLS,
  OPTIONAL_CONTEXT_FUNCTION_TOOLS,
  TEXT_FUNCTION_TOOLS,
  type FunctionToolProfile,
} from "../contracts/functionTools/functionTools";
import { functionToolGrantReviewMatchesProfile as matches } from "./functionToolGrantReview";

describe("Profile permission readiness", () => {
  const profileScopes = [
    [TEXT_FUNCTION_TOOLS, "model.infer.tools.authority_scope.v1"],
    [CONTEXTUAL_FUNCTION_TOOLS, "model.infer.contextual_tools.authority_scope.v1"],
    [OPTIONAL_CONTEXT_FUNCTION_TOOLS, "model.infer.contextual_tools.authority_scope.v2"],
    [INSTRUCTION_CONTEXT_FUNCTION_TOOLS, "model.infer.contextual_tools.authority_scope.v3"],
    [UNIFIED_FUNCTION_TOOLS, "model.infer.contextual_tools.authority_scope.v4"],
  ] as const;

  test.each(profileScopes)("requires the exact model authority scope for %s", (executionProfile, expectedScope) => {
    const profile = { ...GRANT_PROFILE, executionProfile };
    for (const [, authorityScopeSchemaId] of profileScopes) {
      const review = {
        ...GRANT_REVIEW,
        requirements: GRANT_REVIEW.requirements.map((item, index) => index === 0
          ? { ...item, grant: { ...item.grant, authorityScopeSchemaId } }
          : item),
      };
      expect(matches(review, profile, 16, 1800)).toBe(authorityScopeSchemaId === expectedScope);
    }
  });

  test("rejects unknown execution profiles instead of inferring an authority scope", () => {
    for (const executionProfile of [
      "agent.run.sequential.future.v1",
      "agent.run.sequential.future_contextual_tools.v1",
      `${OPTIONAL_CONTEXT_FUNCTION_TOOLS}.future`,
    ]) {
      const profile = { ...GRANT_PROFILE, executionProfile } as FunctionToolProfile;
      for (const [, authorityScopeSchemaId] of profileScopes) {
        const review = {
          ...GRANT_REVIEW,
          requirements: GRANT_REVIEW.requirements.map((item, index) => index === 0
            ? { ...item, grant: { ...item.grant, authorityScopeSchemaId } }
            : item),
        };
        expect(matches(review, profile, 16, 1800)).toBe(false);
      }
    }
  });

  test("matches the saved tool-only selection and its requested allowance", () => {
    expect(matches(GRANT_REVIEW, GRANT_PROFILE, 16, 1800)).toBe(true);
    expect(matches(GRANT_REVIEW, GRANT_PROFILE, 8, 1800)).toBe(false);
    expect(matches(GRANT_REVIEW, { ...GRANT_PROFILE, revision: "changed" }, 16, 1800)).toBe(false);
  });

  test("requires both reviewed compaction recipients for the saved Profile", () => {
    const profile = { ...GRANT_PROFILE, compactionProviderId: "fixture.compact.default", compactionProviderPluginId: "fixture.compact" };
    const model = GRANT_REVIEW.requirements[0]!;
    const compact: FunctionToolGrantRequirement = { ...model, role: "context_compaction", destination: profile.compactionProviderId };
    const summary: FunctionToolGrantRequirement = { ...model, role: "compaction_summary", grant: { ...model.grant, callerPluginId: profile.compactionProviderPluginId } };
    const requirements = [...GRANT_REVIEW.requirements.slice(0, 2), compact, summary, ...GRANT_REVIEW.requirements.slice(2)];
    expect(matches({ ...GRANT_REVIEW, requirements }, profile, 16, 1800)).toBe(true);
    expect(matches(GRANT_REVIEW, profile, 16, 1800)).toBe(false);
    for (const altered of [
      requirements.filter(item => item !== summary),
      requirements.map(item => item === compact ? { ...compact, destination: "other.compactor" } : item),
      requirements.map(item => item === summary ? { ...summary, grant: { ...summary.grant, callerPluginId: profile.agentProviderPluginId } } : item),
      requirements.map(item => item === summary ? { ...summary, destination: "other.model" } : item),
    ]) expect(matches({ ...GRANT_REVIEW, requirements: altered }, profile, 16, 1800)).toBe(false);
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
