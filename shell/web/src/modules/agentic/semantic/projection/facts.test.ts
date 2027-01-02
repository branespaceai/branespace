// @vitest-environment node
import { describe, expect, test } from "vitest";
import type { ModelOnlyRunAuthority } from "../../../../contracts/agents/agentic";
import { GRANT_PROFILE, GRANT_REVIEW } from "../../../../../test-support/functionToolGrants";
import { spatialProviderBodies, spatialTurnFacts } from "./facts";
import { sessionFixture, turnFixture } from "./testFixtures";

function authorityFixture(values: Partial<ModelOnlyRunAuthority> = {}): ModelOnlyRunAuthority {
  return {
    operation: "inspect",
    state: "active",
    reason: "active",
    agentProviderId: "agent-provider",
    agentProviderPluginId: "agent-plugin",
    modelProviderId: "openai-provider",
    modelProviderPluginId: "ai.branespace.provider.openai",
    modelId: "gpt",
    providerClass: "cloud_api",
    dataEgressClass: "external_provider",
    connectionTypeId: "openai.account",
    callerPluginId: "agent-plugin",
    capabilityName: "model.infer",
    riskClass: "high",
    executionProfile: "agent.run.single_move.conversation_history.contextual.v1",
    bindingDigest: "sha256:binding",
    requiredGrants: [],
    conjunctionActive: true,
    alreadyGranted: true,
    reactivated: false,
    grantFound: true,
    alreadyRevoked: false,
    ...values,
  };
}

describe("spatial fact builders", () => {
  test("reduces turns to identity, state, model and observed tool activity", () => {
    const running = turnFixture({
      turnId: "live",
      state: "running",
      outputMessageId: null,
      attachments: [{
        artifactId: "artifact",
        artifactVersionId: "version",
        displayName: "photo.png",
        mediaType: "image/png",
        contentSizeBytes: 10,
      } as never],
    });
    const facts = spatialTurnFacts(
      sessionFixture([turnFixture(), running]),
      (turnId) => turnId === "live"
        ? {
          outputText: "partial",
          items: [
            { kind: "status", sourceClass: "core", text: "Working", toolName: null, timestamp: "t0" },
            { kind: "tool_started", sourceClass: "tool", text: "", toolName: "search", timestamp: "t1" },
            { kind: "tool_completed", sourceClass: "tool", text: "", toolName: "search", timestamp: "t2" },
          ],
        }
        : undefined,
      true,
    );
    expect(facts).toHaveLength(2);
    expect(facts[0]).toMatchObject({
      turnId: "current-turn",
      state: "completed",
      submittedMessageBraneId: "user-message",
      outputMessageBraneId: "assistant-message",
      modelProviderId: "model-provider",
      modelId: "model",
      attachmentCount: 0,
      toolActivity: [],
      awaitingApproval: false,
    });
    expect(facts[1]).toMatchObject({
      turnId: "live",
      state: "running",
      outputMessageBraneId: null,
      attachmentCount: 1,
      awaitingApproval: true,
      toolActivity: [
        { kind: "started", toolName: "search", timestamp: "t1" },
        { kind: "completed", toolName: "search", timestamp: "t2" },
      ],
    });
    expect(JSON.stringify(facts)).not.toContain("partial");
    expect(spatialTurnFacts(undefined, () => undefined, false)).toEqual([]);
  });

  test("builds provider bodies only from grants that carry Core's provider facts", () => {
    const bodies = spatialProviderBodies(authorityFixture({
      requiredGrants: [
        { kind: "leaf_model", state: "missing", authorityScopeSchemaId: "model.infer.authority_scope.v1", authorityScopeDigest: "d1" },
        { kind: "conversation_history", state: "active", authorityScopeSchemaId: "agent.run.conversation_context_egress_authority_scope.v2", authorityScopeDigest: "d2" },
        {
          kind: "web_search",
          state: "active",
          authorityScopeSchemaId: "web.search.authority_scope.v1",
          authorityScopeDigest: "d3",
          callerPluginId: "agent-plugin",
          capabilityName: "web.search",
          riskClass: "high",
          providerId: "brave-provider",
          providerPluginId: "ai.branespace.search.brave",
          modelId: "brave",
          providerClass: "cloud_api",
          dataEgressClass: "external_provider",
          connectionTypeId: "brave.account",
        },
        {
          kind: "web_search",
          state: "active",
          authorityScopeSchemaId: "web.search.authority_scope.v1",
          authorityScopeDigest: "d3",
          callerPluginId: "agent-plugin",
          capabilityName: "web.search",
          riskClass: "high",
          providerId: "brave-provider",
          providerPluginId: "ai.branespace.search.brave",
          modelId: "brave",
          providerClass: "cloud_api",
          dataEgressClass: "external_provider",
          connectionTypeId: "brave.account",
        },
      ],
    }));
    expect(bodies).toEqual([
      {
        role: "leaf_model",
        providerId: "openai-provider",
        providerPluginId: "ai.branespace.provider.openai",
        modelId: "gpt",
        providerClass: "cloud_api",
        dataEgressClass: "external_provider",
        connectionTypeId: "openai.account",
        grantState: "missing",
      },
      {
        role: "web_search",
        providerId: "brave-provider",
        providerPluginId: "ai.branespace.search.brave",
        modelId: "brave",
        providerClass: "cloud_api",
        dataEgressClass: "external_provider",
        connectionTypeId: "brave.account",
        grantState: "active",
      },
    ]);
    expect(spatialProviderBodies(undefined)).toEqual([]);
  });

  test("builds Tool Profile bodies from Core's grant review joined with the saved profile", () => {
    const search = {
      ...GRANT_REVIEW.requirements[0]!,
      requirementId: "requirement-search",
      role: "native_web_search" as const,
      grantStatus: "active" as const,
      dataEgressClass: "external_provider",
    };
    const profile = {
      ...GRANT_PROFILE,
      webSearchProviderId: "brave-provider",
      webSearchProviderPluginId: "ai.branespace.search.brave",
      webSearchModelId: "brave",
    };
    const review = { ...GRANT_REVIEW, requirements: [...GRANT_REVIEW.requirements, search] };
    expect(spatialProviderBodies(undefined, profile, review)).toEqual([
      {
        role: "leaf_model",
        providerId: GRANT_PROFILE.modelProviderId,
        providerPluginId: GRANT_PROFILE.modelProviderPluginId,
        modelId: GRANT_PROFILE.modelId,
        providerClass: null,
        dataEgressClass: "none",
        connectionTypeId: null,
        grantState: "missing",
      },
      {
        role: "web_search",
        providerId: "brave-provider",
        providerPluginId: "ai.branespace.search.brave",
        modelId: "brave",
        providerClass: null,
        dataEgressClass: "external_provider",
        connectionTypeId: null,
        grantState: "active",
      },
    ]);
    expect(spatialProviderBodies(undefined, profile, {
      ...review,
      requirements: [{ ...search, grantStatus: "historical", grantRevision: 7 }],
    })).toMatchObject([{ role: "web_search", grantState: "missing" }]);
    // Native roles the profile leaves unbound and tool destinations add no body.
    expect(
      spatialProviderBodies(undefined, GRANT_PROFILE, review).map((body) => body.role),
    ).toEqual(["leaf_model"]);
    // A review of another revision is not evidence for this profile.
    expect(spatialProviderBodies(
      undefined,
      { ...GRANT_PROFILE, revision: "rev_" + "9".repeat(32) },
      GRANT_REVIEW,
    )).toEqual([]);
    // The authority inspection's richer body keeps precedence over the review's.
    const merged = spatialProviderBodies(
      authorityFixture({ modelProviderId: GRANT_PROFILE.modelProviderId, modelId: GRANT_PROFILE.modelId }),
      GRANT_PROFILE,
      GRANT_REVIEW,
    );
    expect(merged).toHaveLength(1);
    expect(merged[0]?.providerClass).toBe("cloud_api");
  });
});
