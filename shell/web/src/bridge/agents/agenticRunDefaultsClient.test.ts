import { afterEach, describe, expect, test, vi } from "vitest";
import { AgenticRunDefaultsMutationError, type AgenticRunDefaults } from "../../contracts/agents/agenticRunDefaults";
import { createAgenticRunDefaultsOperations } from "./agenticRunDefaultsClient";
import { ApiClientError } from "../transport/apiClient";
import { createStableShellAuthorityController } from "../authority/stableShellAuthority";
import { createTrustedShellSession } from "../authority/trustedShellSession";
import type { TrustedRouteClient } from "../transport/trustedRouteClient";

const PATH = "/api/v1/agent-run-defaults";
const defaults: AgenticRunDefaults = { computerAllowance: 4, delegationLifetimeSeconds: 600, responseOperators: ["fixture.first:v1", "fixture.second", "fixture.first:v1"] };
const body = { computer_allowance: 4, delegation_lifetime_seconds: 600, response_operators: [...defaults.responseOperators!] };
const response = (revision: number | null = 12, values: unknown = body) => ({ schema_id: "agent.run.defaults.v1", revision, defaults: values });
const request = { expectedRevision: 11, defaults };
afterEach(() => vi.restoreAllMocks());

function fixture() {
  const state = { authority: {} };
  const client = { get: vi.fn(async () => response()), put: vi.fn(async () => response()) };
  return { client, state, operations: createAgenticRunDefaultsOperations(client as unknown as TrustedRouteClient, () => state.authority) };
}

describe("saved Agentic run defaults", () => {
  test.each([null, [], ["fixture.first:v1", "fixture.first:v1"]])("preserves ordered operator state %j and absent settings without synthesizing defaults", async (operators) => {
    const { operations, client } = fixture();
    client.get.mockResolvedValue(response(null, { ...body, response_operators: operators }));
    const result = await operations.inspectAgenticRunDefaults();
    expect(result).toEqual({ revision: null, defaults: { ...defaults, responseOperators: operators } });
    expect(Object.isFrozen(result)).toBe(true); expect(Object.isFrozen(result.defaults)).toBe(true);
    expect(client.get).toHaveBeenCalledExactlyOnceWith(PATH, { signal: undefined, maxResponseBytes: 16_384 });
    expect(client.put).not.toHaveBeenCalled();
  });

  test.each([
    { ...response(), schema_id: "other.v1" }, { ...response(), extra: true }, response(0), response(-1), response(Number.MAX_SAFE_INTEGER + 1),
    response(12, { ...body, computer_allowance: true }), response(12, { ...body, computer_allowance: 17 }),
    response(12, { ...body, delegation_lifetime_seconds: 0 }), response(12, { ...body, delegation_lifetime_seconds: 3601 }),
    response(12, { ...body, response_operators: ["private value with spaces"] }), response(12, { ...body, response_operators: ["ą"] }),
    response(12, { ...body, response_operators: ["example.filter\n"] }),
    response(12, { ...body, response_operators: Array(33).fill("fixture") }), response(12, { ...body, token: "private" }),
  ])("rejects malformed persisted state without a fallback", async (value) => {
    const { operations, client } = fixture(); client.get.mockResolvedValue(value);
    await expect(operations.inspectAgenticRunDefaults()).rejects.toThrow("Run defaults are unavailable.");
    expect(client.put).not.toHaveBeenCalled();
  });

  test("replaces only the closed defaults body using exact CAS and accepts an unchanged saved revision", async () => {
    const { operations, client } = fixture(); const abort = new AbortController();
    client.put.mockResolvedValue(response(11));
    await expect(operations.replaceAgenticRunDefaults({ ...request, signal: abort.signal }))
      .resolves.toEqual({ revision: 11, defaults });
    expect(client.put).toHaveBeenCalledExactlyOnceWith(PATH, {
      body: { expected_revision: 11, defaults: body }, signal: abort.signal, maxResponseBytes: 16_384, acceptedStatuses: [503],
    });
    client.put.mockResolvedValue(response(12));
    await expect(operations.replaceAgenticRunDefaults({ ...request, expectedRevision: null })).resolves.toMatchObject({ revision: 12 });
  });

  test.each([
    { ...request, expectedRevision: 0 }, { ...request, defaults: { ...defaults, computerAllowance: 1.5 } },
    { ...request, defaults: { ...defaults, responseOperators: ["x".repeat(256)] } },
    { ...request, defaults: { ...defaults, responseOperators: ["example.filter\n"] } },
    { ...request, defaults: { ...defaults, responseOperators: undefined } },
    { ...request, defaults: { ...defaults, extra: true } },
  ])("refuses malformed updates before dispatch", async (value) => {
    const { operations, client } = fixture();
    await expect(operations.replaceAgenticRunDefaults(value as typeof request)).rejects.toMatchObject({ state: "refused" });
    expect(client.put).not.toHaveBeenCalled();
  });

  test.each([[409, "conflict"], [422, "refused"], [400, "refused"], [413, "refused"], [401, "refused"], [403, "refused"]] as const)("classifies HTTP %i as %s without retry", async (status, state) => {
    const { operations, client } = fixture(); client.put.mockRejectedValueOnce(new ApiClientError("private HTTP detail", "http", status));
    const result = await operations.replaceAgenticRunDefaults(request).catch((error: unknown) => error);
    expect(result).toBeInstanceOf(AgenticRunDefaultsMutationError); expect(result).toMatchObject({ state });
    expect(String(result)).not.toContain("private HTTP detail"); expect(client.put).toHaveBeenCalledTimes(1);
    await expect(operations.replaceAgenticRunDefaults(request)).resolves.toMatchObject({ revision: 12 });
  });

  test("distinguishes a known unavailable write from an uncertain commit", async () => {
    const { operations, client } = fixture();
    client.put.mockResolvedValueOnce({ detail: "agent_run_defaults_unavailable" } as unknown as ReturnType<typeof response>);
    await expect(operations.replaceAgenticRunDefaults(request)).rejects.toMatchObject({ state: "unavailable" });
    client.put.mockResolvedValueOnce({ detail: "agent_run_defaults_outcome_unknown" } as unknown as ReturnType<typeof response>);
    await expect(operations.replaceAgenticRunDefaults(request)).rejects.toMatchObject({ state: "outcome_unknown" });
    await expect(operations.replaceAgenticRunDefaults(request)).rejects.toMatchObject({ state: "outcome_unknown" });
    expect(client.put).toHaveBeenCalledTimes(2);
  });

  test.each([
    new ApiClientError("private transport failure", "network"), new ApiClientError("private abort", "aborted"),
    new ApiClientError("private body", "invalid_json"), new ApiClientError("private failure", "http", 500),
  ])("requires a successful fresh read after an uncertain update", async (failure) => {
    const { operations, client } = fixture(); client.put.mockRejectedValueOnce(failure);
    const result = await operations.replaceAgenticRunDefaults(request).catch((error: unknown) => error);
    expect(result).toMatchObject({ state: "outcome_unknown" }); expect(String(result)).not.toContain("private");
    client.get.mockRejectedValueOnce(new Error("private read failure"));
    await expect(operations.inspectAgenticRunDefaults()).rejects.toThrow();
    await expect(operations.replaceAgenticRunDefaults(request)).rejects.toMatchObject({ state: "outcome_unknown" });
    expect(client.put).toHaveBeenCalledTimes(1);
    const current = await operations.inspectAgenticRunDefaults();
    expect(current).toEqual({ revision: 12, defaults });
    client.put.mockResolvedValue(response(13));
    await expect(operations.replaceAgenticRunDefaults({ ...request, expectedRevision: current.revision })).resolves.toMatchObject({ revision: 13 });
    expect(client.put).toHaveBeenCalledTimes(2);
  });

  test.each([response(null), response(10), response(12, { ...body, computer_allowance: 8 }), { ...response(), extra: true }])("an invalid write acknowledgement never establishes success", async (value) => {
    const { operations, client } = fixture(); client.put.mockResolvedValue(value);
    await expect(operations.replaceAgenticRunDefaults(request)).rejects.toMatchObject({ state: "outcome_unknown" });
    await expect(operations.replaceAgenticRunDefaults(request)).rejects.toMatchObject({ state: "outcome_unknown" });
    expect(client.put).toHaveBeenCalledTimes(1);
  });

  test("a read started before an uncertain PUT cannot reconcile it", async () => {
    const { operations, client } = fixture(); let finish!: (value: ReturnType<typeof response>) => void;
    client.get.mockImplementationOnce(() => new Promise((resolve) => { finish = resolve; }));
    const oldRead = operations.inspectAgenticRunDefaults(); const check = expect(oldRead).rejects.toThrow();
    client.put.mockRejectedValueOnce(new ApiClientError("lost", "network"));
    await expect(operations.replaceAgenticRunDefaults(request)).rejects.toMatchObject({ state: "outcome_unknown" });
    finish(response()); await check;
    await expect(operations.replaceAgenticRunDefaults(request)).rejects.toMatchObject({ state: "outcome_unknown" });
    expect(client.put).toHaveBeenCalledTimes(1);
  });

  test("serializes explicit updates and refuses reads that could reconcile an unfinished write", async () => {
    const { operations, client } = fixture(); let finish!: (value: ReturnType<typeof response>) => void;
    client.put.mockImplementationOnce(() => new Promise((resolve) => { finish = resolve; }));
    const saving = operations.replaceAgenticRunDefaults(request);
    await expect(operations.replaceAgenticRunDefaults(request)).rejects.toMatchObject({ state: "unavailable" });
    await expect(operations.inspectAgenticRunDefaults()).rejects.toThrow();
    expect(client.get).not.toHaveBeenCalled(); expect(client.put).toHaveBeenCalledTimes(1);
    finish(response()); await saving;
  });

  test("cancellation before a write dispatch differs from cancellation after dispatch", async () => {
    const { operations, client } = fixture(); const abort = new AbortController(); abort.abort();
    await expect(operations.replaceAgenticRunDefaults({ ...request, signal: abort.signal })).rejects.toMatchObject({ state: "refused" });
    expect(client.put).not.toHaveBeenCalled();
    const live = new AbortController(); client.put.mockImplementationOnce(async () => { live.abort(); return response(); });
    await expect(operations.replaceAgenticRunDefaults({ ...request, signal: live.signal })).rejects.toMatchObject({ state: "outcome_unknown" });
    expect(client.put).toHaveBeenCalledTimes(1);
  });

  test("authority replacement rejects stale reads and preserves uncertain dispatched writes", async () => {
    const { operations, client, state } = fixture();
    client.get.mockImplementationOnce(async () => { state.authority = {}; return response(); });
    await expect(operations.inspectAgenticRunDefaults()).rejects.toThrow();
    client.put.mockImplementationOnce(async () => { state.authority = {}; return response(); });
    await expect(operations.replaceAgenticRunDefaults(request)).rejects.toMatchObject({ state: "outcome_unknown" });
  });

  test("an ignored write abort releases the pending latch while retaining unknown until authoritative reread", async () => {
    const { operations, client } = fixture(); const abort = new AbortController();
    let finish!: (value: ReturnType<typeof response>) => void;
    client.put.mockImplementationOnce(() => new Promise((resolve) => { finish = resolve; }));
    const saving = operations.replaceAgenticRunDefaults({ ...request, signal: abort.signal });
    const check = expect(saving).rejects.toMatchObject({ state: "outcome_unknown" });
    abort.abort(); await check;
    await expect(operations.replaceAgenticRunDefaults(request)).rejects.toMatchObject({ state: "outcome_unknown" });
    await expect(operations.inspectAgenticRunDefaults()).resolves.toMatchObject({ revision: 12 });
    finish(response(99));
    await expect(operations.replaceAgenticRunDefaults({ ...request, expectedRevision: 12 })).resolves.toMatchObject({ revision: 12 });
    expect(client.put).toHaveBeenCalledTimes(2);
  });

  test("the stable Shell exposes fixed defaults operations and retires stale results without replay", async () => {
    let finish!: (value: Response) => void;
    const firstFetch = vi.fn<typeof fetch>(() => new Promise((resolve) => { finish = resolve; }));
    const secondFetch = vi.fn<typeof fetch>(async () => new Response(JSON.stringify(response()), { headers: { "Content-Type": "application/json" } }));
    const metadata = { presenterSessionId: "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa", actorId: "local.node.operator" as const,
      authorityScope: "app_home:/tmp/run-defaults-fixture", shellOrigin: "http://127.0.0.1:5173",
      issuedAt: "2026-01-01T00:00:00Z", expiresAt: "2099-01-01T00:00:00Z" };
    const first = createTrustedShellSession("fixture-first", metadata, {} as CryptoKey, { fetchImpl: firstFetch, runtimeGenerationId: "first" });
    const second = createTrustedShellSession("fixture-second", { ...metadata }, {} as CryptoKey, { fetchImpl: secondFetch, runtimeGenerationId: "second" });
    const controller = createStableShellAuthorityController(first);
    try {
      const commands = controller.commands;
      const reading = commands.inspectAgenticRunDefaults(); const check = expect(reading).rejects.toThrow();
      controller.installSession(second);
      finish(new Response(JSON.stringify(response()), { headers: { "Content-Type": "application/json" } }));
      await check;
      await expect(commands.inspectAgenticRunDefaults()).resolves.toEqual({ revision: 12, defaults });
      await expect(commands.replaceAgenticRunDefaults(request)).resolves.toEqual({ revision: 12, defaults });
      expect(firstFetch).toHaveBeenCalledTimes(1); expect(secondFetch).toHaveBeenCalledTimes(2);
      expect("get" in commands).toBe(false); expect("put" in commands).toBe(false);
      expect(secondFetch.mock.calls[1]![0]).toBe(PATH);
      expect(secondFetch.mock.calls[1]![1]?.method).toBe("PUT");
    } finally { first.invalidate(); second.invalidate(); controller.dispose(); }
  });
});
