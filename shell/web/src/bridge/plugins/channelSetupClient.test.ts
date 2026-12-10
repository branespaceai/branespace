// @vitest-environment node
import { describe, expect, test, vi } from "vitest";
import { createChannelSetupOperations, parseChannelSetupCatalog, parseChannelSetupResult } from "./channelSetupClient";
import type { TrustedRouteClient } from "../transport/trustedRouteClient";
import type { ChannelRoute, ChannelSetupCatalog } from "../../contracts/channels/channelSetup";
import { FunctionToolCatalogReadinessError } from "../../contracts/functionTools/functionToolGrants";
import { CONNECTION, DIGEST, PRESET_ID, REVISION, SOURCE, TOOL_OPTIONS, UUID, fixtureProfile, wire } from "../../../test-support/functionTools";

const module = { plugin_id: "example.channel", title: "Example messaging", provider_id: "example.channel.receive",
  runtime_revision: "runtime-one", manifest_digest: `sha256:${"a".repeat(64)}` };

describe("trusted channel setup client", () => {
  test("uses fixed authenticated routes and derives fresh action and current presenter identities", async () => {
    const post = vi.fn().mockResolvedValue({ status: "ok", message: "Read complete" });
    const get = vi.fn().mockResolvedValue({ modules: [module], profiles: [], routes: [] });
    let presenter = "session-one";
    const operations = createChannelSetupOperations({ get, post } as unknown as TrustedRouteClient, () => presenter);
    expect(Object.keys(operations).sort()).toEqual(["channelSetupCommand", "listChannelSetup"]);
    await operations.listChannelSetup();
    await operations.channelSetupCommand({ operation: "inspect_native", pluginId: module.plugin_id, payload: {} });
    presenter = "session-two";
    await operations.channelSetupCommand({ operation: "confirm", payload: { review_id: "review-one" } });
    expect(get.mock.calls[0]?.[0]).toBe("/api/v1/channels/setup/catalog");
    expect(post.mock.calls[0]?.[0]).toBe("/api/v1/channels/setup/command");
    expect(post.mock.calls[0]?.[1].body).toMatchObject({ presenter_session_id: "session-one", operation: "inspect_native", plugin_id: module.plugin_id });
    expect(post.mock.calls[1]?.[1].body).toMatchObject({ presenter_session_id: "session-two", operation: "confirm", payload: { review_id: "review-one" } });
    expect(post.mock.calls[0]?.[1].body.action_id).not.toBe(post.mock.calls[1]?.[1].body.action_id);
  });

  test("rejects malformed catalog coordinates and duplicate eligible modules", () => {
    for (const modules of [[{ ...module, manifest_digest: "unverified" }], [module, module], [{ ...module, authority: "unexpected" }]]) {
      expect(() => parseChannelSetupCatalog({ modules, profiles: [], routes: [] })).toThrow();
    }
  });

  test("keeps uncertain results distinct and rejects malformed review authority", () => {
    expect(parseChannelSetupResult({ status: "outcome_unknown", message: "Possibly sent" }).status).toBe("outcome_unknown");
    expect(() => parseChannelSetupResult({ status: "review_required", message: "Missing review" })).toThrow();
    expect(() => parseChannelSetupResult({ status: "ok", message: "Wrong kind", review: {} })).toThrow();
    expect(() => parseChannelSetupResult({ status: "ok", message: "Unexpected", bearer: "never-release" })).toThrow();
    expect(parseChannelSetupResult({ status: "failed", message: "Installation failed" }).status).toBe("failed");
    expect(parseChannelSetupResult({ status: "review_required", message: "Review", review: {
      review_id: "_opaque-review", title: "Native action", items: [], expires_seconds: 300,
    } }).review?.review_id).toBe("_opaque-review");
  });

  test("native helper identification does not fabricate access readiness", () => {
    const native = { schema_version: 1, supported: true, helper_state: "identified", message: "Check permissions",
      settings_json: "{}", checks: [{ id: "inbox", title: "Messages access", state: "unknown", detail: "Not read" }], actions: [] };
    expect(parseChannelSetupResult({ status: "ok", message: "Read", native }).native?.checks[0]?.state).toBe("unknown");
    expect(() => parseChannelSetupResult({ status: "ok", message: "Read", native: { ...native, settings_json: "" } })).toThrow();
  });
});

describe("explicit channel Profile review catalog readiness", () => {
  test("uses the shared Shell readiness owner, including its earlier unknown-result fence", async () => {
    const { client } = profileBridge();
    const shared = { refreshFunctionToolCatalogs: vi.fn().mockRejectedValue(new FunctionToolCatalogReadinessError("outcome_unknown")) };
    const operations = createChannelSetupOperations(client as unknown as TrustedRouteClient, () => UUID("a"), shared);
    expect(await operations.channelSetupCommand(pairRequest())).toMatchObject({ status: "failed",
      message: expect.stringContaining("tool refresh result is unknown") });
    expect(shared.refreshFunctionToolCatalogs).toHaveBeenCalledExactlyOnceWith({ presetId: PRESET_ID, expectedRevision: REVISION, signal: undefined });
    expect(client.get).not.toHaveBeenCalled();
    expect(client.post).not.toHaveBeenCalled();
  });

  test("refreshes expired selected tools once before reviewing pairing under existing grants", async () => {
    const { operations, client } = profileBridge();
    const result = await operations.channelSetupCommand(pairRequest());
    expect(result.status).toBe("review_required");
    expect(client.post.mock.calls.map(([path]) => path)).toEqual([catalogPath, commandPath]);
    expect(client.post.mock.calls[0]![1].body).toEqual({
      connection_id: CONNECTION, authority_requirement_id: UUID("5"), expected_selection_revision: 7,
      expected_grant_revision: 11, idempotency_key: expect.any(String),
    });
    expect(client.post.mock.calls[1]![1].body).toMatchObject({ operation: "review_pair", payload: pairRequest().payload });
    expect(client.put).not.toHaveBeenCalled();
    expect(client.delete).not.toHaveBeenCalled();
  });

  test("opening, status refresh, metadata review and confirmation do not discover tools", async () => {
    const { operations, client } = profileBridge();
    await operations.listChannelSetup();
    for (const operation of ["inspect_native", "review_inspect", "review_native_action", "confirm"] as const)
      await operations.channelSetupCommand({ operation, pluginId: module.plugin_id, payload: {} });
    expect(client.get.mock.calls.map(([path]) => path)).toEqual([channelCatalogPath]);
    expect(client.post.mock.calls.map(([path]) => path)).toEqual(Array(4).fill(commandPath));
  });

  test("fresh selected catalogs require no discovery", async () => {
    const { operations, client, state } = profileBridge();
    state.latest = catalogOperation({ expires_at_epoch_ms: Date.now() + 300_000 });
    expect((await operations.channelSetupCommand(pairRequest())).status).toBe("review_required");
    expect(client.post.mock.calls.map(([path]) => path)).toEqual([commandPath]);
    expect(client.get.mock.calls.some(([path]) => path.includes("catalog-authority"))).toBe(false);
  });

  test("Profiles without remote tools only read exact local Profile facts", async () => {
    const { operations, client, state } = profileBridge();
    state.profile = { ...state.profile, functionToolBindings: [state.profile.functionToolBindings[0]!] };
    expect((await operations.channelSetupCommand(pairRequest())).status).toBe("review_required");
    expect(client.get.mock.calls.map(([path]) => path)).toEqual([profilePath, profilePath]);
    expect(client.post.mock.calls.map(([path]) => path)).toEqual([commandPath]);
  });

  test.each(["missing", "revoked"])("%s catalog access stops before discovery or channel review", async grant_status => {
    const { operations, client, state } = profileBridge();
    state.access = { ...state.access, grant_status, grant_revision: grant_status === "missing" ? null : 11 };
    expect(await operations.channelSetupCommand(pairRequest())).toMatchObject({ status: "failed", message: expect.stringContaining("Catalog access is required") });
    expect(client.post).not.toHaveBeenCalled();
    expect(client.put).not.toHaveBeenCalled();
  });

  test.each(["revision", "bindings"])("changed Profile %s stops the pairing review after catalog refresh", async change => {
    const { operations, client, state } = profileBridge();
    client.post.mockImplementation(async path => {
      expect(path).toBe(catalogPath);
      state.profile = { ...state.profile, ...(change === "revision"
        ? { revision: `rev_${"3".repeat(32)}` } : { functionToolBindingSetDigest: `sha256:${"b".repeat(64)}` }) };
      return catalogOperation({ expires_at_epoch_ms: Date.now() + 300_000 });
    });
    expect(await operations.channelSetupCommand(pairRequest())).toMatchObject({ status: "failed", message: expect.stringContaining("profile or connection changed") });
    expect(client.post.mock.calls.map(([path]) => path)).toEqual([catalogPath]);
  });

  test("a lost discovery result stops the review and is not retried by another explicit click", async () => {
    const { operations, client } = profileBridge();
    client.post.mockRejectedValue(new Error("private transport details"));
    const result = await operations.channelSetupCommand(pairRequest());
    expect(result).toMatchObject({ status: "failed", message: expect.stringContaining("tool refresh result is unknown") });
    expect(result.message).toContain("Pairing review did not start");
    expect(JSON.stringify(result)).not.toContain("private transport");
    expect((await operations.channelSetupCommand(pairRequest())).status).toBe("failed");
    expect(client.post.mock.calls.map(([path]) => path)).toEqual([catalogPath]);
  });

  test.each(["review_pair", "review_enable"] as const)("a later fresh catalog permits explicit %s after unknown tool preparation", async operation => {
    const { operations, client, state } = profileBridge();
    const request = operation === "review_pair" ? pairRequest() : enableRequest();
    client.post.mockRejectedValueOnce(new Error("Lost catalog response"));
    const failed = await operations.channelSetupCommand(request);
    expect(failed).toMatchObject({ status: "failed", message: expect.stringContaining("tool refresh result is unknown") });
    expect(failed.message).toContain(operation === "review_pair" ? "Pairing review did not start" : "Connection review did not start");
    expect(client.post.mock.calls.map(([path]) => path)).toEqual([catalogPath]);
    state.latest = catalogOperation({ expires_at_epoch_ms: Date.now() + 300_000 });
    expect((await operations.channelSetupCommand(request)).status).toBe("review_required");
    expect(client.post.mock.calls.map(([path]) => path)).toEqual([catalogPath, commandPath]);
  });

  test("an uncertain channel response remains uncertain after successful tool preparation", async () => {
    const { operations, client, state } = profileBridge();
    state.latest = catalogOperation({ expires_at_epoch_ms: Date.now() + 300_000 });
    client.post.mockResolvedValue({ status: "outcome_unknown", message: "Channel action result is unknown." });
    expect(await operations.channelSetupCommand(pairRequest())).toEqual({ status: "outcome_unknown", message: "Channel action result is unknown." });
    expect(client.post.mock.calls.map(([path]) => path)).toEqual([commandPath]);
  });

  test("enable review refreshes the exact saved route Profile and rereads the route", async () => {
    const { operations, client } = profileBridge();
    expect((await operations.channelSetupCommand(enableRequest())).status).toBe("review_required");
    expect(client.get.mock.calls.filter(([path]) => path === channelCatalogPath)).toHaveLength(2);
    expect(client.get.mock.calls.filter(([path]) => path === profilePath)).toHaveLength(3);
    expect(client.post.mock.calls.map(([path]) => path)).toEqual([catalogPath, commandPath]);
    expect(client.post.mock.calls[1]![1].body).toMatchObject({ operation: "review_enable", route_id: "route-one", payload: { expected_revision: 1 } });
  });

  test("an edited paired Profile explains re-pairing before catalog discovery or enable review", async () => {
    const { operations, client, state } = profileBridge();
    state.profile = { ...state.profile, revision: `rev_${"3".repeat(32)}` };
    state.catalog = { ...state.catalog, profiles: [{ profile_id: PRESET_ID, revision: state.profile.revision, title: "Updated Agent" }] };
    const result = await operations.channelSetupCommand(enableRequest());
    expect(result).toMatchObject({ status: "failed", message: expect.stringContaining("Pair again") });
    expect(result.message).toContain("new conversation");
    expect(result.message).toContain("previous conversation stays available in Branespace");
    expect(client.get.mock.calls.map(([path]) => path)).toEqual([channelCatalogPath]);
    expect(client.post).not.toHaveBeenCalled();
    expect(client.put).not.toHaveBeenCalled();
    expect(client.delete).not.toHaveBeenCalled();
  });

  test("an omitted Profile is not treated as a changed Profile and exact preparation still runs", async () => {
    const { operations, client, state } = profileBridge();
    state.catalog = { ...state.catalog, profiles: [{ profile_id: "other-profile", revision: "other-revision", title: "Other Agent" }] };
    expect((await operations.channelSetupCommand(enableRequest())).status).toBe("review_required");
    expect(client.post.mock.calls.map(([path]) => path)).toEqual([catalogPath, commandPath]);
  });

  test("a Profile change observed after readiness refresh still requires new pairing", async () => {
    const { operations, client, state } = profileBridge();
    const get = client.get.getMockImplementation()!;
    let reads = 0;
    client.get.mockImplementation(async path => {
      if (path === channelCatalogPath && ++reads === 2) {
        state.catalog = { ...state.catalog, profiles: [{ profile_id: PRESET_ID, revision: `rev_${"3".repeat(32)}`, title: "Updated Agent" }] };
      }
      return get(path);
    });
    expect(await operations.channelSetupCommand(enableRequest())).toMatchObject({ status: "failed", message: expect.stringContaining("Pair again") });
    expect(client.post.mock.calls.map(([path]) => path)).toEqual([catalogPath]);
    expect(state.catalog.routes[0]!.profile_revision).toBe(REVISION);
  });

  test("a changed route after refreshing tools prevents the enable review", async () => {
    const { operations, client, state } = profileBridge();
    client.post.mockImplementation(async path => {
      expect(path).toBe(catalogPath);
      state.catalog = { ...state.catalog, routes: [{ ...state.catalog.routes[0]!, revision: 2 }] };
      return catalogOperation({ expires_at_epoch_ms: Date.now() + 300_000 });
    });
    expect(await operations.channelSetupCommand(enableRequest())).toMatchObject({ status: "failed" });
    expect(client.post.mock.calls.map(([path]) => path)).toEqual([catalogPath]);
  });

  test("a stale route cannot start a remote catalog refresh", async () => {
    const { operations, client } = profileBridge();
    expect(await operations.channelSetupCommand({ ...enableRequest(), payload: { expected_revision: 2 } })).toMatchObject({ status: "failed" });
    expect(client.get.mock.calls.map(([path]) => path)).toEqual([channelCatalogPath]);
    expect(client.post).not.toHaveBeenCalled();
  });
});

const commandPath = "/api/v1/channels/setup/command";
const channelCatalogPath = "/api/v1/channels/setup/catalog";
const profilePath = `/api/v1/agent-run-sequential-function-tool-composition-presets/${PRESET_ID}`;
const catalogPath = `/api/v1/agent-tool-remote-sources/${SOURCE}/catalog-operations`;
function pairRequest() {
  return { operation: "review_pair" as const, pluginId: module.plugin_id, payload: {
    destination: { account_id: "fixture-account", chat_id: "any;-;fixture@example.test", participant_id: "fixture@example.test",
      direction: "self", settings_json: "{}", label: "My phone" }, settings_json: "{}",
    profile_id: PRESET_ID, profile_revision: REVISION, allow_submit: true, allow_reply: true, allow_review: true,
  } };
}
function enableRequest() {
  return { operation: "review_enable" as const, pluginId: module.plugin_id, routeId: "route-one", payload: { expected_revision: 1 } };
}
function catalogOperation(change: Record<string, unknown> = {}) {
  return { source_id: SOURCE, connection_id: CONNECTION, operation_id: UUID("9"), status: "observed", dispatch_status: "started",
    diagnostic_code: null, expires_at_epoch_ms: Date.now() - 1, duplicate: false, catalog_available: false, ...change };
}
function profileBridge() {
  const route: ChannelRoute = { route_id: "route-one", revision: 1, state: "inactive", plugin_id: module.plugin_id,
    profile_id: PRESET_ID, profile_revision: REVISION, chat_label: "My phone", direction: "self",
    allow_submit: true, allow_reply: true, allow_review: true, listener: { state: "stopped", message: "Stopped" } };
  const state = {
    profile: fixtureProfile({ functionToolBindings: TOOL_OPTIONS.map((item, index) => ({ ...item, catalogOperationId: null, ordinal: index + 1 })) }),
    latest: catalogOperation(),
    access: { source_id: SOURCE, connection_id: CONNECTION, authority_requirement_id: UUID("5"), client_id: "fixture.gateway",
      endpoint: "https://tools.example.test/mcp", authentication_class: "none", selection_revision: 7,
      grant_revision: 11 as number | null, grant_status: "active", caller_plugin_id: "ai.branespace.core.remote_tool_catalog_caller",
      capability_name: "mcp.catalog.read", risk_class: "high", authority_scope_schema_id: "mcp.catalog.read.authority_scope.v1",
      authority_scope_digest: DIGEST, provider_id: "fixture.provider.catalog", provider_plugin_id: "fixture.provider",
      network_policy_class: "public_only", data_egress_class: "catalog_only", expires_in_seconds: 60 },
    catalog: { modules: [module], profiles: [{ profile_id: PRESET_ID, revision: REVISION, title: "Personal Agent" }], routes: [route] } as ChannelSetupCatalog,
  };
  const client = {
    get: vi.fn(async (path: string): Promise<unknown> => {
      if (path === channelCatalogPath) return state.catalog;
      if (path === profilePath) return wire(state.profile);
      if (path.includes("/catalog-authority")) return state.access;
      if (path.includes("/catalog-operations")) return { source_id: SOURCE, connection_id: CONNECTION, operation: state.latest };
      throw new Error("Unexpected fixture path");
    }),
    post: vi.fn(async (path: string, _options: { body: unknown }): Promise<unknown> => {
      if (path === catalogPath) return catalogOperation({ expires_at_epoch_ms: Date.now() + 300_000 });
      if (path === commandPath) return { status: "review_required", message: "Review", review: {
        review_id: "fixture-review", title: "Channel review", items: [], expires_seconds: 60,
      } };
      throw new Error("Unexpected fixture path");
    }),
    put: vi.fn(), delete: vi.fn(),
  };
  return { client, state, operations: createChannelSetupOperations(client as unknown as TrustedRouteClient, () => UUID("a")) };
}
