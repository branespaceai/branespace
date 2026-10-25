import { ROUTING_PROFILE_FAMILY, type RoutingCandidate, type RoutingChoices, type RoutingClassifier, type RoutingProfile, type RoutingProfileAuthorization, type RoutingProfileMutation, type RoutingProfilePage, type RoutingProfileReview } from "../../contracts/routing/routingProfiles";
import { array, boolean, digest, displayText, family, identity, integer, nullable, oneOf, profileId, profileText, record, revision, text, timestamp } from "./routingValidation";

export function parseRoutingCandidate(value: unknown): RoutingCandidate {
  const item = record(value, ["alias", "family", "preset_id", "preset_revision", "description"]);
  return { alias: profileText(item.alias, 64), family: family(item.family), presetId: profileId(item.preset_id), presetRevision: revision(item.preset_revision), description: profileText(item.description, 4_096, true) };
}
export function parseRoutingProfile(value: unknown): RoutingProfile {
  const item = record(value, ["family", "profile_id", "revision", "status", "display_name", "router_provider_id", "router_plugin_id", "router_manifest_digest", "router_runtime_artifact_revision", "router_settings_revision", "compaction_provider_id", "compaction_provider_plugin_id", "context_strategy", "recent_context_tokens", "preparation_timeout_seconds", "candidates", "fallback_alias", "created_at", "updated_at", "deleted_at"]);
  if (item.family !== ROUTING_PROFILE_FAMILY) throw new TypeError("Routing profile family is invalid.");
  const candidates = array(item.candidates, 1, 32).map(parseRoutingCandidate);
  const fallbackAlias = nullable(item.fallback_alias, value => text(value, 64));
  if (new Set(candidates.map(candidate => candidate.alias)).size !== candidates.length || new Set(candidates.map(candidate => `${candidate.family}:${candidate.presetId}`)).size !== candidates.length || (fallbackAlias !== null && !candidates.some(candidate => candidate.alias === fallbackAlias))) throw new TypeError("Routing candidate aliases are invalid.");
  const status = oneOf(item.status, ["active", "deleted"]);
  const deletedAt = nullable(item.deleted_at, timestamp);
  const createdAt = timestamp(item.created_at), updatedAt = timestamp(item.updated_at);
  if ((status === "deleted") !== (deletedAt !== null) || updatedAt < createdAt || (deletedAt !== null && deletedAt !== updatedAt)) throw new TypeError("Routing profile lifecycle is invalid.");
  return {
    family: ROUTING_PROFILE_FAMILY, profileId: profileId(item.profile_id), revision: revision(item.revision), status,
    displayName: profileText(item.display_name, 128), routerProviderId: identity(item.router_provider_id), routerPluginId: identity(item.router_plugin_id),
    routerManifestDigest: digest(item.router_manifest_digest), routerRuntimeArtifactRevision: profileText(item.router_runtime_artifact_revision, 255), routerSettingsRevision: nullable(item.router_settings_revision, value => profileText(value, 255)),
    compactionProviderId: nullable(item.compaction_provider_id, identity),
    compactionProviderPluginId: nullable(item.compaction_provider_plugin_id, identity),
    contextStrategy: oneOf(item.context_strategy, ["compact", "recent"]),
    recentContextTokens: integer(item.recent_context_tokens, 1),
    preparationTimeoutSeconds: integer(item.preparation_timeout_seconds, 1, 3600),
    candidates, fallbackAlias, createdAt, updatedAt, deletedAt,
  };
}
export function parseRoutingProfilePage(value: unknown): RoutingProfilePage {
  const item = record(value, ["profiles", "limit", "returned_count", "next_after_profile_id"]);
  const profiles = array(item.profiles).map(parseRoutingProfile);
  const limit = integer(item.limit, 1, 100);
  const returnedCount = integer(item.returned_count, 0, limit);
  const nextAfterProfileId = nullable(item.next_after_profile_id, profileId);
  if (returnedCount !== profiles.length || new Set(profiles.map(profile => profile.profileId)).size !== profiles.length || profiles.some((profile, index) => index > 0 && profile.profileId <= profiles[index - 1]!.profileId) || (nextAfterProfileId !== null && (profiles.length !== limit || nextAfterProfileId !== profiles.at(-1)?.profileId))) throw new TypeError("Routing profile page is inconsistent.");
  return { profiles, limit, returnedCount, nextAfterProfileId };
}
export function parseRoutingProfileMutation(value: unknown): RoutingProfileMutation {
  const item = record(value, ["profile", "changed"]);
  return { profile: parseRoutingProfile(item.profile), changed: boolean(item.changed) };
}

export function parseRoutingChoices(value: unknown): RoutingChoices {
  const item = record(value, ["routers", "destinations", "compaction_providers"]);
  const routers = array(item.routers, 0, 2_048).map(value => {
    const router = record(value, ["router_provider_id", "router_plugin_id", "display_name", "router_manifest_digest", "router_runtime_artifact_revision", "router_settings_revision", "classifier"]);
    return { routerProviderId: identity(router.router_provider_id), routerPluginId: identity(router.router_plugin_id), displayName: displayText(router.display_name, 255), routerManifestDigest: digest(router.router_manifest_digest), routerRuntimeArtifactRevision: text(router.router_runtime_artifact_revision, 255), routerSettingsRevision: nullable(router.router_settings_revision, value => text(value, 255)), classifier: nullable(router.classifier, parseClassifier) };
  });
  const destinations = array(item.destinations, 0, 2_048).map(value => {
    const target = record(value, ["family", "preset_id", "preset_revision", "display_name", "model_id"]);
    return { family: family(target.family), presetId: profileId(target.preset_id), presetRevision: revision(target.preset_revision), displayName: displayText(target.display_name, 255), modelId: displayText(target.model_id, 255) };
  });
  if (new Set(routers.map(router => router.routerProviderId)).size !== routers.length || new Set(destinations.map(target => target.presetId)).size !== destinations.length) throw new TypeError("Routing choices repeat an identity.");
  const compactionProviders = array(item.compaction_providers, 0, 2_048).map(value => {
    const provider = record(value, ["provider_id", "provider_plugin_id"]);
    return { providerId: identity(provider.provider_id), providerPluginId: identity(provider.provider_plugin_id) };
  });
  return { routers, destinations, compactionProviders };
}
function parseClassifier(value: unknown): RoutingClassifier {
  const item = record(value, ["provider_id", "provider_plugin_id", "model_id", "data_egress_class"]);
  return { providerId: identity(item.provider_id), providerPluginId: identity(item.provider_plugin_id), modelId: displayText(item.model_id, 255), dataEgressClass: identity(item.data_egress_class) };
}
export function parseRoutingReview(value: unknown): RoutingProfileReview {
  const item = record(value, ["profile", "review_id", "expires_in_seconds", "requirements", "destinations"]);
  const profile = parseRoutingProfile(item.profile);
  const requirements = array(item.requirements, 1, 68).map(value => {
    const requirement = record(value, ["profile_id", "profile_display_name", "role", "caller_plugin_id", "capability_name", "risk_class", "authority_scope_schema_id", "authority_scope_digest", "grant_status", "grant_revision", "destination", "data_egress_class"]);
    return { profileId: profileId(requirement.profile_id), profileDisplayName: displayText(requirement.profile_display_name, 255), role: oneOf(requirement.role, ["routing_disclosure", "classifier_model", "context_compaction", "compaction_summary"]), callerPluginId: identity(requirement.caller_plugin_id), capabilityName: identity(requirement.capability_name), riskClass: oneOf(requirement.risk_class, ["high"]), authorityScopeSchemaId: identity(requirement.authority_scope_schema_id), authorityScopeDigest: digest(requirement.authority_scope_digest), grantStatus: oneOf(requirement.grant_status, ["missing", "active", "revoked"]), grantRevision: nullable(requirement.grant_revision, value => integer(value, 1)), destination: displayText(requirement.destination, 512), dataEgressClass: identity(requirement.data_egress_class) };
  });
  if (requirements.filter(item => item.role === "routing_disclosure").length !== 1 || requirements.filter(item => item.role === "classifier_model").length > 1) throw new TypeError("Routing authority roles are inconsistent.");
  const destinations = array(item.destinations, 1, 32).map(value => {
    const target = record(value, ["alias", "family", "preset_id", "preset_revision", "display_name", "state", "reason", "permission_review_path"]);
    return { alias: text(target.alias, 64), family: family(target.family), presetId: profileId(target.preset_id), presetRevision: revision(target.preset_revision), displayName: displayText(target.display_name, 255), state: oneOf(target.state, ["current", "unavailable"]), reason: nullable(target.reason, value => displayText(value, 255)), permissionReviewPath: displayText(target.permission_review_path, 255) };
  });
  if (destinations.length !== profile.candidates.length || destinations.some((target, index) => {
    const candidate = profile.candidates[index]!;
    return target.alias !== candidate.alias || target.family !== candidate.family || target.presetId !== candidate.presetId || target.presetRevision !== candidate.presetRevision;
  })) throw new TypeError("Routing review destinations do not match the saved profile.");
  return { profile, reviewId: text(item.review_id, 255), expiresInSeconds: integer(item.expires_in_seconds, 1, 60), requirements, destinations };
}
export function parseRoutingAuthorization(value: unknown): RoutingProfileAuthorization {
  const item = record(value, ["profile_id", "revision", "authorized", "duplicate"]);
  if (item.authorized !== true) throw new TypeError("Routing authorization is incomplete.");
  return { profileId: profileId(item.profile_id), revision: revision(item.revision), authorized: true, duplicate: boolean(item.duplicate) };
}
