import { expect, test, vi } from "vitest";
import { createMemoryRebuildOperations } from "./memoryRebuildClient";
import type { TrustedRouteClient } from "../transport/trustedRouteClient";
const digest = `sha256:${"a".repeat(64)}`;
const request = {
  memoryProviderId: "memory.rebuild",
  memoryScopeId: "default",
  expectedSettingsRevision: "revision",
};
const response = {
  result_state: "ready",
  requested_provider_id: "memory.rebuild",
  memory_scope_id: "default",
  expected_settings_revision: "revision",
  approval_digest: digest,
  source_model_id: "old",
  target_provider_id: "openai.embed",
  target_model_id: "new",
  external_egress: true,
  latest_job_id: null,
  job_id: null,
  job_state: null,
};
test("preview cannot dispatch or carry approval", async () => {
  const post = vi.fn().mockResolvedValue(response);
  const client = createMemoryRebuildOperations({
    post,
  } as unknown as TrustedRouteClient);
  await client.previewMemoryRebuild(request);
  expect(post).toHaveBeenCalledWith(
    "/api/v1/memory-revectorizations/preview",
    expect.objectContaining({
      body: {
        memory_provider_id: "memory.rebuild",
        memory_scope_id: "default",
        expected_settings_revision: "revision",
      },
    }),
  );
});
test("preview rejects another collection or missing target identity", async () => {
  const post = vi
    .fn()
    .mockResolvedValue({ ...response, memory_scope_id: "other" });
  const client = createMemoryRebuildOperations({
    post,
  } as unknown as TrustedRouteClient);
  await expect(client.previewMemoryRebuild(request)).rejects.toThrow(
    "does not match",
  );
  post.mockResolvedValue({ ...response, target_model_id: null });
  await expect(client.previewMemoryRebuild(request)).rejects.toThrow(
    "Incomplete",
  );
});

test("read-only preview and job inspection forward cancellation without changing payloads", async () => {
  const jobId = "a3ece614-f3eb-4321-a8be-291de06771d9";
  const post = vi.fn().mockResolvedValue(response);
  const get = vi.fn().mockResolvedValue({ result_state: "found", job_id: jobId,
    job_state: "running", authorization_state: "active" });
  const client = createMemoryRebuildOperations({ post, get } as unknown as TrustedRouteClient);
  const signal = new AbortController().signal;
  await client.previewMemoryRebuild(request, { signal });
  await client.memoryRebuildStatus(jobId, { signal });
  expect(post).toHaveBeenCalledExactlyOnceWith("/api/v1/memory-revectorizations/preview",
    expect.objectContaining({ signal, body: {
      memory_provider_id: request.memoryProviderId, memory_scope_id: request.memoryScopeId,
      expected_settings_revision: request.expectedSettingsRevision,
    } }));
  expect(get).toHaveBeenCalledExactlyOnceWith(`/api/v1/memory-revectorizations/${jobId}`,
    expect.objectContaining({ signal }));
});
test("start carries exact approval and the caller's retry identity", async () => {
  const post = vi.fn().mockResolvedValue(response);
  const client = createMemoryRebuildOperations({
    post,
  } as unknown as TrustedRouteClient);
  const actionId = "a3ece614-f3eb-4321-a8be-291de06771d9";
  await client.startMemoryRebuild({
    ...request,
    actionId,
    approvalDigest: digest,
  });
  expect(post).toHaveBeenCalledWith(
    "/api/v1/memory-revectorizations",
    expect.objectContaining({
      headers: { "Idempotency-Key": actionId },
      body: expect.objectContaining({ approved_rebuild_digest: digest }),
    }),
  );
});

test("status reads paused_reason and rejects unknown pause codes", async () => {
  const jobId = "a3ece614-f3eb-4321-a8be-291de06771d9";
  const get = vi.fn().mockResolvedValue({
    result_state: "found",
    job_id: jobId,
    job_state: "running",
    authorization_state: "active",
    paused_reason: "outcome_unconfirmed",
  });
  const client = createMemoryRebuildOperations({ get } as unknown as TrustedRouteClient);
  expect(await client.memoryRebuildStatus(jobId)).toEqual({
    jobId,
    jobState: "running",
    authorizationState: "active",
    pausedReason: "outcome_unconfirmed",
  });
  get.mockResolvedValue({
    result_state: "found",
    job_id: jobId,
    job_state: "running",
    authorization_state: "active",
    paused_reason: "raw_private_reason",
  });
  await expect(client.memoryRebuildStatus(jobId)).rejects.toThrow("unavailable");
});
