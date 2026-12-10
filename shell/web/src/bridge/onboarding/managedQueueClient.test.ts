// @vitest-environment node
import { describe, expect, test, vi } from "vitest";
import { ApiClientError } from "../transport/apiClient";
import type { TrustedRouteClient } from "../transport/trustedRouteClient";
import { createManagedQueueOperations } from "./managedQueueClient";
const id = (n: number) => `00000000-0000-0000-0000-${String(n).padStart(12, "0")}`;
const context = id(1), conversation = id(2), input = id(3), node = id(4);
const metadata = { input_id: input, conversation_id: conversation, revision: 1, state: "pending", position: 1, turn_id: null, reason: null, node_id: node, enrollment_event_id: id(5) };
const control = { conversation_id: conversation, revision: 0, paused: true, reviewed_turn_id: null };
const runtime = { armed: false, promotion_in_flight: false, control_revision: null };
const page = { control, active_turn_id: null, inputs: [{ ...metadata, operation_id: id(6), local_custody: null }], runtime };
const command = { preset_id: `preset_${"a".repeat(32)}`, preset_revision: `rev_${"b".repeat(32)}`, text_blocks: ["Private queue text"] };
const file = { position: 1, artifact_id: id(21), artifact_version_id: id(22), content_object_id: "c".repeat(64), display_name: "private.txt", media_type: "text/plain", size_bytes: 360000 };
const detail = { input: metadata, command, command_object_id: "a".repeat(64), request_digest: "b".repeat(64), event_id: id(7), event_sequence: 1,
  capture: { input_id: input, session_id: conversation, store_id: id(8), history_id: id(9), context_id: "Company", principal_id: id(10), private_space_id: id(11), node_id: node, enrollment_event_id: id(5), source_event_id: id(12), source_event_sequence: 1 } };
function fixture(value: unknown) { const post = vi.fn().mockResolvedValue(value); return { post, client: createManagedQueueOperations({ post } as unknown as TrustedRouteClient) }; }

describe("managed queue client", () => {
  test("recipient inspection binds the exact conversation and profile without transmitting node authority", async () => {
    const recipient = { conversation_id: conversation, preset_id: command.preset_id, preset_revision: command.preset_revision,
      recipient_digest: "sha256:" + "d".repeat(64), model_authority_scope: { schema_version: 1,
        provider: { provider_id: "model.provider", provider_plugin_id: "model.plugin", provider_class: "cloud_api" },
        model: { model_id: "exact-model" }, data_egress: { class: "external_provider" }, connection: { connection_type_id: null } } };
    const f = fixture(recipient), selection = { preset_id: command.preset_id, preset_revision: command.preset_revision };
    expect(await f.client.recipient(context, conversation, selection)).toEqual(recipient);
    expect(f.post).toHaveBeenCalledWith(expect.stringContaining("/inputs/recipient"), expect.objectContaining({ body: selection }));
    for (const changed of [{ conversation_id: id(99) }, { preset_revision: "rev_" + "c".repeat(32) }, { recipient_digest: "bad" }, { token: "forbidden" }]) {
      f.post.mockResolvedValue({ ...recipient, ...changed });
      await expect(f.client.recipient(context, conversation, selection)).rejects.toMatchObject({ code: "invalid_response" });
    }
  });
  test("preserves exact confirmed material in enqueue and private inspection", async () => {
    const contextual = { ...command, attachments: [file], attachment_recipient_digest: "sha256:" + "d".repeat(64), attachment_egress_confirmed: true as const };
    const f = fixture({ input: metadata, duplicate: false });
    await f.client.enqueue(context, conversation, { input_id: input, ...contextual });
    expect(f.post).toHaveBeenCalledExactlyOnceWith(expect.stringContaining("/enqueue"), expect.objectContaining({ body: { input_id: input, ...contextual } }));
    f.post.mockResolvedValue({ ...detail, command: contextual });
    const value = await f.client.inspect(context, conversation, input);
    expect(value).toEqual({ input: metadata, command: contextual });
    expect(Object.isFrozen(value.command.attachments)).toBe(true);
    expect(Object.isFrozen(value.command.attachments![0])).toBe(true);
  });
  test("rejects unconfirmed, substituted, duplicate or oversized attachment commands before dispatch", async () => {
    const f = fixture({ input: metadata, duplicate: false });
    const contextual = { ...command, attachments: [file], attachment_recipient_digest: "sha256:" + "d".repeat(64), attachment_egress_confirmed: true };
    for (const selection of [
      { ...contextual, attachment_egress_confirmed: false },
      { ...contextual, attachments: [] },
      { ...contextual, attachment_recipient_digest: "invalid" },
      { ...command, attachments: [file] },
      { ...contextual, attachments: [file, { ...file, position: 2 }] },
      ...[{ position: 2 }, { size_bytes: 16777217 }, { artifact_id: "unknown" }, { content_object_id: "not-a-digest" },
        { display_name: "private\n.txt" }, { media_type: "x".repeat(128) }, { data: "private raw material" }].map(change => ({ ...contextual, attachments: [{ ...file, ...change }] })),
    ]) {
      await expect(f.client.enqueue(context, conversation, { input_id: input, ...selection } as never)).rejects.toMatchObject({ code: "invalid_request" });
      await expect(fixture({ ...detail, command: selection }).client.inspect(context, conversation, input)).rejects.toMatchObject({ code: "invalid_response" });
    }
    expect(f.post).not.toHaveBeenCalled();
  });
  test("reads only fixed protected routes with bounded responses and strips unused proof fields", async () => {
    const f = fixture(page);
    expect(await f.client.query(context, conversation)).toEqual(page);
    expect(f.post).toHaveBeenCalledWith(`/api/v1/managed/contexts/${context}/conversations/${conversation}/inputs/query`, expect.objectContaining({ body: {}, maxResponseBytes: 131072, signal: expect.any(AbortSignal) }));
    f.post.mockResolvedValue(detail);
    expect(await f.client.inspect(context, conversation, input)).toEqual({ input: metadata, command });
    expect(Object.keys(f.client).sort()).toEqual(["control", "edit", "enqueue", "inspect", "query", "recipient", "remove", "reorder"]);
  });
  test("explicit enqueue and CAS choices never accept browser node or principal authority", async () => {
    const f = fixture({ input: metadata, duplicate: false });
    await f.client.enqueue(context, conversation, { input_id: input, ...command });
    expect(f.post).toHaveBeenLastCalledWith(expect.stringContaining("/enqueue"), expect.objectContaining({ body: { input_id: input, ...command } }));
    f.post.mockResolvedValue({ input: metadata });
    await f.client.edit(context, conversation, input, { expected_revision: 1, text_blocks: ["Changed"] });
    await f.client.reorder(context, conversation, input, { expected_revision: 1, direction: "earlier" });
    f.post.mockResolvedValue({ input: { ...metadata, state: "removed" } });
    await f.client.remove(context, conversation, input, 1);
    f.post.mockResolvedValue({ control: { ...control, revision: 1, paused: false }, node: { node_id: node, node_revision: 1, enrollment_event_id: id(5) }, runtime: { ...runtime, armed: true, control_revision: 1 } });
    await f.client.control(context, conversation, { expected_revision: 0, paused: false });
    expect(f.post).toHaveBeenLastCalledWith(expect.stringContaining("/control"), expect.objectContaining({ body: { expected_revision: 0, paused: false } }));
    const count = f.post.mock.calls.length;
    await expect(f.client.enqueue(context, conversation, { input_id: input, ...command, node_id: node } as never)).rejects.toMatchObject({ code: "invalid_request" });
    await expect(f.client.enqueue(context, conversation, { input_id: input, ...command, text_blocks: ["😀".repeat(4097)] })).rejects.toMatchObject({ code: "invalid_request" });
    await expect(f.client.reorder(context, conversation, input, { expected_revision: 1, direction: "up" } as never)).rejects.toMatchObject({ code: "invalid_request" });
    await expect(f.client.query(context + "/other", conversation)).rejects.toMatchObject({ code: "invalid_request" });
    expect(f.post).toHaveBeenCalledTimes(count);
  });
  test("rejects cross-conversation, duplicate, secret-bearing, and incoherent private responses", async () => {
    for (const response of [
      { ...page, inputs: [{ ...page.inputs[0], conversation_id: id(99) }] },
      { ...page, inputs: [page.inputs[0], page.inputs[0]] },
      { ...page, token: "private-sentinel" },
      { ...page, runtime: { ...runtime, armed: true } },
      { ...page, inputs: [{ ...page.inputs[0], local_custody: { custody_id: id(15), revision: 1, custody_state: "unresolved", engine_entered: false, unknown_phases: ["submission", "submission"], turn_id: null } }] },
    ]) await expect(fixture(response).client.query(context, conversation)).rejects.toMatchObject({ code: "invalid_response" });
    await expect(fixture({ ...detail, capture: { ...detail.capture, session_id: id(99) } }).client.inspect(context, conversation, input)).rejects.toMatchObject({ code: "invalid_response" });
  });
  test("unknown mutation acknowledgement or transport failure dispatches once and is never retried", async () => {
    const f = fixture({ input: { ...metadata, input_id: id(99) }, duplicate: false });
    await expect(f.client.enqueue(context, conversation, { input_id: input, ...command })).rejects.toMatchObject({ code: "outcome_unknown" });
    expect(f.post).toHaveBeenCalledTimes(1);
    f.post.mockResolvedValue({ input: metadata });
    await expect(f.client.remove(context, conversation, input, 1)).rejects.toMatchObject({ code: "outcome_unknown" });
    f.post.mockRejectedValue(new Error("private-sentinel"));
    await expect(f.client.control(context, conversation, { expected_revision: 0, paused: false })).rejects.toMatchObject({ code: "outcome_unknown" });
    expect(f.post).toHaveBeenCalledTimes(3);
  });
  test("keeps definite CAS refusal distinct from an unknown effect", async () => {
    const f = fixture(null);
    f.post.mockRejectedValue(new ApiClientError("private", "http", 409, "managed_conversation.conflict"));
    await expect(f.client.remove(context, conversation, input, 1)).rejects.toMatchObject({ code: "conflict" });
  });
});
