import { describe, expect, test, vi } from "vitest";
import { GRANT_REVIEW } from "../../test-support/functionToolGrants";
import {
  PRESET_ID,
  REVISION,
  UUID,
  wire,
} from "../../test-support/functionTools";
import { ApiClientError } from "./apiClient";
import { createFunctionToolGrantOperations } from "./functionToolGrantClient";
import type { TrustedRouteClient } from "./trustedRouteClient";

const ROOT = `/api/v1/agent-run-sequential-function-tool-composition-presets/${PRESET_ID}/grant-requirements`;
const query = {
  presetId: PRESET_ID,
  expectedRevision: REVISION,
  computerAllowance: 16,
  delegationLifetimeSeconds: 1800,
};
const command = {
  presetId: PRESET_ID,
  expectedPresetRevision: REVISION,
  idempotencyKey: "one-explicit-command",
};
function bridge() {
  const client = { get: vi.fn(), post: vi.fn() };
  const presenter = vi.fn(() => GRANT_REVIEW.presenterSessionId);
  return {
    client,
    presenter,
    operations: createFunctionToolGrantOperations(
      client as unknown as TrustedRouteClient,
      presenter,
    ),
  };
}
const mutation = (operation: string) => ({
  preset_id: PRESET_ID,
  preset_revision: REVISION,
  operation,
  duplicate: false,
});

describe("captured function-tool grants", () => {
  test.each(["none", "oauth_bearer"])("admits exact %s typed read grants and rejects substituted authority", async (authentication) => {
    const { client, operations } = bridge();
    const review = { ...GRANT_REVIEW, requirements: GRANT_REVIEW.requirements.map((item) => {
      if (item.toolBindingId === null) return item;
      return { ...item, effectClass: "read_only", authenticationClass: authentication,
        dataEgressClass: authentication === "none" ? "none" : "external_provider",
        grant: item.role === "agent_use" ? item.grant : { ...item.grant,
          capabilityName: "document.read", riskClass: "low", authorityScopeSchemaId: "agent.tool.read.authority_scope.v1" } };
    }) };
    client.get.mockResolvedValue(wire(review));
    await expect(operations.inspectFunctionToolGrants(query)).resolves.toEqual(review);
    for (const change of [
      { authenticationClass: "static_bearer" }, { effectClass: "idempotent_write" },
      { dataEgressClass: authentication === "none" ? "external_provider" : "none" },
      { grant: { ...review.requirements[3]!.grant, authorityScopeSchemaId: "mcp.tool.invoke.authority_scope.v1" } },
    ]) {
      client.get.mockResolvedValue(wire({ ...review, requirements: review.requirements.map((item) =>
        item.role === "leaf_effect" ? { ...item, ...change } : item) }));
      await expect(operations.inspectFunctionToolGrants(query)).rejects.toThrow();
    }
  });

  test("retains Memory's own paired model grants and rejects mixed callers or an incomplete pair", async () => {
    const { client, operations } = bridge();
    const base = GRANT_REVIEW.requirements[0]!;
    const memories = ["memory_retention", "memory_embedding"].map((role, index) => {
      const capabilityName = index === 0 ? "model.infer" : "model.embed";
      return { ...base, role, requirementId: `${index + 8}8888888-8888-4888-8888-888888888888`,
        grant: { ...base.grant, callerPluginId: "ai.fixture.memory", capabilityName,
          riskClass: "high", authorityScopeSchemaId: `${capabilityName}.authority_scope.v1` },
        effectClass: role, toolBindingId: null, operationApprovalClass: null, authenticationClass: null };
    });
    const review = { ...GRANT_REVIEW, requirements: [...GRANT_REVIEW.requirements, ...memories] };
    client.get.mockResolvedValue(wire(review));
    await expect(operations.inspectFunctionToolGrants(query)).resolves.toEqual(review);
    for (const altered of [memories.slice(0, 1), [...memories].reverse(),
      memories.map((item, index) => index ? { ...item, grant: { ...item.grant, callerPluginId: "ai.fixture.other" } } : item),
      memories.map((item) => ({ ...item, grant: { ...item.grant, callerPluginId: base.grant.callerPluginId } })),
    ]) {
      client.get.mockResolvedValue(wire({ ...review, requirements: [...GRANT_REVIEW.requirements, ...altered] }));
      await expect(operations.inspectFunctionToolGrants(query)).rejects.toThrow();
    }
  });

  test.each(["static_bearer", "oauth_bearer"])("admits %s MCP disclosure metadata and rejects a credential claim on a model role", async (authentication) => {
    const { client, operations } = bridge();
    const review = {
      ...GRANT_REVIEW,
      requirements: GRANT_REVIEW.requirements.map((item) => ({
        ...item,
        authenticationClass:
          item.toolBindingId === null ? null : authentication,
      })),
    };
    client.get.mockResolvedValue(wire(review));
    await expect(operations.inspectFunctionToolGrants(query)).resolves.toEqual(
      review,
    );
    client.get.mockResolvedValue(
      wire({
        ...review,
        requirements: review.requirements.map((item) => ({
          ...item,
          authenticationClass: "static_bearer",
        })),
      }),
    );
    await expect(operations.inspectFunctionToolGrants(query)).rejects.toThrow();
    client.get.mockResolvedValue(
      wire({
        ...review,
        requirements: review.requirements.map((item) => ({
          ...item,
          authenticationClass:
            item.role === "leaf_effect" ? "none" : item.authenticationClass,
        })),
      }),
    );
    await expect(operations.inspectFunctionToolGrants(query)).rejects.toThrow();
  });

  test("admits an exact retained native grant and rejects repeated or substituted roles", async () => {
    const { client, operations } = bridge();
    const base = GRANT_REVIEW.requirements[0]!;
    const native = {
      ...base,
      requirementId: "88888888-8888-4888-8888-888888888888",
      role: "native_web_search",
      grant: { ...base.grant, capabilityName: "web.search", riskClass: "high", authorityScopeSchemaId: "web.search.authority_scope.v1" },
      toolBindingId: null,
      destination: "fixture.search:fixture.model",
      effectClass: "web_search",
      operationApprovalClass: null,
      authenticationClass: null,
    };
    const review = { ...GRANT_REVIEW, requirements: [...GRANT_REVIEW.requirements, native] };
    client.get.mockResolvedValue(wire(review));
    await expect(operations.inspectFunctionToolGrants(query)).resolves.toEqual(review);
    for (const requirements of [
      [...review.requirements, { ...native, requirementId: "99999999-9999-4999-8999-999999999999" }],
      [...GRANT_REVIEW.requirements, { ...native, grant: { ...native.grant, capabilityName: "mcp.tool.invoke" } }],
      [native, ...GRANT_REVIEW.requirements],
    ]) {
      client.get.mockResolvedValue(wire({ ...review, requirements }));
      await expect(operations.inspectFunctionToolGrants(query)).rejects.toThrow();
    }
  });

  test("reads and changes only fixed selectors with retained presenter authority", async () => {
    const { client, presenter, operations } = bridge();
    client.get.mockResolvedValue(wire(GRANT_REVIEW));
    await expect(operations.inspectFunctionToolGrants(query)).resolves.toEqual(
      GRANT_REVIEW,
    );
    const url = new URL(client.get.mock.calls[0]![0], "http://fixture.local");
    expect(url.pathname).toBe(ROOT);
    expect(Object.fromEntries(url.searchParams)).toEqual({
      expected_revision: REVISION,
      computer_allowance: "16",
      delegation_lifetime_seconds: "1800",
    });
    expect(client.get.mock.calls[0]![1]).toMatchObject({
      headers: {
        "Branespace-Presenter-Session-Id": GRANT_REVIEW.presenterSessionId,
      },
      maxResponseBytes: 2_097_152,
    });
    client.post.mockResolvedValueOnce(mutation("authorize_all"));
    await operations.authorizeFunctionToolGrants({
      ...command,
      snapshotId: GRANT_REVIEW.grantRequirementsSnapshotId,
    });
    expect(client.post).toHaveBeenLastCalledWith(
      `${ROOT}/authorize-all`,
      expect.objectContaining({
        body: {
          grant_requirements_snapshot_id:
            GRANT_REVIEW.grantRequirementsSnapshotId,
          expected_preset_revision: REVISION,
          idempotency_key: command.idempotencyKey,
        },
      }),
    );
    presenter.mockReturnValue(UUID("c"));
    client.post.mockResolvedValueOnce(mutation("revoke"));
    await operations.revokeFunctionToolGrant({
      ...command,
      requirementId: UUID("4"),
      expectedGrantRevision: 3,
    });
    expect(client.post).toHaveBeenLastCalledWith(
      `${ROOT}/${UUID("4")}/revoke`,
      expect.objectContaining({
        headers: { "Branespace-Presenter-Session-Id": UUID("c") },
        body: {
          expected_preset_revision: REVISION,
          expected_grant_revision: 3,
          idempotency_key: command.idempotencyKey,
        },
      }),
    );
  });

  test("rejects substituted selectors, incomplete grant pairs and downgraded MCP risk", async () => {
    const { client, operations } = bridge();
    const leaf = GRANT_REVIEW.requirements[3]!;
    for (const response of [
      { ...GRANT_REVIEW, presetRevision: `rev_${"f".repeat(32)}` },
      { ...GRANT_REVIEW, presenterSessionId: UUID("f") },
      { ...GRANT_REVIEW, computerAllowance: 2 },
      { ...GRANT_REVIEW, delegationLifetimeSeconds: 20 },
      { ...GRANT_REVIEW, expiresInSeconds: 61 },
      { ...GRANT_REVIEW, requirements: GRANT_REVIEW.requirements.slice(0, 3) },
      {
        ...GRANT_REVIEW,
        requirements: [
          ...GRANT_REVIEW.requirements.slice(0, 3),
          { ...leaf, grant: { ...leaf.grant, riskClass: "low" } },
        ],
      },
      {
        ...GRANT_REVIEW,
        requirements: [
          ...GRANT_REVIEW.requirements.slice(0, 3),
          { ...leaf, toolBindingId: UUID("f") },
        ],
      },
      {
        ...GRANT_REVIEW,
        requirements: [
          ...GRANT_REVIEW.requirements.slice(0, 3),
          { ...leaf, grantStatus: "active" },
        ],
      },
      { ...GRANT_REVIEW, unexpectedAuthority: "forbidden" },
    ]) {
      client.get.mockResolvedValueOnce(wire(response));
      await expect(
        operations.inspectFunctionToolGrants(query),
      ).rejects.toThrow();
    }
    expect(client.post).not.toHaveBeenCalled();
  });

  test("refuses invalid arguments and retired presenter before dispatch", async () => {
    const { client, operations, presenter } = bridge();
    await expect(
      operations.authorizeFunctionToolGrants({
        ...command,
        snapshotId: "../arbitrary",
      }),
    ).rejects.toMatchObject({ state: "refused" });
    await expect(
      operations.revokeFunctionToolGrant({
        ...command,
        requirementId: UUID("4"),
        expectedGrantRevision: 0,
      }),
    ).rejects.toMatchObject({ state: "refused" });
    presenter.mockImplementation(() => {
      throw new Error("secret fixture diagnostic");
    });
    await expect(operations.inspectFunctionToolGrants(query)).rejects.toThrow();
    await expect(
      operations.authorizeFunctionToolGrants({
        ...command,
        snapshotId: UUID("a"),
      }),
    ).rejects.toMatchObject({
      state: "refused",
      message: "Profile permission command could not be confirmed.",
    });
    expect(client.get).not.toHaveBeenCalled();
    expect(client.post).not.toHaveBeenCalled();
  });

  test("preserves uncertain command outcomes without retrying", async () => {
    const { client, operations } = bridge();
    for (const [status, state] of [
      [409, "conflict"],
      [403, "refused"],
      [422, "refused"],
      [503, "outcome_unknown"],
    ] as const) {
      client.post.mockRejectedValueOnce(
        new ApiClientError("private response", "http", status),
      );
      await expect(
        operations.authorizeFunctionToolGrants({
          ...command,
          snapshotId: UUID("a"),
        }),
      ).rejects.toMatchObject({ state });
    }
    client.post.mockRejectedValueOnce(new Error("connection lost"));
    await expect(
      operations.authorizeFunctionToolGrants({
        ...command,
        snapshotId: UUID("a"),
      }),
    ).rejects.toMatchObject({ state: "outcome_unknown" });
    client.post.mockResolvedValueOnce(mutation("revoke"));
    await expect(
      operations.authorizeFunctionToolGrants({
        ...command,
        snapshotId: UUID("a"),
      }),
    ).rejects.toMatchObject({ state: "outcome_unknown" });
    expect(client.post).toHaveBeenCalledTimes(6);
    expect(client.get).not.toHaveBeenCalled();
  });
});
