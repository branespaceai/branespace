import { describe, expect, test } from "vitest";
import { validateProviderBodies, validateTurnFacts } from "./validation";

const fact = {
  turnId: "turn",
  state: "running",
  submittedMessageBraneId: "u1",
  outputMessageBraneId: null,
  modelProviderId: "provider",
  modelProviderPluginId: "plugin",
  modelId: "model",
  createdAt: "2026-09-26T10:00:00.000Z",
  startedAt: null,
  terminalAt: null,
  attachmentCount: 1,
  outputArtifactCount: 0,
  acquiredArtifactCount: 0,
  providerFailureCode: null,
  toolActivity: [{ kind: "started", toolName: "search", timestamp: "t1" }],
  awaitingApproval: false,
};

describe("spatial fact validation", () => {
  test("keeps well-formed turn facts, drops malformed ones and bounds activity", () => {
    const facts = validateTurnFacts([
      fact,
      { ...fact, turnId: "turn" },
      { ...fact, turnId: "bad-state", state: "exploded" },
      { ...fact, turnId: "bad-count", attachmentCount: -1 },
      {
        ...fact,
        turnId: "noisy",
        toolActivity: [
          ...Array.from({ length: 40 }, (_, index) => ({ kind: "progress", toolName: null, timestamp: `t${index}` })),
          { kind: "unknown", toolName: null, timestamp: "x" },
        ],
      },
      null,
      "text",
    ]);
    expect(facts.map((item) => item.turnId)).toEqual(["turn", "noisy"]);
    expect(facts[1]!.toolActivity).toHaveLength(32);
    expect(validateTurnFacts(undefined)).toEqual([]);
    expect(validateTurnFacts({})).toEqual([]);
  });

  test("keeps only provider bodies with every Core fact present", () => {
    const body = {
      role: "leaf_model",
      providerId: "provider",
      providerPluginId: "plugin",
      modelId: "model",
      providerClass: "cloud_api",
      dataEgressClass: "external_provider",
      connectionTypeId: null,
      grantState: "active",
    };
    const bodies = validateProviderBodies([
      body,
      body,
      { ...body, role: "camera" },
      { ...body, providerId: "other", grantState: "unknown" },
      { ...body, providerId: "other", dataEgressClass: "" },
      { ...body, providerId: "embed", role: "memory_embedding" },
      { ...body, providerId: "reviewed", providerClass: null },
      { ...body, providerId: "unclassified", providerClass: undefined },
    ]);
    expect(bodies.map((item) => `${item.role}:${item.providerId}`)).toEqual([
      "leaf_model:provider",
      "memory_embedding:embed",
      "leaf_model:reviewed",
    ]);
    expect(bodies[2]?.providerClass).toBeNull();
    expect(validateProviderBodies(null)).toEqual([]);
  });
});
