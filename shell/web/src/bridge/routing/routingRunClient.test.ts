// @vitest-environment node
import { webcrypto } from "node:crypto";
import { afterEach, beforeEach, describe, expect, test, vi } from "vitest";
import { ApiClientError } from "../transport/apiClient";
import { acceptedSubmission, deferred, GENERATION, id, initialResponse, meta, NOW, PRESET, recoveryFixture, REVISION, SESSION, TURN } from "../functionTools/execution/functionToolRunClient.test.fixture";
import { parseRoutingSubmission } from "./routingRunProjections";
import { createRoutingConversationOperations } from "./routingRunClient";
import { buildRoutingTurnRequest } from "./routingRunRequests";

const ROUTER = `preset_${"a".repeat(32)}`, ROUTER_REV = `rev_${"b".repeat(32)}`, ATTEMPT = id(90);
const input = () => ({ sessionId: SESSION, routerProfileId: ROUTER, expectedRevision: ROUTER_REV, goalTextBlocks: ["Check the printer."], computerAllowance: 1, delegationLifetimeSeconds: 600 });
function receipt(state = "reserved") {
  const selected = ["selected", "dispatching", "submitted"].includes(state);
  return { schema_id: "conversation.routing_submission.v1", schema_version: 1, attempt_id: ATTEMPT, session_id: SESSION, router_profile_id: ROUTER, router_profile_revision: ROUTER_REV, revision: state === "reserved" ? 1 : 2, state, reason_code: ["failed", "outcome_unknown", "cancelled"].includes(state) ? "routing_stopped" : null, selected_target: selected ? { alias: "tools", family: "agent.run.composition_preset.sequential_function_tools_trusted_host.v1", preset_id: PRESET, preset_revision: REVISION } : null, router_invocation_id: selected ? id(91) : null, classifier_invocation_id: null, submission: state === "submitted" ? acceptedSubmission() : null };
}
function fixture() {
  const original = recoveryFixture();
  const bound = original.host.bindRoutingView!({ moduleId: "agentic", viewId: "routing" });
  original.client.post.mockResolvedValue(receipt());
  return { ...original, ...bound };
}
beforeEach(() => { vi.useFakeTimers(); vi.setSystemTime(new Date(NOW)); vi.stubGlobal("crypto", webcrypto); });
afterEach(() => { vi.useRealTimers(); vi.unstubAllGlobals(); vi.restoreAllMocks(); });

describe("conversation routing bridge", () => {
  test("retains newer compaction progress while polling the same routing revision", async () => {
    const f = fixture();
    const context = (revision: number, phase: string) => ({ timestamp: NOW, progress: { operation_id: id(97), phase, revision } });
    f.client.post.mockResolvedValue({ ...receipt(), context_compaction: context(8, "compacting") });
    expect((await f.routing.submit(input())).contextCompaction?.progress.phase).toBe("compacting");
    f.client.get.mockResolvedValueOnce({ ...receipt(), context_compaction: context(7, "measuring") });
    expect((await f.routing.recover({ sessionId: SESSION }))?.contextCompaction?.progress.phase).toBe("compacting");
    f.client.get.mockResolvedValueOnce({ ...receipt("failed"), context_compaction: context(9, "outcome_unknown") });
    expect((await f.routing.recover({ sessionId: SESSION }))?.contextCompaction?.progress.phase).toBe("outcome_unknown");
    f.client.get.mockResolvedValueOnce({ ...receipt("failed"), context_compaction: context(10, "outcome_unknown") });
    expect((await f.routing.recover({ sessionId: SESSION }))?.contextCompaction?.progress.revision).toBe(10);
    expect(f.client.post).toHaveBeenCalledTimes(1);
  });
  test("posts once, polls the original key, and adopts the exact destination into existing tool custody", async () => {
    const f = fixture();
    expect((await f.routing.submit(input())).state).toBe("reserved");
    const post = f.client.post.mock.calls[0]!;
    expect(post[0]).toBe(`/api/v1/agent-sessions/${SESSION}/routing-turns`);
    expect(post[1].body).toMatchObject({ router_profile_id: ROUTER, expected_revision: ROUTER_REV, goal: [{ type: "text", text: "Check the printer." }], computer_allowance: 1, delegation_lifetime_seconds: 600 });
    f.client.get.mockResolvedValueOnce({ ...receipt("submitted"), submission: { ...acceptedSubmission(), duplicate: true } }).mockResolvedValueOnce(initialResponse());
    const result = await f.routing.recover({ sessionId: SESSION });
    expect(result?.routerProfileId).toBe(ROUTER);
    expect(result?.submission?.turn.selection.presetId).toBe(PRESET);
    expect(f.client.get.mock.calls[0]?.[1]?.headers?.["Idempotency-Key"]).toBe(post[1].headers?.["Idempotency-Key"]);
    expect((await f.functionTools.observeInitial({ sessionId: SESSION, turnId: TURN })).state).toBe("prepared");
    await expect(f.other.observeInitial({ sessionId: SESSION, turnId: TURN })).rejects.toThrow("unavailable");
    expect(f.client.post).toHaveBeenCalledTimes(1);
    expect(f.client.post.mock.calls.some(call => call[0].endsWith("/function-tool-turns"))).toBe(false);
  });
  test("uncertain HTTP failure blocks resubmission and only a read recovers it", async () => {
    const f = fixture(); f.client.post.mockRejectedValue(new ApiClientError("Lost", "network"));
    await expect(f.routing.submit(input())).rejects.toMatchObject({ kind: "network" });
    await expect(f.routing.submit(input())).rejects.toMatchObject({ kind: "invalid_request" });
    f.client.get.mockResolvedValue(receipt("failed"));
    expect((await f.routing.recover({ sessionId: SESSION }))?.state).toBe("failed");
    expect(f.client.post).toHaveBeenCalledTimes(1);
  });
  test.each([408, 429])("ambiguous HTTP %s is classified as unknown and retains the original key", async status => {
    const f = fixture(); f.client.post.mockRejectedValueOnce(new ApiClientError("Unconfirmed", "http", status));
    await expect(f.routing.submit(input())).rejects.toMatchObject({ kind: "network", status });
    await expect(f.routing.submit(input())).rejects.toMatchObject({ kind: "invalid_request" });
    f.client.get.mockResolvedValueOnce(receipt("failed"));
    await f.routing.recover({ sessionId: SESSION });
    expect(f.client.get.mock.calls[0]?.[1]?.headers?.["Idempotency-Key"]).toBe(f.client.post.mock.calls[0]?.[1].headers?.["Idempotency-Key"]);
    expect(f.client.post).toHaveBeenCalledTimes(1);
  });
  test.each([400, 401, 403, 404, 409, 413, 422])("definite HTTP %s rejection releases the request for a later explicit submit", async status => {
    const f = fixture(); f.client.post.mockRejectedValueOnce(new ApiClientError("Rejected", "http", status));
    await expect(f.routing.submit(input())).rejects.toMatchObject({ kind: "http", status });
    expect(await f.routing.recover({ sessionId: SESSION })).toBeNull();
    await f.routing.submit(input());
    expect(f.client.post).toHaveBeenCalledTimes(2);
    expect(f.client.post.mock.calls[1]?.[1].headers?.["Idempotency-Key"]).not.toBe(f.client.post.mock.calls[0]?.[1].headers?.["Idempotency-Key"]);
  });
  test("explicit acknowledgement releases only local unknown custody and a later submit uses a fresh key", async () => {
    const f = fixture(), canonical = receipt("outcome_unknown");
    f.client.post.mockResolvedValueOnce(canonical);
    const returned = await f.routing.submit(input());
    await expect(f.routing.submit(input())).rejects.toMatchObject({ kind: "invalid_request" });
    const gate = deferred<unknown>(); f.client.get.mockReturnValueOnce(gate.promise);
    const lateRead = f.routing.recover({ sessionId: SESSION });
    expect(f.routing.acknowledgeUnknown({ sessionId: SESSION, attemptId: ATTEMPT })).toBeUndefined();
    expect(await f.routing.recover({ sessionId: SESSION })).toBeNull();
    expect(f.client.post).toHaveBeenCalledTimes(1); expect(f.client.get).toHaveBeenCalledTimes(1);
    expect(f.client.postWithoutBody).not.toHaveBeenCalled();
    expect(returned.state).toBe("outcome_unknown"); expect(canonical.state).toBe("outcome_unknown");
    await f.routing.submit(input());
    gate.resolve(canonical);
    await expect(lateRead).rejects.toThrow("custody changed");
    expect(f.client.post).toHaveBeenCalledTimes(2);
    expect(f.client.post.mock.calls[1]?.[1].headers?.["Idempotency-Key"]).not.toBe(f.client.post.mock.calls[0]?.[1].headers?.["Idempotency-Key"]);
  });
  test.each(["absent", "unconfirmed", "reserved", "classifying", "selected", "dispatching", "submitted", "failed", "cancelled", "wrong session", "wrong attempt", "changed authority", "other view", "cleared"])("unknown acknowledgement rejects %s without transport effects", async scenario => {
    const f = fixture();
    if (scenario === "unconfirmed") {
      f.client.post.mockRejectedValueOnce(new ApiClientError("Lost", "network"));
      await expect(f.routing.submit(input())).rejects.toThrow();
    } else if (scenario !== "absent") {
      f.client.post.mockResolvedValueOnce(receipt(["reserved", "classifying", "selected", "dispatching", "submitted", "failed", "cancelled"].includes(scenario) ? scenario : "outcome_unknown"));
      await f.routing.submit(input());
    }
    if (scenario === "changed authority") f.current.mockReturnValue({ metadata: { ...meta }, generation: id(80) });
    if (scenario === "cleared") f.routing.clear();
    const operations = scenario === "other view" ? f.host.bindRoutingView!({ moduleId: "agentic", viewId: "routing" }).routing : f.routing;
    const posts = f.client.post.mock.calls.length;
    expect(() => operations.acknowledgeUnknown({ sessionId: scenario === "wrong session" ? id(80) : SESSION, attemptId: scenario === "wrong attempt" ? id(81) : ATTEMPT })).toThrow();
    expect(f.client.post).toHaveBeenCalledTimes(posts); expect(f.client.get).not.toHaveBeenCalled();
    expect(f.client.postWithoutBody).not.toHaveBeenCalled();
  });
  test("late transport completion after cancellation cannot acquire tool custody", async () => {
    const f = fixture(), gate = deferred<unknown>(), abort = new AbortController();
    f.client.post.mockReturnValueOnce(gate.promise);
    const submitting = f.routing.submit({ ...input(), signal: abort.signal });
    const rejected = expect(submitting).rejects.toMatchObject({ kind: "aborted" });
    abort.abort(); await rejected;
    gate.resolve(receipt("submitted")); await Promise.resolve();
    await expect(f.functionTools.observeInitial({ sessionId: SESSION, turnId: TURN })).rejects.toThrow("unavailable");
    f.client.get.mockResolvedValueOnce(receipt("submitted"));
    expect((await f.routing.recover({ sessionId: SESSION }))?.state).toBe("submitted");
    expect(f.client.post).toHaveBeenCalledTimes(1);
  });
  test.each(["other session", "other profile", "other revision", "other attempt", "changed target", "older revision"])("rejects receipt substitution: %s", async scenario => {
    const f = fixture(); f.client.post.mockResolvedValueOnce(receipt("selected"));
    await f.routing.submit(input());
    const changed = { ...receipt("submitted"), revision: 3 };
    if (scenario === "other session") changed.session_id = id(81);
    if (scenario === "other profile") changed.router_profile_id = PRESET;
    if (scenario === "other revision") changed.router_profile_revision = REVISION;
    if (scenario === "other attempt") changed.attempt_id = id(82);
    if (scenario === "changed target") changed.selected_target = { ...changed.selected_target!, alias: "different" };
    if (scenario === "older revision") changed.revision = 1;
    f.client.get.mockResolvedValueOnce(changed);
    await expect(f.routing.recover({ sessionId: SESSION })).rejects.toThrow();
    await expect(f.functionTools.observeInitial({ sessionId: SESSION, turnId: TURN })).rejects.toThrow("unavailable");
  });
  test("authority changes and another view cannot recover or adopt the retained request", async () => {
    const f = fixture(); await f.routing.submit(input());
    const other = f.host.bindRoutingView!({ moduleId: "agentic", viewId: "routing" });
    expect(await other.routing.recover({ sessionId: SESSION })).toBeNull();
    f.current.mockReturnValue({ metadata: { ...meta }, generation: id(80) });
    const reads = f.client.get.mock.calls.length;
    await expect(f.routing.recover({ sessionId: SESSION })).rejects.toThrow("unavailable");
    expect(f.client.get).toHaveBeenCalledTimes(reads);
  });
  test.each(["failed", "outcome_unknown", "cancelled"])("a terminal %s receipt cannot return to classification", async state => {
    const f = fixture(); f.client.post.mockResolvedValueOnce(receipt(state));
    await f.routing.submit(input());
    f.client.get.mockResolvedValueOnce({ ...receipt("classifying"), revision: 3 });
    await expect(f.routing.recover({ sessionId: SESSION })).rejects.toThrow("terminal routing decision");
    expect(f.client.post).toHaveBeenCalledTimes(1);
  });
  test("cancels the exact attempt once; uncertain cancellation is only polled", async () => {
    const f = fixture(); await f.routing.submit(input());
    const request = { sessionId: SESSION, attemptId: ATTEMPT };
    f.client.postWithoutBody.mockRejectedValueOnce(new ApiClientError("Lost", "network"));
    await expect(f.routing.cancel(request)).rejects.toMatchObject({ kind: "network" });
    await expect(f.routing.cancel(request)).rejects.toMatchObject({ kind: "invalid_request" });
    expect(f.client.post).toHaveBeenCalledTimes(1); expect(f.client.postWithoutBody).toHaveBeenCalledTimes(1);
    expect(f.client.postWithoutBody.mock.calls[0]?.[0]).toBe(`/api/v1/agent-sessions/${SESSION}/routing-turns/${ATTEMPT}/cancel`);
    expect(f.client.postWithoutBody.mock.calls[0]?.[1]?.headers?.["Idempotency-Key"]).not.toBe(f.client.post.mock.calls[0]?.[1].headers?.["Idempotency-Key"]);
    expect(f.client.postWithoutBody.mock.calls[0]?.[1]).not.toHaveProperty("body");
    f.client.get.mockResolvedValueOnce(receipt("cancelled"));
    expect((await f.routing.recover({ sessionId: SESSION }))?.state).toBe("cancelled");
  });
  test("reads reopened provenance without adopting authority or creating another turn", async () => {
    const f = fixture();
    f.client.get.mockResolvedValueOnce(receipt("submitted"));
    expect((await f.routing.inspectTurn({ sessionId: SESSION, turnId: TURN }))?.selectedTarget?.presetId).toBe(PRESET);
    await expect(f.functionTools.observeInitial({ sessionId: SESSION, turnId: TURN })).rejects.toThrow("unavailable");
    f.client.get.mockRejectedValueOnce(new ApiClientError("Direct turn", "http", 404));
    expect(await f.routing.inspectTurn({ sessionId: SESSION, turnId: TURN })).toBeNull();
    expect(f.client.post).not.toHaveBeenCalled();
  });
  test("strict state/target/turn schemas preserve ordinary turn parser compatibility", () => {
    for (const invalid of [
      { ...receipt(), extra: true }, { ...receipt(), schema_version: 2 },
      { ...receipt(), state: "rerouting" }, { ...receipt(), submission: acceptedSubmission() },
      { ...receipt("submitted"), selected_target: null },
      { ...receipt("failed"), reason_code: null },
      { ...receipt("submitted"), selected_target: { ...receipt("submitted").selected_target!, preset_id: ROUTER } },
      { ...receipt("selected"), selected_target: { ...receipt("selected").selected_target!, family: "profile.routing.preset.v1" } },
    ]) expect(() => parseRoutingSubmission(invalid, SESSION)).toThrow();
    expect(parseRoutingSubmission(receipt("submitted"), SESSION).submission?.turn.selection.presetId).toBe(PRESET);
  });
  test("rejects invalid input before transport and captures accepted run limits exactly", async () => {
    const f = fixture();
    for (const invalid of [{ ...input(), computerAllowance: 0 }, { ...input(), goalTextBlocks: ["\ud800"] }, { ...input(), expectedRevision: "latest" }]) await expect(f.routing.submit(invalid)).rejects.toMatchObject({ kind: "invalid_request" });
    expect(f.client.post).not.toHaveBeenCalled();
    const source = { ...input(), readRequests: [{ bindingId: id(50), maximumCallCount: 1, arguments: [{ value: "old" }] }], responseOperators: ["fixture.filter"] };
    const built = buildRoutingTurnRequest(source);
    source.readRequests[0]!.arguments[0]!.value = "new"; source.responseOperators.push("changed.filter");
    expect(built.limits.readRequests?.[0]?.arguments).toEqual([{ value: "old" }]);
    expect(built.limits.responseOperators).toEqual(["fixture.filter"]);
  });
  test.each(["agent.run.composition_preset.model_only.v1", "agent.run.composition_preset.sequential_trusted_host.v5"])("%s returns provenance without function-tool adoption", async family => {
    const f = fixture(), adopt = vi.fn();
    const route = createRoutingConversationOperations(f.client, { current: () => ({ metadata: meta, generation: GENERATION }), adopt });
    const direct = receipt("submitted"); direct.selected_target!.family = family;
    direct.submission!.turn.execution_profile = family === "agent.run.composition_preset.model_only.v1"
      ? "agent.run.single_move.conversation_history.model_only.v1"
      : "agent.run.sequential.conversation_tools_trusted_host.v4";
    f.client.post.mockResolvedValueOnce(direct);
    expect((await route.submit(input())).state).toBe("submitted");
    expect(adopt).not.toHaveBeenCalled();
  });
});
