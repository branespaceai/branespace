import { describe, expect, test, vi } from "vitest";
import type { TrustedRouteClient } from "../transport/trustedRouteClient";
import { createOperationalFailureOperations } from "./client";

const failure = {
  id: "failure-1", revision: 1, status: "unresolved", plugin_id: "provider.example", operation: "Indexing",
  scope_label: "Messages", title: "Related items unavailable", detail: "Indexing failed.",
  first_observed_at: "2026-09-17T08:00:00Z", last_observed_at: "2026-09-17T08:01:00Z",
  pending_recovery: null,
  actions: [{ id: "retry", label: "Retry indexing", kind: "command", available: true, unavailable_reason: null }],
};
const status = { mode: "alternate", unresolved_count: 51, observed_at: "2026-09-17T08:02:00Z", failures: [failure], next_cursor: "next" };

function setup() {
  const get = vi.fn().mockResolvedValue(status);
  const post = vi.fn();
  const client = { get, post } as unknown as TrustedRouteClient;
  return { get, post, operations: createOperationalFailureOperations(client) };
}

describe("operational status transport", () => {
  test("uses fixed bounded local projection reads and preserves total count", async () => {
    const { get, post, operations } = setup();
    const result = await operations.readOperationalStatus("after one");
    expect(result.unresolvedCount).toBe(51);
    expect(result.failures).toHaveLength(1);
    expect(get).toHaveBeenCalledWith("/api/v1/operational-status?limit=50&after=after+one", expect.objectContaining({ maxResponseBytes: 262144 }));
    expect(post).not.toHaveBeenCalled();
  });

  test.each([
    { ...status, mode: "normal" },
    { ...status, unresolved_count: -1 },
    { ...status, failures: [failure, failure] },
    { ...status, failures: [{ ...failure, status: "resolved" }] },
    { ...status, failures: [{ ...failure, actions: [...failure.actions, ...failure.actions] }] },
    { ...status, failures: [{ ...failure, provider_error: "secret-canary" }] },
    { ...status, observed_at: "invalid" },
  ])("rejects invalid/incomplete projections instead of admitting Normal", async (value) => {
    const { get, operations } = setup();
    get.mockResolvedValue(value);
    await expect(operations.readOperationalStatus()).rejects.toBeInstanceOf(TypeError);
  });

  test("submits only explicit identity/revision/request fields and never retries an ambiguous request", async () => {
    const { post, operations } = setup();
    post.mockRejectedValue(new Error("lost response"));
    await expect(operations.requestOperationalRecovery({ failureId: failure.id, actionId: "retry", expectedRevision: 1, requestId: "request-1" })).rejects.toThrow("lost response");
    expect(post).toHaveBeenCalledOnce();
    expect(post).toHaveBeenCalledWith("/api/v1/operational-failures/failure-1/actions", {
      body: { action_id: "retry", expected_revision: 1, request_id: "request-1" }, maxResponseBytes: 32768,
    });
  });

  test("cannot interpret an accepted request or unrelated result as resolved", async () => {
    const { post, operations } = setup();
    const request = { failureId: failure.id, actionId: "retry", expectedRevision: 1, requestId: "request-1" };
    post.mockResolvedValue({ failure, resolved: true, resolution_event_id: "resolution", detail: "Restored" });
    await expect(operations.requestOperationalRecovery(request)).rejects.toBeInstanceOf(TypeError);
    post.mockResolvedValue({ failure: { ...failure, id: "other", status: "resolved" }, resolved: true, resolution_event_id: "resolution", detail: "Restored" });
    await expect(operations.requestOperationalRecovery(request)).rejects.toBeInstanceOf(TypeError);
  });

  test.each(["recovering", "outcome_unknown"])("reads the exact persisted %s recovery reference without dispatching", async (state) => {
    const { get, post, operations } = setup();
    get.mockResolvedValue({ ...status, failures: [{ ...failure, revision: 3, status: state,
      pending_recovery: { request_id: "saved-request", action_id: "retry", expected_revision: 1 } }] });
    const result = await operations.readOperationalStatus();
    expect(result.failures[0]?.pendingRecovery).toEqual({ requestId: "saved-request", actionId: "retry", expectedRevision: 1 });
    expect(post).not.toHaveBeenCalled();
  });

  test.each([
    undefined,
    { request_id: "saved-request", action_id: "retry", expected_revision: 0 },
    { request_id: "saved-request", action_id: "retry", expected_revision: 3 },
    { request_id: "saved-request", action_id: "retry", expected_revision: 1, retry: true },
    null,
  ])("rejects missing or inconsistent pending recovery references", async (pendingRecovery) => {
    const { get, operations } = setup();
    get.mockResolvedValue({ ...status, failures: [{ ...failure, revision: 3, status: "recovering", pending_recovery: pendingRecovery }] });
    await expect(operations.readOperationalStatus()).rejects.toBeInstanceOf(TypeError);
  });

  test("rejects pending recovery on a resolved failure", async () => {
    const { post, operations } = setup();
    post.mockResolvedValue({ failure: { ...failure, status: "resolved", revision: 3,
      pending_recovery: { request_id: "saved-request", action_id: "retry", expected_revision: 1 } },
      resolved: true, resolution_event_id: "resolved", detail: "Restored" });
    await expect(operations.requestOperationalRecovery({ failureId: failure.id, actionId: "retry",
      requestId: "saved-request", expectedRevision: 1 })).rejects.toBeInstanceOf(TypeError);
  });
});
