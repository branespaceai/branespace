// @vitest-environment node
import { describe, expect, test, vi } from "vitest";
import { createOAuthConnectionOperations, parseOAuthAuthorization } from "./oauthConnectionClient";
import type { TrustedRouteClient } from "../transport/trustedRouteClient";
import type { WebShellPresenterSessionMetadata } from "../../contracts/governance/authority/shellAuthority";
import { parseOAuthSetup } from "./oauthSetupResponses";
import { postJson } from "../transport/apiClient";

const CONNECTION = `conn_${"a".repeat(32)}`;
const absent = () => ({
  schema_version: 1, connection_id: CONNECTION, authorization_id: null, lifecycle_state: "absent",
  authorization_revision: 0, lease_generation: 0, operation_id: null, operation_stage: null,
  operation_deadline_epoch_ms: null, outcome: null, disconnect_pending: false,
  generation: null, credential_revision: null, expires_at_epoch_ms: null, refresh_available: false,
});

describe("OAuth connection status bridge", () => {
  test("reads only a closed reason for the current settled failure", () => {
    const id = "11111111-1111-4111-8111-111111111111";
    const failed = { ...absent(), authorization_id: id, authorization_revision: 2,
      lease_generation: 1, lifecycle_state: "action_required", operation_id: id,
      operation_stage: "settled", operation_deadline_epoch_ms: Date.now(),
      outcome: "action_required", diagnostic_code: "scope_changed" };
    expect(parseOAuthAuthorization(failed, CONNECTION).diagnosticCode).toBe("scope_changed");
    expect(parseOAuthAuthorization(absent(), CONNECTION).diagnosticCode).toBeNull();
    for (const changed of [
      { diagnostic_code: "private-provider-error" }, { operation_stage: "pending_callback" },
      { outcome: "succeeded" }, { disconnect_pending: true }, { token: "forbidden" },
    ]) expect(() => parseOAuthAuthorization({ ...failed, ...changed }, CONNECTION)).toThrow();
  });

  test("preserves a serialized client metadata failure for the saved-review recovery UI", async () => {
    const id = "11111111-1111-4111-8111-111111111111";
    const raw = {
      schema_version: 1, connection_id: CONNECTION, request_id: id, step: "client_setup",
      options: null, review: null, registrations: null,
      client_setup: {
        operation_id: id, record_digest: "sha256:" + "a".repeat(64), rendering_digest: "sha256:" + "b".repeat(64),
        state: "failed_no_effect", display_text: "Client metadata could not be validated.", configuration: null,
        presenter_session_id: id, host_generation_id: id, nonce: "c".repeat(64),
        issued_at_epoch_ms: Date.now(), expires_at_epoch_ms: Date.now() + 60_000,
        reason: "client_metadata_unavailable",
      },
    };
    const fetchImpl = vi.fn<typeof fetch>().mockImplementation(async () => new Response(JSON.stringify(raw), {
      status: 200, headers: { "Content-Type": "application/json" },
    }));
    const operations = createOAuthConnectionOperations({
      post: (path, options) => postJson(path, { ...options, apiBase: "http://127.0.0.1:8765", fetchImpl }),
    } as TrustedRouteClient, {
      current: () => ({ metadata: { presenterSessionId: id } as WebShellPresenterSessionMetadata, generation: id }),
      sign: vi.fn(),
    });
    const result = await operations.inspectOAuthSetup({ connectionId: CONNECTION });
    expect(result.clientSetup).toMatchObject({ state: "failed_no_effect", reason: "client_metadata_unavailable" });
    expect(fetchImpl).toHaveBeenCalledOnce();
    expect(fetchImpl.mock.calls[0][0]).toBe(`http://127.0.0.1:8765/api/v1/connections/${CONNECTION}/oauth/inspect`);
    expect(JSON.parse(String(fetchImpl.mock.calls[0][1]?.body))).toEqual({
      presenter: { presenter_session_id: id, host_generation_id: id },
    });
    expect(() => parseOAuthSetup({ ...raw, client_setup: { ...raw.client_setup, reason: "unknown_reason" } }, CONNECTION)).toThrow();
    expect(() => parseOAuthSetup({ ...raw, client_setup: { ...raw.client_setup, private_detail: "fixture" } }, CONNECTION)).toThrow();
  });

  test("decodes only distinct bounded metadata adapter options for client registration", () => {
    const id = "11111111-1111-4111-8111-111111111111";
    const option = { adapter_id: "local.fixture", release_digest: "sha256:" + "f".repeat(64) };
    const inspect = (adapters: unknown) => parseOAuthSetup({
      schema_version: 1, connection_id: CONNECTION, request_id: id, step: "client_setup",
      options: null, review: null, registrations: null,
      client_setup: {
        operation_id: id, record_digest: option.release_digest, rendering_digest: option.release_digest,
        state: "client_configuration", display_text: "", reason: null,
        presenter_session_id: id, host_generation_id: id, nonce: "c".repeat(64),
        issued_at_epoch_ms: 1000, expires_at_epoch_ms: 2000,
        configuration: { issuer: "https://issuer.example", issuers: ["https://issuer.example"],
          methods: ["dynamic", "manual"], metadata_uri: "https://example.org/client.json", scopes: [], adapters },
      },
    }, CONNECTION);
    expect(inspect([option]).clientSetup?.configuration?.adapters).toEqual([option]);
    for (const invalid of [[option, option], [{ ...option, release_digest: "unbound" }],
      [{ ...option, extra: "unreviewed" }], Array(65).fill(option)]) {
      expect(() => inspect(invalid)).toThrow();
    }
  });

  test("sends explicit plugin and typed consumers with no invented source revision", async () => {
    const id = "11111111-1111-4111-8111-111111111111";
    const post = vi.fn().mockResolvedValue({
      schema_version: 1, connection_id: CONNECTION, request_id: null,
      step: "idle", options: null, review: null, registrations: null,
    });
    const operations = createOAuthConnectionOperations({ post } as unknown as TrustedRouteClient, {
      current: () => ({ metadata: { presenterSessionId: id } as WebShellPresenterSessionMetadata, generation: id }),
      sign: vi.fn(),
    });
    for (const consumerClass of ["remote_mcp", "typed_capability"] as const) {
      await operations.prepareOAuthSetup({
        connectionId: CONNECTION, sourceId: "fixture.provider", expectedSourceRevision: null,
        replaceExisting: false, consumerClass,
      });
      expect(post).toHaveBeenLastCalledWith(`/api/v1/connections/${CONNECTION}/oauth/prepare`, {
        body: { presenter: { presenter_session_id: id, host_generation_id: id },
          source_id: "fixture.provider", expected_source_revision: null,
          consumer_class: consumerClass, replace_existing: false },
        signal: undefined, maxResponseBytes: 262_144,
      });
    }
    expect(() => operations.prepareOAuthSetup({
      connectionId: CONNECTION, sourceId: "fixture.provider", expectedSourceRevision: 1,
      consumerClass: "typed_capability", replaceExisting: false,
    })).toThrow();
    expect(post).toHaveBeenCalledTimes(2);
  });

  test("binds save-and-use to the reviewed setup and keeps manual client selection compatible", async () => {
    const id = "11111111-1111-4111-8111-111111111111";
    const post = vi.fn().mockResolvedValue({ schema_version: 1, connection_id: CONNECTION, request_id: null,
      step: "idle", options: null, review: null, registrations: null });
    const operations = createOAuthConnectionOperations({ post } as unknown as TrustedRouteClient, {
      current: () => ({ metadata: { presenterSessionId: id } as WebShellPresenterSessionMetadata, generation: id }), sign: vi.fn(),
    });
    const input = { connectionId: CONNECTION, requestId: id, optionId: id, allowRefresh: false };
    await operations.selectOAuthSetup(input);
    expect(post.mock.calls[0][1].body).not.toHaveProperty("expected_client_setup_id");
    await operations.selectOAuthSetup({ ...input, expectedClientSetupId: id });
    expect(post.mock.calls[1][1].body).toMatchObject({ option_id: id, expected_client_setup_id: id, allow_refresh: false });
  });

  test("an older Core can show its current client without replaying the rejected selection", async () => {
    const id = "11111111-1111-4111-8111-111111111111";
    const raw = { schema_version: 1, connection_id: CONNECTION, request_id: id, step: "registration", options: null,
      review: null, registrations: { expires_at_epoch_ms: Date.now() + 60_000, items: [{ option_id: id, registration_id: id,
        client_id: "current-client", issuer: "https://issuer.example", protected_resource: "https://resource.example/mcp" }] } };
    const fetchImpl = vi.fn<typeof fetch>().mockResolvedValueOnce(new Response(null, { status: 422 }))
      .mockResolvedValueOnce(new Response(JSON.stringify(raw), { headers: { "Content-Type": "application/json" } }));
    const operations = createOAuthConnectionOperations({
      post: (path, options) => postJson(path, { ...options, apiBase: "http://127.0.0.1:8765", fetchImpl }),
    } as TrustedRouteClient, {
      current: () => ({ metadata: { presenterSessionId: id } as WebShellPresenterSessionMetadata, generation: id }), sign: vi.fn(),
    });
    const state = await operations.selectOAuthSetup({ connectionId: CONNECTION, requestId: id, optionId: id,
      allowRefresh: false, expectedClientSetupId: id });
    expect(state.registrationOptions?.items[0].clientId).toBe("current-client");
    expect(fetchImpl.mock.calls.map(([path]) => String(path).split("/").at(-1))).toEqual(["select", "inspect"]);
  });

  test("parses missing registration as a diagnostic without a request or effect", () => {
    const raw = {
      schema_version: 1, connection_id: CONNECTION, request_id: null,
      step: "registration_required", options: null, review: null, registrations: null,
    };
    expect(parseOAuthSetup(raw, CONNECTION).step).toBe("registration_required");
    expect(() => parseOAuthSetup({ ...raw, request_id: "11111111-1111-4111-8111-111111111111" }, CONNECTION)).toThrow();
  });

  test("parses bounded client options and rejects cross-phase or unexpected registration data", () => {
    const id = "11111111-1111-4111-8111-111111111111";
    const raw = {
      schema_version: 1, connection_id: CONNECTION, request_id: id, step: "registration",
      options: null, review: null, registrations: {
        expires_at_epoch_ms: Date.now() + 60_000, items: [{
          option_id: id, registration_id: id, client_id: "public-client",
          issuer: "https://issuer.example", protected_resource: "https://resource.example",
        }],
      },
    };
    expect(parseOAuthSetup(raw, CONNECTION).registrationOptions?.items[0].clientId).toBe("public-client");
    for (const value of [
      { ...raw, step: "options" },
      { ...raw, registrations: null },
      { ...raw, registrations: { ...raw.registrations, items: [] } },
      { ...raw, registrations: { ...raw.registrations, items: [
        { ...raw.registrations.items[0], client_secret: "synthetic-forbidden" },
      ] } },
      { ...raw, registrations: { ...raw.registrations, items: [raw.registrations.items[0], raw.registrations.items[0]] } },
    ]) expect(() => parseOAuthSetup(value, CONNECTION)).toThrow();
  });

  test("reads only the exact bounded local connection route", async () => {
    const get = vi.fn().mockResolvedValue(absent());
    const operations = createOAuthConnectionOperations({ get } as unknown as TrustedRouteClient);
    const result = await operations.inspectOAuthAuthorization({ connectionId: CONNECTION });
    expect(result.lifecycleState).toBe("absent");
    expect(get).toHaveBeenCalledWith(`/api/v1/connections/${CONNECTION}/oauth`, {
      signal: expect.any(AbortSignal), maxResponseBytes: 4096,
    });
    await expect(operations.inspectOAuthAuthorization({ connectionId: "https://external.example" })).rejects.toThrow();
    expect(get).toHaveBeenCalledTimes(1);
  });

  test("rejects foreign identities, credential fields and incoherent lifecycle metadata", () => {
    for (const value of [
      { ...absent(), connection_id: `conn_${"b".repeat(32)}` },
      { ...absent(), token: "must-never-reach-the-view" },
      { ...absent(), refresh_available: true },
      { ...absent(), lifecycle_state: "ready" },
      { ...absent(), lease_generation: Number.MAX_SAFE_INTEGER + 1 },
      { ...absent(), operation_deadline_epoch_ms: Date.now() },
    ]) expect(() => parseOAuthAuthorization(value, CONNECTION)).toThrow();
  });
});


describe("shared OAuth observations", () => {
  test("preserves a transport rejection even when it has no error value", async () => {
    const get = vi.fn().mockRejectedValueOnce(undefined).mockResolvedValue(absent());
    const operations = createOAuthConnectionOperations({ get } as unknown as TrustedRouteClient);
    const result = await Promise.allSettled([operations.inspectOAuthAuthorization({ connectionId: CONNECTION })]);
    expect(result[0].status).toBe("rejected");
    expect((await operations.inspectOAuthAuthorization({ connectionId: CONNECTION })).lifecycleState).toBe("absent");
  });
  test("coalesces ten simultaneous consumers and reads again after settlement", async () => {
    const pending = deferred<unknown>();
    const get = vi.fn().mockReturnValue(pending.promise);
    const operations = createOAuthConnectionOperations({ get } as unknown as TrustedRouteClient);
    const reads = Array.from({ length: 10 }, () => operations.inspectOAuthAuthorization({ connectionId: CONNECTION }));
    await Promise.resolve();
    expect(get).toHaveBeenCalledTimes(1);
    pending.resolve(absent());
    expect(await Promise.all(reads)).toHaveLength(10);
    await operations.inspectOAuthAuthorization({ connectionId: CONNECTION });
    expect(get).toHaveBeenCalledTimes(2);
  });

  test("one subscriber can cancel without aborting another subscriber", async () => {
    const pending = deferred<unknown>();
    const get = vi.fn().mockReturnValue(pending.promise);
    const operations = createOAuthConnectionOperations({ get } as unknown as TrustedRouteClient);
    const controller = new AbortController();
    const cancelled = operations.inspectOAuthAuthorization({ connectionId: CONNECTION, signal: controller.signal });
    const kept = operations.inspectOAuthAuthorization({ connectionId: CONNECTION });
    const rejected = expect(cancelled).rejects.toMatchObject({ name: "AbortError" });
    await Promise.resolve(); controller.abort(); await rejected;
    expect(get.mock.calls[0][1].signal.aborted).toBe(false);
    pending.resolve(absent());
    expect((await kept).lifecycleState).toBe("absent");
    expect(get).toHaveBeenCalledOnce();
  });

  test("aborts an unobserved read and allows a fresh read without waiting for its transport", async () => {
    const pending = deferred<unknown>();
    const get = vi.fn().mockReturnValueOnce(pending.promise).mockResolvedValue(absent());
    const operations = createOAuthConnectionOperations({ get } as unknown as TrustedRouteClient);
    const controller = new AbortController();
    const result = operations.inspectOAuthAuthorization({ connectionId: CONNECTION, signal: controller.signal });
    const rejected = expect(result).rejects.toMatchObject({ name: "AbortError" });
    await Promise.resolve(); controller.abort(); await rejected;
    expect(get.mock.calls[0][1].signal.aborted).toBe(true);
    expect((await operations.inspectOAuthAuthorization({ connectionId: CONNECTION })).lifecycleState).toBe("absent");
    expect(get).toHaveBeenCalledTimes(2);
    pending.resolve(absent());
  });

  test("invalidates earlier observations around a command without retrying the command", async () => {
    const pending = deferred<unknown>();
    const get = vi.fn().mockReturnValueOnce(pending.promise).mockResolvedValue(absent());
    const post = vi.fn().mockResolvedValue(absent());
    const operations = createOAuthConnectionOperations({ get, post } as unknown as TrustedRouteClient);
    const result = operations.inspectOAuthAuthorization({ connectionId: CONNECTION });
    const rejected = expect(result).rejects.toMatchObject({ name: "AbortError" });
    await Promise.resolve();
    await operations.cancelOAuth({ connectionId: CONNECTION, operationId: "11111111-1111-4111-8111-111111111111" });
    await rejected;
    await operations.inspectOAuthAuthorization({ connectionId: CONNECTION });
    expect(get).toHaveBeenCalledTimes(2); expect(post).toHaveBeenCalledOnce();
    pending.resolve(absent());
  });

  test("does not share setup observations across presenter generations or cache failed reads", async () => {
    const pending = deferred<unknown>();
    let generation = "first";
    const post = vi.fn().mockReturnValue(pending.promise);
    const operations = createOAuthConnectionOperations({ post } as unknown as TrustedRouteClient, {
      current: () => ({ metadata: { presenterSessionId: "presenter" } as WebShellPresenterSessionMetadata, generation }), sign: vi.fn(),
    });
    const one = operations.inspectOAuthSetup({ connectionId: CONNECTION });
    const two = operations.inspectOAuthSetup({ connectionId: CONNECTION });
    generation = "second";
    const three = operations.inspectOAuthSetup({ connectionId: CONNECTION });
    const results = Promise.allSettled([one, two, three]);
    await Promise.resolve(); expect(post).toHaveBeenCalledTimes(2);
    pending.reject(new Error("offline"));
    expect((await results).every(result => result.status === "rejected")).toBe(true);
    await expect(operations.inspectOAuthSetup({ connectionId: CONNECTION })).rejects.toThrow("offline");
    expect(post).toHaveBeenCalledTimes(3);
  });
});

function deferred<T>() {
  let resolve!: (value: T | PromiseLike<T>) => void;
  let reject!: (reason?: unknown) => void;
  const promise = new Promise<T>((done, failed) => { resolve = done; reject = failed; });
  return { promise, resolve, reject };
}
