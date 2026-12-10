// @vitest-environment node
import { describe, expect, test, vi } from "vitest";
import type { WebShellPresenterSessionMetadata } from "../../../contracts/governance/authority/shellAuthority";
import type { TrustedRouteClient } from "../../transport/trustedRouteClient";
import { UpdatePermissionAuthorizationError } from "../../../contracts/plugins/updateSetup";
import { ApiClientError } from "../../transport/apiClient";
import { createUpdateSetupOperations, parseUpdatePermissionReview, parseUpdateSetup } from "./updateSetupClient";

const authority = { presenterSessionId: "presenter", authorityScope: "home-one", shellOrigin: "http://127.0.0.1:5173" } as WebShellPresenterSessionMetadata;
function snapshot(state = "settings_review") {
  return { complete: state === "ready", checked_owner_count: 1, items: [{ owner_kind: "plugin_settings", owner_id: "module.example", display_name: "Example", state, reason_codes: state === "ready" ? [] : ["settings_release_changed"], dependency_plugin_ids: ["module.example"], target: { kind: "plugin_settings", plugin_id: "module.example", profile_id: null, profile_revision: null, family: null, source_plugin_id: null, focus_session_id: null, focus_turn_id: null, connection_id: null, connection_type_id: null } }] };
}
describe("read-only update setup", () => {
  test("discard response after authority or origin replacement even with the same presenter ID", async () => {
    for (const change of [{ authorityScope: "home-two" }, { shellOrigin: "https://other.example" }]) {
      let parent = authority;
      const client = { get: vi.fn(async () => { parent = { ...parent, ...change }; return snapshot("ready"); }) } as unknown as TrustedRouteClient;
      await expect(createUpdateSetupOperations(client, () => parent).inspectUpdateSetup()).rejects.toThrow("presenter changed");
    }
  });
  test("passes exact filters, controls and presenter using GET only", async () => {
    const get = vi.fn<TrustedRouteClient["get"]>().mockResolvedValue(snapshot());
    const client = { get, post: vi.fn(), put: vi.fn(), delete: vi.fn(), postBinary: vi.fn(), postWithoutBody: vi.fn() };
    const signal = new AbortController().signal;
    const result = await createUpdateSetupOperations(client, () => authority).inspectUpdateSetup({ updatedPluginIds: ["module.example"], computerAllowance: 16, delegationLifetimeSeconds: 1800, focus: { sessionId: "session", turnId: "turn" }, signal });
    expect(get).toHaveBeenCalledWith("/api/v1/update-setup?updated_plugin_id=module.example&computer_allowance=16&delegation_lifetime_seconds=1800&focus_session_id=session&focus_turn_id=turn", { signal, headers: { "Branespace-Presenter-Session-Id": "presenter" }, maxResponseBytes: 4_194_304 });
    expect(result.items[0]?.target.pluginId).toBe("module.example");
    expect(client.post).not.toHaveBeenCalled(); expect(client.put).not.toHaveBeenCalled();
  });
  test("rejects incomplete summary, duplicate owner and cross-owner target", () => {
    expect(() => parseUpdateSetup({ ...snapshot(), complete: true })).toThrow();
    const duplicate = snapshot(); duplicate.items.push(duplicate.items[0]!); duplicate.checked_owner_count = 2;
    expect(() => parseUpdateSetup(duplicate)).toThrow();
    const mismatch = snapshot(); mismatch.items[0]!.target.plugin_id = "other";
    expect(() => parseUpdateSetup(mismatch)).toThrow();
  });
  test("unavailable remains actionable uncertainty rather than complete", () => {
    const result = parseUpdateSetup(snapshot("unavailable"));
    expect(result.complete).toBe(false); expect(result.items[0]?.state).toBe("unavailable");
  });
  test("connection review carries an exact account and type, with no mutation", () => {
    const value = snapshot("connection_review"), row = value.items[0]!;
    row.owner_kind = "connection"; row.owner_id = "saved-account";
    Object.assign(row.target, { kind: "connection", plugin_id: null,
      connection_id: "saved-account", connection_type_id: "example.account" });
    expect(parseUpdateSetup(value).items[0]).toMatchObject({ ownerKind: "connection", state: "connection_review",
      target: { connectionId: "saved-account", connectionTypeId: "example.account" } });
    for (const change of [{ connection_id: "another-account" }, { connection_id: null }, { connection_type_id: null }]) {
      expect(() => parseUpdateSetup({ ...value, items: [{ ...row, target: { ...row.target, ...change } }] })).toThrow();
    }
    expect(() => parseUpdateSetup(snapshot("connection_review"))).toThrow();
  });
  test("discard response after presenter replacement", async () => {
    let parent = authority;
    const get = vi.fn<TrustedRouteClient["get"]>().mockImplementation(async () => { parent = { ...authority, presenterSessionId: "replacement" }; return snapshot("ready"); });
    const client = { get } as unknown as TrustedRouteClient;
    await expect(createUpdateSetupOperations(client, () => parent).inspectUpdateSetup()).rejects.toThrow("presenter changed");
  });
  test("rejects incomplete controls before transport and closed-response fields", async () => {
    const get = vi.fn<TrustedRouteClient["get"]>().mockResolvedValue(snapshot());
    const client = { get, post: vi.fn(), put: vi.fn(), delete: vi.fn(), postBinary: vi.fn(), postWithoutBody: vi.fn() };
    const operations = createUpdateSetupOperations(client, () => authority);
    await expect(operations.inspectUpdateSetup({ computerAllowance: 16 })).rejects.toThrow("together");
    expect(get).not.toHaveBeenCalled();
    expect(() => parseUpdateSetup({ ...snapshot(), checked_owner_count: 0 })).toThrow();
    const row = snapshot().items[0]!;
    expect(() => parseUpdateSetup({ ...snapshot(), items: [{ ...row, unexpected: "hidden" }] })).toThrow();
  });
});

function permissionReview() {
  return { review_id: "review", expires_in_seconds: 60, entries: [{ owner_key: "basic_profile:basic", owner_kind: "basic_profile", display_name: "Basic", state: "eligible", reason_code: null,
    target: { ...snapshot().items[0]!.target, kind: "basic_profile", plugin_id: null, profile_id: "basic", profile_revision: "r1", family: "agent.run.composition_preset.model_only.v1" },
    requirements: [{ key: "model", label: "Use exact model with conversation context", capability_name: "model.inference", caller_plugin_id: "caller", recipient: "Provider · model", data_egress_class: "external", risk_class: "high", effect_class: null, disclosures: ["Context goes to the selected model."], authority_scope_digest: "digest", grant_status: "missing" }] }] };
}
describe("combined permission review transport", () => {
  test("all-setup review sends the backend's empty list for an absent plugin filter", async () => {
    const post = vi.fn<TrustedRouteClient["post"]>().mockResolvedValue(permissionReview());
    await createUpdateSetupOperations({ post } as unknown as TrustedRouteClient, () => authority).permissions!.review({});
    expect(post).toHaveBeenCalledWith("/api/v1/update-setup/permissions/review", expect.objectContaining({ body: {
      updated_plugin_ids: [], computer_allowance: null, delegation_lifetime_seconds: null, focus_session_id: null, focus_turn_id: null,
    } }));
  });
  test("review reads owner facts with exact context, then sends only the approved handle and owner", async () => {
    const post = vi.fn<TrustedRouteClient["post"]>().mockResolvedValueOnce(permissionReview())
      .mockResolvedValueOnce({ owner_key: "basic_profile:basic", state: "authorized" });
    const operations = createUpdateSetupOperations({ post } as unknown as TrustedRouteClient, () => authority).permissions!;
    await operations.review({ updatedPluginIds: ["updated"], computerAllowance: 16, delegationLifetimeSeconds: 1800, focus: { sessionId: "session" } });
    expect(post).toHaveBeenNthCalledWith(1, "/api/v1/update-setup/permissions/review", expect.objectContaining({
      body: { updated_plugin_ids: ["updated"], computer_allowance: 16, delegation_lifetime_seconds: 1800, focus_session_id: "session", focus_turn_id: null },
      headers: { "Branespace-Presenter-Session-Id": "presenter", Accept: "application/json; profile=routing-updates", Prefer: "include-setup-readiness" },
    }));
    expect(post).toHaveBeenCalledTimes(1);
    await expect(operations.authorize({ reviewId: "review", ownerKey: "basic_profile:basic", idempotencyKey: "request" })).resolves.toEqual({ ownerKey: "basic_profile:basic", state: "authorized" });
    expect(post).toHaveBeenNthCalledWith(2, "/api/v1/update-setup/permissions/authorize", expect.objectContaining({ body: { review_id: "review", owner_key: "basic_profile:basic", idempotency_key: "request" } }));
  });
  test("closed parsing rejects duplicate owners, hidden fields, inconsistent permission state and wrong targets", () => {
    const value = permissionReview();
    expect(parseUpdatePermissionReview(value).setupComplete).toBeUndefined();
    expect(parseUpdatePermissionReview({ ...value, setup_complete: true }).setupComplete).toBe(true);
    expect(() => parseUpdatePermissionReview({ ...value, setup_complete: "true" })).toThrow();
    expect(parseUpdatePermissionReview(value).entries[0]?.requirements[0]?.recipient).toBe("Provider · model");
    expect(() => parseUpdatePermissionReview({ ...value, entries: [...value.entries, ...value.entries] })).toThrow();
    const row = value.entries[0]!;
    for (const changed of [
      { ...row, hidden: true }, { ...row, requirements: [] },
      { ...row, state: "ready" }, { ...row, target: { ...row.target, kind: "agent_profile" } },
      { ...row, requirements: [{ ...row.requirements[0], grant_status: "unknown" }] },
      { ...row, requirements: [...row.requirements, ...row.requirements] },
    ]) expect(() => parseUpdatePermissionReview({ ...value, entries: [changed] })).toThrow();
    expect(() => parseUpdatePermissionReview({ ...value, expires_in_seconds: 0 })).toThrow();
  });
  test("router continuation carries only the exact saved destination versions", async () => {
    const row = permissionReview().entries[0]!;
    const renewed = { profileId: "leaf", previousRevision: "old", revision: "saved" };
    const destination = { family: "tools", profile_id: renewed.profileId, profile_revision: renewed.previousRevision };
    const router = { ...row, owner_key: "routing_profile:router", owner_kind: "routing_profile",
      target: { ...row.target, kind: "routing_profile", profile_id: "router" }, routing_destinations: [destination] };
    const reviewed = parseUpdatePermissionReview({ ...permissionReview(), entries: [router] });
    expect(reviewed.entries[0]?.routingDestinations).toEqual([{ family: "tools", profileId: "leaf", profileRevision: "old" }]);
    expect(() => parseUpdatePermissionReview({ ...permissionReview(), entries: [{ ...row, routing_destinations: [destination] }] })).toThrow();
    const post = vi.fn<TrustedRouteClient["post"]>().mockResolvedValue({ owner_key: router.owner_key, state: "authorized" });
    const operations = createUpdateSetupOperations({ post } as unknown as TrustedRouteClient, () => authority).permissions!;
    await operations.authorize({ reviewId: "review", ownerKey: router.owner_key, idempotencyKey: "once", renewedDestinations: [renewed] });
    expect(post).toHaveBeenCalledExactlyOnceWith("/api/v1/update-setup/permissions/authorize", expect.objectContaining({
      body: { review_id: "review", owner_key: router.owner_key, idempotency_key: "once",
        renewed_destinations: [{ profile_id: "leaf", previous_revision: "old", revision: "saved" }] },
    }));
  });
  test("discards stale review; uncertain command replies are never converted into success or replayed", async () => {
    let parent = authority;
    const post = vi.fn<TrustedRouteClient["post"]>().mockImplementationOnce(async () => { parent = { ...authority, authorityScope: "other" }; return permissionReview(); });
    const operations = createUpdateSetupOperations({ post } as unknown as TrustedRouteClient, () => parent).permissions!;
    await expect(operations.review({})).rejects.toThrow("presenter changed");
    parent = authority;
    post.mockImplementationOnce(async () => { parent = { ...authority, presenterSessionId: "replacement" }; return { owner_key: "basic_profile:basic", state: "authorized" }; });
    await expect(operations.authorize({ reviewId: "review", ownerKey: "basic_profile:basic", idempotencyKey: "once" })).rejects.toMatchObject({ disposition: "unknown" });
    expect(post).toHaveBeenCalledTimes(2);
  });
  test.each([
    [new ApiClientError("changed", "http", 409), "rejected"],
    [new ApiClientError("unavailable", "http", 503), "unknown"],
    [new ApiClientError("network", "network"), "unknown"],
  ] as const)("classifies command failure without retry", async (failure, disposition) => {
    const post = vi.fn<TrustedRouteClient["post"]>().mockRejectedValue(failure);
    const operations = createUpdateSetupOperations({ post } as unknown as TrustedRouteClient, () => authority).permissions!;
    const result = operations.authorize({ reviewId: "review", ownerKey: "owner", idempotencyKey: "once" });
    await expect(result).rejects.toBeInstanceOf(UpdatePermissionAuthorizationError);
    await expect(result).rejects.toMatchObject({ disposition });
    expect(post).toHaveBeenCalledTimes(1);
  });
  test("malformed or wrong-owner success remains unknown", async () => {
    for (const response of [{ owner_key: "other", state: "authorized" }, { owner_key: "owner", state: "unknown" }, { owner_key: "owner", state: "authorized", grants: [] }]) {
      const post = vi.fn<TrustedRouteClient["post"]>().mockResolvedValue(response);
      await expect(createUpdateSetupOperations({ post } as unknown as TrustedRouteClient, () => authority).permissions!
        .authorize({ reviewId: "review", ownerKey: "owner", idempotencyKey: "once" })).rejects.toMatchObject({ disposition: "unknown" });
      expect(post).toHaveBeenCalledTimes(1);
    }
  });
});
