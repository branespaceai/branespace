import type { UpdateSetupItem, UpdateSetupOperations, UpdateSetupOwnerKind, UpdateSetupSnapshot, UpdateSetupState, UpdateSetupTarget, UpdateSetupContext, UpdatePermissionReview, UpdatePermissionEntry } from "../../../contracts/plugins/updateSetup";
import { UpdatePermissionAuthorizationError } from "../../../contracts/plugins/updateSetup";
import { ApiClientError } from "../../transport/apiClient";
import type { WebShellPresenterSessionMetadata } from "../../../contracts/governance/authority/shellAuthority";
import type { TrustedRouteClient } from "../../transport/trustedRouteClient";

const kinds: readonly UpdateSetupOwnerKind[] = ["plugin_settings", "connection", "basic_profile", "agent_profile", "routing_profile", "semantic_indexing", "conversation_relevance"];
const states: readonly UpdateSetupState[] = ["ready", "settings_review", "connection_review", "profile_review", "permissions", "unavailable"];
function object(value: unknown, keys: readonly string[]): Record<string, unknown> {
  if (!value || typeof value !== "object" || Array.isArray(value)) throw new TypeError("Invalid update setup response.");
  const result = value as Record<string, unknown>;
  if (Object.keys(result).length !== keys.length || keys.some(key => !Object.hasOwn(result, key))) throw new TypeError("Invalid update setup fields.");
  return result;
}
function text(value: unknown, limit = 255): string {
  if (typeof value !== "string" || value.length < 1 || value.length > limit || value.trim() !== value) throw new TypeError("Invalid update setup text.");
  return value;
}
function array(value: unknown): unknown[] { if (!Array.isArray(value)) throw new TypeError("Invalid update setup list."); return value; }
function nullable(value: unknown): string | null { return value === null ? null : text(value); }
function member<T extends string>(value: unknown, choices: readonly T[]): T { if (!choices.includes(value as T)) throw new TypeError("Invalid update setup state."); return value as T; }
export function parseUpdateSetup(value: unknown): UpdateSetupSnapshot {
  const result = object(value, ["complete", "checked_owner_count", "items"]);
  const items = array(result.items).map((entry): UpdateSetupItem => {
    const row = object(entry, ["owner_kind", "owner_id", "display_name", "state", "reason_codes", "dependency_plugin_ids", "target"]);
    const kind = member(row.owner_kind, kinds), state = member(row.state, states);
    const navigation = parseTarget(row.target);
    const id = text(row.owner_id);
    if (kind !== navigation.kind || (kind === "plugin_settings" && navigation.pluginId !== id)
      || (kind === "connection" && (navigation.connectionId !== id || navigation.connectionTypeId === null))
      || (kind !== "connection" && (navigation.connectionId !== null || navigation.connectionTypeId !== null || state === "connection_review"))
      || (["basic_profile", "agent_profile", "routing_profile"].includes(kind) && (navigation.profileId !== id || navigation.profileRevision === null || navigation.family === null))
      || (["semantic_indexing", "conversation_relevance"].includes(kind) && navigation.sourcePluginId !== id
        && !(kind === "semantic_indexing" && id === "semantic_indexing" && state === "unavailable" && navigation.sourcePluginId === null))) throw new TypeError("Invalid update setup target.");
    return { ownerKind: kind, ownerId: id, displayName: text(row.display_name), state,
      reasonCodes: array(row.reason_codes).map(value => text(value)), dependencyPluginIds: array(row.dependency_plugin_ids).map(value => text(value)), target: navigation };
  });
  if (typeof result.complete !== "boolean" || result.checked_owner_count !== items.length
    || result.complete !== items.every(item => item.state === "ready")
    || new Set(items.map(item => `${item.ownerKind}:${item.ownerId}`)).size !== items.length) throw new TypeError("Invalid update setup summary.");
  return { complete: result.complete, checkedOwnerCount: items.length, items };
}
function parseTarget(value: unknown): UpdateSetupTarget {
  const target = object(value, ["kind", "plugin_id", "connection_id", "connection_type_id", "profile_id", "profile_revision", "family", "source_plugin_id", "focus_session_id", "focus_turn_id"]);
  return {
    kind: member(target.kind, kinds), pluginId: nullable(target.plugin_id), profileId: nullable(target.profile_id),
    connectionId: nullable(target.connection_id), connectionTypeId: nullable(target.connection_type_id),
    profileRevision: nullable(target.profile_revision), family: nullable(target.family), sourcePluginId: nullable(target.source_plugin_id),
    focusSessionId: nullable(target.focus_session_id), focusTurnId: nullable(target.focus_turn_id),
  };
}
export function parseUpdatePermissionReview(value: unknown): UpdatePermissionReview {
  const hasReadiness = value !== null && typeof value === "object" && Object.hasOwn(value, "setup_complete");
  const result = object(value, ["review_id", "expires_in_seconds", "entries", ...(hasReadiness ? ["setup_complete"] : [])]);
  if (hasReadiness && typeof result.setup_complete !== "boolean") throw new TypeError("Invalid update setup readiness.");
  if (!Number.isSafeInteger(result.expires_in_seconds) || (result.expires_in_seconds as number) <= 0) throw new TypeError("Invalid permission review lifetime.");
  const entries = array(result.entries).map((value): UpdatePermissionEntry => {
    const hasDestinations = value !== null && typeof value === "object" && Object.hasOwn(value, "routing_destinations");
    const entry = object(value, ["owner_key", "owner_kind", "display_name", "state", "reason_code", "target", "requirements",
      ...(hasDestinations ? ["routing_destinations"] : [])]);
    const target = parseTarget(entry.target), kind = member(entry.owner_kind, kinds);
    const routingDestinations = hasDestinations ? array(entry.routing_destinations).map(value => {
      const row = object(value, ["family", "profile_id", "profile_revision"]);
      return { family: text(row.family), profileId: text(row.profile_id), profileRevision: text(row.profile_revision) };
    }) : [];
    if (routingDestinations.length && kind !== "routing_profile") throw new TypeError("Invalid routing destinations.");
    if (target.kind !== kind) throw new TypeError("Invalid permission review target.");
    const requirements = array(entry.requirements).map(value => {
      const row = object(value, ["key", "label", "capability_name", "caller_plugin_id", "recipient", "data_egress_class", "risk_class", "effect_class", "disclosures", "authority_scope_digest", "grant_status"]);
      return { key: text(row.key), label: text(row.label, 4096), capabilityName: text(row.capability_name), callerPluginId: text(row.caller_plugin_id),
        recipient: text(row.recipient, 4096), dataEgressClass: nullable(row.data_egress_class), authorityScopeDigest: text(row.authority_scope_digest),
        riskClass: text(row.risk_class), effectClass: nullable(row.effect_class), disclosures: array(row.disclosures).map(value => text(value, 16_384)),
        grantStatus: member(row.grant_status, ["missing", "active", "revoked"] as const) };
    });
    const state = member(entry.state, ["eligible", "ready", "needs_attention"] as const);
    if (new Set(requirements.map(row => row.key)).size !== requirements.length
      || (state === "eligible" && !requirements.some(row => row.grantStatus !== "active"))
      || (state === "ready" && requirements.some(row => row.grantStatus !== "active"))) throw new TypeError("Invalid permission review requirements.");
    return { ownerKey: text(entry.owner_key, 1024), ownerKind: kind, displayName: text(entry.display_name), state,
      reasonCode: nullable(entry.reason_code), target, requirements, ...(routingDestinations.length ? { routingDestinations } : {}) };
  });
  if (new Set(entries.map(row => row.ownerKey)).size !== entries.length) throw new TypeError("Duplicate permission review owner.");
  return { reviewId: text(result.review_id), expiresInSeconds: result.expires_in_seconds as number, entries,
    ...(hasReadiness ? { setupComplete: result.setup_complete as boolean } : {}) };
}
function contextBody(options: UpdateSetupContext) {
  if ((options.computerAllowance === undefined) !== (options.delegationLifetimeSeconds === undefined)) throw new TypeError("Exact run controls are required together.");
  if (options.computerAllowance !== undefined && (!Number.isSafeInteger(options.computerAllowance) || options.computerAllowance < 0
    || !Number.isSafeInteger(options.delegationLifetimeSeconds) || options.delegationLifetimeSeconds! < 1)) throw new TypeError("Invalid run controls.");
  return {
    updated_plugin_ids: options.updatedPluginIds?.map(value => text(value)) ?? [],
    ...(options.affectedProfileIds?.length ? { affected_profile_ids: options.affectedProfileIds.map(id => text(id)) } : {}),
    computer_allowance: options.computerAllowance ?? null,
    delegation_lifetime_seconds: options.delegationLifetimeSeconds ?? null,
    focus_session_id: options.focus ? text(options.focus.sessionId) : null,
    focus_turn_id: options.focus?.turnId ? text(options.focus.turnId) : null,
  };
}
export function createUpdateSetupOperations(client: TrustedRouteClient, current: () => WebShellPresenterSessionMetadata): UpdateSetupOperations {
  const headers = (parent: WebShellPresenterSessionMetadata) => ({ "Branespace-Presenter-Session-Id": parent.presenterSessionId });
  const assertCurrent = (parent: WebShellPresenterSessionMetadata) => {
    const latest = current();
    if (latest.presenterSessionId !== parent.presenterSessionId || latest.authorityScope !== parent.authorityScope
      || latest.shellOrigin !== parent.shellOrigin) throw new TypeError("Update setup presenter changed.");
  };
  return {
    async inspectUpdateSetup(options = {}) {
      const parent = current(), query = new URLSearchParams(), body = contextBody(options);
      for (const id of body.updated_plugin_ids ?? []) query.append("updated_plugin_id", id);
      for (const id of body.affected_profile_ids ?? []) query.append("affected_profile_id", id);
      if (body.computer_allowance !== null) {
        query.set("computer_allowance", String(body.computer_allowance)); query.set("delegation_lifetime_seconds", String(body.delegation_lifetime_seconds));
      }
      if (body.focus_session_id !== null) query.set("focus_session_id", body.focus_session_id);
      if (body.focus_turn_id !== null) query.set("focus_turn_id", body.focus_turn_id);
      const result = await client.get(`/api/v1/update-setup${query.size ? `?${query}` : ""}`, {
        signal: options.signal, headers: headers(parent), maxResponseBytes: 4_194_304,
      });
      assertCurrent(parent);
      return parseUpdateSetup(result);
    },
    permissions: {
      async review(options) {
        const parent = current();
        const result = await client.post("/api/v1/update-setup/permissions/review", {
          body: contextBody(options), signal: options.signal,
          headers: { ...headers(parent), Accept: "application/json; profile=routing-updates", Prefer: "include-setup-readiness" }, maxResponseBytes: 4_194_304,
        });
        assertCurrent(parent);
        return parseUpdatePermissionReview(result);
      },
      async authorize(options) {
        const parent = current();
        const body = { review_id: text(options.reviewId), owner_key: text(options.ownerKey, 1024), idempotency_key: text(options.idempotencyKey),
          ...(options.renewedDestinations?.length ? { renewed_destinations: options.renewedDestinations.map(row => ({
            profile_id: text(row.profileId), previous_revision: text(row.previousRevision), revision: text(row.revision),
          })) } : {}) };
        try {
          const result = object(await client.post("/api/v1/update-setup/permissions/authorize", {
            body, signal: options.signal, headers: headers(parent), maxResponseBytes: 4_194_304,
          }), ["owner_key", "state"]);
          assertCurrent(parent);
          if (result.owner_key !== options.ownerKey) throw new TypeError("Permission result owner changed.");
          return { ownerKey: text(result.owner_key, 1024), state: member(result.state, ["authorized", "already_active"] as const) };
        } catch (error) {
          throw new UpdatePermissionAuthorizationError(error instanceof ApiClientError && error.status === 409 ? "rejected" : "unknown");
        }
      },
    },
  };
}
