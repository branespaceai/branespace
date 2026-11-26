import { RoutingProfileMutationError, RoutingProfileReviewError, type RoutingProfileAvailability, type RoutingProfileOperations, type RoutingProfileReadiness, type RoutingProfileWrite } from "../../contracts/routing/routingProfiles";
import type { WebShellPresenterSessionMetadata } from "../../contracts/governance/authority/shellAuthority";
import { ApiClientError } from "../transport/apiClient";
import type { TrustedRouteClient } from "../transport/trustedRouteClient";
import { parseRoutingAuthorization, parseRoutingCandidate, parseRoutingChoices, parseRoutingProfile, parseRoutingProfileMutation, parseRoutingProfilePage, parseRoutingReview } from "./routingProfileProjections";
import { array, displayText, identity, integer, nullable, oneOf, profileId, profileText, record, revision, text } from "./routingValidation";

const ROOT = "/api/v1/routing-profiles";
const MAX_RESPONSE_BYTES = 2_097_152;
type Request = { readonly signal?: AbortSignal };
type LastRoutingCheck = { revision: string; parentId: string; state?: RoutingProfileAvailability };
/** Retains exact prepared reviews; saving or inspecting never grants authority. */
export function createRoutingProfileOperations(client: TrustedRouteClient, current?: () => WebShellPresenterSessionMetadata): RoutingProfileOperations {
  const reviews = new Map<string, { profileId: string; revision: string; parentId: string; expiresAt: number }>();
  // Older nodes can report availability through an explicit review. Retain only
  // its display state, independently of the receipt used to authorize a change.
  const lastChecks = new Map<string, LastRoutingCheck>();
  function parent() { if (!current) throw new TypeError("Routing presenter authority is unavailable."); return current(); }
  function headers() { const authority = parent(); return { "Branespace-Presenter-Session-Id": authority.presenterSessionId, Origin: authority.shellOrigin }; }
  async function command<T>(method: "post" | "put" | "delete", options: Request, prepare: () => { path: string; body: unknown; headers?: Record<string, string> }, parse: (value: unknown) => T): Promise<T> {
    let request: ReturnType<typeof prepare>;
    let presenterId: string;
    try { if (options.signal?.aborted) throw new TypeError("Stopped"); presenterId = parent().presenterSessionId; request = prepare(); }
    catch { throw new RoutingProfileMutationError("refused"); }
    try {
      const value = await client[method](request.path, { body: request.body, headers: request.headers ?? headers(), signal: options.signal, maxResponseBytes: MAX_RESPONSE_BYTES });
      if (parent().presenterSessionId !== presenterId) throw new TypeError("Routing presenter authority changed.");
      return parse(value);
    }
    catch (error) {
      if (error instanceof ApiClientError && error.kind === "http") {
        if (error.status === 409) throw new RoutingProfileMutationError("conflict");
        if ([400, 401, 403, 404, 413, 422].includes(error.status ?? 0)) throw new RoutingProfileMutationError("refused");
      }
      throw new RoutingProfileMutationError("outcome_unknown");
    }
  }
  function save(options: RoutingProfileWrite, existing?: { profileId: string; expectedRevision: string }) {
    let body: ReturnType<typeof writeBody>;
    return command(existing ? "put" : "post", options, () => {
      body = writeBody(options);
      if (existing) lastChecks.delete(existing.profileId);
      return { path: existing ? `${ROOT}/${profileId(existing.profileId)}` : ROOT, body: { ...body, ...(existing ? { expected_revision: revision(existing.expectedRevision) } : {}), idempotency_key: crypto.randomUUID() } };
    }, value => {
      const result = parseRoutingProfileMutation(value), saved = result.profile;
      if (saved.status !== "active" || (existing && saved.profileId !== existing.profileId) || saved.displayName !== body.display_name || saved.routerProviderId !== body.router_provider_id || saved.fallbackAlias !== body.fallback_alias || saved.compactionProviderId !== body.compaction_provider_id || saved.compactionProviderPluginId !== body.compaction_provider_plugin_id || saved.contextStrategy !== body.context_strategy || saved.recentContextTokens !== body.recent_context_tokens || saved.preparationTimeoutSeconds !== body.preparation_timeout_seconds || JSON.stringify(saved.candidates) !== JSON.stringify(body.candidates.map(parseRoutingCandidate))) throw new TypeError("Saved routing profile differs from the request.");
      return result;
    });
  }
  async function inspectReadiness(options: Request & { profileId: string; expectedRevision: string }): Promise<RoutingProfileReadiness> {
    const id = profileId(options.profileId), expected = revision(options.expectedRevision), presenter = parent().presenterSessionId;
    const previous = lastChecks.get(id);
    let value: unknown;
    try {
      value = await client.get(`${ROOT}/${id}/availability?${new URLSearchParams({ expected_revision: expected })}`, {
        headers: headers(), signal: options.signal, maxResponseBytes: 65_536, errorDetails: { 404: ["Not Found"] },
      });
    } catch (error) {
      if (options.signal?.aborted || parent().presenterSessionId !== presenter) throw error;
      if (error instanceof ApiClientError && error.kind === "http" && error.status === 404 && error.detailCode === "Not Found") {
        const last = lastChecks.get(id);
        return { state: last?.parentId === presenter && last.revision === expected && last.state ? last.state : "not_checked", affectedDestinations: [] };
      }
      if (lastChecks.get(id) === previous) lastChecks.delete(id);
      throw error;
    }
    const changed = value !== null && typeof value === "object" && "state" in value && value.state === "destination_tools_changed";
    const result = record(value, ["profile_id", "revision", "state", ...(changed ? ["affected_destinations", "repair_plugin_ids"] : [])]);
    if (options.signal?.aborted || parent().presenterSessionId !== presenter || result.profile_id !== id || result.revision !== expected)
      throw new TypeError("Router availability does not match the current request.");
    return { state: oneOf(result.state, ["available", "needs_permission", "configuration_changed", "destination_tools_changed", "unavailable"]),
      affectedDestinations: changed ? array(result.affected_destinations, 1, 32).map(name => displayText(name, 255)) : [],
      ...(changed ? { repairPluginIds: array(result.repair_plugin_ids, 1, 32).map(identity) } : {}) };
  }
  return Object.freeze({
    async listProfiles(options = {}) {
      const limit = integer(options.limit ?? 50, 1, 100);
      const query = new URLSearchParams({ limit: String(limit) });
      if (options.afterProfileId !== undefined) query.set("after_profile_id", profileId(options.afterProfileId));
      // A page may contain 32 descriptions of 4096 UTF-8 bytes per profile.
      const result = parseRoutingProfilePage(await client.get(`${ROOT}?${query}`, { signal: options.signal, headers: headers(), maxResponseBytes: 16_777_216 }));
      if (result.limit !== limit || (options.afterProfileId !== undefined && result.profiles.some(item => item.profileId <= options.afterProfileId!))) throw new TypeError("Routing profile page does not match the request.");
      return result;
    },
    async inspectProfile(options) {
      const id = profileId(options.profileId);
      const result = parseRoutingProfile(await client.get(`${ROOT}/${id}`, { signal: options.signal, headers: headers(), maxResponseBytes: MAX_RESPONSE_BYTES }));
      if (result.profileId !== id) throw new TypeError("Routing profile does not match the request.");
      return result;
    },
    inspectReadiness,
    async inspectAvailability(options) { return (await inspectReadiness(options)).state; },
    createProfile(options) { return save(options); },
    replaceProfile(options) { return save(options, options); },
    deleteProfile(options) {
      lastChecks.delete(options.profileId);
      return command("delete", options, () => ({ path: `${ROOT}/${profileId(options.profileId)}`, body: { expected_revision: revision(options.expectedRevision), idempotency_key: crypto.randomUUID() } }), value => {
        const result = parseRoutingProfileMutation(value);
        if (result.profile.profileId !== options.profileId || result.profile.status !== "deleted") throw new TypeError("Routing deletion differs from the request.");
        return result;
      });
    },
    async listChoices(options = {}) { return parseRoutingChoices(await client.get(`${ROOT}/choices`, { signal: options.signal, headers: headers(), maxResponseBytes: MAX_RESPONSE_BYTES })); },
    async review(options) {
      const id = profileId(options.profileId), expected = revision(options.expectedRevision), authority = parent();
      const check: LastRoutingCheck = { revision: expected, parentId: authority.presenterSessionId };
      lastChecks.delete(id);
      if (lastChecks.size >= 100) lastChecks.delete(lastChecks.keys().next().value!);
      lastChecks.set(id, check);
      let value: unknown;
      try {
        value = await client.get(`${ROOT}/${id}/review?${new URLSearchParams({ expected_revision: expected })}`, {
          signal: options.signal, headers: headers(), maxResponseBytes: MAX_RESPONSE_BYTES,
          errorDetails: { 409: ["routing_profile_router_changed", "routing_profile_revision_changed"] },
        });
      } catch (error) {
        if (error instanceof ApiClientError && error.kind === "http" && error.status === 409) {
          if (error.detailCode === "routing_profile_router_changed") {
            if (!options.signal?.aborted && parent().presenterSessionId === check.parentId) check.state = "configuration_changed";
            throw new RoutingProfileReviewError("router_changed");
          }
          if (error.detailCode === "routing_profile_revision_changed") throw new RoutingProfileReviewError("profile_changed");
        }
        throw error;
      }
      const result = parseRoutingReview(value);
      if (options.signal?.aborted || parent().presenterSessionId !== authority.presenterSessionId || result.profile.profileId !== id || result.profile.revision !== expected || result.profile.status !== "active") throw new TypeError("Routing review does not match the current request.");
      for (const [key, retained] of reviews) if (retained.expiresAt <= Date.now() || retained.profileId === id) reviews.delete(key);
      if (reviews.size >= 32) throw new TypeError("Too many routing reviews are retained.");
      reviews.set(result.reviewId, { profileId: id, revision: expected, parentId: authority.presenterSessionId, expiresAt: Date.now() + result.expiresInSeconds * 1_000 });
      check.state = result.destinations.some(item => item.state !== "current" && item.reason !== "routing_destination_tools_changed") ? "configuration_changed"
        : result.destinations.some(item => item.reason === "routing_destination_tools_changed") ? "destination_tools_changed"
        : result.requirements.every(item => item.grantStatus === "active") ? "available" : "needs_permission";
      return result;
    },
    authorize(options) {
      return command("post", options, () => {
        const reviewId = text(options.reviewId, 255), retained = reviews.get(reviewId), authority = parent();
        if (!retained || retained.profileId !== profileId(options.profileId) || retained.revision !== revision(options.expectedRevision) || retained.parentId !== authority.presenterSessionId || retained.expiresAt <= Date.now()) throw new TypeError("Routing review is unavailable.");
        lastChecks.clear();
        reviews.delete(reviewId);
        return { path: `${ROOT}/${retained.profileId}/authorize`, headers: headers(), body: { review_id: reviewId, expected_revision: retained.revision, idempotency_key: crypto.randomUUID() } };
      }, value => {
        const result = parseRoutingAuthorization(value);
        if (result.profileId !== options.profileId || result.revision !== options.expectedRevision) throw new TypeError("Routing authorization differs from the review.");
        return result;
      });
    },
  } satisfies RoutingProfileOperations);
}

function writeBody(options: RoutingProfileWrite) {
  const candidates = array(options.candidates, 1, 32).map(value => {
    const candidate = value as Record<string, unknown>;
    const wire = { alias: candidate.alias, family: candidate.family, preset_id: candidate.presetId, preset_revision: candidate.presetRevision, description: candidate.description };
    parseRoutingCandidate(wire);
    return wire;
  });
  const fallbackAlias = nullable(options.fallbackAlias, value => text(value, 64));
  if (new Set(candidates.map(item => item.alias)).size !== candidates.length || new Set(candidates.map(item => `${item.family}:${item.preset_id}`)).size !== candidates.length || (fallbackAlias !== null && !candidates.some(item => item.alias === fallbackAlias))) throw new TypeError("Routing candidate aliases are invalid.");
  return { compaction_provider_id: nullable(options.compactionProviderId ?? null, identity),
    compaction_provider_plugin_id: nullable(options.compactionProviderPluginId ?? null, identity),
    context_strategy: oneOf(options.contextStrategy ?? "compact", ["compact", "recent"]),
    recent_context_tokens: integer(options.recentContextTokens ?? 20_000, 1),
    preparation_timeout_seconds: integer(options.preparationTimeoutSeconds ?? 300, 1, 3600),
    display_name: profileText(options.displayName, 128), router_provider_id: identity(options.routerProviderId), candidates, fallback_alias: fallbackAlias };
}
