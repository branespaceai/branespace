// @vitest-environment node
import { describe, expect, test, vi } from "vitest";
import type { TrustedRouteClient } from "../transport/trustedRouteClient";
import { fetchJson } from "../transport/apiClient";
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
  test("keeps current failures visible with an exact unacknowledged gap", async () => {
    const { get, post, operations } = setup();
    const coverage = { gap_id: "a".repeat(64), history_digest: "b".repeat(64), acknowledged: false,
      acknowledged_at: null, acknowledgement_event_id: null, stage: "unknown", report_digest: null,
      diagnostics: ["unavailable", "unavailable", "unavailable"] };
    get.mockResolvedValue({ ...status, mode: "incomplete", reporting_coverage: coverage });
    expect((await operations.readOperationalStatus()).failures[0].id).toBe(failure.id);
    get.mockResolvedValue({ ...status, mode: "normal", unresolved_count: 0, failures: [], next_cursor: null,
      reporting_coverage: coverage });
    await expect(operations.readOperationalStatus()).rejects.toBeInstanceOf(TypeError);
    post.mockRejectedValue(new Error("lost acknowledgement"));
    await expect(operations.acknowledgeReportingGap(coverage.gap_id, coverage.history_digest)).rejects.toThrow();
    expect(post).toHaveBeenCalledOnce();
    expect(post).toHaveBeenCalledWith("/api/v1/operational-status/reporting-gap/acknowledge", {
      body: { gap_id: coverage.gap_id, history_digest: coverage.history_digest }, maxResponseBytes: 262144,
    });
  });
  test.each([
    ['{"detail":"operational_reporting_incomplete"}', "operational_reporting_incomplete"],
    ['{"detail":"private-provider-error"}', undefined],
    ['{"detail":"operational_reporting_incomplete","token":"private"}', undefined],
    ['{"detail":"private","detail":"operational_reporting_incomplete"}', undefined],
  ])("retains only an exact admitted status reason: %s", async (body, detailCode) => {
    const get: TrustedRouteClient["get"] = (path, options) => fetchJson(path, {
      ...options, fetchImpl: vi.fn().mockResolvedValue(new Response(body, { status: 503 })),
    });
    const operations = createOperationalFailureOperations({ get } as TrustedRouteClient);
    await expect(operations.readOperationalStatus()).rejects.toMatchObject({ kind: "http", status: 503, detailCode });
  });

  test("uses fixed bounded local projection reads and preserves total count", async () => {
    const { get, post, operations } = setup();
    const result = await operations.readOperationalStatus("after one");
    expect(result.unresolvedCount).toBe(51);
    expect(result.failures).toHaveLength(1);
    expect(get).toHaveBeenCalledWith("/api/v1/operational-status?limit=50&after=after+one", expect.objectContaining({ maxResponseBytes: 262144 }));
    expect(post).not.toHaveBeenCalled();
  });

  test("admits an optional content-free projection revision for consistent attention counts", async () => {
    const { get, operations } = setup();
    get.mockResolvedValue({ ...status, projection: { history_id: "a".repeat(64), revision: 0 } });
    expect((await operations.readOperationalStatus()).projection).toEqual({ historyId: "a".repeat(64), revision: 0 });
    for (const projection of [{ history_id: "private-path", revision: 1 },
      { history_id: "a".repeat(64), revision: -1 }, { history_id: "a".repeat(64), revision: 1, extra: true }]) {
      get.mockResolvedValue({ ...status, projection });
      await expect(operations.readOperationalStatus()).rejects.toBeInstanceOf(TypeError);
    }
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

  test("admits an exact memory collection navigation target and rejects malformed targets", async () => {
    const { get, operations } = setup();
    const target = {
      kind: "memory_collection",
      provider_id: "memory.rebuild",
      scope_id: "research",
      job_id: "d2712d08-83bb-4c7e-92a4-b22d04b495c9",
    };
    get.mockResolvedValue({
      ...status,
      failures: [{ ...failure, status: "outcome_unknown", navigation_target: target }],
    });
    const result = await operations.readOperationalStatus();
    expect(result.failures[0]?.navigationTarget).toEqual({
      kind: "memory_collection",
      providerId: "memory.rebuild",
      scopeId: "research",
      jobId: "d2712d08-83bb-4c7e-92a4-b22d04b495c9",
    });
    for (const invalid of [
      { ...target, kind: "other" },
      { ...target, extra: true },
      { kind: "memory_collection", provider_id: "memory.rebuild" },
    ]) {
      get.mockResolvedValue({
        ...status,
        failures: [{ ...failure, status: "outcome_unknown", navigation_target: invalid }],
      });
      await expect(operations.readOperationalStatus()).rejects.toBeInstanceOf(TypeError);
    }
  });
});
