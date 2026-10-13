import { describe, expect, test, vi } from "vitest";
import { ManagedConversationError } from "../../contracts/onboarding/managedConversations";
import type { ManagedConversationSend, ManagedMetadataOperation } from "../../contracts/onboarding/managedConversations";
import { ApiClientError, fetchBinary, postJson, postJsonBinary } from "../transport/apiClient";
import type { TrustedRouteClient } from "../transport/trustedRouteClient";
import { createManagedConversationOperations } from "./managedConversationClient";

const contextId = "10000000-0000-0000-0000-000000000001";
const conversationId = "20000000-0000-0000-0000-000000000002";
const operationId = "30000000-0000-0000-0000-000000000003";
const turnId = "40000000-0000-0000-0000-000000000004";
const submittedId = "50000000-0000-0000-0000-000000000005";
const outputId = "60000000-0000-0000-0000-000000000006";
const presetId = `preset_${"1".repeat(32)}`;
const presetRevision = `rev_${"2".repeat(32)}`;
const base = `/api/v1/managed/contexts/${contextId}/conversations`;
const item = `${base}/${conversationId}`;
const metadata = { conversation_id: conversationId, created_at: "2026-10-05T12:00:00+00:00", updated_at: "2026-10-05T12:00:00.000Z", title: null, archived: false, revision: 1 };
const attempt = { attempt_id: operationId, context_id: contextId, state: "checking" };
const completedTurn = { turn_id: turnId, accepted_event_sequence: 12, state: "completed", submitted_message_id: submittedId, submitted_text_blocks: ["Synthetic prompt"], output_message_id: outputId, output_text_blocks: ["Synthetic result"] };
const page = { conversation_id: conversationId, turns: [completedTurn], truncated: false, next_before_sequence: 12 };
const preset = { preset_id: presetId, revision: presetRevision, display_name: "Synthetic profile" };
const request: ManagedConversationSend = { operation_id: operationId, preset_id: presetId, preset_revision: presetRevision, text_blocks: ["Synthetic prompt"] };
const sent = { turn: { turn_id: turnId, state: "completed", revision: 3 }, custody_id: operationId, custody_state: "settled" };
const custody = { custody_id: operationId, revision: 4, context_id: contextId, node_id: submittedId, attempt_id: outputId,
  custody_state: "unresolved", vault_confirmed: true, engine_entered: true, model_effect_entered: true,
  unknown_phases: ["engine_result"], turn_id: turnId };

function fixture(value: unknown) {
  const post = vi.fn().mockResolvedValue(value), get = vi.fn();
  return { post, get, operations: createManagedConversationOperations({ post, get } as unknown as TrustedRouteClient) };
}
async function code(promise: Promise<unknown>, value: string) {
  await expect(promise).rejects.toMatchObject({ name: "ManagedConversationError", code: value });
}

describe("managed conversation trusted local routes", () => {
  test("material operations use scoped routes, retained UUIDs and bounded binary envelopes", async () => {
    const artifact = { artifact_id: conversationId, version_id: turnId, content_object_id: "b".repeat(64), content_size_bytes: 3 };
    const postBinary = vi.fn().mockResolvedValue({ artifact, duplicate: false });
    const post = vi.fn().mockResolvedValue({ operation_id: operationId, state: "confirmed", artifact });
    const blob = new Blob(["abc"], { type: "application/octet-stream" });
    const postJsonBinary = vi.fn().mockResolvedValue(blob);
    const operations = createManagedConversationOperations({ postBinary, post, postJsonBinary } as unknown as TrustedRouteClient);
    const file = new File(["abc"], "private.txt", { type: "text/plain" });
    expect(await operations.importArtifact(contextId, operationId, file)).toEqual({ artifact, duplicate: false });
    expect(postBinary.mock.calls[0]![0]).toBe(`/api/v1/managed/contexts/${contextId}/artifacts/imports/${operationId}`);
    expect(postBinary.mock.calls[0]![1]).toMatchObject({ maxResponseBytes: 4096, contentType: "application/vnd.branespace.artifact-import.v1" });
    expect(await operations.inspectArtifactImport(contextId, operationId)).toEqual({ operation_id: operationId, state: "confirmed", artifact });
    expect(post.mock.calls[0]![1].body).toEqual({});
    expect(await operations.artifactContent(contextId, conversationId, turnId)).toBe(blob);
    expect(postJsonBinary.mock.calls[0]![1]).toMatchObject({ body: {}, maxResponseBytes: 16 * 1024 * 1024 });
    expect(postBinary).toHaveBeenCalledTimes(1);
  });
  test("material failures and malformed receipts never become a safe upload retry", async () => {
    const postBinary = vi.fn().mockResolvedValue({ artifact: null, duplicate: false });
    const post = vi.fn().mockResolvedValue({ operation_id: turnId, state: "confirmed", artifact: null });
    const operations = createManagedConversationOperations({ postBinary, post } as unknown as TrustedRouteClient);
    await code(operations.importArtifact(contextId, operationId, new File(["abc"], "private.txt")), "outcome_unknown");
    await code(operations.inspectArtifactImport(contextId, operationId), "invalid_response");
    await code(operations.importArtifact("bad", operationId, new File([], "file")), "invalid_request");
    expect(postBinary).toHaveBeenCalledTimes(1); expect(post).toHaveBeenCalledTimes(1);
  });
  test("binary reads cancel an over-limit chunked response before collecting its tail", async () => {
    const cancelled = vi.fn();
    const body = new ReadableStream<Uint8Array>({ start(controller) { controller.enqueue(new Uint8Array(2)); controller.enqueue(new Uint8Array(2)); }, cancel: cancelled });
    await expect(fetchBinary("/api/v1/material", { maxResponseBytes: 3, fetchImpl: vi.fn().mockResolvedValue(new Response(body)) })).rejects.toMatchObject({ kind: "response_too_large" });
    expect(cancelled).toHaveBeenCalledTimes(1);
    const binary = await fetchBinary("/api/v1/material", { maxResponseBytes: 3, fetchImpl: vi.fn().mockResolvedValue(new Response(new Uint8Array([0, 255, 3]), { headers: { "Content-Type": "application/octet-stream" } })) });
    expect(binary.size).toBe(3); expect(binary.type).toBe("application/octet-stream");
  });
  test("Origin-bound binary reads send JSON POST and preserve bounded error classification", async () => {
    const fetchImpl = vi.fn<typeof fetch>().mockResolvedValue(new Response(new Uint8Array([0, 255]), { headers: { "Content-Type": "application/octet-stream" } }));
    expect((await postJsonBinary("/api/v1/material", {body: {}, maxResponseBytes: 2, fetchImpl})).size).toBe(2);
    expect(fetchImpl).toHaveBeenCalledExactlyOnceWith("/api/v1/material", expect.objectContaining({method:"POST", body:"{}", credentials:"omit", cache:"no-store", headers: expect.objectContaining({"Content-Type":"application/json"})}));
    const cancelled = vi.fn();
    fetchImpl.mockResolvedValueOnce(new Response(new ReadableStream({start(c) { c.enqueue(new Uint8Array(3)); }, cancel:cancelled})));
    await expect(postJsonBinary("/api/v1/material", {body: {}, maxResponseBytes: 2, fetchImpl})).rejects.toMatchObject({kind:"response_too_large"});
    expect(cancelled).toHaveBeenCalledOnce();
    fetchImpl.mockResolvedValueOnce(new Response(JSON.stringify({detail:"managed_conversation.authentication_required"}), {status:401}));
    await expect(postJsonBinary("/api/v1/material", {body:{}, fetchImpl, errorDetails:{401:["managed_conversation.authentication_required"]}})).rejects.toMatchObject({status:401, detailCode:"managed_conversation.authentication_required"});
  });
  test.each(["create", "rename", "archive", "restore", "delete"] as const)("inspects the exact %s receipt without replay or stored content", async action => {
    const request = { action, conversation_id: action === "create" ? null : conversationId };
    const result = { operation_id: operationId, action, conversation_id: conversationId, state: "confirmed" };
    const f = fixture(result);
    expect(await f.operations.inspectMetadataOperation(contextId, operationId, request)).toEqual(result);
    expect(f.post).toHaveBeenCalledExactlyOnceWith(`${base}/metadata-operations/${operationId}/inspect`, expect.objectContaining({ body: request }));
    f.post.mockResolvedValue({ ...result, state: "unresolved", conversation_id: request.conversation_id });
    expect((await f.operations.inspectMetadataOperation(contextId, operationId, request)).state).toBe("unresolved");
    expect(f.post).toHaveBeenCalledTimes(2);
  });
  test.each([
    { operation_id: turnId }, { action: "archive" }, { conversation_id: turnId },
    { state: "not_executed" }, { title: "forbidden" }, { conversation_id: null },
  ])("rejects a confused or expanded metadata receipt", async patch => {
    const f = fixture({ operation_id: operationId, action: "rename", conversation_id: conversationId, state: "confirmed", ...patch });
    await code(f.operations.inspectMetadataOperation(contextId, operationId, { action: "rename", conversation_id: conversationId }), "invalid_response");
    expect(f.post).toHaveBeenCalledOnce();
  });
  test("Create inspection requires an exact subject only for positive confirmation", async () => {
    const f = fixture({ operation_id: operationId, action: "create", conversation_id: null, state: "confirmed" });
    await code(f.operations.inspectMetadataOperation(contextId, operationId, { action: "create", conversation_id: null }), "invalid_response");
    f.post.mockResolvedValue({ operation_id: operationId, action: "create", conversation_id: conversationId, state: "unresolved" });
    await code(f.operations.inspectMetadataOperation(contextId, operationId, { action: "create", conversation_id: null }), "invalid_response");
  });
  test("metadata inspection rejects invalid action/subject selectors before network", async () => {
    const f = fixture(null);
    for (const request of [
      { action: "send", conversation_id: conversationId }, { action: "create", conversation_id: conversationId },
      { action: "delete", conversation_id: null }, { action: "rename", conversation_id: conversationId, title: "unretained" },
    ]) await code(f.operations.inspectMetadataOperation(contextId, operationId, request as ManagedMetadataOperation), "invalid_request");
    expect(f.post).not.toHaveBeenCalled();
  });
  test("reads private and archived metadata only through bounded fixed POST routes", async () => {
    const f = fixture({ conversations: [metadata] });
    expect(await f.operations.list(contextId)).toEqual([metadata]);
    expect(f.post).toHaveBeenLastCalledWith(`${base}/query`, expect.objectContaining({ body: { limit: 50, include_archived: false }, maxResponseBytes: 131072, signal: expect.any(AbortSignal) }));
    f.post.mockResolvedValue({ conversations: [{ ...metadata, archived: true }] });
    expect((await f.operations.list(contextId, { limit: 1, include_archived: true }))[0]!.archived).toBe(true);
    expect(f.post).toHaveBeenLastCalledWith(`${base}/query`, expect.objectContaining({ body: { limit: 1, include_archived: true } }));
    f.post.mockResolvedValue(metadata);
    expect(await f.operations.get(contextId, conversationId)).toEqual(metadata);
    expect(f.post).toHaveBeenLastCalledWith(`${item}/inspect`, expect.objectContaining({ body: {} }));
    expect(f.get).not.toHaveBeenCalled();
  });
  test("uses caller UUIDs for explicit one-shot create, rename, archive, restore and delete", async () => {
    const f = fixture({ conversation: metadata, duplicate: false });
    expect((await f.operations.create(contextId, operationId)).conversation).toEqual(metadata);
    expect(f.post).toHaveBeenLastCalledWith(`${base}/create`, expect.objectContaining({ body: { operation_id: operationId } }));
    f.post.mockResolvedValue({ conversation: { ...metadata, title: "Private title", revision: 2 }, duplicate: false });
    await f.operations.rename(contextId, conversationId, { operation_id: operationId, title: "Private title" });
    expect(f.post).toHaveBeenLastCalledWith(`${item}/rename`, expect.objectContaining({ body: { operation_id: operationId, title: "Private title" } }));
    f.post.mockResolvedValue({ conversation: { ...metadata, archived: true, revision: 3 }, duplicate: false });
    await f.operations.archive(contextId, conversationId, operationId);
    expect(f.post).toHaveBeenLastCalledWith(`${item}/archive`, expect.objectContaining({ body: { operation_id: operationId } }));
    f.post.mockResolvedValue({ conversation: metadata, duplicate: true });
    await f.operations.restore(contextId, conversationId, operationId);
    expect(f.post).toHaveBeenLastCalledWith(`${item}/restore`, expect.objectContaining({ body: { operation_id: operationId } }));
    f.post.mockResolvedValue({ conversation_id: conversationId, duplicate: false, content_cleanup_pending: true });
    expect((await f.operations.delete(contextId, conversationId, operationId)).content_cleanup_pending).toBe(true);
    expect(f.post).toHaveBeenLastCalledWith(`${item}/delete`, expect.objectContaining({ body: { operation_id: operationId } }));
  });
  test("binds human attempt reads and explicit decisions to both attempt and context", async () => {
    const f = fixture(attempt);
    await f.operations.sessionStart(contextId, { attempt_id: operationId, expected_revision: 3 });
    expect(f.post).toHaveBeenLastCalledWith(`/api/v1/identity/contexts/${contextId}/session/start`, expect.objectContaining({ body: { attempt_id: operationId, expected_revision: 3 }, acceptedStatuses: [202] }));
    await f.operations.sessionInspect(contextId, operationId);
    expect(f.post).toHaveBeenLastCalledWith(`/api/v1/identity/contexts/session/attempts/${operationId}/inspect`, expect.objectContaining({ body: {} }));
    await f.operations.sessionComplete(contextId, operationId);
    expect(f.post).toHaveBeenLastCalledWith(`/api/v1/identity/contexts/session/attempts/${operationId}/complete`, expect.objectContaining({ body: {} }));
    f.post.mockResolvedValue({ ...attempt, state: "cancelled" });
    await f.operations.sessionCancel(contextId, operationId);
    expect(f.post).toHaveBeenLastCalledWith(`/api/v1/identity/contexts/session/attempts/${operationId}/cancel`, expect.objectContaining({ body: {} }));
    f.post.mockResolvedValue({ context_id: contextId, state: "signed_in" });
    expect((await f.operations.sessionState(contextId)).state).toBe("signed_in");
    f.post.mockResolvedValue({ context_id: contextId, state: "signed_out" });
    expect((await f.operations.sessionEnd(contextId)).state).toBe("signed_out");
  });
  test("observes a bounded canonical history page with ordered unique turns and next cursor", async () => {
    const f = fixture(page);
    expect(await f.operations.history(contextId, conversationId, { before_sequence: 20 })).toEqual(page);
    expect(f.post).toHaveBeenCalledWith(`${item}/history`, expect.objectContaining({ body: { before_sequence: 20 } }));
    f.post.mockResolvedValue({ ...page, turns: [{ ...completedTurn, state: "failed", output_message_id: null, output_text_blocks: [] }] });
    expect((await f.operations.history(contextId, conversationId)).turns[0]!.state).toBe("failed");
    f.post.mockResolvedValue({ conversation_id: conversationId, turns: [], truncated: false, next_before_sequence: null });
    expect((await f.operations.history(contextId, conversationId)).turns).toEqual([]);
  });
  test("allows filtered empty preset pages with a forward continuation", async () => {
    const f = fixture({ presets: [], next_after_preset_id: presetId });
    expect(await f.operations.presets(contextId)).toEqual({ presets: [], next_after_preset_id: presetId });
    f.post.mockResolvedValue({ presets: [preset], next_after_preset_id: presetId });
    expect((await f.operations.presets(contextId, { limit: 1 })).presets).toEqual([preset]);
    expect(f.post).toHaveBeenLastCalledWith(`${base}/presets/query`, expect.objectContaining({ body: { limit: 1, after_preset_id: null } }));
    await code(f.operations.presets(contextId, { after_preset_id: presetId }), "invalid_response");
  });
  test("sends only selected preset revision and bounded text, and exposes content-free custody", async () => {
    const f = fixture(sent);
    expect(await f.operations.send(contextId, conversationId, request)).toEqual(sent);
    expect(f.post).toHaveBeenCalledExactlyOnceWith(`${item}/turns`, expect.objectContaining({ body: request, maxResponseBytes: 131072 }));
    f.post.mockResolvedValue({ operation_id: operationId, custody });
    expect(await f.operations.inspectOperation(contextId, operationId)).toEqual({ operation_id: operationId, custody });
    expect(f.post).toHaveBeenLastCalledWith(`${base}/operations/${operationId}/inspect`, expect.objectContaining({ body: {} }));
    f.post.mockResolvedValue({ operation_id: operationId, custody: null });
    expect((await f.operations.inspectOperation(contextId, operationId)).custody).toBeNull();
    // Inspect does not query remote sign-in, replay, or invent a no-effect result.
    expect(f.post).toHaveBeenCalledTimes(3);
  });
  test("combines observer cancellation with a finite request budget", async () => {
    const f = fixture({ conversations: [] }), controller = new AbortController();
    await f.operations.list(contextId, { signal: controller.signal });
    const signal = f.post.mock.calls[0]![1].signal as AbortSignal;
    expect(signal).not.toBe(controller.signal); expect(signal.aborted).toBe(false);
    controller.abort(); expect(signal.aborted).toBe(true);
  });
});

describe("managed response and mutation failure boundaries", () => {
  test.each([
    { ...metadata, conversation_id: operationId }, { ...metadata, token: "forbidden" },
    { ...metadata, revision: Number.MAX_SAFE_INTEGER + 1 }, { ...metadata, archived: 1 },
    { ...metadata, created_at: "2026-10-05T12:00:00" }, { ...metadata, title: " padded " },
  ])("rejects unbound, expanded or malformed metadata", async value => {
    await code(fixture(value).operations.get(contextId, conversationId), "invalid_response");
  });
  test.each([
    { ...attempt, attempt_id: conversationId }, { ...attempt, context_id: conversationId },
    { ...attempt, authorization_url: "forbidden" }, { ...attempt, state: "signed_in" },
  ])("rejects human attempt identity confusion or secret/URL fields", async value => {
    await code(fixture(value).operations.sessionInspect(contextId, operationId), "invalid_response");
  });
  test.each([
    { ...page, conversation_id: operationId }, { ...page, turns: [completedTurn, completedTurn] },
    { ...page, next_before_sequence: 11 }, { ...page, turns: [], next_before_sequence: null, truncated: true },
    { ...page, turns: [{ ...completedTurn, state: "running" }] },
    { ...page, turns: [{ ...completedTurn, state: "failed" }] },
    { ...page, turns: [{ ...completedTurn, output_message_id: submittedId }] },
    { ...page, turns: [{ ...completedTurn, output_text_blocks: ["x".repeat(12_000)] }] },
  ])("rejects invalid history structure, ordering, terminal state or budget", async value => {
    await code(fixture(value).operations.history(contextId, conversationId), "invalid_response");
  });
  test("history before cursor excludes the boundary turn", async () => {
    await code(fixture(page).operations.history(contextId, conversationId, { before_sequence: 12 }), "invalid_response");
  });
  test("counts history Unicode code points consistently with Core", async () => {
    const value = { ...page, turns: [{ ...completedTurn, submitted_text_blocks: ["😀".repeat(6000)], output_text_blocks: ["😀".repeat(6000)] }] };
    expect((await fixture(value).operations.history(contextId, conversationId)).turns).toHaveLength(1);
  });
  test.each([
    { ...custody, context_id: operationId }, { ...custody, unknown_phases: ["submission", "submission"] },
    { ...custody, unknown_phases: ["submission", "evidence"] }, { ...custody, custody_state: "safe_to_retry" },
    { ...custody, bearer: "forbidden" },
  ])("rejects inconsistent or expanded local custody", async value => {
    await code(fixture({ operation_id: operationId, custody: value }).operations.inspectOperation(contextId, operationId), "invalid_response");
  });
  test("list denies duplicate, oversized and unexpectedly archived inventories", async () => {
    for (const conversations of [[metadata, metadata], Array(101).fill(metadata), [{ ...metadata, archived: true }]]) {
      await code(fixture({ conversations }).operations.list(contextId), "invalid_response");
    }
  });
  test.each([new Error("private transport diagnostic"), new ApiClientError("lost", "network"),
    new ApiClientError("aborted", "aborted"), new ApiClientError("bad JSON", "invalid_json", 200),
    new ApiClientError("too large", "response_too_large", 200), new ApiClientError("gateway", "http", 502)])(
    "preserves uncertain mutation outcomes without replay or diagnostic leakage", async error => {
      const f = fixture(null); f.post.mockRejectedValue(error);
      await code(f.operations.send(contextId, conversationId, request), "outcome_unknown");
      expect(f.post).toHaveBeenCalledTimes(1);
    });
  test.each([
    [401, "managed_conversation.authentication_required", "authentication_required"],
    [401, "managed_conversation.authentication_required_before_send", "authentication_required_before_send"],
    [409, "managed_conversation.outcome_unknown", "outcome_unknown"],
    [409, "managed_conversation.inspection_required", "inspection_required"],
    [409, "managed_conversation.busy", "busy"],
    [503, "managed_conversation.unavailable", "unavailable"],
  ] as const)("preserves exact bounded HTTP failure %s/%s", async (status, detail, expected) => {
    const f = fixture(null); f.post.mockRejectedValue(new ApiClientError("bounded", "http", status, detail));
    await code(f.operations.send(contextId, conversationId, request), expected);
    expect(f.post).toHaveBeenCalledTimes(1);
  });
  test("a before-send code cannot certify a metadata mutation or a different status", async () => {
    const f = fixture(null);
    f.post.mockRejectedValue(new ApiClientError("bounded", "http", 401, "managed_conversation.authentication_required_before_send"));
    await code(f.operations.create(contextId, operationId), "authentication_required");
    f.post.mockRejectedValue(new ApiClientError("bounded", "http", 503, "managed_conversation.authentication_required_before_send"));
    await code(f.operations.send(contextId, conversationId, request), "outcome_unknown");
  });
  test("malformed success is uncertain for mutations, including lost session start acknowledgement", async () => {
    const f = fixture({ ...sent, access_token: "forbidden" });
    await code(f.operations.send(contextId, conversationId, request), "outcome_unknown");
    f.post.mockResolvedValue({ ...attempt, context_id: conversationId });
    await code(f.operations.sessionStart(contextId, { attempt_id: operationId, expected_revision: 1 }), "outcome_unknown");
    f.post.mockResolvedValue(attempt);
    expect(await f.operations.sessionInspect(contextId, operationId)).toEqual(attempt);
    expect(f.post).toHaveBeenCalledTimes(3);
  });
  test("mutation response must match requested identity and intended metadata result", async () => {
    const f = fixture({ conversation: metadata, duplicate: false });
    await code(f.operations.archive(contextId, conversationId, operationId), "outcome_unknown");
    await code(f.operations.rename(contextId, conversationId, { operation_id: operationId, title: "New title" }), "outcome_unknown");
    f.post.mockResolvedValue({ conversation_id: operationId, duplicate: false, content_cleanup_pending: false });
    await code(f.operations.delete(contextId, conversationId, operationId), "outcome_unknown");
  });
  test("duplicate metadata receipt may reflect a later command without replaying the old command", async () => {
    const f = fixture({ conversation: metadata, duplicate: true });
    expect((await f.operations.archive(contextId, conversationId, operationId)).conversation.archived).toBe(false);
    expect((await f.operations.rename(contextId, conversationId, { operation_id: operationId, title: "Earlier title" })).conversation.title).toBeNull();
    expect(f.post).toHaveBeenCalledTimes(2);
  });
  test("rejects path, prompt, revision and extra-field violations before dispatch", async () => {
    const f = fixture(null);
    await code(f.operations.get("../escape", conversationId), "invalid_request");
    await code(f.operations.create(contextId, "https://remote.example"), "invalid_request");
    await code(f.operations.list(contextId, { limit: 101 }), "invalid_request");
    await code(f.operations.sessionStart(contextId, { attempt_id: operationId, expected_revision: 0 }), "invalid_request");
    for (const value of [
      { ...request, preset_revision: "latest" }, { ...request, text_blocks: [] },
      { ...request, text_blocks: [" "] }, { ...request, text_blocks: ["😀".repeat(8193)] },
      { ...request, text_blocks: ["\uD800"] }, { ...request, text_blocks: Array(17).fill("x") },
      { ...request, text_blocks: ["x" + "\u0000".repeat(12_000)] }, { ...request, bearer: "forbidden" },
    ]) await code(f.operations.send(contextId, conversationId, value), "invalid_request");
    expect(f.post).not.toHaveBeenCalled();
  });
  test("fixed errors never expose underlying payloads", () => {
    const error = new ManagedConversationError("outcome_unknown");
    expect(String(error)).toBe("ManagedConversationError: Managed workspace operation is unavailable.");
  });
  test("actual JSON transport bounds and allowlisted codes reach the typed client", async () => {
    const fetchImpl = vi.fn<typeof fetch>().mockResolvedValue(new Response(JSON.stringify({ detail: "managed_conversation.authentication_required" }), { status: 401 }));
    const operations = createManagedConversationOperations({ post: (path, options) => postJson(path, { ...options, fetchImpl }) } as TrustedRouteClient);
    await code(operations.send(contextId, conversationId, request), "authentication_required");
    fetchImpl.mockResolvedValue(new Response(JSON.stringify({ private_remote_error: "do not retain" }), { status: 503 }));
    await code(operations.send(contextId, conversationId, request), "outcome_unknown");
    fetchImpl.mockResolvedValue(new Response("{}", { headers: { "Content-Length": "131073" } }));
    await code(operations.send(contextId, conversationId, request), "outcome_unknown");
    expect(fetchImpl).toHaveBeenCalledTimes(3);
    expect(fetchImpl.mock.calls.every(([path, options]) => path === `${item}/turns` && options?.method === "POST" && options?.cache === "no-store")).toBe(true);
  });
});
