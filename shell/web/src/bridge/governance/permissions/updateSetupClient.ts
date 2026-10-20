import type { UpdateSetupItem, UpdateSetupOperations, UpdateSetupOwnerKind, UpdateSetupSnapshot, UpdateSetupState, UpdateSetupTarget } from "../../../contracts/plugins/updateSetup";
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
function text(value: unknown): string {
  if (typeof value !== "string" || value.length < 1 || value.length > 255 || value.trim() !== value) throw new TypeError("Invalid update setup text.");
  return value;
}
function array(value: unknown): unknown[] { if (!Array.isArray(value)) throw new TypeError("Invalid update setup list."); return value; }
function nullable(value: unknown): string | null { return value === null ? null : text(value); }
function member<T extends string>(value: unknown, choices: readonly T[]): T { if (!choices.includes(value as T)) throw new TypeError("Invalid update setup state."); return value as T; }
export function parseUpdateSetup(value: unknown): UpdateSetupSnapshot {
  const result = object(value, ["complete", "checked_owner_count", "items"]);
  const items = array(result.items).map((entry): UpdateSetupItem => {
    const row = object(entry, ["owner_kind", "owner_id", "display_name", "state", "reason_codes", "dependency_plugin_ids", "target"]);
    const target = object(row.target, ["kind", "plugin_id", "connection_id", "connection_type_id", "profile_id", "profile_revision", "family", "source_plugin_id", "focus_session_id", "focus_turn_id"]);
    const kind = member(row.owner_kind, kinds), state = member(row.state, states);
    const navigation: UpdateSetupTarget = {
      kind: member(target.kind, kinds), pluginId: nullable(target.plugin_id), profileId: nullable(target.profile_id),
      connectionId: nullable(target.connection_id), connectionTypeId: nullable(target.connection_type_id),
      profileRevision: nullable(target.profile_revision), family: nullable(target.family), sourcePluginId: nullable(target.source_plugin_id),
      focusSessionId: nullable(target.focus_session_id), focusTurnId: nullable(target.focus_turn_id),
    };
    const id = text(row.owner_id);
    if (kind !== navigation.kind || (kind === "plugin_settings" && navigation.pluginId !== id)
      || (kind === "connection" && (navigation.connectionId !== id || navigation.connectionTypeId === null))
      || (kind !== "connection" && (navigation.connectionId !== null || navigation.connectionTypeId !== null || state === "connection_review"))
      || (["basic_profile", "agent_profile", "routing_profile"].includes(kind) && (navigation.profileId !== id || navigation.profileRevision === null || navigation.family === null))
      || (["semantic_indexing", "conversation_relevance"].includes(kind) && navigation.sourcePluginId !== id
        && !(kind === "semantic_indexing" && id === "semantic_indexing" && state === "unavailable" && navigation.sourcePluginId === null))) throw new TypeError("Invalid update setup target.");
    return { ownerKind: kind, ownerId: id, displayName: text(row.display_name), state,
      reasonCodes: array(row.reason_codes).map(text), dependencyPluginIds: array(row.dependency_plugin_ids).map(text), target: navigation };
  });
  if (typeof result.complete !== "boolean" || result.checked_owner_count !== items.length
    || result.complete !== items.every(item => item.state === "ready")
    || new Set(items.map(item => `${item.ownerKind}:${item.ownerId}`)).size !== items.length) throw new TypeError("Invalid update setup summary.");
  return { complete: result.complete, checkedOwnerCount: items.length, items };
}
export function createUpdateSetupOperations(client: TrustedRouteClient, current: () => WebShellPresenterSessionMetadata): UpdateSetupOperations {
  return { async inspectUpdateSetup(options = {}) {
    const parent = current(), query = new URLSearchParams();
    for (const id of options.updatedPluginIds ?? []) query.append("updated_plugin_id", text(id));
    if ((options.computerAllowance === undefined) !== (options.delegationLifetimeSeconds === undefined)) throw new TypeError("Exact run controls are required together.");
    if (options.computerAllowance !== undefined) {
      if (!Number.isSafeInteger(options.computerAllowance) || options.computerAllowance < 0 || !Number.isSafeInteger(options.delegationLifetimeSeconds) || options.delegationLifetimeSeconds! < 1) throw new TypeError("Invalid run controls.");
      query.set("computer_allowance", String(options.computerAllowance)); query.set("delegation_lifetime_seconds", String(options.delegationLifetimeSeconds));
    }
    if (options.focus) { query.set("focus_session_id", text(options.focus.sessionId)); if (options.focus.turnId) query.set("focus_turn_id", text(options.focus.turnId)); }
    const result = await client.get(`/api/v1/update-setup${query.size ? `?${query}` : ""}`, {
      signal: options.signal, headers: { "Branespace-Presenter-Session-Id": parent.presenterSessionId }, maxResponseBytes: 4_194_304,
    });
    const latest = current();
    if (latest.presenterSessionId !== parent.presenterSessionId || latest.authorityScope !== parent.authorityScope
      || latest.shellOrigin !== parent.shellOrigin) throw new TypeError("Update setup presenter changed.");
    return parseUpdateSetup(result);
  } };
}
