// @vitest-environment node
import { describe, expect, test, vi } from "vitest";
import {
  CHOICES,
  DIGEST,
  DRAFT,
  DEPENDENCIES,
  OPTIONS,
  PRESET_ID,
  REVISION,
  TOOL_OPTIONS,
  UUID,
  fixtureProfile,
  wire,
  wireOptions,
} from "../../../../test-support/functionTools";
import {
  FunctionToolOptionsReadError,
  CONTEXTUAL_FUNCTION_TOOLS,
  INSTRUCTION_CONTEXT_FUNCTION_TOOLS,
  UNIFIED_FUNCTION_TOOLS,
  OPTIONAL_CONTEXT_FUNCTION_TOOLS,
  TEXT_FUNCTION_TOOLS,
} from "../../../contracts/functionTools/functionTools";
import { ApiClientError } from "../../transport/apiClient";
import { createFunctionToolProfileOperations } from "./functionToolClient";
import type { TrustedRouteClient } from "../../transport/trustedRouteClient";

const ROOT = "/api/v1/agent-run-sequential-function-tool-composition-presets";
const mutation = () => wire({ preset: fixtureProfile(), changed: true });
function bridge() {
  const client = { get: vi.fn(), post: vi.fn(), put: vi.fn(), delete: vi.fn() };
  return {
    client,
    operations: createFunctionToolProfileOperations(
      client as unknown as TrustedRouteClient,
    ),
  };
}

describe("function-tool Profile bridge", () => {
  test("accepts a connected typed tool without a catalog and requires egress disclosure", async () => {
    const { client, operations } = bridge();
    const option = {
      ...TOOL_OPTIONS[0]!,
      connectionId: `conn_${"a".repeat(32)}`,
      dataEgressClass: "external_provider" as const,
    };
    const query = {
      executionProfile: TEXT_FUNCTION_TOOLS,
      modelProviderId: OPTIONS.modelProviderId,
      modelId: OPTIONS.modelId,
    } as const;
    client.get.mockResolvedValueOnce(wireOptions({ options: [option] }));
    await expect(operations.listFunctionToolOptions(query)).resolves.toMatchObject({
      options: [option],
    });
    for (const invalid of [
      { ...option, catalogOperationId: UUID("a") },
      { ...option, gatewayRenewalDigest: DIGEST },
      { ...option, dataEgressClass: "none" as const },
    ]) {
      client.get.mockResolvedValueOnce(wireOptions({ options: [invalid] }));
      await expect(operations.listFunctionToolOptions(query)).rejects.toThrow();
    }
    expect(client.post).not.toHaveBeenCalled();
  });

  test("reads gateway comparisons only as exact digests on remote options and saved tools", async () => {
    const { client, operations } = bridge();
    const tool = { ...TOOL_OPTIONS[1]!, toolScopeDigest: DIGEST, gatewayRenewalDigest: DIGEST };
    const saved = fixtureProfile({ functionToolBindings: [{ ...tool, catalogOperationId: null, ordinal: 1 }] });
    const query = { executionProfile: TEXT_FUNCTION_TOOLS, modelProviderId: OPTIONS.modelProviderId,
      modelId: OPTIONS.modelId, remoteCatalogOperationIds: [tool.catalogOperationId!] } as const;
    client.get.mockResolvedValueOnce(wire(saved)).mockResolvedValueOnce(wireOptions({ options: [tool] }))
      .mockResolvedValueOnce(wireOptions({ options: [{ ...tool, gatewayRenewalDigest: "invalid" }] }));
    await expect(operations.inspectFunctionToolProfile({ presetId: PRESET_ID })).resolves.toEqual(saved);
    await expect(operations.listFunctionToolOptions(query)).resolves.toMatchObject({ options: [tool] });
    await expect(operations.listFunctionToolOptions(query)).rejects.toThrow();
  });

  test("reads only exact revision-fenced MCP dependencies and rejects broader coverage or substituted coordinates", async () => {
    const { client, operations } = bridge();
    const query = {
      presetId: PRESET_ID,
      expectedRevision: REVISION,
      toolBindingId: DEPENDENCIES.toolBindingId,
    };
    client.get.mockResolvedValueOnce(wire(DEPENDENCIES));
    await expect(
      operations.listFunctionToolLeafDependents(query),
    ).resolves.toEqual(DEPENDENCIES);
    const url = new URL(client.get.mock.calls[0]![0], "http://fixture.local");
    expect(url.pathname).toBe(`${ROOT}/${PRESET_ID}/tool-leaf-dependents`);
    expect(Object.fromEntries(url.searchParams)).toEqual({
      expected_revision: REVISION,
      tool_binding_id: query.toolBindingId,
      limit: "50",
    });
    for (const response of [
      { ...DEPENDENCIES, toolBindingId: UUID("a") },
      { ...DEPENDENCIES, presetRevision: `rev_${"a".repeat(32)}` },
      { ...DEPENDENCIES, otherPathsMayDepend: false },
      { ...DEPENDENCIES, coverage: "all_consumers" },
      { ...DEPENDENCIES, grant: { ...DEPENDENCIES.grant, riskClass: "low" } },
      { ...DEPENDENCIES, examinedProfileCount: 0 },
      {
        ...DEPENDENCIES,
        profiles: [DEPENDENCIES.profiles[0], DEPENDENCIES.profiles[0]],
      },
      { ...DEPENDENCIES, nextAfterPresetId: PRESET_ID },
    ]) {
      client.get.mockResolvedValueOnce(wire(response));
      await expect(
        operations.listFunctionToolLeafDependents(query),
      ).rejects.toThrow();
    }
    client.get.mockResolvedValueOnce(wire(DEPENDENCIES));
    await expect(
      operations.listFunctionToolLeafDependents({
        ...query,
        afterPresetId: PRESET_ID,
      }),
    ).rejects.toThrow();
    expect(client.post).not.toHaveBeenCalled();
    expect(client.put).not.toHaveBeenCalled();
    expect(client.delete).not.toHaveBeenCalled();
  });

  test.each([
    [TEXT_FUNCTION_TOOLS, "model.infer.tools.v1"],
    [CONTEXTUAL_FUNCTION_TOOLS, "model.infer.contextual_tools.v1"],
    [OPTIONAL_CONTEXT_FUNCTION_TOOLS, "model.infer.contextual_tools.v2"],
    [INSTRUCTION_CONTEXT_FUNCTION_TOOLS, "model.infer.contextual_tools.v3"],
    [UNIFIED_FUNCTION_TOOLS, "model.infer.contextual_tools.v4"],
  ] as const)("uses exact contract pair %s / %s and no default mutation", async (executionProfile, modelContractId) => {
    const { client, operations } = bridge();
    client.get
      .mockResolvedValueOnce(wire({ ...CHOICES, executionProfile }))
      .mockResolvedValueOnce(wireOptions({ modelContractId }));
    await expect(
      operations.listFunctionToolCompositionOptions({
        executionProfile,
      }),
    ).resolves.toEqual({ ...CHOICES, executionProfile });
    await expect(
      operations.listFunctionToolOptions({
        executionProfile,
        modelProviderId: OPTIONS.modelProviderId,
        modelId: OPTIONS.modelId,
        remoteCatalogOperationIds: [UUID("8"), UUID("9")],
      }),
    ).resolves.toEqual({ ...OPTIONS, modelContractId });
    const query = new URL(client.get.mock.calls[1]![0], "http://fixture.local")
      .searchParams;
    expect(query.getAll("remote_catalog_operation_ids")).toEqual([
      UUID("8"),
      UUID("9"),
    ]);
    client.post.mockResolvedValueOnce(wire({ preset: fixtureProfile({ executionProfile }), changed: true }));
    await expect(
      operations.createFunctionToolProfile({ ...DRAFT, executionProfile }),
    ).resolves.toMatchObject({ preset: fixtureProfile({ executionProfile }) });
    expect(client.post).toHaveBeenCalledWith(
      ROOT,
      expect.objectContaining({
        body: wire({ ...DRAFT, executionProfile }),
        maxResponseBytes: 2_097_152,
      }),
    );
    expect(client.put).not.toHaveBeenCalled();
    expect(client.delete).not.toHaveBeenCalled();
  });

  test("replaces the whole profile under its revision fence and reads canonical pages", async () => {
    const { client, operations } = bridge();
    client.get
      .mockResolvedValueOnce(
        wire({
          presets: [fixtureProfile()],
          limit: 1,
          returnedCount: 1,
          nextAfterPresetId: PRESET_ID,
        }),
      )
      .mockResolvedValueOnce(wire(fixtureProfile()));
    const result = await operations.listFunctionToolProfiles({ limit: 1 });
    expect(result.nextAfterPresetId).toBe(PRESET_ID);
    expect(client.get.mock.calls[0]![0]).toBe(`${ROOT}?limit=1`);
    await expect(
      operations.inspectFunctionToolProfile({ presetId: PRESET_ID }),
    ).resolves.toEqual(fixtureProfile());
    client.put.mockResolvedValueOnce(mutation());
    await operations.replaceFunctionToolProfile({
      ...DRAFT,
      presetId: PRESET_ID,
      expectedRevision: REVISION,
    });
    expect(client.put).toHaveBeenCalledWith(
      `${ROOT}/${PRESET_ID}`,
      expect.objectContaining({
        body: { ...(wire(DRAFT) as object), expected_revision: REVISION },
      }),
    );
    client.delete.mockResolvedValueOnce(
      wire({
        preset: fixtureProfile({
          status: "deleted",
          deletedAt: "2026-09-07T00:00:01Z",
          availabilityReason: "preset_deleted",
        }),
        changed: true,
      }),
    );
    await operations.deleteFunctionToolProfile({
      presetId: PRESET_ID,
      expectedRevision: REVISION,
    });
    expect(client.delete).toHaveBeenCalledWith(
      `${ROOT}/${PRESET_ID}`,
      expect.objectContaining({ body: { expected_revision: REVISION } }),
    );
  });

  test("refuses malformed commands before dispatch and never inserts or guesses selections", async () => {
    const { client, operations } = bridge();
    for (const draft of [
      { ...DRAFT, bindingIds: [UUID("3"), UUID("3")] },
      { ...DRAFT, snapshotId: "invalid" },
      { ...DRAFT, memoryPluginId: "fixture.memory" },
      { ...DRAFT, imageGenerationProviderId: "fixture.image" },
    ])
      await expect(
        operations.createFunctionToolProfile(draft),
      ).rejects.toMatchObject({ outcome: "refused" });
    await expect(
      operations.listFunctionToolOptions({
        executionProfile: TEXT_FUNCTION_TOOLS,
        modelProviderId: OPTIONS.modelProviderId,
        modelId: OPTIONS.modelId,
        presetId: PRESET_ID,
      }),
    ).rejects.toThrow();
    expect(client.post).not.toHaveBeenCalled();
    expect(client.get).not.toHaveBeenCalled();
  });

  test("preserves unknown commit outcomes without retries, reads, or permissive response parsing", async () => {
    const { client, operations } = bridge();
    for (const response of [
      { ...(mutation() as object), extra: "forged" },
      wire({
        preset: fixtureProfile({ displayName: "Another request" }),
        changed: true,
      }),
      wire({
        preset: fixtureProfile({ functionToolBindings: [] }),
        changed: true,
      }),
      wire({
        preset: fixtureProfile({ family: "legacy" as never }),
        changed: true,
      }),
    ]) {
      client.post.mockResolvedValueOnce(response);
      await expect(
        operations.createFunctionToolProfile(DRAFT),
      ).rejects.toMatchObject({ outcome: "outcome_unknown" });
    }
    client.post.mockRejectedValueOnce(new Error("connection lost"));
    await expect(
      operations.createFunctionToolProfile(DRAFT),
    ).rejects.toMatchObject({ outcome: "outcome_unknown" });
    expect(client.post).toHaveBeenCalledTimes(5);
    expect(client.get).not.toHaveBeenCalled();
    client.post.mockRejectedValueOnce(
      new ApiClientError("changed", "http", 409),
    );
    await expect(
      operations.createFunctionToolProfile(DRAFT),
    ).rejects.toMatchObject({ outcome: "conflict" });
  });

  test("rejects cross-model, cross-profile, expired-shape and duplicate option projections", async () => {
    const { client, operations } = bridge();
    for (const response of [
      wireOptions({ modelId: "substituted" }),
      wireOptions({ modelContractId: "model.infer.contextual_tools.v1" }),
      wireOptions({ modelContractId: "model.infer.contextual_tools.v2" }),
      wireOptions({ modelContractId: "model.infer.contextual_tools.v3" }),
      wireOptions({ presetId: PRESET_ID, presetRevision: REVISION }),
      wireOptions({ expiresInSeconds: 61 }),
      wireOptions({ options: [OPTIONS.options[0]!, OPTIONS.options[0]!] }),
    ]) {
      client.get.mockResolvedValueOnce(response);
      await expect(
        operations.listFunctionToolOptions({
          executionProfile: TEXT_FUNCTION_TOOLS,
          modelProviderId: OPTIONS.modelProviderId,
          modelId: OPTIONS.modelId,
        }),
      ).rejects.toThrow();
    }
    for (const [executionProfile, modelContractId] of [
      [OPTIONAL_CONTEXT_FUNCTION_TOOLS, "model.infer.tools.v1"],
      [OPTIONAL_CONTEXT_FUNCTION_TOOLS, "model.infer.contextual_tools.v1"],
      [CONTEXTUAL_FUNCTION_TOOLS, "model.infer.contextual_tools.v2"],
      [INSTRUCTION_CONTEXT_FUNCTION_TOOLS, "model.infer.contextual_tools.v2"],
      [OPTIONAL_CONTEXT_FUNCTION_TOOLS, "model.infer.contextual_tools.v3"],
      [UNIFIED_FUNCTION_TOOLS, "model.infer.contextual_tools.v3"],
      [INSTRUCTION_CONTEXT_FUNCTION_TOOLS, "model.infer.contextual_tools.v4"],
    ] as const) {
      client.get.mockResolvedValueOnce(wireOptions({ modelContractId }));
      await expect(operations.listFunctionToolOptions({
        executionProfile, modelProviderId: OPTIONS.modelProviderId, modelId: OPTIONS.modelId,
      })).rejects.toThrow();
    }
    client.get.mockResolvedValueOnce(
      wire({ ...CHOICES, executionProfile: CONTEXTUAL_FUNCTION_TOOLS }),
    );
    await expect(
      operations.listFunctionToolCompositionOptions({
        executionProfile: TEXT_FUNCTION_TOOLS,
      }),
    ).rejects.toThrow();
    client.get.mockResolvedValueOnce(
      wire({
        presets: [fixtureProfile()],
        limit: 50,
        returnedCount: 1,
        nextAfterPresetId: PRESET_ID,
      }),
    );
    await expect(operations.listFunctionToolProfiles()).rejects.toThrow();
  });

  test("requires exact source coordinates and explicitly included remote catalog origins", async () => {
    const { client, operations } = bridge();
    for (const option of [
      { ...TOOL_OPTIONS[0]!, projectionId: null },
      { ...TOOL_OPTIONS[0]!, remoteToolId: "forged" },
      { ...TOOL_OPTIONS[1]!, catalogOperationId: null },
      { ...TOOL_OPTIONS[1]!, connectionId: null },
      { ...TOOL_OPTIONS[1]!, projectionId: "forged" },
      { ...TOOL_OPTIONS[1]!, catalogOperationId: UUID("a") },
    ]) {
      client.get.mockResolvedValueOnce(wireOptions({ options: [option] }));
      await expect(
        operations.listFunctionToolOptions({
          executionProfile: TEXT_FUNCTION_TOOLS,
          modelProviderId: OPTIONS.modelProviderId,
          modelId: OPTIONS.modelId,
          remoteCatalogOperationIds: [UUID("9")],
        }),
      ).rejects.toThrow();
    }
    client.get.mockResolvedValueOnce(wireOptions());
    await expect(
      operations.listFunctionToolOptions({
        executionProfile: TEXT_FUNCTION_TOOLS,
        modelProviderId: OPTIONS.modelProviderId,
        modelId: OPTIONS.modelId,
      }),
    ).rejects.toThrow();
    client.get.mockResolvedValueOnce(
      wire(
        fixtureProfile({
          functionToolBindings: TOOL_OPTIONS.map((item, index) => ({
            ...item,
            ordinal: index + 1,
          })),
        }),
      ),
    );
    await expect(
      operations.inspectFunctionToolProfile({ presetId: PRESET_ID }),
    ).rejects.toThrow();
  });
});

test("tool-list reads expose only the allowlisted connection-review error", async () => {
  const { client, operations } = bridge();
  const query = { executionProfile: TEXT_FUNCTION_TOOLS, modelProviderId: DRAFT.modelProviderId,
    modelId: DRAFT.modelId, remoteCatalogOperationIds: [UUID("9")] } as const;
  client.get.mockRejectedValueOnce(new ApiClientError("unavailable", "http", 409, "connection_tools_review_required"));
  await expect(operations.listFunctionToolOptions(query)).rejects.toBeInstanceOf(FunctionToolOptionsReadError);
  expect(client.get).toHaveBeenCalledWith(expect.any(String), expect.objectContaining({ errorDetails: { 409: ["connection_tools_review_required"] } }));
  const unrelated = new ApiClientError("unavailable", "http", 503);
  client.get.mockRejectedValueOnce(unrelated);
  await expect(operations.listFunctionToolOptions(query)).rejects.toBe(unrelated);
  expect(client.post).not.toHaveBeenCalled();
});
