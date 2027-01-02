import { afterEach, describe, expect, test, vi } from "vitest";
import { GRANT_PROFILE, GRANT_REVIEW } from "../../../../test-support/functionToolGrants";
import {
  PRESET_ID,
  REVISION,
  UUID,
  wire,
} from "../../../../test-support/functionTools";
import { ApiClientError } from "../../transport/apiClient";
import { FunctionToolCatalogReadinessError, FunctionToolProfileToolsChangedError } from "../../../contracts/functionTools/functionToolGrants";
import { createFunctionToolGrantOperations } from "./functionToolGrantClient";
import type { TrustedRouteClient } from "../../transport/trustedRouteClient";

const ROOT = `/api/v1/agent-run-sequential-function-tool-composition-presets/${PRESET_ID}/grant-requirements`;

test("compaction review retains separate source retention and summary recipients", async () => {
  const { client, operations } = bridge();
  const model = GRANT_REVIEW.requirements[0]!;
  const compact = { ...model, requirementId: UUID("c"), role: "context_compaction", destination: "fixture.compact.default",
    grant: { ...model.grant, riskClass: "high", capabilityName: "context.compact", authorityScopeSchemaId: "context.compact.authority_scope.v1" },
    effectClass: "private_context_retention", dataEgressClass: "none" };
  const summary = { ...model, requirementId: UUID("d"), role: "compaction_summary",
    grant: { ...model.grant, callerPluginId: "fixture.compact", riskClass: "high", authorityScopeSchemaId: "model.infer.authority_scope.v1" } };
  const requirements = [...GRANT_REVIEW.requirements.slice(0, 2), compact, summary, ...GRANT_REVIEW.requirements.slice(2)];
  client.get.mockResolvedValue(wire({ ...GRANT_REVIEW, requirements }));
  const reviewed = await operations.inspectFunctionToolGrants(query);
  expect(reviewed.requirements.slice(2, 4).map(item => item.role)).toEqual(["context_compaction", "compaction_summary"]);
  for (const broken of [requirements.filter(item => item !== summary), requirements.map(item => item === summary ? { ...summary, destination: "unreviewed-model" } : item)]) {
    client.get.mockResolvedValue(wire({ ...GRANT_REVIEW, requirements: broken }));
    await expect(operations.inspectFunctionToolGrants(query)).rejects.toThrow();
  }
  expect(client.post).not.toHaveBeenCalled();
});
afterEach(() => { vi.restoreAllMocks(); vi.useRealTimers(); });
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
  test("an older Core reports only the last explicit review for the same presenter, profile revision and limits", async () => {
    const { operations, client, presenter } = bridge();
    const inspect = operations.inspectFunctionToolAccessStatus!;
    const missingRoute = new ApiClientError("fixed", "http", 404, "Not Found");
    client.get.mockRejectedValue(missingRoute);
    await expect(inspect(query)).resolves.toEqual({ lastReviewedPending: null });
    expect(client.get).toHaveBeenCalledTimes(1);
    expect(client.get.mock.calls[0]![1].errorDetails[404]).toEqual(["Not Found"]);
    client.get.mockResolvedValueOnce(wire(GRANT_REVIEW));
    await operations.inspectFunctionToolGrants({ ...query, profile: GRANT_PROFILE });
    await expect(inspect(query)).resolves.toEqual({ lastReviewedPending: 4 });
    client.post.mockResolvedValueOnce(mutation("authorize_all"));
    await operations.authorizeFunctionToolGrants({ ...command, snapshotId: GRANT_REVIEW.grantRequirementsSnapshotId });
    await expect(inspect(query)).resolves.toEqual({ lastReviewedPending: 0 });
    await expect(inspect({ ...query, computerAllowance: 2 })).resolves.toEqual({ lastReviewedPending: null });
    await expect(inspect({ ...query, expectedRevision: `rev_${"5".repeat(32)}` })).resolves.toEqual({ lastReviewedPending: null });
    presenter.mockReturnValue(UUID("c"));
    await expect(inspect(query)).resolves.toEqual({ lastReviewedPending: null });
    presenter.mockReturnValue(GRANT_REVIEW.presenterSessionId);
    client.post.mockRejectedValueOnce(new Error("interrupted"));
    await expect(operations.revokeFunctionToolGrant({ ...command, requirementId: UUID("1"), expectedGrantRevision: 1 })).rejects.toThrow();
    await expect(inspect(query)).resolves.toEqual({ lastReviewedPending: null });
    client.get.mockResolvedValueOnce(wire(GRANT_REVIEW));
    await operations.inspectFunctionToolGrants({ ...query, profile: GRANT_PROFILE });
    for (const error of [new ApiClientError("fixed", "http", 404), new ApiClientError("fixed", "http", 403), new ApiClientError("fixed", "http", 503)]) {
      client.get.mockRejectedValueOnce(error);
      await expect(inspect(query)).rejects.toBe(error);
    }
    await expect(inspect(query)).resolves.toEqual({ lastReviewedPending: null });
    expect(client.post).toHaveBeenCalledTimes(2);
  });
  test("an unmatched review, duplicate approval or a review superseded by a mutation cannot confirm legacy readiness", async () => {
    const { client, operations } = bridge();
    const inspect = operations.inspectFunctionToolAccessStatus!;
    client.get.mockRejectedValue(new ApiClientError("fixed", "http", 404, "Not Found"));
    const review = { ...query, profile: GRANT_PROFILE };
    client.get.mockResolvedValueOnce(wire({ ...GRANT_REVIEW, computerSelectionId: `sha256:${"3".repeat(64)}` }));
    await operations.inspectFunctionToolGrants(review);
    await expect(inspect(query)).resolves.toEqual({ lastReviewedPending: null });
    client.get.mockResolvedValueOnce(wire(GRANT_REVIEW));
    await operations.inspectFunctionToolGrants(review);
    client.post.mockResolvedValueOnce({ ...mutation("authorize_all"), duplicate: true });
    await operations.authorizeFunctionToolGrants({ ...command, snapshotId: GRANT_REVIEW.grantRequirementsSnapshotId });
    await expect(inspect(query)).resolves.toEqual({ lastReviewedPending: null });
    let finish!: (value: unknown) => void;
    client.get.mockReturnValueOnce(new Promise(resolve => { finish = resolve; }));
    const reading = operations.inspectFunctionToolGrants(review);
    await Promise.resolve();
    client.post.mockResolvedValueOnce(mutation("revoke"));
    await operations.revokeFunctionToolGrant({ ...command, requirementId: UUID("1"), expectedGrantRevision: 1 });
    finish(wire(GRANT_REVIEW));
    await reading;
    await expect(inspect(query)).resolves.toEqual({ lastReviewedPending: null });
  });
  test("reads only the pending count for this presenter, revision and computer limits", async () => {
    const { client, presenter, operations } = bridge();
    const response = { preset_id: PRESET_ID, preset_revision: REVISION, presenter_session_id: presenter(),
      computer_allowance: query.computerAllowance, delegation_lifetime_seconds: query.delegationLifetimeSeconds, pending_permissions: 0 };
    const inspect = operations.inspectFunctionToolAccessStatus!;
    client.get.mockResolvedValue(response);
    await expect(inspect(query)).resolves.toBe(0);
    expect(client.get.mock.calls[0]![0]).toContain(`/${PRESET_ID}/access-status?expected_revision=${REVISION}`);
    for (const mismatch of [{ preset_id: "other" }, { preset_revision: "old" }, { presenter_session_id: UUID("c") },
      { computer_allowance: 0 }, { delegation_lifetime_seconds: 0 }, { pending_permissions: -1 }, { grant_requirements_snapshot_id: "extra" }]) {
      client.get.mockResolvedValueOnce({ ...response, ...mismatch });
      await expect(inspect(query)).rejects.toThrow();
    }
    client.get.mockRejectedValueOnce(new ApiClientError("fixed", "http", 409, "profile_catalog_expired"));
    await expect(inspect(query)).rejects.toBeInstanceOf(FunctionToolCatalogReadinessError);
    expect(client.post).not.toHaveBeenCalled();
  });
  test("classifies exact catalog expiry without starting discovery or a grant command", async () => {
    const { client, operations } = bridge();
    client.get.mockRejectedValueOnce(new ApiClientError("fixed", "http", 409, "profile_catalog_expired"));
    await expect(operations.inspectFunctionToolGrants(query)).rejects.toMatchObject({
      name: "FunctionToolCatalogReadinessError", state: "expired",
    });
    client.get.mockRejectedValueOnce(new ApiClientError("fixed", "http", 503, "profile_catalog_expired"));
    await expect(operations.inspectFunctionToolGrants(query)).rejects.not.toBeInstanceOf(FunctionToolCatalogReadinessError);
    expect(client.get).toHaveBeenCalledTimes(2);
    expect(client.post).not.toHaveBeenCalled();
  });
  test("accepts historical permission evidence only with a positive revision", async () => {
    const { client, operations } = bridge();
    const historical = (grantRevision: number | null) => wire({
      ...GRANT_REVIEW,
      requirements: GRANT_REVIEW.requirements.map((item, index) =>
        index === 0 ? { ...item, grantStatus: "historical", grantRevision } : item),
    });
    client.get.mockResolvedValueOnce(historical(41));
    const review = await operations.inspectFunctionToolGrants(query);
    expect(review.requirements[0]).toMatchObject({ grantStatus: "historical", grantRevision: 41 });
    for (const invalid of [null, 0, -1, 1.5, Number.MAX_SAFE_INTEGER + 1]) {
      client.get.mockResolvedValueOnce(historical(invalid));
      await expect(operations.inspectFunctionToolGrants(query)).rejects.toThrow();
    }
    expect(client.post).not.toHaveBeenCalled();
  });

  test.each(["v4", "v5"])("reads exact context %s authority without converting historical grants", async version => {
    const { client, operations } = bridge();
    const review = { ...GRANT_REVIEW, requirements: GRANT_REVIEW.requirements.map(item => item.role === "conversation_context"
      ? { ...item, grant: { ...item.grant, authorityScopeSchemaId: `agent.run.conversation_context_egress_authority_scope.${version}` } } : item) };
    client.get.mockResolvedValue(wire(review));
    await expect(operations.inspectFunctionToolGrants(query)).resolves.toEqual(review);
    client.get.mockResolvedValue(wire({ ...review, requirements: review.requirements.map(item => item.role === "conversation_context"
      ? { ...item, grant: { ...item.grant, authorityScopeSchemaId: "agent.run.conversation_context_egress_authority_scope.v6" } } : item) }));
    await expect(operations.inspectFunctionToolGrants(query)).rejects.toThrow();
    expect(client.post).not.toHaveBeenCalled();
  });

  test("reviews the exact configurable envelope above the former hard ceilings", async () => {
    const { client, operations } = bridge();
    const limits = { computerAllowance: 42, delegationLifetimeSeconds: 7200 };
    client.get.mockResolvedValue(wire({ ...GRANT_REVIEW, ...limits }));
    await expect(operations.inspectFunctionToolGrants({ ...query, ...limits })).resolves.toMatchObject(limits);
    const url = new URL(client.get.mock.calls[0]![0], "http://localhost");
    expect(url.searchParams.get("computer_allowance")).toBe("42");
    expect(url.searchParams.get("delegation_lifetime_seconds")).toBe("7200");
    expect(client.post).not.toHaveBeenCalled();
  });
  test.each([0, -1, 1.5, Number.MAX_SAFE_INTEGER + 1, Infinity, NaN])(
    "refuses unrepresentable or nonpositive limits before review: %s", async (value) => {
      const { client, operations } = bridge();
      await expect(operations.inspectFunctionToolGrants({ ...query, computerAllowance: value })).rejects.toThrow();
      await expect(operations.inspectFunctionToolGrants({ ...query, delegationLifetimeSeconds: value })).rejects.toThrow();
      expect(client.get).not.toHaveBeenCalled();
    },
  );
  test("known tool change distinguishes exact409 from ordinary review errors and grant uncertainty", async () => {
    const { client, operations } = bridge();
    client.get.mockRejectedValueOnce(new ApiClientError("fixed", "http", 409, "profile_tools_changed"));
    await expect(operations.inspectFunctionToolGrants(query)).rejects.toBeInstanceOf(FunctionToolProfileToolsChangedError);
    expect(client.get.mock.calls[0]![1].errorDetails).toEqual({ 409: ["profile_tools_changed", "profile_catalog_expired"] });
    client.get.mockRejectedValueOnce(new ApiClientError("fixed", "http", 503, "profile_tools_changed"));
    await expect(operations.inspectFunctionToolGrants(query)).rejects.toBeInstanceOf(ApiClientError);
    client.post.mockRejectedValueOnce(new ApiClientError("fixed", "http", 409, "profile_tools_changed"));
    await expect(operations.authorizeFunctionToolGrants({ ...command, snapshotId: GRANT_REVIEW.grantRequirementsSnapshotId }))
      .rejects.toBeInstanceOf(FunctionToolProfileToolsChangedError);
    client.post.mockRejectedValueOnce(new ApiClientError("fixed", "http", 503, "profile_tools_changed"));
    await expect(operations.authorizeFunctionToolGrants({ ...command, snapshotId: GRANT_REVIEW.grantRequirementsSnapshotId }))
      .rejects.toMatchObject({ state: "outcome_unknown" });
    expect(client.post).toHaveBeenCalledTimes(2);
  });
  test.each(["model.infer.tools.authority_scope.v1", "model.infer.contextual_tools.authority_scope.v1", "model.infer.contextual_tools.authority_scope.v2", "model.infer.contextual_tools.authority_scope.v3"])(
    "requires current context authority alongside exact model scope %s", async (authorityScopeSchemaId) => {
    const { client, operations } = bridge();
    const review = { ...GRANT_REVIEW, requirements: GRANT_REVIEW.requirements.map(item => item.role === "model_tools"
      ? { ...item, grant: { ...item.grant, authorityScopeSchemaId } } : item) };
    client.get.mockResolvedValue(wire(review));
    const current = await operations.inspectFunctionToolGrants(query);
    expect(current.requirements.find((item) => item.role === "model_tools")?.grant.authorityScopeSchemaId).toBe(authorityScopeSchemaId);
    expect(current.requirements.find((item) => item.role === "conversation_context")
      ?.grant.authorityScopeSchemaId).toBe("agent.run.conversation_context_egress_authority_scope.v4");
    client.get.mockResolvedValue(wire({ ...GRANT_REVIEW,
      requirements: GRANT_REVIEW.requirements.map((item) => item.role === "conversation_context"
        ? { ...item, grant: { ...item.grant,
          authorityScopeSchemaId: "agent.run.conversation_context_egress_authority_scope.v3" } }
        : item),
    }));
    await expect(operations.inspectFunctionToolGrants(query)).rejects.toThrow();
    expect(client.post).not.toHaveBeenCalled();
  });

  test("shares a slow exact read, isolates cancellation and never renews a later subscriber's TTL", async () => {
    vi.useFakeTimers();
    let now = 0;
    vi.spyOn(performance, "now").mockImplementation(() => now);
    const { client, operations } = bridge();
    let finish!: (value: unknown) => void;
    client.get.mockImplementationOnce(() => new Promise((resolve) => { finish = resolve; }));
    const cancelled = new AbortController();
    const first = operations.inspectFunctionToolGrants({ ...query, signal: cancelled.signal });
    const firstResult = expect(first).rejects.toMatchObject({ name: "AbortError" });
    await vi.advanceTimersByTimeAsync(0);
    now = 5_000;
    await vi.advanceTimersByTimeAsync(5_000);
    const second = operations.inspectFunctionToolGrants(query);
    cancelled.abort();
    await firstResult;
    now = 25_000;
    await vi.advanceTimersByTimeAsync(20_000);
    expect(client.get).toHaveBeenCalledTimes(1);
    expect(client.get.mock.calls[0]![1].signal.aborted).toBe(false);
    finish(wire(GRANT_REVIEW));
    await expect(second).resolves.toMatchObject({ expiresInSeconds: 55 });
    client.get.mockResolvedValue(wire(GRANT_REVIEW));
    await operations.inspectFunctionToolGrants(query);
    expect(client.get).toHaveBeenCalledTimes(2);
  });

  test("serializes different limits and drops cancelled queued reads", async () => {
    const { client, operations } = bridge();
    let finish!: (value: unknown) => void;
    client.get.mockImplementationOnce(() => new Promise((resolve) => { finish = resolve; }));
    const first = operations.inspectFunctionToolGrants(query);
    await Promise.resolve();
    const cancelled = new AbortController();
    const stale = operations.inspectFunctionToolGrants({ ...query, computerAllowance: 4, signal: cancelled.signal });
    const staleResult = expect(stale).rejects.toMatchObject({ name: "AbortError" });
    cancelled.abort();
    await staleResult;
    const next = operations.inspectFunctionToolGrants({ ...query, computerAllowance: 8 });
    expect(client.get).toHaveBeenCalledTimes(1);
    client.get.mockResolvedValue(wire({ ...GRANT_REVIEW, computerAllowance: 8 }));
    finish(wire(GRANT_REVIEW));
    await first;
    await expect(next).resolves.toMatchObject({ computerAllowance: 8 });
    expect(client.get).toHaveBeenCalledTimes(2);
    expect(client.get.mock.calls[1]![0]).toContain("computer_allowance=8");
  });

  test("bounds an unfinished read at sixty seconds and never retries it", async () => {
    vi.useFakeTimers();
    const { client, operations } = bridge();
    client.get.mockImplementation((_path, options) => new Promise((_resolve, reject) => {
      options.signal.addEventListener("abort", () => reject(new DOMException("Timed out", "AbortError")), { once: true });
    }));
    const reading = operations.inspectFunctionToolGrants(query);
    const result = expect(reading).rejects.toMatchObject({ name: "AbortError" });
    await vi.advanceTimersByTimeAsync(59_000);
    expect(client.get.mock.calls[0]![1].signal.aborted).toBe(false);
    await vi.advanceTimersByTimeAsync(1_000);
    await result;
    expect(client.get).toHaveBeenCalledTimes(1);
    expect(client.post).not.toHaveBeenCalled();
  });

  test("refuses a queued read when its presenter changes", async () => {
    const { client, presenter, operations } = bridge();
    let finish!: (value: unknown) => void;
    client.get.mockImplementationOnce(() => new Promise((resolve) => { finish = resolve; }));
    const first = operations.inspectFunctionToolGrants(query);
    const firstResult = expect(first).rejects.toThrow();
    await Promise.resolve();
    const queued = operations.inspectFunctionToolGrants({ ...query, computerAllowance: 8 });
    const queuedResult = expect(queued).rejects.toMatchObject({ name: "AbortError" });
    presenter.mockReturnValue(UUID("9"));
    finish(wire(GRANT_REVIEW));
    await firstResult;
    await queuedResult;
    expect(client.get).toHaveBeenCalledTimes(1);
  });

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

  test.each(["read_only", "idempotent_write", "non_idempotent_write", "unclassified_external"])(
    "admits explicitly scoped execution-context %s grants without treating writes as MCP",
    async effectClass => {
      const { client, operations } = bridge();
      for (const dataEgressClass of ["none", "external_provider"]) {
        const review = { ...GRANT_REVIEW, requirements: GRANT_REVIEW.requirements.map(item =>
          item.toolBindingId === null ? item : {
            ...item, effectClass, dataEgressClass, authenticationClass: "none",
            grant: item.role === "agent_use" ? item.grant : { ...item.grant,
              capabilityName: "example.operation", riskClass: "high",
              authorityScopeSchemaId: "agent.tool.execution.authority_scope.v1" },
          }) };
        client.get.mockResolvedValue(wire(review));
        await expect(operations.inspectFunctionToolGrants(query)).resolves.toEqual(review);
        for (const alteration of [
          { authenticationClass: "oauth_bearer" },
          { dataEgressClass: "local_network" },
          ...(effectClass === "read_only" ? [] : [{ operationApprovalClass: "run_delegated" }]),
        ]) {
          client.get.mockResolvedValue(wire({ ...review, requirements: review.requirements.map(item =>
            item.toolBindingId === null ? item : { ...item, ...alteration }) }));
          await expect(operations.inspectFunctionToolGrants(query)).rejects.toThrow();
        }
      }
      expect(client.post).not.toHaveBeenCalled();
    },
  );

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
      { ...GRANT_REVIEW, requirements: GRANT_REVIEW.requirements.map(item => item.role === "conversation_context"
        ? { ...item, grant: { ...item.grant, authorityScopeSchemaId: "model.infer.contextual_tools.authority_scope.v2" } } : item) },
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
