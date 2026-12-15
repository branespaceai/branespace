// @vitest-environment node
import { describe, expect, test, vi } from "vitest";
import { ApiClientError } from "../transport/apiClient";
import { createRemoteToolOperations } from "./remoteToolClient";
import type { TrustedRouteClient } from "../transport/trustedRouteClient";

const SOURCE = "22222222-2222-4222-8222-222222222222";
const CONNECTION = `conn_${"a".repeat(32)}`;
const OPTION = "33333333-3333-4333-8333-333333333333";
const SNAPSHOT = "44444444-4444-4444-8444-444444444444";
const REQUIREMENT = "55555555-5555-4555-8555-555555555555";
const OPERATION = "66666666-6666-4666-8666-666666666666";
const ROOT = `/api/v1/agent-tool-remote-sources/${SOURCE}`;
const TARGET = { sourceId: SOURCE, connectionId: CONNECTION };
const WIRE_TARGET = { source_id: SOURCE, connection_id: CONNECTION };
const KEY = "explicit-user-attempt";
const GRANT = { ...TARGET, requirementId: REQUIREMENT, expectedSelectionRevision: 1,
  expectedGrantRevision: null, idempotencyKey: KEY };

describe("remote tool trusted routes", () => {
  test("uncertain sign-in renewal is distinguished only when Core proves catalog discovery never started", async () => {
    const { client, operations } = bridge();
    const failure = new ApiClientError("private detail", "http", 503, "remote_catalog_oauth_recovery_required");
    client.post.mockRejectedValueOnce(failure);
    await expect(operations.discoverRemoteCatalog({ ...GRANT, expectedGrantRevision: 1 })).rejects.toMatchObject({
      outcome: "outcome_unknown", reason: "oauth_recovery_required",
      message: expect.stringContaining("Tool discovery did not start"),
    });
    expect(client.post.mock.calls[0]![1]).toMatchObject({ errorDetails: {
      503: ["remote_catalog_oauth_recovery_required"],
    } });
    for (const other of [new ApiClientError("private detail", "http", 503),
      new ApiClientError("private detail", "network")]) {
      client.post.mockRejectedValueOnce(other);
      await expect(operations.discoverRemoteCatalog({ ...GRANT, expectedGrantRevision: 1 })).rejects.toMatchObject({
        outcome: "outcome_unknown", reason: undefined,
      });
    }
    client.put.mockRejectedValueOnce(failure);
    await expect(operations.authorizeRemoteCatalog(GRANT)).rejects.toMatchObject({ outcome: "outcome_unknown", reason: undefined });
  });

  test("the settled-refresh conflict is recognized only for catalog discovery", async () => {
    const { client, operations } = bridge();
    const failure = new ApiClientError("private detail", "http", 409, "remote_catalog_review_expired_after_refresh");
    client.post.mockRejectedValueOnce(failure);
    await expect(operations.discoverRemoteCatalog({ ...GRANT, expectedGrantRevision: 1 })).rejects.toMatchObject({
      outcome: "conflict", reason: "review_expired_after_refresh",
    });
    expect(client.post.mock.calls[0]![1]).toMatchObject({ errorDetails: {
      409: ["remote_source_oauth_runtime_unavailable", "remote_catalog_review_expired_after_refresh"],
    } });
    client.put.mockRejectedValueOnce(failure);
    await expect(operations.authorizeRemoteCatalog(GRANT)).rejects.toMatchObject({ outcome: "conflict", reason: undefined });
  });

  test.each([
    ["remote_client_selection_required", "client_selection_required"],
    ["remote_oauth_reauthorization_required", "oauth_reauthorization_required"],
    ["remote_catalog_caller_unavailable", "catalog_caller_unavailable"],
  ])("classifies only the exact review code %s without changing the connection", async (code, reason) => {
    const { client, operations } = bridge();
    client.get.mockRejectedValueOnce(new ApiClientError("private detail", "http", 409, code));
    await expect(operations.reviewRemoteCatalogAccess(TARGET)).rejects.toMatchObject({
      name: "RemoteCatalogAccessReviewError", reason,
    });
    expect(client.get).toHaveBeenCalledExactlyOnceWith(`${ROOT}/catalog-authority?connection_id=${CONNECTION}`,
      expect.objectContaining({ errorDetails: { 409: ["remote_client_selection_required", "remote_oauth_reauthorization_required", "remote_catalog_caller_unavailable"] } }));
    for (const failure of [new ApiClientError("private detail", "http", 503, code),
      new ApiClientError("private detail", "http", 409), new ApiClientError("private detail", "network")]) {
      client.get.mockRejectedValueOnce(failure);
      await expect(operations.reviewRemoteCatalogAccess(TARGET)).rejects.toBe(failure);
    }
    expect(client.put).not.toHaveBeenCalled(); expect(client.post).not.toHaveBeenCalled(); expect(client.delete).not.toHaveBeenCalled();
  });

  test("reads paged canonical intent and exact gateway options without choosing one", async () => {
    const { client, operations } = bridge();
    client.get.mockResolvedValueOnce(page()).mockResolvedValueOnce(source()).mockResolvedValueOnce(options());
    await expect(operations.listRemoteSources()).resolves.toMatchObject({ sources: [{ sourceId: SOURCE, state: "active" }], returnedCount: 1 });
    await expect(operations.inspectRemoteSource({ sourceId: SOURCE })).resolves.toMatchObject({ connectionId: CONNECTION });
    await expect(operations.listRemoteClientOptions(TARGET)).resolves.toMatchObject({ snapshotId: SNAPSHOT, selectionRevision: 0,
      options: [{ optionId: OPTION, publicName: "Fixture gateway" }] });
    expect(client.get.mock.calls.map(([path]) => path)).toEqual([
      "/api/v1/agent-tool-remote-sources?limit=50", ROOT, `${ROOT}/remote-client-options?connection_id=${CONNECTION}`,
    ]);
    expect(client.get.mock.calls.every(([, request]) => request?.maxResponseBytes === 262_144)).toBe(true);
    expect(client.put).not.toHaveBeenCalled();
    expect(client.post).not.toHaveBeenCalled();
  });

  test("requests an inert gateway renewal only on opt-in and accepts a legacy reply", async () => {
    const { client, operations } = bridge();
    const request = { ...TARGET, includeGatewayRenewal: true, signal: new AbortController().signal };
    const reply = { ...options(), selection_revision: 4, authentication_class: "oauth_bearer",
      renewal: access({ authentication_class: "oauth_bearer", selection_revision: 5, recipient_review: null }) };
    client.get.mockResolvedValueOnce(reply).mockResolvedValueOnce(options()).mockResolvedValueOnce(reply);
    await expect(operations.listRemoteClientOptions(request)).resolves.toMatchObject({ selectionRevision: 4,
      renewal: { ...TARGET, selectionRevision: 5, authenticationClass: "oauth_bearer", providerPluginId: "fixture.provider" } });
    expect(client.get).toHaveBeenCalledExactlyOnceWith(`${ROOT}/remote-client-options?connection_id=${CONNECTION}`,
      { headers: { Prefer: "include-gateway-renewal" }, signal: request.signal, maxResponseBytes: 262_144 });
    await expect(operations.listRemoteClientOptions(request)).resolves.not.toHaveProperty("renewal");
    await expect(operations.listRemoteClientOptions(TARGET)).rejects.toThrow("Remote tool response is invalid.");
    expect(client.get.mock.calls.at(-1)?.[1]?.headers).toBeUndefined();
    expect(client.put).not.toHaveBeenCalled();
    expect(client.post).not.toHaveBeenCalled();
  });

  test("gateway disclosure matches the exact connection, next revision and offered client", async () => {
    const { client, operations } = bridge();
    const request = { ...TARGET, includeGatewayRenewal: true };
    const reply = { ...options(), selection_revision: 1, renewal: access({ selection_revision: 2 }) };
    client.get.mockResolvedValueOnce(reply);
    await expect(operations.listRemoteClientOptions(request)).resolves.toMatchObject({ renewal: { clientId: "fixture.gateway" } });
    for (const change of [{ source_id: "another" }, { connection_id: `conn_${"b".repeat(32)}` }, { selection_revision: 1 },
      { authentication_class: "oauth_bearer" }, { client_id: "other" }, { provider_plugin_id: "other" }, { recipient_review: {} }]) {
      client.get.mockResolvedValueOnce({ ...reply, renewal: { ...reply.renewal, ...change } });
      await expect(operations.listRemoteClientOptions(request)).rejects.toThrow("Remote tool response is invalid.");
    }
  });

  test("uses closed idempotent source commands and retains current metadata on duplicates", async () => {
    const { client, operations } = bridge();
    const draft = { connectionId: CONNECTION, publicName: "Fixture tools", endpointSettingField: "endpoint",
      authenticationClass: "none" as const, idempotencyKey: KEY };
    client.post.mockResolvedValueOnce({ source: source(), duplicate: false })
      .mockResolvedValueOnce({ source: source({ state: "disabled", revision: 3 }), duplicate: false })
      .mockResolvedValueOnce({ source: source({ state: "deleted", revision: 4 }), duplicate: true });
    client.put.mockResolvedValueOnce({ source: source({ revision: 2 }), duplicate: false });
    client.delete.mockResolvedValueOnce({ source: source({ state: "deleted", revision: 4 }), duplicate: false });
    await operations.createRemoteSource(draft);
    await operations.updateRemoteSource({ ...draft, sourceId: SOURCE, expectedRevision: 1 });
    await operations.disableRemoteSource({ sourceId: SOURCE, expectedRevision: 2, idempotencyKey: KEY });
    await operations.deleteRemoteSource({ sourceId: SOURCE, expectedRevision: 3, idempotencyKey: KEY });
    await expect(operations.createRemoteSource(draft)).resolves.toMatchObject({ source: { state: "deleted" }, duplicate: true });
    expect(client.post.mock.calls[0]).toEqual(["/api/v1/agent-tool-remote-sources", {
      body: { connection_id: CONNECTION, public_name: "Fixture tools", endpoint_setting_field: "endpoint",
        authentication_class: "none", idempotency_key: KEY }, signal: undefined, maxResponseBytes: 262_144,
      errorDetails: { 409: ["remote_source_oauth_runtime_unavailable"] },
    }]);
    expect(client.put.mock.calls[0]?.[1].body).toMatchObject({ expected_revision: 1 });
    expect(client.delete.mock.calls[0]).toEqual([ROOT, expect.objectContaining({ body: { expected_revision: 3, idempotency_key: KEY } })]);
    expect(client.get).not.toHaveBeenCalled();
  });

  test("accepts OAuth source intent without registering a client or starting sign-in", async () => {
    const { client, operations } = bridge();
    client.post.mockResolvedValue({ source: source({ authentication_class: "oauth_bearer" }), duplicate: false });
    await operations.createRemoteSource({ connectionId: CONNECTION, publicName: "OAuth server", endpointSettingField: "endpoint", authenticationClass: "oauth_bearer", idempotencyKey: KEY });
    expect(client.post).toHaveBeenCalledExactlyOnceWith("/api/v1/agent-tool-remote-sources", expect.objectContaining({ body: expect.objectContaining({ authentication_class: "oauth_bearer" }) }));
  });

  test("saves exact gateway tokens and reads a later cleared choice on duplicate", async () => {
    const { client, operations } = bridge();
    client.get.mockResolvedValueOnce(selection());
    client.put.mockResolvedValueOnce({ selection: selection(), duplicate: false })
      .mockResolvedValueOnce({ selection: selection({ state: "cleared", revision: 2 }), duplicate: true });
    client.delete.mockResolvedValueOnce({ selection: selection({ state: "cleared", revision: 2 }), duplicate: false });
    const save = { ...TARGET, snapshotId: SNAPSHOT, optionId: OPTION, expectedRevision: 0, idempotencyKey: KEY };
    await operations.saveRemoteClientSelection(save);
    await operations.inspectRemoteClientSelection(TARGET);
    await operations.clearRemoteClientSelection({ ...TARGET, expectedRevision: 1, idempotencyKey: "clear-attempt" });
    await expect(operations.saveRemoteClientSelection(save)).resolves.toMatchObject({ duplicate: true, selection: { state: "cleared" } });
    expect(client.put.mock.calls[0]).toEqual([`${ROOT}/remote-client-binding`, expect.objectContaining({ body: {
      connection_id: CONNECTION, remote_client_options_snapshot_id: SNAPSHOT, option_id: OPTION, expected_revision: 0, idempotency_key: KEY,
    } })]);
    expect(client.put.mock.calls[1]).toEqual(client.put.mock.calls[0]);
    expect(client.post).not.toHaveBeenCalled();
  });

  test("reviews Core risk and sends only exact authority selectors on grant or revoke", async () => {
    const { client, operations } = bridge();
    client.get.mockResolvedValueOnce(access()).mockResolvedValueOnce(access({ grant_status: "active", grant_revision: 1 }));
    client.put.mockResolvedValueOnce(grantMutation("authorize"));
    client.delete.mockResolvedValueOnce(grantMutation("revoke"));
    await expect(operations.reviewRemoteCatalogAccess(TARGET)).resolves.toMatchObject({ riskClass: "high", endpoint: "https://tools.example.test/mcp" });
    await operations.authorizeRemoteCatalog(GRANT);
    await operations.reviewRemoteCatalogAccess({ ...TARGET, requirementId: REQUIREMENT });
    await operations.revokeRemoteCatalog({ ...GRANT, expectedGrantRevision: 1 });
    expect(client.put.mock.calls[0]).toEqual([`${ROOT}/catalog-authority`, expect.objectContaining({ body: grantBody() })]);
    expect(client.delete.mock.calls[0]?.[1].body).toEqual({ ...grantBody(), expected_grant_revision: 1 });
    expect(client.get.mock.calls[1]?.[0]).toBe(`${ROOT}/catalog-authority/${REQUIREMENT}?connection_id=${CONNECTION}`);
    expect(client.post).not.toHaveBeenCalled();
  });

  test("discovers once and recovers durable unavailable custody through read-only lookup", async () => {
    const { client, operations } = bridge();
    client.post.mockResolvedValueOnce(operation());
    client.get.mockResolvedValueOnce({ ...WIRE_TARGET, operation: operation({ catalog_available: false }) })
      .mockResolvedValueOnce(operation({ status: "dispatch_started", catalog_available: false, expires_at_epoch_ms: null }));
    await expect(operations.discoverRemoteCatalog({ ...GRANT, expectedGrantRevision: 1 })).resolves.toMatchObject({ operationId: OPERATION, catalogAvailable: true });
    await expect(operations.inspectLatestRemoteCatalog(TARGET)).resolves.toMatchObject({ operation: { operationId: OPERATION, catalogAvailable: false } });
    await expect(operations.inspectRemoteCatalogOperation({ ...TARGET, operationId: OPERATION })).resolves.toMatchObject({ status: "dispatch_started", catalogAvailable: false });
    expect(client.post).toHaveBeenCalledExactlyOnceWith(`${ROOT}/catalog-operations`, expect.objectContaining({ body: { ...grantBody(), expected_grant_revision: 1 } }));
    expect(client.get.mock.calls.map(([path]) => path)).toEqual([
      `${ROOT}/catalog-operations?connection_id=${CONNECTION}`, `${ROOT}/catalog-operations/${OPERATION}?connection_id=${CONNECTION}`,
    ]);
  });

  test("rejects invalid command selectors before dispatch", async () => {
    const { client, operations } = bridge();
    const invalid = [
      () => operations.discoverRemoteCatalog({ ...GRANT, expectedGrantRevision: 0 }),
      () => operations.authorizeRemoteCatalog({ ...GRANT, expectedSelectionRevision: Number.MAX_SAFE_INTEGER + 1 }),
      () => operations.revokeRemoteCatalog({ ...GRANT, requirementId: "../authority" }),
      () => operations.saveRemoteClientSelection({ ...TARGET, expectedRevision: 0, snapshotId: SNAPSHOT, optionId: "../gateway", idempotencyKey: KEY }),
      () => operations.clearRemoteClientSelection({ ...TARGET, connectionId: SOURCE, expectedRevision: 1, idempotencyKey: KEY }),
      () => operations.disableRemoteSource({ sourceId: "plugin.source", expectedRevision: 1, idempotencyKey: KEY }),
      () => operations.createRemoteSource({ connectionId: CONNECTION, publicName: "Fixture", endpointSettingField: "endpoint", authenticationClass: "unsupported" as "none", idempotencyKey: KEY }),
      () => operations.deleteRemoteSource({ sourceId: SOURCE, expectedRevision: 1, idempotencyKey: "" }),
    ];
    for (const call of invalid) await expect(call()).rejects.toMatchObject({ outcome: "refused" });
    expect(client.post).not.toHaveBeenCalled();
    expect(client.put).not.toHaveBeenCalled();
    expect(client.delete).not.toHaveBeenCalled();
  });

  test("retains observed catalog counts after custody loss and rejects invented or malformed counts", async () => {
    const { client, operations } = bridge();
    client.get.mockResolvedValueOnce(operation({ catalog_available: false, accepted_count: 3, rejected_count: 0 }));
    await expect(operations.inspectRemoteCatalogOperation({ ...TARGET, operationId: OPERATION }))
      .resolves.toMatchObject({ catalogAvailable: false, acceptedCount: 3, rejectedCount: 0 });
    client.get.mockResolvedValueOnce(operation({ accepted_count: 0, rejected_count: 0 }));
    await expect(operations.inspectRemoteCatalogOperation({ ...TARGET, operationId: OPERATION }))
      .resolves.toMatchObject({ acceptedCount: 0 });
    for (const invalid of [
      { accepted_count: 3 }, { accepted_count: -1, rejected_count: 0 },
      { accepted_count: 129, rejected_count: 0 }, { accepted_count: 0, rejected_count: null },
      { status: "rejected", catalog_available: false, accepted_count: 0, rejected_count: 0 },
    ]) {
      client.get.mockResolvedValueOnce(operation(invalid));
      await expect(operations.inspectRemoteCatalogOperation({ ...TARGET, operationId: OPERATION }))
        .rejects.toThrow("Remote tool response is invalid");
    }
  });

  test("preserves unknown outcomes without retry or provider diagnostics", async () => {
    for (const failure of [
      new ApiClientError("sensitive-fixture", "network"), new ApiClientError("sensitive-fixture", "aborted"),
      new ApiClientError("sensitive-fixture", "http", 503), new ApiClientError("sensitive-fixture", "invalid_json"),
      new ApiClientError("sensitive-fixture", "http", 503, "remote_source_oauth_runtime_unavailable"),
    ]) {
      const { client, operations } = bridge();
      client.post.mockRejectedValueOnce(failure);
      const error = await operations.discoverRemoteCatalog({ ...GRANT, expectedGrantRevision: 1 }).catch((error: unknown) => error);
      expect(error).toMatchObject({ outcome: "outcome_unknown" });
      expect(String(error)).not.toContain("sensitive-fixture");
      expect(client.post).toHaveBeenCalledTimes(1);
      expect(client.get).not.toHaveBeenCalled();
    }
  });

  test("explains the exact pre-mutation OAuth runtime refusal without retrying", async () => {
    const { client, operations } = bridge();
    client.post.mockRejectedValueOnce(new ApiClientError("sensitive-fixture", "http", 409, "remote_source_oauth_runtime_unavailable"));
    const error = await operations.createRemoteSource({ connectionId: CONNECTION, publicName: "OAuth server",
      endpointSettingField: "endpoint", authenticationClass: "oauth_bearer", idempotencyKey: KEY }).catch((error: unknown) => error);
    expect(error).toMatchObject({ outcome: "refused", reason: "oauth_runtime_unavailable" });
    expect(String(error)).toContain("OAuth sign-in support is unavailable");
    expect(String(error)).toContain("installed, enabled and activated");
    expect(String(error)).not.toContain("sensitive-fixture");
    expect(client.post).toHaveBeenCalledTimes(1);
    expect(client.get).not.toHaveBeenCalled();
  });

  test("does not treat foreign or malformed success metadata as proof of completion", async () => {
    for (const value of [
      operation({ connection_id: `conn_${"b".repeat(32)}` }), operation({ source_id: "foreign.source" }),
      operation({ token: "sensitive-fixture" }), operation({ status: "dispatch_started" }),
      operation({ diagnostic_code: "sensitive-fixture" }), operation({ expires_at_epoch_ms: Number.MAX_SAFE_INTEGER + 1 }),
    ]) {
      const { client, operations } = bridge();
      client.post.mockResolvedValueOnce(value);
      await expect(operations.discoverRemoteCatalog({ ...GRANT, expectedGrantRevision: 1 })).rejects.toMatchObject({ outcome: "outcome_unknown" });
      expect(client.post).toHaveBeenCalledTimes(1);
    }
  });

  test("distinguishes revision conflicts and pre-dispatch HTTP refusals", async () => {
    const { client, operations } = bridge();
    client.put.mockRejectedValueOnce(new ApiClientError("fixed", "http", 409))
      .mockRejectedValueOnce(new ApiClientError("fixed", "http", 403));
    await expect(operations.authorizeRemoteCatalog(GRANT)).rejects.toMatchObject({ outcome: "conflict" });
    await expect(operations.authorizeRemoteCatalog(GRANT)).rejects.toMatchObject({ outcome: "refused" });
    expect(client.put).toHaveBeenCalledTimes(2);
  });

  test("bounds inventory and refuses inconsistent read projections", async () => {
    for (const value of [page({ returned_count: 2 }), page({ sources: [source(), source()], returned_count: 2 }),
      page({ limit: 100 }), page({ next_after_source_id: "foreign" }), page({ sources: [source({ origin_class: "plugin_facet" })] })]) {
      const { client, operations } = bridge();
      client.get.mockResolvedValueOnce(value);
      await expect(operations.listRemoteSources()).rejects.toThrow("Remote tool response is invalid.");
    }
    const { client, operations } = bridge();
    await expect(operations.listRemoteSources({ limit: 101 })).rejects.toThrow();
    expect(client.get).not.toHaveBeenCalled();
  });
});

function bridge() {
  const client = { get: vi.fn<TrustedRouteClient["get"]>(), post: vi.fn<TrustedRouteClient["post"]>(),
    put: vi.fn<TrustedRouteClient["put"]>(), delete: vi.fn<TrustedRouteClient["delete"]>() };
  return { client, operations: createRemoteToolOperations(client as unknown as TrustedRouteClient) };
}

function source(overrides: Record<string, unknown> = {}) {
  return { ...WIRE_TARGET, origin_class: "custom_brane", public_name: "Fixture tools", state: "active", revision: 1,
    connection_type_id: "fixture.mcp", endpoint_setting_field: "endpoint", authentication_class: "none", owner_plugin_id: null, ...overrides };
}
function page(overrides: Record<string, unknown> = {}) {
  return { sources: [source()], limit: 50, returned_count: 1, next_after_source_id: null, ...overrides };
}
function options() {
  return { ...WIRE_TARGET, schema_id: "agent.tool.remote_client_options.v1", remote_client_options_snapshot_id: SNAPSHOT,
    source_public_name: "Fixture tools", authentication_class: "none", selection_revision: 0, expires_in_seconds: 60,
    options: [{ option_id: OPTION, client_id: "fixture.gateway", public_name: "Fixture gateway", provider_plugin_id: "fixture.provider" }] };
}
function selection(overrides: Record<string, unknown> = {}) {
  return { ...WIRE_TARGET, selection_id: OPTION, revision: 1, state: "selected", client_id: "fixture.gateway", provider_plugin_id: "fixture.provider", ...overrides };
}
function access(overrides: Record<string, unknown> = {}) {
  return { ...WIRE_TARGET, authority_requirement_id: REQUIREMENT, client_id: "fixture.gateway", endpoint: "https://tools.example.test/mcp",
    authentication_class: "none", selection_revision: 1, grant_revision: null, grant_status: "missing",
    caller_plugin_id: "ai.branespace.core.remote_tool_catalog_caller", capability_name: "mcp.catalog.read", risk_class: "high",
    authority_scope_schema_id: "mcp.catalog.read.authority_scope.v1", authority_scope_digest: `sha256:${"a".repeat(64)}`,
    provider_id: "fixture.provider.catalog", provider_plugin_id: "fixture.provider", network_policy_class: "public_only",
    data_egress_class: "catalog_only", expires_in_seconds: 60, ...overrides };
}
function grantMutation(action: string) {
  return { ...WIRE_TARGET, authority_requirement_id: REQUIREMENT, action, duplicate: false };
}
function grantBody() {
  return { connection_id: CONNECTION, authority_requirement_id: REQUIREMENT, expected_selection_revision: 1,
    expected_grant_revision: null, idempotency_key: KEY };
}
function operation(overrides: Record<string, unknown> = {}) {
  return { ...WIRE_TARGET, operation_id: OPERATION, status: "observed", dispatch_status: "started", diagnostic_code: null,
    expires_at_epoch_ms: 1_800_000_000_000, duplicate: false, catalog_available: true, ...overrides };
}
