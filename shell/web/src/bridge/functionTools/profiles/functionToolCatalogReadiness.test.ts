import { afterEach, describe, expect, test, vi } from "vitest";
import { GRANT_REVIEW } from "../../../../test-support/functionToolGrants";
import {
  CONNECTION, DIGEST, PRESET_ID, REVISION, SOURCE, TOOL_OPTIONS, UUID, fixtureProfile, wire, wireOptions,
} from "../../../../test-support/functionTools";
import { ApiClientError } from "../../transport/apiClient";
import { createFunctionToolCatalogReadiness } from "./functionToolCatalogReadiness";
import { createFunctionToolGrantOperations } from "../authority/functionToolGrantClient";
import { createFunctionToolConversationHost } from "../execution/functionToolRunClient";
import { parseFunctionToolOptions, parseFunctionToolProfile } from "./functionToolResponses";
import type { TrustedRouteClient, TrustedRoutePostOptions } from "../../transport/trustedRouteClient";

afterEach(() => { vi.useRealTimers(); vi.restoreAllMocks(); });
const request = { presetId: PRESET_ID, expectedRevision: REVISION };
const profilePath = `/api/v1/agent-run-sequential-function-tool-composition-presets/${PRESET_ID}`;
const target = { source_id: SOURCE, connection_id: CONNECTION };
function operation(change: Record<string, unknown> = {}) {
  return { ...target, operation_id: UUID("9"), status: "observed", dispatch_status: "started",
    diagnostic_code: null, expires_at_epoch_ms: Date.now() - 1, duplicate: false,
    catalog_available: false, ...change };
}
function access(change: Record<string, unknown> = {}) {
  return { ...target, authority_requirement_id: UUID("5"), client_id: "fixture.gateway",
    endpoint: "https://tools.example.test/mcp", authentication_class: "none", selection_revision: 7,
    grant_revision: 11, grant_status: "active", caller_plugin_id: "ai.branespace.core.remote_tool_catalog_caller",
    capability_name: "mcp.catalog.read", risk_class: "high", authority_scope_schema_id: "mcp.catalog.read.authority_scope.v1",
    authority_scope_digest: DIGEST, provider_id: "fixture.provider.catalog", provider_plugin_id: "fixture.provider",
    network_policy_class: "public_only", data_egress_class: "catalog_only", expires_in_seconds: 60, ...change };
}
function bridge() {
  const state = {
    profile: fixtureProfile({ functionToolBindings: TOOL_OPTIONS.map((item, index) => ({ ...item,
      catalogOperationId: null, ordinal: index + 1 })) }),
    latest: operation(), access: access(), presenter: UUID("a"),
  };
  const client = {
    get: vi.fn(async (path: string) => {
      if (path === profilePath) return wire(state.profile);
      if (path.includes("/catalog-authority")) return state.access;
      return { ...target, operation: state.latest };
    }),
    post: vi.fn(async (_path: string, _options: TrustedRoutePostOptions) => operation({ expires_at_epoch_ms: Date.now() + 300_000 })),
    put: vi.fn(), delete: vi.fn(),
  };
  const currentPresenter = () => state.presenter;
  return { client, state, currentPresenter,
    operations: createFunctionToolCatalogReadiness(client as unknown as TrustedRouteClient, currentPresenter) };
}

describe("explicit saved Profile catalog preflight", () => {
  test("a warm Send reuses only its last successful check without extending its lifetime or polling", async () => {
    vi.useFakeTimers();
    const { operations, client, state } = bridge();
    state.latest = operation({ expires_at_epoch_ms: Date.now() + 300_000 });
    const send = { ...request, reuseRecentReadiness: true };
    await operations.refreshFunctionToolCatalogs(send);
    expect(client.get).toHaveBeenCalledTimes(3);
    await vi.advanceTimersByTimeAsync(30_000);
    await operations.refreshFunctionToolCatalogs(send);
    expect(client.get).toHaveBeenCalledTimes(3);
    await vi.advanceTimersByTimeAsync(30_000);
    expect(client.get).toHaveBeenCalledTimes(3);
    expect(vi.getTimerCount()).toBe(0);
    await operations.refreshFunctionToolCatalogs(send);
    expect(client.get).toHaveBeenCalledTimes(6);
    expect(client.post).not.toHaveBeenCalled();
  });

  test.each(["wall forward", "wall backward", "monotonic", "catalog margin"])(
    "Send readiness is bounded by %s", async (change) => {
      vi.useFakeTimers();
      const { operations, client, state } = bridge();
      state.latest = operation({ expires_at_epoch_ms: Date.now() + (change === "catalog margin" ? 70_000 : 300_000) });
      const send = { ...request, reuseRecentReadiness: true };
      await operations.refreshFunctionToolCatalogs(send);
      client.get.mockClear();
      if (change === "wall forward") vi.setSystemTime(Date.now() + 240_000);
      else if (change === "wall backward") vi.setSystemTime(Date.now() - 1);
      else await vi.advanceTimersByTimeAsync(change === "catalog margin" ? 10_000 : 60_000);
      await operations.refreshFunctionToolCatalogs(send);
      expect(client.get).toHaveBeenCalled();
    },
  );

  test("an explicit refresh always checks again and a refusal clears a previous Send hint", async () => {
    const { operations, client, state } = bridge();
    state.latest = operation({ expires_at_epoch_ms: Date.now() + 300_000 });
    const send = { ...request, reuseRecentReadiness: true };
    await operations.refreshFunctionToolCatalogs(send);
    state.latest = operation({ status: "dispatch_started", dispatch_status: "unknown", expires_at_epoch_ms: null });
    await expect(operations.refreshFunctionToolCatalogs(request)).rejects.toMatchObject({ state: "outcome_unknown" });
    client.get.mockClear();
    await expect(operations.refreshFunctionToolCatalogs(send)).rejects.toMatchObject({ state: "outcome_unknown" });
    expect(client.get).toHaveBeenCalled();
    expect(client.post).not.toHaveBeenCalled();
  });

  test("slow preparation consumes the Send hint lifetime before it is published", async () => {
    vi.useFakeTimers();
    const { operations, client, state } = bridge();
    state.latest = operation({ expires_at_epoch_ms: Date.now() + 300_000 });
    const original = client.get.getMockImplementation()!;
    client.get.mockImplementationOnce(async (path) => {
      await new Promise((resolve) => setTimeout(resolve, 50_000));
      return original(path);
    });
    const send = { ...request, reuseRecentReadiness: true };
    const first = operations.refreshFunctionToolCatalogs(send);
    await vi.advanceTimersByTimeAsync(50_000);
    await first;
    client.get.mockClear();
    await operations.refreshFunctionToolCatalogs(send);
    expect(client.get).not.toHaveBeenCalled();
    await vi.advanceTimersByTimeAsync(10_000);
    await operations.refreshFunctionToolCatalogs(send);
    expect(client.get).toHaveBeenCalledTimes(3);
  });

  test.each(["presenter", "revision", "profile"])("a changed %s cannot reuse the Send hint", async (change) => {
    const { operations, client, state } = bridge();
    state.latest = operation({ expires_at_epoch_ms: Date.now() + 300_000 });
    const send = { ...request, reuseRecentReadiness: true };
    await operations.refreshFunctionToolCatalogs(send);
    client.get.mockClear();
    if (change === "presenter") state.presenter = UUID("b");
    else if (change === "revision") send.expectedRevision = `rev_${"d".repeat(32)}`;
    else send.presetId = `preset_${"b".repeat(32)}`;
    await operations.refreshFunctionToolCatalogs(send).catch(() => undefined);
    expect(client.get).toHaveBeenCalled();
  });

  test("a Send waits for an explicit in-flight check instead of using earlier readiness", async () => {
    const { operations, client, state } = bridge();
    state.latest = operation({ expires_at_epoch_ms: Date.now() + 300_000 });
    const send = { ...request, reuseRecentReadiness: true };
    await operations.refreshFunctionToolCatalogs(send);
    const original = client.get.getMockImplementation()!;
    let release!: () => void;
    client.get.mockImplementationOnce(async (path) => {
      await new Promise<void>((resolve) => { release = resolve; });
      return original(path);
    });
    const explicit = operations.refreshFunctionToolCatalogs(request);
    await Promise.resolve(); await Promise.resolve();
    const settled = vi.fn();
    const pending = operations.refreshFunctionToolCatalogs(send).then(settled);
    await Promise.resolve();
    expect(settled).not.toHaveBeenCalled();
    release();
    await Promise.all([explicit, pending]);
    expect(settled).toHaveBeenCalledOnce();
    expect(client.get).toHaveBeenCalledTimes(6);
  });

  test("uncertain sign-in renewal is recoverable without inventing an unknown catalog dispatch", async () => {
    const { operations, client } = bridge();
    client.post.mockRejectedValueOnce(new ApiClientError("private detail", "http", 503, "remote_catalog_oauth_recovery_required"));
    await expect(operations.refreshFunctionToolCatalogs(request)).rejects.toMatchObject({
      state: "oauth_recovery_required", idempotencyKey: undefined,
      target: { sourceId: SOURCE, connectionId: CONNECTION },
    });
    expect(client.post).toHaveBeenCalledOnce();
    // After recovery in the connection owner, a new explicit review can proceed.
    // The failed request is never replayed and no extra approval is manufactured.
    await expect(operations.refreshFunctionToolCatalogs(request)).resolves.toBeUndefined();
    expect(client.post).toHaveBeenCalledTimes(2);
    expect(client.post.mock.calls[0]![1].body).not.toEqual(client.post.mock.calls[1]![1].body);
    expect(client.put).not.toHaveBeenCalled(); expect(client.delete).not.toHaveBeenCalled();
  });

  test("sign-in recovery never clears an independently unresolved catalog operation", async () => {
    const { operations, client, state } = bridge();
    client.post.mockRejectedValueOnce(new ApiClientError("private detail", "http", 503, "remote_catalog_oauth_recovery_required"));
    await expect(operations.refreshFunctionToolCatalogs(request)).rejects.toMatchObject({ state: "oauth_recovery_required" });
    state.latest = operation({ status: "dispatch_started", dispatch_status: "unknown", expires_at_epoch_ms: null });
    await expect(operations.refreshFunctionToolCatalogs(request)).rejects.toMatchObject({ state: "outcome_unknown" });
    expect(client.post).toHaveBeenCalledOnce();
  });

  test("settled OAuth renewal may obtain one fresh unchanged review before the first catalog discovery", async () => {
    const { operations, client, state } = bridge();
    client.post.mockImplementationOnce(async () => {
      state.access = access({ authority_requirement_id: UUID("6") });
      throw new ApiClientError("private detail", "http", 409, "remote_catalog_review_expired_after_refresh");
    });
    await operations.refreshFunctionToolCatalogs(request);
    expect(client.post).toHaveBeenCalledTimes(2);
    const commands = client.post.mock.calls.map(([, options]) => options.body as Record<string, unknown>);
    expect(commands[0]).toMatchObject({ authority_requirement_id: UUID("5") });
    expect(commands[1]).toMatchObject({ authority_requirement_id: UUID("6"), expected_grant_revision: 11,
      expected_selection_revision: 7, connection_id: CONNECTION });
    expect(commands[0]!.idempotency_key).not.toBe(commands[1]!.idempotency_key);
    expect(client.get.mock.calls.filter(([path]) => path.includes("/catalog-authority"))).toHaveLength(2);
    expect(client.put).not.toHaveBeenCalled(); expect(client.delete).not.toHaveBeenCalled();
  });

  test.each([
    { selection_revision: 8 }, { grant_revision: 12 }, { authority_scope_digest: `sha256:${"e".repeat(64)}` },
    { grant_status: "revoked" },
  ])("fresh review cannot change authority after settled OAuth: %j", async (change) => {
    const { operations, client, state } = bridge();
    client.post.mockImplementationOnce(async () => {
      state.access = access(change);
      throw new ApiClientError("private detail", "http", 409, "remote_catalog_review_expired_after_refresh");
    });
    await expect(operations.refreshFunctionToolCatalogs(request)).rejects.toMatchObject({
      state: "grant_status" in change ? "authorization_required" : "conflict",
      target: { sourceId: SOURCE, connectionId: CONNECTION },
    });
    expect(client.post).toHaveBeenCalledOnce();
  });

  test("a second confirmed review expiry stops rather than creating a maintenance loop", async () => {
    const { operations, client } = bridge();
    client.post.mockRejectedValue(new ApiClientError("private detail", "http", 409, "remote_catalog_review_expired_after_refresh"));
    await expect(operations.refreshFunctionToolCatalogs(request)).rejects.toMatchObject({ state: "conflict" });
    expect(client.post).toHaveBeenCalledTimes(2);
  });

  test("a known review expiry cannot erase another pending catalog operation", async () => {
    const { operations, client, state } = bridge();
    client.post.mockImplementationOnce(async () => {
      state.latest = operation({ status: "dispatch_started", dispatch_status: "unknown", expires_at_epoch_ms: null });
      throw new ApiClientError("private detail", "http", 409, "remote_catalog_review_expired_after_refresh");
    });
    await expect(operations.refreshFunctionToolCatalogs(request)).rejects.toMatchObject({ state: "outcome_unknown" });
    expect(client.post).toHaveBeenCalledOnce();
  });

  test.each([
    new ApiClientError("private detail", "http", 503, "remote_catalog_review_expired_after_refresh"),
    new ApiClientError("private detail", "http", 409),
    new ApiClientError("private detail", "network"),
  ])("only the closed confirmed pre-catalog conflict permits a fresh review", async (failure) => {
    const { operations, client } = bridge();
    client.post.mockRejectedValueOnce(failure);
    await expect(operations.refreshFunctionToolCatalogs(request)).rejects.toBeDefined();
    expect(client.post).toHaveBeenCalledOnce();
    expect(client.get.mock.calls.filter(([path]) => path.includes("/catalog-authority"))).toHaveLength(1);
  });

  test("parallel session views share current catalog readiness without rejecting either Send", async () => {
    const { client, state, currentPresenter } = bridge();
    state.latest = operation({ expires_at_epoch_ms: Date.now() + 300_000 });
    const get = client.get.getMockImplementation()!;
    let release!: () => void;
    const firstRead = new Promise<void>((resolve) => { release = resolve; });
    client.get.mockImplementationOnce(async path => {
      await firstRead;
      return get(path);
    });
    const grants = createFunctionToolGrantOperations(client as unknown as TrustedRouteClient, currentPresenter);
    const host = createFunctionToolConversationHost(client as unknown as TrustedRouteClient, {
      current: () => ({ generation: UUID("b"), metadata: {
        presenterSessionId: state.presenter, actorId: "local.node.operator", authorityScope: "fixture",
        shellOrigin: "http://127.0.0.1:5173", issuedAt: "2026-09-30T00:00:00Z", expiresAt: "2026-09-30T00:10:00Z",
      } }), signInitial: vi.fn(), deriveKey: vi.fn(),
    }, grants);
    const views = Array.from({ length: 3 }, (_, index) => host.bindView({ moduleId: "agentic", viewId: UUID(String(index + 1)) }));
    const preparing = views.map(view => view.refreshFunctionToolCatalogs(request));
    const settled = Promise.allSettled(preparing);
    release();
    expect((await settled).map((item) => item.status)).toEqual(["fulfilled", "fulfilled", "fulfilled"]);
    expect(client.get.mock.calls.filter(([path]) => path === profilePath)).toHaveLength(2);
    expect(client.post).not.toHaveBeenCalled();
    host.clear();
  });

  test("saved connection coordinates do not become catalog option handles", () => {
    const { state } = bridge();
    expect(parseFunctionToolProfile(wire(state.profile)).functionToolBindings[1]).toMatchObject({
      connectionId: CONNECTION, catalogOperationId: null,
    });
    const saved = state.profile.functionToolBindings[1]!;
    expect(() => parseFunctionToolOptions(wireOptions({ options: [saved] }))).toThrow();
    expect(() => parseFunctionToolProfile(wire({ ...state.profile,
      functionToolBindings: state.profile.functionToolBindings.map((binding) => binding.sourceClass === "remote_mcp"
        ? { ...binding, catalogOperationId: UUID("9") } : binding),
    }))).toThrow();
  });
  test("uses one exact existing grant for grouped tools, without changing Profile or permissions", async () => {
    const { operations, client, state } = bridge();
    const remote = state.profile.functionToolBindings[1]!;
    state.profile = { ...state.profile, functionToolBindings: [{ ...remote, ordinal: 1 }, { ...remote,
      bindingId: UUID("6"), selectionKey: `sha256:${"6".repeat(64)}`, ordinal: 2, remoteToolId: "second" }] };
    await operations.refreshFunctionToolCatalogs(request);
    expect(client.post).toHaveBeenCalledExactlyOnceWith(
      `/api/v1/agent-tool-remote-sources/${SOURCE}/catalog-operations`, expect.objectContaining({ body: {
        connection_id: CONNECTION, authority_requirement_id: UUID("5"), expected_selection_revision: 7,
        expected_grant_revision: 11, idempotency_key: expect.any(String),
      } }),
    );
    expect(client.get.mock.calls.filter(([path]) => path === profilePath)).toHaveLength(3);
    expect(client.put).not.toHaveBeenCalled(); expect(client.delete).not.toHaveBeenCalled();
  });

  test("fresh durable metadata skips discovery even when full catalog custody was lost", async () => {
    const { operations, client, state } = bridge();
    state.latest = operation({ expires_at_epoch_ms: Date.now() + 300_000, catalog_available: false });
    await operations.refreshFunctionToolCatalogs(request);
    expect(client.post).not.toHaveBeenCalled();
    expect(client.get.mock.calls.some(([path]) => path.includes("catalog-authority"))).toBe(false);
  });

  test("refreshes a witness with only sixty seconds left rather than consuming its remaining preparation window", async () => {
    const { operations, client, state } = bridge();
    state.latest = operation({ expires_at_epoch_ms: Date.now() + 60_000 });
    await operations.refreshFunctionToolCatalogs(request);
    expect(client.post).toHaveBeenCalledTimes(1);
  });

  test("typed-only Profiles perform no remote operations", async () => {
    const { operations, client, state } = bridge();
    state.profile = { ...state.profile, functionToolBindings: [state.profile.functionToolBindings[0]!] };
    await operations.refreshFunctionToolCatalogs(request);
    expect(client.get.mock.calls.map(([path]) => path)).toEqual([profilePath, profilePath]);
    expect(client.post).not.toHaveBeenCalled();
  });

  test.each(["missing", "revoked"])("does not authorize or discover with a %s catalog grant", async (status) => {
    const { operations, client, state } = bridge();
    state.access = access({ grant_status: status, grant_revision: status === "missing" ? null : 11 });
    await expect(operations.refreshFunctionToolCatalogs(request)).rejects.toMatchObject({ state: "authorization_required" });
    expect(client.post).not.toHaveBeenCalled(); expect(client.put).not.toHaveBeenCalled();
  });

  test.each(["reserved", "dispatch_started", "unavailable"])("a canonical %s operation blocks a new dispatch", async (status) => {
    const { operations, client, state } = bridge();
    state.latest = operation({ status, expires_at_epoch_ms: null, dispatch_status: status === "reserved" ? "not_started" : "unknown" });
    await expect(operations.refreshFunctionToolCatalogs(request)).rejects.toMatchObject({ state: "outcome_unknown" });
    expect(client.post).not.toHaveBeenCalled();
  });

  test("lost POST retains its key and stops; a later explicit attempt may use independently admitted metadata", async () => {
    const { operations, client, state } = bridge();
    client.post.mockRejectedValueOnce(new ApiClientError("private provider detail", "network"));
    const error = await operations.refreshFunctionToolCatalogs(request).catch((failure: unknown) => failure);
    expect(error).toMatchObject({ state: "outcome_unknown", target: { sourceId: SOURCE, connectionId: CONNECTION },
      idempotencyKey: (client.post.mock.calls[0]![1].body as Record<string, unknown>).idempotency_key });
    expect(String(error)).not.toContain("private provider detail");
    await expect(operations.refreshFunctionToolCatalogs(request)).rejects.toMatchObject({ state: "outcome_unknown",
      target: { sourceId: SOURCE, connectionId: CONNECTION } });
    expect(client.post).toHaveBeenCalledTimes(1);
    state.latest = operation({ expires_at_epoch_ms: Date.now() + 300_000 });
    await expect(operations.refreshFunctionToolCatalogs(request)).resolves.toBeUndefined();
    expect(client.post).toHaveBeenCalledTimes(1);
  });

  test("failed metadata reads never trigger discovery as a generic recovery fallback", async () => {
    const { operations, client } = bridge();
    client.get.mockRejectedValueOnce(new Error("private read failure"));
    await expect(operations.refreshFunctionToolCatalogs(request)).rejects.toMatchObject({ state: "unavailable", target: undefined });
    expect(client.post).not.toHaveBeenCalled();
  });

  test("connection recovery identifies the failing target when a Profile has multiple connections", async () => {
    const { operations, client, state } = bridge();
    const second = { sourceId: UUID("7"), connectionId: `conn_${"c".repeat(32)}` };
    const remote = state.profile.functionToolBindings[1]!;
    state.profile = { ...state.profile, functionToolBindings: [{ ...remote, ordinal: 1 }, { ...remote,
      ...second, bindingId: UUID("6"), selectionKey: `sha256:${"6".repeat(64)}`, ordinal: 2 }] };
    client.get.mockImplementation(async (path) => {
      if (path === profilePath) return wire(state.profile);
      if (path.includes(second.sourceId)) throw new Error("private connection detail");
      return { ...target, operation: operation({ expires_at_epoch_ms: Date.now() + 300_000 }) };
    });
    const error = await operations.refreshFunctionToolCatalogs(request).catch((failure: unknown) => failure);
    expect(error).toMatchObject({ state: "unavailable", target: second });
    expect(String(error)).not.toContain("private connection detail");
    expect(client.post).not.toHaveBeenCalled();
  });

  test.each([
    ["remote_client_selection_required", "client_selection_required"],
    ["remote_oauth_reauthorization_required", "oauth_reauthorization_required"],
    ["remote_catalog_caller_unavailable", "catalog_caller_unavailable"],
  ])("review failure %s directs explicit connection setup without discovering or granting", async (code, reason) => {
    const { operations, client } = bridge();
    const read = client.get.getMockImplementation()!;
    client.get.mockImplementation(async path => {
      if (path.includes("/catalog-authority"))
        throw new ApiClientError("private detail", "http", 409, code);
      return read(path);
    });
    await expect(operations.refreshFunctionToolCatalogs(request)).rejects.toMatchObject({ state: reason });
    expect(client.post).not.toHaveBeenCalled(); expect(client.put).not.toHaveBeenCalled(); expect(client.delete).not.toHaveBeenCalled();
  });

  test("foreign target metadata never selects a different connection or dispatches", async () => {
    const { operations, client, state } = bridge();
    state.access = access({ connection_id: `conn_${"e".repeat(32)}` });
    await expect(operations.refreshFunctionToolCatalogs(request)).rejects.toMatchObject({ state: "unavailable" });
    expect(client.post).not.toHaveBeenCalled();
  });

  test.each([1, 2, 3])("a presenter change during metadata step %i prevents dispatch", async (at) => {
    const { operations, client, state } = bridge();
    const read = client.get.getMockImplementation()!; let count = 0;
    client.get.mockImplementation(async (path) => { const result = await read(path); if (++count === at) state.presenter = UUID("b"); return result; });
    await expect(operations.refreshFunctionToolCatalogs(request)).rejects.toMatchObject({ state: "unavailable" });
    expect(client.post).not.toHaveBeenCalled();
  });

  test.each([1, 2, 3])("a profile revision change on inspection %i cannot complete preflight", async (at) => {
    const { operations, client, state } = bridge(); let count = 0;
    const read = client.get.getMockImplementation()!;
    client.get.mockImplementation(async (path) => {
      if (path === profilePath && ++count === at) state.profile = { ...state.profile, revision: `rev_${"e".repeat(32)}` };
      return read(path);
    });
    await expect(operations.refreshFunctionToolCatalogs(request)).rejects.toMatchObject({ state: "conflict" });
    expect(client.post).toHaveBeenCalledTimes(at === 3 ? 1 : 0);
  });

  test("cancellation before dispatch stops reads without creating an unknown mutation", async () => {
    const { operations, client } = bridge(); const cancel = new AbortController(); cancel.abort();
    await expect(operations.refreshFunctionToolCatalogs({ ...request, signal: cancel.signal })).rejects.toMatchObject({ name: "AbortError" });
    expect(client.get).not.toHaveBeenCalled(); expect(client.post).not.toHaveBeenCalled();
  });

  test("cancellation of a dispatched POST remains unknown and does not retry", async () => {
    const { operations, client } = bridge(); const cancel = new AbortController();
    client.post.mockImplementationOnce(async () => { cancel.abort(); return new Promise(() => {}); });
    await expect(operations.refreshFunctionToolCatalogs({ ...request, signal: cancel.signal })).rejects.toMatchObject({ state: "outcome_unknown" });
    expect(client.post).toHaveBeenCalledTimes(1);
  });

  test("a hung POST is bounded even if its route ignores AbortSignal", async () => {
    vi.useFakeTimers();
    const { operations, client } = bridge(); client.post.mockImplementationOnce(() => new Promise(() => {}));
    const pending = operations.refreshFunctionToolCatalogs(request);
    const check = expect(pending).rejects.toMatchObject({ state: "outcome_unknown" });
    await vi.advanceTimersByTimeAsync(119_999); expect(client.post).toHaveBeenCalledTimes(1);
    await vi.advanceTimersByTimeAsync(1); await check;
    expect(client.post).toHaveBeenCalledTimes(1);
  });

  test("known observed but already stale results fail readiness without becoming unknown", async () => {
    const { operations, client } = bridge();
    client.post.mockResolvedValueOnce(operation());
    await expect(operations.refreshFunctionToolCatalogs(request)).rejects.toMatchObject({ state: "unavailable" });
    await expect(operations.refreshFunctionToolCatalogs(request)).resolves.toBeUndefined();
    expect(client.post).toHaveBeenCalledTimes(2);
  });

  test("a confirmed reservation rollback permits a new explicit attempt without latching uncertainty", async () => {
    const { operations, client } = bridge();
    client.post.mockResolvedValueOnce(operation({ status: "unavailable", dispatch_status: "not_started",
      expires_at_epoch_ms: null }));
    await expect(operations.refreshFunctionToolCatalogs(request)).rejects.toMatchObject({ state: "unavailable" });
    expect(client.post).toHaveBeenCalledTimes(1);
    await expect(operations.refreshFunctionToolCatalogs(request)).resolves.toBeUndefined();
    expect(client.post).toHaveBeenCalledTimes(2);
    expect(client.post.mock.calls[0]![1].body).not.toEqual(client.post.mock.calls[1]![1].body);
  });

  test("a definite review conflict permits another explicit review without replaying its request", async () => {
    const { operations, client } = bridge();
    client.post.mockRejectedValueOnce(new ApiClientError("private detail", "http", 409));
    await expect(operations.refreshFunctionToolCatalogs(request)).rejects.toMatchObject({ state: "conflict" });
    expect(client.post).toHaveBeenCalledTimes(1);
    await expect(operations.refreshFunctionToolCatalogs(request)).resolves.toBeUndefined();
    expect(client.post).toHaveBeenCalledTimes(2);
    expect(client.post.mock.calls[0]![1].body).not.toEqual(client.post.mock.calls[1]![1].body);
  });

  test.each(["started", "unknown"])("unavailable discovery with %s dispatch stays unknown and cannot retry", async (dispatch) => {
    const { operations, client } = bridge();
    client.post.mockResolvedValueOnce(operation({ status: "unavailable", dispatch_status: dispatch,
      expires_at_epoch_ms: null }));
    await expect(operations.refreshFunctionToolCatalogs(request)).rejects.toMatchObject({ state: "outcome_unknown" });
    await expect(operations.refreshFunctionToolCatalogs(request)).rejects.toMatchObject({ state: "outcome_unknown" });
    expect(client.post).toHaveBeenCalledTimes(1);
  });

  test("an unclassified server failure remains unknown even without a newer catalog operation", async () => {
    const { operations, client } = bridge();
    client.post.mockRejectedValueOnce(new ApiClientError("private detail", "http", 503));
    await expect(operations.refreshFunctionToolCatalogs(request)).rejects.toMatchObject({ state: "outcome_unknown" });
    await expect(operations.refreshFunctionToolCatalogs(request)).rejects.toMatchObject({ state: "outcome_unknown" });
    expect(client.post).toHaveBeenCalledTimes(1);
  });

  test.each(["observed", "rejected"])("an explicit unknown dispatch remains unknown despite %s metadata", async (status) => {
    const { operations, client } = bridge();
    client.post.mockResolvedValueOnce(operation({ status, dispatch_status: "unknown" }));
    await expect(operations.refreshFunctionToolCatalogs(request)).rejects.toMatchObject({ state: "outcome_unknown" });
    await expect(operations.refreshFunctionToolCatalogs(request)).rejects.toMatchObject({ state: "outcome_unknown" });
    expect(client.post).toHaveBeenCalledTimes(1);
  });

  test("new grant inspection cannot join a pending pre-refresh review", async () => {
    const { client, currentPresenter, state } = bridge(); state.presenter = GRANT_REVIEW.presenterSessionId;
    state.latest = operation({ expires_at_epoch_ms: Date.now() + 300_000 });
    const get = client.get.getMockImplementation()!; let finish!: (value: unknown) => void; let reviews = 0;
    client.get.mockImplementation(async (path) => {
      if (!path.includes("grant-requirements")) return get(path);
      reviews += 1;
      return reviews === 1 ? new Promise((resolve) => { finish = resolve; }) : wire(GRANT_REVIEW);
    });
    const grants = createFunctionToolGrantOperations(client as unknown as TrustedRouteClient, currentPresenter);
    const query = { ...request, computerAllowance: 16, delegationLifetimeSeconds: 1800 };
    const old = grants.inspectFunctionToolGrants(query); const oldCheck = expect(old).rejects.toThrow();
    await Promise.resolve();
    await grants.refreshFunctionToolCatalogs(request);
    const next = grants.inspectFunctionToolGrants(query);
    finish(wire(GRANT_REVIEW)); await oldCheck;
    await expect(next).resolves.toMatchObject({ presetRevision: REVISION });
    expect(reviews).toBe(2);
  });

  test("refreshing one Profile preserves another Profile's pending permission review", async () => {
    const { client, currentPresenter, state } = bridge(); state.presenter = GRANT_REVIEW.presenterSessionId;
    state.latest = operation({ expires_at_epoch_ms: Date.now() + 300_000 });
    const otherPreset = `preset_${"e".repeat(32)}`;
    const get = client.get.getMockImplementation()!; let finish!: (value: unknown) => void;
    client.get.mockImplementation(async (path) => path.includes("grant-requirements")
      ? new Promise((resolve) => { finish = resolve; }) : get(path));
    const grants = createFunctionToolGrantOperations(client as unknown as TrustedRouteClient, currentPresenter);
    const old = grants.inspectFunctionToolGrants({ ...request, presetId: otherPreset,
      computerAllowance: 16, delegationLifetimeSeconds: 1800 });
    await Promise.resolve();
    await grants.refreshFunctionToolCatalogs(request);
    finish(wire({ ...GRANT_REVIEW, presetId: otherPreset }));
    await expect(old).resolves.toMatchObject({ presetId: otherPreset });
  });

  test("refresh discards a queued old review before it can delay the current review", async () => {
    const { client, currentPresenter, state } = bridge(); state.presenter = GRANT_REVIEW.presenterSessionId;
    state.latest = operation({ expires_at_epoch_ms: Date.now() + 300_000 });
    const otherPreset = `preset_${"e".repeat(32)}`;
    const get = client.get.getMockImplementation()!; let finishActive!: (value: unknown) => void;
    const grantPaths: string[] = [];
    client.get.mockImplementation(async (path) => {
      if (!path.includes("grant-requirements")) return get(path);
      grantPaths.push(path);
      return path.includes(otherPreset)
        ? new Promise((resolve) => { finishActive = resolve; }) : wire(GRANT_REVIEW);
    });
    const grants = createFunctionToolGrantOperations(client as unknown as TrustedRouteClient, currentPresenter);
    const query = { ...request, computerAllowance: 16, delegationLifetimeSeconds: 1800 };
    const active = grants.inspectFunctionToolGrants({ ...query, presetId: otherPreset });
    const old = grants.inspectFunctionToolGrants(query); const oldCheck = expect(old).rejects.toThrow();
    await Promise.resolve();
    await grants.refreshFunctionToolCatalogs(request);
    const current = grants.inspectFunctionToolGrants(query);
    finishActive(wire({ ...GRANT_REVIEW, presetId: otherPreset }));
    await expect(active).resolves.toMatchObject({ presetId: otherPreset });
    await oldCheck;
    await expect(current).resolves.toMatchObject({ presetId: PRESET_ID });
    expect(grantPaths).toHaveLength(2);
    expect(grantPaths.filter((path) => path.includes(PRESET_ID))).toHaveLength(1);
  });

  test("a final fence before entering discovery never latches a phantom unknown operation", async () => {
    const { operations, client, state } = bridge(); const original = state.presenter;
    const random = vi.spyOn(crypto, "randomUUID").mockImplementationOnce(() => {
      state.presenter = UUID("f"); return "cccccccc-cccc-4ccc-8ccc-cccccccccccc" as const;
    });
    await expect(operations.refreshFunctionToolCatalogs(request)).rejects.toMatchObject({ state: "unavailable" });
    expect(client.post).not.toHaveBeenCalled();
    random.mockRestore(); state.presenter = original;
    await expect(operations.refreshFunctionToolCatalogs(request)).resolves.toBeUndefined();
    expect(client.post).toHaveBeenCalledTimes(1);
  });

  test("multiple sources refresh sequentially with a newly read grant for each", async () => {
    const { operations, client, state } = bridge();
    const second = { source_id: UUID("7"), connection_id: `conn_${"c".repeat(32)}` };
    const remote = state.profile.functionToolBindings[1]!;
    state.profile = { ...state.profile, functionToolBindings: [{ ...remote, ordinal: 1 }, { ...remote,
      bindingId: UUID("6"), selectionKey: `sha256:${"6".repeat(64)}`, ordinal: 2,
      sourceId: second.source_id, connectionId: second.connection_id }] };
    const events: string[] = []; let finish!: (value: ReturnType<typeof operation>) => void;
    client.get.mockImplementation(async (path) => {
      if (path === profilePath) return wire(state.profile);
      const current = path.includes(second.source_id) ? second : target;
      const label = current === second ? "second" : "first";
      if (path.includes("catalog-authority")) { events.push(`${label}:grant`); return access(current); }
      return { ...current, operation: operation(current) };
    });
    client.post.mockImplementation(async (path) => {
      if (path.includes(second.source_id)) { events.push("second:dispatch");
        return operation({ ...second, expires_at_epoch_ms: Date.now() + 300_000 }); }
      events.push("first:dispatch");
      return new Promise((resolve) => { finish = resolve; });
    });
    const pending = operations.refreshFunctionToolCatalogs(request);
    await vi.waitFor(() => expect(events).toEqual(["first:grant", "first:dispatch"]));
    finish(operation({ expires_at_epoch_ms: Date.now() + 300_000 }));
    await pending;
    expect(events).toEqual(["first:grant", "first:dispatch", "second:grant", "second:dispatch"]);
    expect(client.post.mock.calls[0]![1].body).not.toHaveProperty("authorization");
    expect(client.post.mock.calls[1]![1].body).toMatchObject({ connection_id: second.connection_id });
  });

  test("a concurrent preflight cannot create a second discovery owner", async () => {
    const { operations, client } = bridge();
    let finish!: (value: ReturnType<typeof operation>) => void;
    client.post.mockImplementationOnce(() => new Promise((resolve) => { finish = resolve; }));
    const first = operations.refreshFunctionToolCatalogs(request);
    await vi.waitFor(() => expect(client.post).toHaveBeenCalledTimes(1));
    const second = operations.refreshFunctionToolCatalogs(request);
    finish(operation({ expires_at_epoch_ms: Date.now() + 300_000 }));
    await Promise.all([first, second]);
    expect(client.post).toHaveBeenCalledTimes(1);
  });

  test("cancelling one session leaves another session's shared discovery running", async () => {
    const { operations, client } = bridge(); const cancel = new AbortController();
    let finish!: (value: ReturnType<typeof operation>) => void;
    client.post.mockImplementationOnce(() => new Promise(resolve => { finish = resolve; }));
    const first = operations.refreshFunctionToolCatalogs({ ...request, signal: cancel.signal });
    const stopped = expect(first).rejects.toMatchObject({ name: "AbortError" });
    const second = operations.refreshFunctionToolCatalogs(request);
    await vi.waitFor(() => expect(client.post).toHaveBeenCalledOnce());
    cancel.abort(); await stopped;
    expect(client.post.mock.calls[0]![1].signal?.aborted).toBe(false);
    finish(operation({ expires_at_epoch_ms: Date.now() + 300_000 }));
    await second;
    expect(client.post).toHaveBeenCalledOnce();
  });

  test("all cancelled waiters retain an uncertain discovery and never replay it", async () => {
    const { operations, client } = bridge();
    const cancel = [new AbortController(), new AbortController()];
    client.post.mockImplementationOnce(() => new Promise(() => {}));
    const pending = cancel.map(controller => operations.refreshFunctionToolCatalogs({ ...request, signal: controller.signal }));
    const settled = Promise.allSettled(pending);
    await vi.waitFor(() => expect(client.post).toHaveBeenCalledOnce());
    cancel.forEach(controller => controller.abort());
    const results = await settled;
    expect(results[0]).toMatchObject({ status: "rejected", reason: { name: "AbortError" } });
    expect(results[1]).toMatchObject({ status: "rejected", reason: { state: "outcome_unknown" } });
    await expect(operations.refreshFunctionToolCatalogs(request)).rejects.toMatchObject({ state: "outcome_unknown" });
    expect(client.post).toHaveBeenCalledOnce();
  });

  test("different profiles queue and re-read shared target metadata after its single discovery", async () => {
    const { operations, client, state } = bridge();
    const otherPreset = `preset_${"e".repeat(32)}`;
    const read = client.get.getMockImplementation()!;
    client.get.mockImplementation(async path => path.endsWith(otherPreset)
      ? wire({ ...state.profile, presetId: otherPreset }) : read(path));
    let finish!: (value: ReturnType<typeof operation>) => void;
    client.post.mockImplementationOnce(async () => {
      state.latest = await new Promise(resolve => { finish = resolve; });
      return state.latest;
    });
    const first = operations.refreshFunctionToolCatalogs(request);
    const second = operations.refreshFunctionToolCatalogs({ ...request, presetId: otherPreset });
    await vi.waitFor(() => expect(client.post).toHaveBeenCalledOnce());
    expect(client.get.mock.calls.some(([path]) => path.endsWith(otherPreset))).toBe(false);
    finish(operation({ expires_at_epoch_ms: Date.now() + 300_000 }));
    await Promise.all([first, second]);
    expect(client.get.mock.calls.filter(([path]) => path.endsWith(otherPreset))).toHaveLength(2);
    expect(client.post).toHaveBeenCalledOnce();
  });

  test("a cancelled queued profile never starts reads or dispatches", async () => {
    const { operations, client } = bridge(); const cancel = new AbortController();
    let finish!: (value: ReturnType<typeof operation>) => void;
    client.post.mockImplementationOnce(() => new Promise(resolve => { finish = resolve; }));
    const first = operations.refreshFunctionToolCatalogs(request);
    const otherPreset = `preset_${"e".repeat(32)}`;
    const second = operations.refreshFunctionToolCatalogs({ ...request, presetId: otherPreset, signal: cancel.signal });
    const stopped = expect(second).rejects.toMatchObject({ name: "AbortError" });
    await vi.waitFor(() => expect(client.post).toHaveBeenCalledOnce());
    cancel.abort(); await stopped;
    finish(operation({ expires_at_epoch_ms: Date.now() + 300_000 }));
    await first;
    await Promise.resolve();
    expect(client.get.mock.calls.some(([path]) => path.endsWith(otherPreset))).toBe(false);
    expect(client.post).toHaveBeenCalledOnce();
  });

  test("a new explicit preparation does not join an already cancelled queued profile", async () => {
    const { operations, client, state } = bridge(); const cancel = new AbortController();
    const otherPreset = `preset_${"e".repeat(32)}`;
    const read = client.get.getMockImplementation()!;
    client.get.mockImplementation(async path => path.endsWith(otherPreset)
      ? wire({ ...state.profile, presetId: otherPreset }) : read(path));
    let finish!: (value: ReturnType<typeof operation>) => void;
    client.post.mockImplementationOnce(async () => {
      state.latest = await new Promise(resolve => { finish = resolve; });
      return state.latest;
    });
    const first = operations.refreshFunctionToolCatalogs(request);
    const cancelled = operations.refreshFunctionToolCatalogs({ ...request, presetId: otherPreset, signal: cancel.signal });
    const stopped = expect(cancelled).rejects.toMatchObject({ name: "AbortError" });
    await vi.waitFor(() => expect(client.post).toHaveBeenCalledOnce());
    cancel.abort(); await stopped;
    const next = operations.refreshFunctionToolCatalogs({ ...request, presetId: otherPreset });
    const completed = expect(next).resolves.toBeUndefined();
    finish(operation({ expires_at_epoch_ms: Date.now() + 300_000 }));
    await first; await completed;
    expect(client.get.mock.calls.filter(([path]) => path.endsWith(otherPreset))).toHaveLength(2);
    expect(client.post).toHaveBeenCalledOnce();
  });

  test("the whole multisource action stops at five minutes rather than restarting its budget", async () => {
    vi.useFakeTimers();
    const { operations, client, state } = bridge(); const selected = state.profile.functionToolBindings[1]!;
    state.profile = { ...state.profile, functionToolBindings: ["5", "6", "7"].map((digit, index) => ({
      ...selected, ordinal: index + 1, bindingId: UUID(digit), sourceId: UUID(digit),
      selectionKey: `sha256:${digit.repeat(64)}`,
    })) };
    client.get.mockImplementation(async (path) => {
      if (path === profilePath) return wire(state.profile);
      const source = path.split("/")[4]!;
      if (path.includes("catalog-authority")) return access({ source_id: source });
      return { ...target, source_id: source, operation: operation({ source_id: source }) };
    });
    client.post.mockImplementation(async (path) => {
      await new Promise((resolve) => setTimeout(resolve, 110_000));
      return operation({ source_id: path.split("/")[4]!, expires_at_epoch_ms: Date.now() + 300_000 });
    });
    const pending = operations.refreshFunctionToolCatalogs(request);
    const result = expect(pending).rejects.toMatchObject({ state: "outcome_unknown" });
    await vi.advanceTimersByTimeAsync(300_000); await result;
    expect(client.post).toHaveBeenCalledTimes(3);
    vi.clearAllTimers();
  });
});
