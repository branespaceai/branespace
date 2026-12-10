// @vitest-environment node
import { describe, expect, test, vi } from "vitest";
import type { ManagedContextConfiguration } from "../../contracts/onboarding/managedContexts";
import type { TrustedRouteClient } from "../transport/trustedRouteClient";
import { createManagedContextOperations } from "./managedContextClient";

const id = "10000000-0000-0000-0000-000000000001";
const other = "20000000-0000-0000-0000-000000000002";
const configuration: ManagedContextConfiguration = {
  service_origin: "https://workspace.example", store_id: id, history_id: other, context_id: "company",
  issuer: "https://id.example", discovery_url: "https://id.example/.well-known/openid-configuration",
  client_id: "native-client", redirect_uri: "http://127.0.0.1:44100/callback", signing_algorithm: "RS256",
  resource: "https://workspace.example", issuer_ca_file: null, service_ca_file: "/private/company-ca.pem",
};
const review = { configuration, configuration_digest: "a".repeat(64) };
const context = { context_id: id, ownership_relation_id: other, local_principal_id: id, configuration,
  remote_principal_id: other, remote_private_space_id: id, state: "active", revision: 1 };
const status = { attempt_id: id, state: "checking", reason: null, context: null };
function fixture(value: unknown) {
  const post = vi.fn().mockResolvedValue(value), get = vi.fn();
  return { post, get, operations: createManagedContextOperations({ post, get } as unknown as TrustedRouteClient) };
}

describe("managed workspace local route boundary", () => {
  test("uses bounded protected POST queries without disclosing an issuer URL to transport", async () => {
    const f = fixture({ contexts: [context] });
    const signal = new AbortController().signal;
    expect(await f.operations.list({ signal })).toEqual([context]);
    expect(f.post).toHaveBeenCalledExactlyOnceWith("/api/v1/identity/contexts/query", expect.objectContaining({ signal: expect.any(AbortSignal), body: {}, maxResponseBytes: 131072 }));
    expect(f.get).not.toHaveBeenCalled();
    f.post.mockResolvedValue(status);
    await f.operations.inspect(id, { signal });
    expect(f.post).toHaveBeenLastCalledWith(`/api/v1/identity/contexts/attempts/${id}/inspect`, expect.objectContaining({ body: {}, signal: expect.any(AbortSignal) }));
  });
  test("review and join carry only the exact non-secret configuration and caller attempt", async () => {
    const f = fixture(review);
    expect(await f.operations.review(configuration)).toEqual(review);
    f.post.mockResolvedValue(status);
    await f.operations.start({ attempt_id: id, action: "join", ...review });
    expect(f.post).toHaveBeenLastCalledWith("/api/v1/identity/contexts/attempts", expect.objectContaining({ acceptedStatuses: [202], body: { attempt_id: id, action: "join", ...review } }));
    const calls = f.post.mock.calls.length;
    await expect(f.operations.review({ ...configuration, password: "disallowed" })).rejects.toThrow();
    expect(f.post).toHaveBeenCalledTimes(calls);
  });
  test("rejoin binds saved identity/revision/digest and never resubmits editable trust", async () => {
    const f = fixture(status);
    const request = { action: "rejoin" as const, attempt_id: id, context_id: other, expected_revision: 2, configuration_digest: review.configuration_digest };
    await f.operations.start(request);
    expect(f.post).toHaveBeenCalledWith("/api/v1/identity/contexts/attempts", expect.objectContaining({ body: request }));
  });
  test.each([
    { ...status, attempt_id: other }, { ...status, access_token: "disallowed" },
    { ...status, state: "completed" }, { ...status, state: "invented" },
    { ...status, context }, { ...status, reason: "arbitrary remote error" },
  ])("denies unbound, credential-bearing or inconsistent attempt responses", async value => {
    const f = fixture(value);
    await expect(f.operations.inspect(id)).rejects.toThrow("response is invalid");
    expect(f.post).toHaveBeenCalledTimes(1);
  });
  test("denies path injection before any request and never retries uncertain mutation", async () => {
    const f = fixture(status);
    await expect(f.operations.cancel("../escape")).rejects.toThrow();
    expect(f.post).not.toHaveBeenCalled();
    f.post.mockRejectedValue(new Error("network"));
    await expect(f.operations.complete(id)).rejects.toThrow("network");
    expect(f.post).toHaveBeenCalledTimes(1);
  });
  test("forwards observer cancellation alongside a finite request deadline", async () => {
    const f = fixture({ contexts: [] });
    const controller = new AbortController();
    await f.operations.list({ signal: controller.signal });
    const signal = f.post.mock.calls[0]![1].signal as AbortSignal;
    expect(signal).not.toBe(controller.signal);
    expect(signal.aborted).toBe(false); controller.abort(); expect(signal.aborted).toBe(true);
  });
  test("requires a correlated left revision and validates bounded inventory", async () => {
    const f = fixture({ ...context, state: "left", revision: 2 });
    expect((await f.operations.leave(id, 1)).revision).toBe(2);
    f.post.mockResolvedValue({ ...context, state: "left", revision: 1 });
    await expect(f.operations.leave(id, 1)).rejects.toThrow();
    for (const contexts of [[context, context], Array(129).fill(context), [{ ...context, revision: 1.5 }]]) {
      f.post.mockResolvedValue({ contexts });
      await expect(f.operations.list()).rejects.toThrow();
    }
  });
});
