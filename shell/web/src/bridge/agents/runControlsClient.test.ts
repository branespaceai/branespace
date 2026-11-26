import { afterEach, describe, expect, test, vi } from "vitest";
import { RunControlsMutationError, type RunControlsOperations } from "../../contracts/agents/runRequestControls";
import { createRunControlsOperations } from "./runControlsClient";
import { ApiClientError } from "../transport/apiClient";
import { createStableShellAuthorityController } from "../governance/authority/stableShellAuthority";
import { createTrustedShellSession } from "../governance/authority/trustedShellSession";
import type { TrustedRouteClient } from "../transport/trustedRouteClient";
import { createPolicySchema } from "../../../test-support/computerDelegationPolicy";
import { createAgentPolicySchema } from "../../../test-support/agentRunPolicy";
import { createAgenticHostOperations, type AgenticPresenterAuthority } from "./agenticClient";
import {
  APPROVAL_COMMITMENT, APPROVAL_ID, CHALLENGE_ID, CURRENT_PRESENTER_ID, SEQUENTIAL_PRESET_ID,
  SESSION_ID, TURN_ID, computerOperationApprovalResponse, currentPresenterAuthority, routeClient,
  sequentialPresetCatalogResponse,
} from "./agenticClient.test.fixture";

describe("computer operation approval and settlement", () => {
  test("a signing failure leaves the reviewed command unsent", async () => {
    const get = vi.fn<TrustedRouteClient["get"]>(async path => path.endsWith("/sequential-challenge")
      ? { schema_id: "conversation.turn.sequential_challenge.v1", schema_version: 1, state: "active", challenge_id: CHALLENGE_ID }
      : { ...computerOperationApprovalResponse(), can_remember_for_request: true });
    const post = vi.fn<TrustedRouteClient["post"]>();
    const host = createAgenticHostOperations(routeClient(get, post), {
      ...currentPresenterAuthority(), async sign() { throw new Error("Signing key unavailable."); },
    });
    try {
      const view = host.operations.bindAgenticView({ moduleId: "agentic", viewId: "computer" });
      const selection = { sessionId: SESSION_ID, turnId: TURN_ID };
      await view.getAgentSessionComputerOperationApproval!(selection);
      await expect(view.decideAgentSessionComputerOperation!({
        ...selection, approvalId: APPROVAL_ID, decision: "approve", rememberForRequest: true,
      })).rejects.toMatchObject({ kind: "invalid_request" });
      expect(post).not.toHaveBeenCalled();
    } finally { host.clear(); }
  });

  test.each(["once", "command", "folder"])("signs the selected %s scope", async (scope) => {
    const remember = scope !== "once";
    const folder = scope === "folder" ? "/example/photos" : undefined;
    const args = folder ? ["/bin/ls", "-1A", folder] : ["lp", "-d", "HP30138B534DD6", "summary.pdf"];
    const get = vi.fn<TrustedRouteClient["get"]>(async (path, options) => {
      if (path === "/api/v1/agent-run-sequential-composition-presets?limit=100") {
        return sequentialPresetCatalogResponse();
      }
      if (
        path ===
        `/api/v1/agent-sessions/${SESSION_ID}/turns/${TURN_ID}/sequential-challenge`
      ) {
        return {
          schema_id: "conversation.turn.sequential_challenge.v1",
          schema_version: 1,
          state: "active",
          challenge_id: CHALLENGE_ID,
        };
      }
      if (
        path ===
        `/api/v1/agent-runs/sequential/challenges/${CHALLENGE_ID}` +
          "/computer-operation-approval"
      ) {
        expect(options?.headers).toEqual({
          "Branespace-Presenter-Session-Id": CURRENT_PRESENTER_ID,
          Accept: "application/json; profile=request-domain-approval",
        });
        const review = computerOperationApprovalResponse();
        review.packet.plan.request.arguments = args;
        return { ...review, ...(remember ? { can_remember_for_request: true } : {}),
          ...(folder ? { folder_for_request: folder } : {}) };
      }
      throw new Error(`unexpected GET ${path}`);
    });
    const post = vi.fn<TrustedRouteClient["post"]>(async () => ({
      schema_id: "agent.run.computer_operation_approval_decision_result.v1",
      schema_version: 1,
      approval_id: APPROVAL_ID,
      state: "approved",
    }));
    const sign = vi.fn<AgenticPresenterAuthority["sign"]>(async (unsigned) => ({
      ...unsigned,
      mac: `hmac-sha256:${"f".repeat(64)}`,
    }));
    const presenterAuthority: AgenticPresenterAuthority = {
      currentMetadata: () => ({
        presenterSessionId: CURRENT_PRESENTER_ID,
        shellOrigin: "http://127.0.0.1:5173",
        actorId: "local.node.operator",
        authorityScope: "app_home:/tmp/branespace-dev",
        issuedAt: "2026-08-27T10:00:00Z",
        expiresAt: "2026-08-27T18:00:00Z",
      }),
      sign,
    };
    const host = createAgenticHostOperations(
      routeClient(get, post),
      presenterAuthority,
    );
    const operations = host.operations.bindAgenticView({
      moduleId: "ai.branespace.shell.agentic",
      viewId: "view-computer-approval",
    });

    const presets = await operations.listSequentialCompositionPresets?.();
    const query = await operations.getAgentSessionComputerOperationApproval?.({
      sessionId: SESSION_ID,
      turnId: TURN_ID,
    });
    if (!remember) {
      await expect(operations.decideAgentSessionComputerOperation?.({
        sessionId: SESSION_ID, turnId: TURN_ID, approvalId: APPROVAL_ID, decision: "approve", rememberForRequest: true,
      })).rejects.toThrow("no longer current");
      expect(sign).not.toHaveBeenCalled();
    }
    if (!folder) {
      await expect(operations.decideAgentSessionComputerOperation?.({
        sessionId: SESSION_ID, turnId: TURN_ID, approvalId: APPROVAL_ID, decision: "approve", allowFolderForRequest: true,
      })).rejects.toThrow("no longer current");
      expect(sign).not.toHaveBeenCalled();
    }
    const outcome = await operations.decideAgentSessionComputerOperation?.({
      sessionId: SESSION_ID,
      turnId: TURN_ID,
      approvalId: APPROVAL_ID,
      decision: "approve",
      ...(folder ? { allowFolderForRequest: true } : remember ? { rememberForRequest: true } : {}),
    });

    expect(presets?.defaultPresetId).toBe(SEQUENTIAL_PRESET_ID);
    expect(query).toEqual({
      state: "pending",
      operation: {
        approvalId: APPROVAL_ID,
        ...(remember ? { canRememberForRequest: true } : {}),
        ...(folder ? { folderForRequest: folder } : {}),
        executable: "/usr/bin/env",
        arguments: args,
        cwd: "/tmp/branespace-work/outputs",
        resourceReference: "aaaaaaaa-0000-4000-8000-00000000000a",
        principalClass: "current_user",
        fingerprint: "aaaaaaaaaaaaaaaa",
        expiresAt: "2026-08-27T10:05:00Z",
      },
    });
    expect(sign).toHaveBeenCalledWith(
      expect.objectContaining({
        presenter_session_id: CURRENT_PRESENTER_ID,
        target_kind: folder ? "computer_folder_for_request" : remember ? "computer_operation_for_request" : "computer_operation",
        target_id: APPROVAL_ID,
        target_commitment: APPROVAL_COMMITMENT,
        presenter_nonce: "A".repeat(43),
      }),
    );
    expect(outcome).toEqual({ approvalId: APPROVAL_ID, state: "approved" });
    expect(post).toHaveBeenCalledWith(
      `/api/v1/agent-runs/sequential/challenges/${CHALLENGE_ID}` +
        `/computer-operation-approvals/${APPROVAL_ID}/decisions`,
      expect.objectContaining({
        acceptedStatuses: [409, 410, 503],
        body: expect.objectContaining({
          approval_id: APPROVAL_ID,
          approval_plan_commitment: APPROVAL_COMMITMENT,
          decision: "approve",
        }),
      }),
    );
    host.clear();
  });

  test.each([
    ["unavailable", "none", "none", 3],
    ["unavailable", "active", "unavailable", 3],
    ["outcome_unknown", "none", "outcome_unknown", 2],
  ] as const)("reconciles %s against %s without deciding an operation", async (state, later, expected, reads) => {
    let challengeReads = 0;
    const get = vi.fn<TrustedRouteClient["get"]>(async (path) => {
      if (path.endsWith("/sequential-challenge")) {
        const active = ++challengeReads === 1 || later === "active";
        return { schema_id: "conversation.turn.sequential_challenge.v1", schema_version: 1,
          state: active ? "active" : "none", challenge_id: active ? CHALLENGE_ID : null };
      }
      return { schema_id: "agent.run.computer_operation_approval_query_result.v1",
        schema_version: 1, state, approval_id: null, packet: null };
    });
    const post = vi.fn<TrustedRouteClient["post"]>();
    const host = createAgenticHostOperations(routeClient(get, post), currentPresenterAuthority());
    const view = host.operations.bindAgenticView({ moduleId: "agentic", viewId: "settlement" });
    expect(await view.getAgentSessionComputerOperationApproval!({ sessionId: SESSION_ID, turnId: TURN_ID }))
      .toEqual({ state: expected, operation: null });
    expect(get).toHaveBeenCalledTimes(reads);
    expect(post).not.toHaveBeenCalled();
    host.clear();
  });
});

const policy = { maximum_computer_allowance: 4, maximum_delegation_lifetime_seconds: 600 };
const policyBody = { ...policy };
const operators = ["fixture.first:v1", "fixture.second", "fixture.first:v1"];
const policyResponse = (revision: number | null = 12, value: unknown = policyBody, schema: unknown = createPolicySchema()) => ({
  schema_id: "computer.delegation.policy.v1", revision, capability_name: "computer.execute",
  authority_profile_id: "computer.execute.policy.run_delegated.v1", policy_schema: schema, policy: value,
});
const selectionResponse = (revision: number | null = 12, value: unknown = operators) => ({
  schema_id: "response.construction.selection.v1", revision, operator_provider_ids: value,
});
const agentPolicy = { maximum_model_rounds: 80 };
const agentPolicyResponse = (revision: number | null = 12, value: unknown = agentPolicy, schema: unknown = createAgentPolicySchema()) => ({
  schema_id: "agent.run.policy.v1", revision, capability_name: "agent.run",
  authority_profile_id: "agent.run.policy.execution.v1", policy_schema: schema, policy: value,
});
const resources = [{
  name: "computer delegation policy", path: "/api/v1/computer-delegation-policy", unavailable: "computer_delegation_policy_unavailable",
  response: policyResponse, request: { expectedRevision: 11, policy }, body: { expected_revision: 11, policy: policyBody },
  expected: { revision: 12, policySchema: createPolicySchema(), policy }, different: policyResponse(12, { ...policyBody, maximum_computer_allowance: 8 }),
  inspect: (operations: RunControlsOperations) => operations.inspectPolicy(),
  replace: (operations: RunControlsOperations, request: unknown) => operations.replacePolicy(request as Parameters<RunControlsOperations["replacePolicy"]>[0]),
  malformed: [
    { ...policyResponse(), capability_name: "model.infer" }, { ...policyResponse(), authority_profile_id: "different" },
    policyResponse(12, { ...policyBody, maximum_computer_allowance: true }), policyResponse(12, { ...policyBody, maximum_computer_allowance: Number.MAX_SAFE_INTEGER + 1 }),
    policyResponse(12, { ...policyBody, maximum_delegation_lifetime_seconds: 0 }), policyResponse(12, { ...policyBody, maximum_delegation_lifetime_seconds: Number.MAX_SAFE_INTEGER + 1 }),
    policyResponse(12, { ...policyBody, extra: true }),
    { ...policyResponse(), policy_schema: undefined },
    policyResponse(12, policyBody, null),
    policyResponse(12, policyBody, { ...createPolicySchema(), type: "array" }),
    policyResponse(12, policyBody, { ...createPolicySchema(), additionalProperties: true }),
    policyResponse(12, policyBody, { ...createPolicySchema(), required: ["missing_field"] }),
    policyResponse(12, policyBody, { ...createPolicySchema(), properties: {
      ...createPolicySchema().properties, maximum_computer_allowance: { type: "string", title: "Actions", description: "Unsupported", minimum: 1, maximum: 16 },
    } }),
    policyResponse(12, policyBody, { ...createPolicySchema(), properties: {
      ...createPolicySchema().properties, maximum_computer_allowance: { type: "integer", title: "Actions", description: "Inverted", minimum: 17, maximum: 16 },
    } }),
    policyResponse(12, policyBody, { ...createPolicySchema(), properties: {
      ...createPolicySchema().properties, maximum_computer_allowance: { type: "integer", title: "Actions", description: "Missing minimum" },
    } }),
    policyResponse(12, policyBody, { ...createPolicySchema(), title: 42 }),
  ],
  invalidRequests: [
    ...[1.5, Number.NaN, Number.POSITIVE_INFINITY, Number.MAX_SAFE_INTEGER + 1].map(value => ({
      expectedRevision: 11, policy: { ...policy, maximum_computer_allowance: value },
    })),
    { expectedRevision: 11, policy: { ...policy, extra: true } },
    ...[null, [], {}, { "unsupported-key": 1 }, { constructor: 1 }].map(value => ({
      expectedRevision: 11, policy: value,
    })),
  ],
}, {
  name: "agent run policy", path: "/api/v1/agent-run-policy", unavailable: "agent_run_policy_unavailable",
  response: agentPolicyResponse, request: { expectedRevision: 11, policy: agentPolicy }, body: { expected_revision: 11, policy: agentPolicy },
  expected: { revision: 12, policySchema: createAgentPolicySchema(), policy: agentPolicy },
  different: agentPolicyResponse(12, { maximum_model_rounds: 81 }),
  inspect: (operations: RunControlsOperations) => operations.inspectAgentPolicy(),
  replace: (operations: RunControlsOperations, request: unknown) => operations.replaceAgentPolicy(request as Parameters<RunControlsOperations["replaceAgentPolicy"]>[0]),
  malformed: [
    policyResponse(), { ...agentPolicyResponse(), capability_name: "computer.execute" },
    { ...agentPolicyResponse(), authority_profile_id: "computer.execute.policy.run_delegated.v1" },
    agentPolicyResponse(12, { maximum_model_rounds: 0 }), agentPolicyResponse(12, { maximum_model_rounds: Number.MAX_SAFE_INTEGER + 1 }),
    agentPolicyResponse(12, { maximum_model_rounds: 80, extra: 1 }),
    agentPolicyResponse(12, agentPolicy, { ...createAgentPolicySchema(), required: [] }),
  ],
  invalidRequests: [true, 0.5, Number.POSITIVE_INFINITY, Number.MAX_SAFE_INTEGER + 1].map(value => ({
    expectedRevision: 11, policy: { maximum_model_rounds: value },
  })),
}, {
  name: "response construction selection", path: "/api/v1/response-construction-selection", unavailable: "response_construction_selection_unavailable",
  response: selectionResponse, request: { expectedRevision: 11, operatorProviderIds: operators },
  body: { expected_revision: 11, operator_provider_ids: operators }, expected: { revision: 12, operatorProviderIds: operators },
  different: selectionResponse(12, ["different"]),
  inspect: (operations: RunControlsOperations) => operations.inspectSelection(),
  replace: (operations: RunControlsOperations, request: unknown) => operations.replaceSelection(request as Parameters<RunControlsOperations["replaceSelection"]>[0]),
  malformed: [{ ...selectionResponse(), operator_provider_ids: undefined }, selectionResponse(12, ["private value with spaces"]), selectionResponse(12, ["ą"]),
    selectionResponse(12, ["example.filter\n"]), selectionResponse(12, Array(33).fill("fixture")), selectionResponse(12, ["x".repeat(256)])],
  invalidRequests: [{ expectedRevision: 11, operatorProviderIds: ["x".repeat(256)] }, { expectedRevision: 11, operatorProviderIds: ["example.filter\n"] },
    { expectedRevision: 11, operatorProviderIds: undefined }],
}];
afterEach(() => vi.restoreAllMocks());
function fixture(response: unknown = policyResponse()) {
  const state = { authority: {} };
  const client = { get: vi.fn(async (_path: string): Promise<unknown> => response), put: vi.fn(async (): Promise<unknown> => response) };
  return { client, state, operations: createRunControlsOperations(client as unknown as TrustedRouteClient, () => state.authority) };
}

for (const resource of resources) describe(resource.name, () => {
  test("reads exact immutable snapshots without synthesizing a fallback", async () => {
    const { operations, client } = fixture(resource.response(null));
    const result = await resource.inspect(operations);
    expect(result).toEqual({ ...resource.expected, revision: null });
    expect(Object.isFrozen(result)).toBe(true);
    expect(client.get).toHaveBeenCalledExactlyOnceWith(resource.path, { signal: undefined, maxResponseBytes: 16_384 });
    expect(client.put).not.toHaveBeenCalled();
  });

  test.each([
    { ...resource.response(), schema_id: "other.v1" }, { ...resource.response(), extra: true }, resource.response(0), resource.response(-1),
    resource.response(Number.MAX_SAFE_INTEGER + 1), ...resource.malformed,
  ])("rejects malformed persisted state without a fallback: %j", async (value) => {
    const { operations, client } = fixture(value);
    await expect(resource.inspect(operations)).rejects.toThrow("Run controls are unavailable.");
    expect(client.put).not.toHaveBeenCalled();
  });

  test("replaces only its closed body using independent CAS and accepts an unchanged revision", async () => {
    const { operations, client } = fixture(resource.response(11)); const abort = new AbortController();
    await expect(resource.replace(operations, { ...resource.request, signal: abort.signal })).resolves.toEqual({ ...resource.expected, revision: 11 });
    expect(client.put).toHaveBeenCalledExactlyOnceWith(resource.path, {
      body: resource.body, signal: abort.signal, maxResponseBytes: 16_384, acceptedStatuses: [503],
    });
    client.put.mockResolvedValue(resource.response(12));
    await expect(resource.replace(operations, { ...resource.request, expectedRevision: null })).resolves.toMatchObject({ revision: 12 });
  });

  test.each([{ ...resource.request, expectedRevision: 0 }, ...resource.invalidRequests])("refuses malformed updates before dispatch: %j", async (value) => {
    const { operations, client } = fixture(resource.response());
    await expect(resource.replace(operations, value)).rejects.toMatchObject({ state: "refused" });
    expect(client.put).not.toHaveBeenCalled();
  });

  test.each([[409, "conflict"], [422, "refused"], [400, "refused"], [413, "refused"], [401, "refused"], [403, "refused"]] as const)("classifies HTTP %i as %s without retry", async (status, state) => {
    const { operations, client } = fixture(resource.response()); client.put.mockRejectedValueOnce(new ApiClientError("private HTTP detail", "http", status));
    const result = await resource.replace(operations, resource.request).catch((error: unknown) => error);
    expect(result).toBeInstanceOf(RunControlsMutationError); expect(result).toMatchObject({ state });
    expect(String(result)).not.toContain("private HTTP detail"); expect(client.put).toHaveBeenCalledTimes(1);
    await expect(resource.replace(operations, resource.request)).resolves.toMatchObject({ revision: 12 });
  });

  test("distinguishes known unavailable writes from uncertain commits", async () => {
    const { operations, client } = fixture(resource.response());
    client.put.mockResolvedValueOnce({ detail: resource.unavailable });
    await expect(resource.replace(operations, resource.request)).rejects.toMatchObject({ state: "unavailable" });
    client.put.mockResolvedValueOnce({ detail: "outcome_unknown" });
    await expect(resource.replace(operations, resource.request)).rejects.toMatchObject({ state: "outcome_unknown" });
    await expect(resource.replace(operations, resource.request)).rejects.toMatchObject({ state: "outcome_unknown" });
    expect(client.put).toHaveBeenCalledTimes(2);
  });

  test.each([
    new ApiClientError("private transport failure", "network"), new ApiClientError("private abort", "aborted"),
    new ApiClientError("private body", "invalid_json"), new ApiClientError("private failure", "http", 500),
  ])("requires a successful fresh read after an uncertain update", async (failure) => {
    const { operations, client } = fixture(resource.response()); client.put.mockRejectedValueOnce(failure);
    const result = await resource.replace(operations, resource.request).catch((error: unknown) => error);
    expect(result).toMatchObject({ state: "outcome_unknown" }); expect(String(result)).not.toContain("private");
    client.get.mockRejectedValueOnce(new Error("private read failure"));
    await expect(resource.inspect(operations)).rejects.toThrow();
    await expect(resource.replace(operations, resource.request)).rejects.toMatchObject({ state: "outcome_unknown" });
    expect(client.put).toHaveBeenCalledTimes(1);
    await expect(resource.inspect(operations)).resolves.toEqual(resource.expected);
    client.put.mockResolvedValue(resource.response(13));
    await expect(resource.replace(operations, { ...resource.request, expectedRevision: 12 })).resolves.toMatchObject({ revision: 13 });
    expect(client.put).toHaveBeenCalledTimes(2);
  });

  test.each([resource.response(null), resource.response(10), resource.different, { ...resource.response(), extra: true }])("invalid acknowledgement never establishes success: %j", async (value) => {
    const { operations, client } = fixture(value);
    await expect(resource.replace(operations, resource.request)).rejects.toMatchObject({ state: "outcome_unknown" });
    await expect(resource.replace(operations, resource.request)).rejects.toMatchObject({ state: "outcome_unknown" });
    expect(client.put).toHaveBeenCalledTimes(1);
  });

  test("a read started before an uncertain PUT cannot reconcile it", async () => {
    const { operations, client } = fixture(resource.response()); let finish!: (value: unknown) => void;
    client.get.mockImplementationOnce(() => new Promise((resolve) => { finish = resolve; }));
    const oldRead = resource.inspect(operations); const check = expect(oldRead).rejects.toThrow();
    client.put.mockRejectedValueOnce(new ApiClientError("lost", "network"));
    await expect(resource.replace(operations, resource.request)).rejects.toMatchObject({ state: "outcome_unknown" });
    finish(resource.response()); await check;
    await expect(resource.replace(operations, resource.request)).rejects.toMatchObject({ state: "outcome_unknown" });
    expect(client.put).toHaveBeenCalledTimes(1);
  });

  test("serializes updates and refuses reads that could reconcile an unfinished write", async () => {
    const { operations, client } = fixture(resource.response()); let finish!: (value: unknown) => void;
    client.put.mockImplementationOnce(() => new Promise((resolve) => { finish = resolve; }));
    const saving = resource.replace(operations, resource.request);
    await expect(resource.replace(operations, resource.request)).rejects.toMatchObject({ state: "unavailable" });
    await expect(resource.inspect(operations)).rejects.toThrow();
    expect(client.get).not.toHaveBeenCalled(); expect(client.put).toHaveBeenCalledTimes(1);
    finish(resource.response()); await saving;
  });

  test("cancellation before dispatch differs from cancellation after dispatch", async () => {
    const { operations, client } = fixture(resource.response()); const abort = new AbortController(); abort.abort();
    await expect(resource.replace(operations, { ...resource.request, signal: abort.signal })).rejects.toMatchObject({ state: "refused" });
    expect(client.put).not.toHaveBeenCalled();
    const live = new AbortController(); client.put.mockImplementationOnce(async () => { live.abort(); return resource.response(); });
    await expect(resource.replace(operations, { ...resource.request, signal: live.signal })).rejects.toMatchObject({ state: "outcome_unknown" });
    expect(client.put).toHaveBeenCalledTimes(1);
  });

  test("authority replacement rejects stale reads and preserves uncertain dispatched writes", async () => {
    const { operations, client, state } = fixture(resource.response());
    client.get.mockImplementationOnce(async () => { state.authority = {}; return resource.response(); });
    await expect(resource.inspect(operations)).rejects.toThrow();
    client.put.mockImplementationOnce(async () => { state.authority = {}; return resource.response(); });
    await expect(resource.replace(operations, resource.request)).rejects.toMatchObject({ state: "outcome_unknown" });
  });

  test("ignored write abort releases the latch while retaining unknown until authoritative reread", async () => {
    const { operations, client } = fixture(resource.response()); const abort = new AbortController();
    let finish!: (value: unknown) => void;
    client.put.mockImplementationOnce(() => new Promise((resolve) => { finish = resolve; }));
    const saving = resource.replace(operations, { ...resource.request, signal: abort.signal });
    const check = expect(saving).rejects.toMatchObject({ state: "outcome_unknown" }); abort.abort(); await check;
    await expect(resource.replace(operations, resource.request)).rejects.toMatchObject({ state: "outcome_unknown" });
    await expect(resource.inspect(operations)).resolves.toMatchObject({ revision: 12 });
    finish(resource.response(99));
    await expect(resource.replace(operations, { ...resource.request, expectedRevision: 12 })).resolves.toMatchObject({ revision: 12 });
    expect(client.put).toHaveBeenCalledTimes(2);
  });
});

test.each([null, [], ["fixture.first:v1", "fixture.first:v1"]])("preserves null, empty, ordered and duplicate operator choices: %j", async (value) => {
  const { operations, client } = fixture(selectionResponse(null, value));
  await expect(operations.inspectSelection()).resolves.toEqual({ revision: null, operatorProviderIds: value });
  client.put.mockResolvedValue(selectionResponse(12, value));
  const result = await operations.replaceSelection({ expectedRevision: null, operatorProviderIds: value });
  expect(result.operatorProviderIds).toEqual(value);
  if (result.operatorProviderIds) expect(Object.isFrozen(result.operatorProviderIds)).toBe(true);
  expect(client.put.mock.calls[0]).toEqual(["/api/v1/response-construction-selection", {
    body: { expected_revision: null, operator_provider_ids: value }, signal: undefined, maxResponseBytes: 16_384, acceptedStatuses: [503],
  }]);
});

test("policy uncertainty does not block selection and cannot be reconciled by reading selection", async () => {
  const { operations, client } = fixture(selectionResponse());
  client.put.mockRejectedValueOnce(new ApiClientError("lost", "network"));
  await expect(operations.replacePolicy({ expectedRevision: 11, policy })).rejects.toMatchObject({ state: "outcome_unknown" });
  await expect(operations.inspectSelection()).resolves.toMatchObject({ revision: 12 });
  await expect(operations.replaceSelection({ expectedRevision: 11, operatorProviderIds: operators })).resolves.toMatchObject({ revision: 12 });
  await expect(operations.replacePolicy({ expectedRevision: 11, policy })).rejects.toMatchObject({ state: "outcome_unknown" });
  expect(client.put).toHaveBeenCalledTimes(2);
});

test("an uncertain agent-policy save is isolated from computer policy and response selection", async () => {
  const { operations, client } = fixture();
  client.get.mockImplementation(async path => path === "/api/v1/agent-run-policy" ? agentPolicyResponse() : policyResponse());
  client.put.mockRejectedValueOnce(new ApiClientError("lost response", "network"));
  const request = { expectedRevision: 11, policy: agentPolicy };
  await expect(operations.replaceAgentPolicy(request)).rejects.toMatchObject({ state: "outcome_unknown" });
  await operations.inspectPolicy();
  await expect(operations.replacePolicy({ expectedRevision: 11, policy })).resolves.toMatchObject({ policy });
  await expect(operations.replaceAgentPolicy(request)).rejects.toMatchObject({ state: "outcome_unknown" });
  expect(client.put).toHaveBeenCalledTimes(2);
  await operations.inspectAgentPolicy(); client.put.mockResolvedValue(agentPolicyResponse());
  await expect(operations.replaceAgentPolicy(request)).resolves.toMatchObject({ policy: agentPolicy });
});


test.each(resources)("stable Shell exposes $name operations and retires stale results without replay", async (resource) => {
  let finish!: (value: Response) => void;
  const firstFetch = vi.fn<typeof fetch>(() => new Promise((resolve) => { finish = resolve; }));
  const secondFetch = vi.fn<typeof fetch>(async () => new Response(JSON.stringify(resource.response()), { headers: { "Content-Type": "application/json" } }));
  const metadata = { presenterSessionId: "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa", actorId: "local.node.operator" as const,
    authorityScope: "app_home:/tmp/run-controls-fixture", shellOrigin: "http://127.0.0.1:5173",
    issuedAt: "2026-01-01T00:00:00Z", expiresAt: "2099-01-01T00:00:00Z" };
  const first = createTrustedShellSession("fixture-first", metadata, {} as CryptoKey, { fetchImpl: firstFetch, runtimeGenerationId: "first" });
  const second = createTrustedShellSession("fixture-second", { ...metadata }, {} as CryptoKey, { fetchImpl: secondFetch, runtimeGenerationId: "second" });
  const controller = createStableShellAuthorityController(first);
  try {
    const commands = controller.commands;
    const reading = resource.inspect(commands); const check = expect(reading).rejects.toThrow();
    controller.installSession(second);
    finish(new Response(JSON.stringify(resource.response()), { headers: { "Content-Type": "application/json" } })); await check;
    await expect(resource.inspect(commands)).resolves.toEqual(resource.expected);
    await expect(resource.replace(commands, resource.request)).resolves.toEqual(resource.expected);
    expect(firstFetch).toHaveBeenCalledTimes(1); expect(secondFetch).toHaveBeenCalledTimes(2);
    expect("get" in commands).toBe(false); expect("put" in commands).toBe(false);
    expect(secondFetch.mock.calls[1]![0]).toBe(resource.path);
    expect(secondFetch.mock.calls[1]![1]?.method).toBe("PUT");
  } finally { first.invalidate(); second.invalidate(); controller.dispose(); }
});


test("policy snapshots retain arbitrary schema fields, supplied bounds and immutable metadata", async () => {
  const schema = {
    ...createPolicySchema(), title: "Fixture policy", description: "An independently described policy.",
    required: ["attempt_limit", "validity_seconds", "byte_allowance"],
    properties: {
      validity_seconds: { type: "integer", title: "Window", description: "Declared window.", minimum: 10, maximum: 12_000 },
      attempt_limit: { type: "integer", title: "Attempts", description: "Declared attempts.", minimum: 2, maximum: 500 },
      byte_allowance: { type: "integer", title: "Bytes", description: "Declared bytes.", minimum: 1, maximum: 1_000_000 },
    },
  };
  const values = { attempt_limit: 200, validity_seconds: 7200, byte_allowance: 65_536 };
  const { operations, client } = fixture(policyResponse(12, values, schema));
  const snapshot = await operations.inspectPolicy();
  expect(snapshot).toEqual({ revision: 12, policySchema: schema, policy: values });
  expect(Object.keys(snapshot.policySchema.properties)).toEqual(["validity_seconds", "attempt_limit", "byte_allowance"]);
  expect(Object.isFrozen(snapshot.policySchema)).toBe(true);
  expect(Object.isFrozen(snapshot.policySchema.properties)).toBe(true);
  expect(Object.isFrozen(snapshot.policySchema.properties.attempt_limit)).toBe(true);
  expect(Object.isFrozen(snapshot.policySchema.required)).toBe(true);
  expect(Object.isFrozen(snapshot.policy)).toBe(true);
  schema.properties.attempt_limit.maximum = 1;
  schema.required.push("late_field"); values.attempt_limit = 1;
  expect(snapshot.policySchema.properties.attempt_limit?.maximum).toBe(500);
  expect(snapshot.policySchema.required).not.toContain("late_field");
  expect(snapshot.policy.attempt_limit).toBe(200);
  expect(client.put).not.toHaveBeenCalled();
});

test("policy writes pass generic safe integers without imposing host policy bounds", async () => {
  const schema = { ...createPolicySchema(), required: ["attempt_limit", "validity_seconds", "offset", "optional_allowance"], properties: {
    attempt_limit: { type: "integer", title: "Attempts", description: "Declared count.", minimum: 1, maximum: 1000 },
    validity_seconds: { type: "integer", title: "Window", description: "Declared window.", minimum: 1, maximum: 20_000 },
    offset: { type: "integer", title: "Offset", description: "Declared offset.", minimum: -10, maximum: 10 },
    optional_allowance: { type: "integer", title: "Optional allowance", description: "Zero is permitted.", minimum: 0, maximum: 10 },
  } };
  const values = { attempt_limit: 200, validity_seconds: 7200, offset: -1, optional_allowance: 0 };
  const { operations, client } = fixture(policyResponse(12, values, schema));
  await expect(operations.replacePolicy({ expectedRevision: 11, policy: values })).resolves.toMatchObject({ policy: values });
  expect(client.put).toHaveBeenCalledExactlyOnceWith("/api/v1/computer-delegation-policy", {
    body: { expected_revision: 11, policy: values }, signal: undefined, maxResponseBytes: 16_384, acceptedStatuses: [503],
  });
});

test.each([
  { maximum_computer_allowance: 42, maximum_delegation_lifetime_seconds: 7200 },
  { maximum_computer_allowance: Number.MAX_SAFE_INTEGER, maximum_delegation_lifetime_seconds: Number.MAX_SAFE_INTEGER },
])("an omitted maximum preserves exact policy values without an artificial ceiling: %j", async (values) => {
  const { operations, client } = fixture(policyResponse(12, values));
  const snapshot = await operations.inspectPolicy();
  expect(snapshot.policy).toEqual(values);
  expect(Object.values(snapshot.policySchema.properties).every(field => !Object.hasOwn(field, "maximum"))).toBe(true);
  await expect(operations.replacePolicy({ expectedRevision: 11, policy: values })).resolves.toEqual(snapshot);
  expect(client.put).toHaveBeenCalledExactlyOnceWith("/api/v1/computer-delegation-policy", {
    body: { expected_revision: 11, policy: values }, signal: undefined, maxResponseBytes: 16_384, acceptedStatuses: [503],
  });
});

test.each([
  { minimum: undefined }, { minimum: null }, { minimum: "1" }, { minimum: Number.NaN },
  { minimum: Number.MAX_SAFE_INTEGER + 1 }, { type: undefined },
  { maximum: undefined }, { maximum: null }, { maximum: "42" }, { maximum: Number.NaN },
  { maximum: Number.POSITIVE_INFINITY }, { maximum: Number.MAX_SAFE_INTEGER + 1 }, { maximum: 0 },
  { exclusiveMaximum: 100 },
])("optional maxima do not weaken schema validation: %j", async (override) => {
  const schema = createPolicySchema();
  const invalid = { ...schema, properties: { ...schema.properties,
    maximum_computer_allowance: { ...schema.properties.maximum_computer_allowance, ...override },
  } };
  const { operations, client } = fixture(policyResponse(12, policy, invalid));
  await expect(operations.inspectPolicy()).rejects.toThrow("Run controls are unavailable.");
  expect(client.put).not.toHaveBeenCalled();
});

test.each([0, -1])("the backend refuses invalid policy-specific value %i after dispatch", async (value) => {
  const { operations, client } = fixture();
  client.put.mockRejectedValueOnce(new ApiClientError("policy minimum is one", "http", 422));
  const values = { ...policy, maximum_computer_allowance: value };
  await expect(operations.replacePolicy({ expectedRevision: 11, policy: values })).rejects.toMatchObject({ state: "refused" });
  expect(client.put).toHaveBeenCalledExactlyOnceWith("/api/v1/computer-delegation-policy", {
    body: { expected_revision: 11, policy: values }, signal: undefined, maxResponseBytes: 16_384, acceptedStatuses: [503],
  });
});

test("returned policy values must fit the returned schema before a write acknowledgement establishes success", async () => {
  const schema = { ...createPolicySchema(), required: ["attempt_limit"], properties: {
    attempt_limit: { type: "integer", title: "Attempts", description: "Declared count.", minimum: 1, maximum: 10 },
  } };
  const values = { attempt_limit: 200 };
  const { operations, client } = fixture(policyResponse(12, values, schema));
  await expect(operations.replacePolicy({ expectedRevision: 11, policy: values })).rejects.toMatchObject({ state: "outcome_unknown" });
  expect(client.put).toHaveBeenCalledOnce();
  await expect(operations.inspectPolicy()).rejects.toThrow("Run controls are unavailable.");
  await expect(operations.replacePolicy({ expectedRevision: 11, policy: values })).rejects.toMatchObject({ state: "outcome_unknown" });
  expect(client.put).toHaveBeenCalledOnce();
});
