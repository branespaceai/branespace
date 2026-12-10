// @vitest-environment node
import { afterEach, describe, expect, test, vi } from "vitest";
import { RoutingProfileMutationError, RoutingProfileReviewError } from "../../contracts/routing/routingProfiles";
import { ApiClientError } from "../transport/apiClient";
import type { TrustedRouteClient } from "../transport/trustedRouteClient";
import { createRoutingProfileOperations } from "./routingProfileClient";
import { parseRoutingChoices, parseRoutingProfile, parseRoutingReview } from "./routingProfileProjections";
import { meta } from "../functionTools/execution/functionToolRunClient.test.fixture";

const ID = `preset_${"a".repeat(32)}`, TARGET = `preset_${"b".repeat(32)}`, REV = `rev_${"c".repeat(32)}`;
const ROOT = "/api/v1/routing-profiles";
const candidate = () => ({ alias: "Answer 🖨", family: "agent.run.composition_preset.model_only.v1", preset_id: TARGET, preset_revision: REV, description: "Private text; never a grant." });
function profile() {
  return { family: "profile.routing.preset.v1", profile_id: ID, revision: REV, status: "active", display_name: "My router", router_provider_id: "fixture.router", router_plugin_id: "fixture.router.plugin", router_manifest_digest: `sha256:${"d".repeat(64)}`, router_runtime_artifact_revision: "opaque revision / 1", router_settings_revision: null, compaction_provider_id: null, compaction_provider_plugin_id: null, context_strategy: "compact", recent_context_tokens: 20000, preparation_timeout_seconds: 300, candidates: [candidate()], fallback_alias: null, created_at: "2026-10-01T10:00:00Z", updated_at: "2026-10-01T10:00:00Z", deleted_at: null };
}
function review() {
  return { profile: profile(), review_id: "review-fixture", expires_in_seconds: 60, requirements: [{ profile_id: ID, profile_display_name: "My router", role: "routing_disclosure", caller_plugin_id: "fixture.router.plugin", capability_name: "profile.route", risk_class: "high", authority_scope_schema_id: "profile.route.authority_scope.v1", authority_scope_digest: `sha256:${"e".repeat(64)}`, grant_status: "missing", grant_revision: null, destination: "local router", data_egress_class: "none" }], destinations: [{ ...candidate(), description: undefined, display_name: "Answer", state: "current", reason: null, permission_review_path: `/profiles/${TARGET}` }].map(({ description: _, ...target }) => target) };
}
function fixture() {
  const client = { get: vi.fn(), post: vi.fn(), put: vi.fn(), delete: vi.fn() };
  let parent = { ...meta };
  const operations = createRoutingProfileOperations(client as unknown as TrustedRouteClient, () => parent);
  return { client, operations, replaceParent() { parent = { ...parent, presenterSessionId: "00000099-1111-4111-8111-111111111111" }; } };
}
afterEach(() => { vi.useRealTimers(); vi.restoreAllMocks(); });

describe("routing profile bridge", () => {
  test("reads the current availability of the exact router without preparing a review", async () => {
    const f = fixture();
    const query = { profileId: ID, expectedRevision: REV };
    const result = { profile_id: ID, revision: REV, state: "available" };
    f.client.get.mockResolvedValueOnce(result);
    await expect(f.operations.inspectAvailability!(query)).resolves.toBe("available");
    expect(f.client.get).toHaveBeenCalledWith(`${ROOT}/${ID}/availability?expected_revision=${REV}`, expect.objectContaining({
      headers: { "Branespace-Presenter-Session-Id": meta.presenterSessionId, Origin: meta.shellOrigin },
    }));
    for (const wrong of [{ ...result, profile_id: TARGET }, { ...result, revision: "old" }, { ...result, state: "saved" }]) {
      f.client.get.mockResolvedValueOnce(wrong);
      await expect(f.operations.inspectAvailability!(query)).rejects.toThrow();
    }
    await expect(f.operations.authorize({ ...query, reviewId: "review-fixture" })).rejects.toMatchObject({ state: "refused" });
    expect(f.client.post).not.toHaveBeenCalled();
  });

  test("on an older Core shows only the same presenter's last review of the exact revision", async () => {
    const f = fixture(), query = { profileId: ID, expectedRevision: REV };
    const missingRoute = new ApiClientError("fixed", "http", 404, "Not Found");
    f.client.get.mockRejectedValue(missingRoute);
    await expect(f.operations.inspectAvailability!(query)).resolves.toBe("not_checked");
    f.client.get.mockResolvedValueOnce(review());
    await f.operations.review(query);
    await expect(f.operations.inspectAvailability!(query)).resolves.toBe("needs_permission");
    const allowed = review();
    allowed.requirements[0]!.grant_status = "active";
    f.client.get.mockResolvedValueOnce(allowed);
    await f.operations.review(query);
    await expect(f.operations.inspectAvailability!(query)).resolves.toBe("available");
    await expect(f.operations.inspectAvailability!({ ...query, expectedRevision: `rev_${"9".repeat(32)}` })).resolves.toBe("not_checked");
    f.client.get.mockRejectedValueOnce(new ApiClientError("profile missing", "http", 404));
    await expect(f.operations.inspectAvailability!(query)).rejects.toThrow();
    await expect(f.operations.inspectAvailability!(query)).resolves.toBe("not_checked");
    f.client.get.mockResolvedValueOnce(allowed);
    await f.operations.review(query);
    f.replaceParent();
    await expect(f.operations.inspectAvailability!(query)).resolves.toBe("not_checked");
    expect(f.client.post).not.toHaveBeenCalled();
  });
  test("parallel composer checks name affected destinations and preserve the open permission review", async () => {
    const f = fixture(), query = { profileId: ID, expectedRevision: REV };
    f.client.get.mockResolvedValueOnce(review());
    const consent = await f.operations.review(query);
    const blocked = { profile_id: ID, revision: REV, state: "destination_tools_changed", affected_destinations: ["Research agent"], repair_plugin_ids: ["example.crm"] };
    f.client.get.mockResolvedValue(blocked);
    const reads = await Promise.all(Array.from({ length: 3 }, () => f.operations.inspectReadiness!(query)));
    expect(reads).toEqual(Array(3).fill({ state: "destination_tools_changed", affectedDestinations: ["Research agent"], repairPluginIds: ["example.crm"] }));
    for (const invalid of [{ ...blocked, affected_destinations: [] }, { ...blocked, state: "available" }]) {
      f.client.get.mockResolvedValueOnce(invalid);
      await expect(f.operations.inspectReadiness!(query)).rejects.toThrow();
    }
    expect(f.client.get.mock.calls.slice(1).every(([path]) => path.includes("/availability?"))).toBe(true);
    f.client.post.mockResolvedValue({ profile_id: ID, revision: REV, authorized: true, duplicate: false });
    await expect(f.operations.authorize({ ...query, reviewId: consent.reviewId })).resolves.toMatchObject({ authorized: true });
    expect(f.client.post).toHaveBeenCalledOnce();
  });
  test("preserves workspace Agent identities in saved choices and reviews", () => {
    const family = "agent.run.composition_preset.sequential_trusted_host.v5";
    const saved = { ...profile(), candidates: [{ ...candidate(), family }], fallback_alias: candidate().alias };
    expect(parseRoutingProfile(saved).candidates[0]?.family).toBe(family);
    const inspected = review();
    expect(parseRoutingReview({ ...inspected, profile: saved,
      destinations: inspected.destinations.map(item => ({ ...item, family })) }).destinations[0]?.family).toBe(family);
    for (const family of ["agent.run.composition_preset.sequential_trusted_host.v4", "profile.routing.preset.v1"]) {
      expect(() => parseRoutingProfile({ ...saved, candidates: [{ ...candidate(), family }] })).toThrow();
    }
  });
  test.each([
    ["routing_profile_router_changed", "router_changed"],
    ["routing_profile_revision_changed", "profile_changed"],
  ])("projects only the closed review recovery code %s", async (code, reason) => {
    const f = fixture();
    f.client.get.mockRejectedValue(new ApiClientError("private diagnostic", "http", 409, code));
    await expect(f.operations.review({ profileId: ID, expectedRevision: REV })).rejects.toMatchObject({ name: "RoutingProfileReviewError", reason });
    expect(f.client.get.mock.calls[0]?.[1].errorDetails).toEqual({ 409: ["routing_profile_router_changed", "routing_profile_revision_changed"] });
    expect(f.client.post).not.toHaveBeenCalled(); expect(f.client.put).not.toHaveBeenCalled();
  });
  test.each([
    new ApiClientError("unknown", "http", 409),
    new ApiClientError("unknown", "http", 409, "private_new_reason"),
    new ApiClientError("unavailable", "http", 503, "routing_profile_router_changed"),
    new ApiClientError("network", "network"),
  ])("does not infer an editable binding from an unrecognized error", async error => {
    const f = fixture(); f.client.get.mockRejectedValue(error);
    await expect(f.operations.review({ profileId: ID, expectedRevision: REV })).rejects.toBe(error);
    expect(error).not.toBeInstanceOf(RoutingProfileReviewError);
  });
  test("reads exact ordered configuration without granting or running it", async () => {
    const f = fixture();
    f.client.get.mockResolvedValueOnce({ profiles: [profile()], limit: 50, returned_count: 1, next_after_profile_id: null }).mockResolvedValueOnce(profile()).mockResolvedValueOnce(review());
    expect((await f.operations.listProfiles()).profiles[0]?.profileId).toBe(ID);
    expect((await f.operations.inspectProfile({ profileId: ID })).routerRuntimeArtifactRevision).toBe("opaque revision / 1");
    const result = await f.operations.review({ profileId: ID, expectedRevision: REV });
    expect(result.destinations[0]?.state).toBe("current");
    expect(result.requirements[0]?.grantStatus).toBe("missing");
    expect(f.client.get.mock.calls.map(call => call[0])).toEqual([`${ROOT}?limit=50`, `${ROOT}/${ID}`, `${ROOT}/${ID}/review?expected_revision=${REV}`]);
    for (const call of f.client.get.mock.calls) expect(call[1].headers).toEqual({ "Branespace-Presenter-Session-Id": meta.presenterSessionId, Origin: meta.shellOrigin });
    expect(f.client.post).not.toHaveBeenCalled(); expect(f.client.put).not.toHaveBeenCalled(); expect(f.client.delete).not.toHaveBeenCalled();
  });
  test("rejects unknown fields, recursive targets, duplicate aliases, invalid scalar and byte bounds", () => {
    for (const invalid of [
      { ...profile(), secret: "not admitted" },
      { ...profile(), candidates: [{ ...candidate(), family: "profile.routing.preset.v1" }] },
      { ...profile(), candidates: [candidate(), candidate()] },
      { ...profile(), fallback_alias: "missing" },
      { ...profile(), candidates: [{ ...candidate(), alias: "🖨".repeat(17) }] },
      { ...profile(), candidates: [{ ...candidate(), description: "d".repeat(4_097) }] },
      { ...profile(), display_name: "\ud800" },
      { ...profile(), router_manifest_digest: "not-a-digest" },
      { ...profile(), status: "deleted" },
    ]) expect(() => parseRoutingProfile(invalid)).toThrow();
    expect(parseRoutingProfile({ ...profile(), candidates: [{ ...candidate(), alias: "a".repeat(64), description: "d".repeat(4_096) }], display_name: "x".repeat(128) }).candidates[0]?.description).toHaveLength(4_096);
  });
  test("requires a current retained review and authorizes it once with presenter headers", async () => {
    const f = fixture();
    f.client.get.mockResolvedValue(review());
    const input = { profileId: ID, expectedRevision: REV, reviewId: "review-fixture" };
    await expect(f.operations.authorize(input)).rejects.toMatchObject({ state: "refused" });
    expect(f.client.post).not.toHaveBeenCalled();
    await f.operations.review(input);
    f.client.post.mockResolvedValue({ profile_id: ID, revision: REV, authorized: true, duplicate: false });
    expect((await f.operations.authorize(input)).authorized).toBe(true);
    expect(f.client.post).toHaveBeenCalledWith(`${ROOT}/${ID}/authorize`, expect.objectContaining({ headers: { "Branespace-Presenter-Session-Id": meta.presenterSessionId, Origin: meta.shellOrigin }, body: { review_id: input.reviewId, expected_revision: REV, idempotency_key: expect.any(String) } }));
    await expect(f.operations.authorize(input)).rejects.toMatchObject({ state: "refused" });
    expect(f.client.post).toHaveBeenCalledTimes(1);
  });
  test.each(["expired", "changed authority", "unknown outcome"])("does not replay a %s review", async scenario => {
    vi.useFakeTimers();
    const f = fixture(); f.client.get.mockResolvedValue(review());
    const input = { profileId: ID, expectedRevision: REV, reviewId: "review-fixture" };
    await f.operations.review(input);
    if (scenario === "expired") vi.advanceTimersByTime(60_000);
    if (scenario === "changed authority") f.replaceParent();
    if (scenario === "unknown outcome") f.client.post.mockRejectedValue(new ApiClientError("Lost", "network"));
    await expect(f.operations.authorize(input)).rejects.toBeInstanceOf(RoutingProfileMutationError);
    await expect(f.operations.authorize(input)).rejects.toMatchObject({ state: "refused" });
    expect(f.client.post).toHaveBeenCalledTimes(scenario === "unknown outcome" ? 1 : 0);
  });
  test("validates review coordinates and choices independently of authority", () => {
    expect(() => parseRoutingReview({ ...review(), destinations: [{ ...review().destinations[0], preset_revision: `rev_${"f".repeat(32)}` }] })).toThrow();
    expect(() => parseRoutingReview({ ...review(), requirements: [] })).toThrow();
    const router = profile();
    const choices = { compaction_providers: [], routers: [{ router_provider_id: router.router_provider_id, router_plugin_id: router.router_plugin_id, display_name: router.display_name, router_manifest_digest: router.router_manifest_digest, router_runtime_artifact_revision: router.router_runtime_artifact_revision, router_settings_revision: null, classifier: null }], destinations: [{ family: candidate().family, preset_id: TARGET, preset_revision: REV, display_name: "Answer", model_id: "model" }] };
    expect(parseRoutingChoices(choices).routers[0]?.classifier).toBeNull();
    expect(parseRoutingChoices({ ...choices, destinations: [{ ...choices.destinations[0], display_name: "🖨".repeat(255) }] }).destinations[0]?.displayName).toBe("🖨".repeat(255));
    expect(() => parseRoutingChoices({ ...choices, destinations: [...choices.destinations, ...choices.destinations] })).toThrow();
  });
  test("writes the exact finite selection without implicit grants or retry", async () => {
    const f = fixture(), parsed = parseRoutingProfile(profile());
    const input = { displayName: parsed.displayName, routerProviderId: parsed.routerProviderId, candidates: parsed.candidates, fallbackAlias: parsed.fallbackAlias };
    f.client.post.mockResolvedValue({ profile: profile(), changed: true });
    await f.operations.createProfile(input);
    expect(f.client.post.mock.calls[0]?.[1].body).toEqual({ display_name: input.displayName, router_provider_id: input.routerProviderId, candidates: [candidate()], fallback_alias: null, compaction_provider_id: null, compaction_provider_plugin_id: null, context_strategy: "compact", recent_context_tokens: 20000, preparation_timeout_seconds: 300, idempotency_key: expect.any(String) });
    expect(f.client.post.mock.calls[0]?.[1].headers).toEqual({ "Branespace-Presenter-Session-Id": meta.presenterSessionId, Origin: meta.shellOrigin });
    f.client.put.mockRejectedValue(new ApiClientError("Lost", "network"));
    await expect(f.operations.replaceProfile({ ...input, profileId: ID, expectedRevision: REV })).rejects.toMatchObject({ state: "outcome_unknown" });
    expect(f.client.put).toHaveBeenCalledTimes(1);
    f.client.delete.mockResolvedValue({ profile: { ...profile(), status: "deleted", updated_at: "2026-10-01T11:00:00Z", deleted_at: "2026-10-01T11:00:00Z" }, changed: true });
    await f.operations.deleteProfile({ profileId: ID, expectedRevision: REV });
    expect(f.client.delete.mock.calls[0]?.[1].body).toEqual({ expected_revision: REV, idempotency_key: expect.any(String) });
  });
});
