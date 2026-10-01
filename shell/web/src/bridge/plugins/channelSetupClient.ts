import type {
  ChannelDestination, ChannelModule, ChannelNativeStatus, ChannelProfile, ChannelRoute,
  ChannelSetupCatalog, ChannelSetupOperations, ChannelSetupResult, ChannelSetupReview,
} from "../../contracts/channels/channelSetup";
import { FunctionToolCatalogReadinessError, type FunctionToolGrantOperations } from "../../contracts/functionTools/functionToolGrants";
import { createFunctionToolCatalogReadiness } from "../functionTools/profiles/functionToolCatalogReadiness";
import type { TrustedRouteClient } from "../transport/trustedRouteClient";

const MAX_RESPONSE_BYTES = 512 * 1_024;
const OPERATIONS = new Set(["inspect_native", "review_native_action", "review_inspect", "review_pair",
  "review_enable", "pause", "revoke", "review_test", "confirm"]);

export function createChannelSetupOperations(
  client: TrustedRouteClient,
  currentPresenter: () => string,
  catalogs: Pick<FunctionToolGrantOperations, "refreshFunctionToolCatalogs"> = createFunctionToolCatalogReadiness(client, currentPresenter),
): ChannelSetupOperations {
  async function listChannelSetup(options: { readonly signal?: AbortSignal } = {}) {
    return parseChannelSetupCatalog(await client.get("/api/v1/channels/setup/catalog", {
      signal: options.signal, maxResponseBytes: MAX_RESPONSE_BYTES,
    }));
  }
  async function reviewProfile(options: Parameters<ChannelSetupOperations["channelSetupCommand"]>[0], presenter: string): Promise<ChannelSetupResult | undefined> {
    // A user-requested pairing or permission review refreshes existing selected
    // catalogs. Inspection, confirmation and background status reads never do.
    if (options.operation !== "review_pair" && options.operation !== "review_enable") return;
    let profileId = options.payload.profile_id, revision = options.payload.profile_revision;
    let route: ChannelRoute | undefined;
    function fence() {
      if (options.signal?.aborted) throw new DOMException("Channel review cancelled.", "AbortError");
      if (currentPresenter() !== presenter) throw new FunctionToolCatalogReadinessError("conflict");
    }
    function selectedRoute(catalog: ChannelSetupCatalog) {
      const selected = catalog.routes.find(item => item.route_id === options.routeId);
      if (!selected || selected.revision !== options.payload.expected_revision ||
          (options.pluginId !== undefined && selected.plugin_id !== options.pluginId) ||
          !["inactive", "paused"].includes(selected.state)) throw new FunctionToolCatalogReadinessError("conflict");
      return selected;
    }
    function pairingRecovery(catalog: ChannelSetupCatalog, selected: ChannelRoute): ChannelSetupResult | undefined {
      // The bounded catalog may omit a Profile. Only a matching identity with
      // a different revision proves that this pairing needs to be replaced.
      const profile = catalog.profiles.find(item => item.profile_id === selected.profile_id);
      if (profile && profile.revision !== selected.profile_revision) return {
        status: "failed",
        message: "Your Agent Profile changed. Choose Pair again to remove the old pairing, then select the same chat and review the current Profile and permissions. This starts a new conversation; your previous conversation stays available in Branespace.",
      };
    }
    fence();
    if (options.operation === "review_enable") {
      const catalog = await listChannelSetup({ signal: options.signal });
      fence();
      route = selectedRoute(catalog);
      const recovery = pairingRecovery(catalog, route);
      if (recovery) return recovery;
      profileId = route.profile_id; revision = route.profile_revision;
    }
    fence();
    if (typeof profileId !== "string" || typeof revision !== "string") throw new FunctionToolCatalogReadinessError("unavailable");
    await catalogs.refreshFunctionToolCatalogs({ presetId: profileId, expectedRevision: revision, signal: options.signal });
    if (route) {
      const catalog = await listChannelSetup({ signal: options.signal });
      fence();
      const current = selectedRoute(catalog);
      if (current.profile_id !== route.profile_id || current.profile_revision !== route.profile_revision ||
          current.plugin_id !== route.plugin_id || current.state !== route.state) throw new FunctionToolCatalogReadinessError("conflict");
      const recovery = pairingRecovery(catalog, current);
      if (recovery) return recovery;
    }
    fence();
  }
  return Object.freeze({
    listChannelSetup,
    async channelSetupCommand(options) {
      if (!OPERATIONS.has(options.operation) ||
          (options.pluginId !== undefined && !identifier(options.pluginId)) ||
          (options.routeId !== undefined && !identifier(options.routeId)) ||
          JSON.stringify(options.payload).length > 64 * 1_024) throw new TypeError("Invalid channel setup request.");
      const presenter = currentPresenter();
      try {
        const recovery = await reviewProfile(options, presenter);
        if (recovery) return recovery;
      }
      catch (error) {
        if (error instanceof FunctionToolCatalogReadinessError) return {
          // Catalog uncertainty stays with its readiness owner. This channel
          // command has not been dispatched and must not imply a message effect.
          status: "failed", message: error.state === "outcome_unknown"
            ? `${options.operation === "review_pair" ? "Pairing" : "Connection"} review did not start. ${error.message}`
            : error.message,
        };
        throw error;
      }
      return parseChannelSetupResult(await client.post("/api/v1/channels/setup/command", {
        body: { action_id: crypto.randomUUID(), presenter_session_id: presenter, operation: options.operation, payload: options.payload,
          ...(options.pluginId === undefined ? {} : { plugin_id: options.pluginId }),
          ...(options.routeId === undefined ? {} : { route_id: options.routeId }) },
        signal: options.signal, maxResponseBytes: MAX_RESPONSE_BYTES,
      }));
    },
  } satisfies ChannelSetupOperations);
}

export function parseChannelSetupCatalog(value: unknown): ChannelSetupCatalog {
  const row = object(value, ["modules", "profiles", "routes"]);
  const modules = array(row.modules, 128, module);
  const profiles = array(row.profiles, 128, profile);
  const routes = array(row.routes, 256, route);
  unique(modules.map(item => item.plugin_id)); unique(profiles.map(item => item.profile_id)); unique(routes.map(item => item.route_id));
  return { modules, profiles, routes };
}

export function parseChannelSetupResult(value: unknown): ChannelSetupResult {
  const row = object(value, ["status", "message"], ["review", "native", "destinations", "route"]);
  const status = oneOf(row.status, ["ok", "failed", "review_required", "outcome_unknown"] as const);
  if ((status === "review_required") !== (row.review !== undefined)) invalid();
  return { status, message: string(row.message, 4096, true),
    ...(row.review === undefined ? {} : { review: review(row.review) }),
    ...(row.native === undefined ? {} : { native: native(row.native) }),
    ...(row.destinations === undefined ? {} : { destinations: array(row.destinations, 50, destination) }),
    ...(row.route === undefined ? {} : { route: route(row.route) }) };
}

function module(value: unknown): ChannelModule {
  const row = object(value, ["plugin_id", "title", "provider_id", "runtime_revision", "manifest_digest"]);
  const digest = string(row.manifest_digest, 71);
  if (!/^sha256:[0-9a-f]{64}$/.test(digest)) invalid();
  return { plugin_id: identity(row.plugin_id), title: string(row.title, 255), provider_id: identity(row.provider_id),
    runtime_revision: string(row.runtime_revision, 255), manifest_digest: digest };
}
function profile(value: unknown): ChannelProfile {
  const row = object(value, ["profile_id", "revision", "title"]);
  return { profile_id: identity(row.profile_id), revision: string(row.revision, 255), title: string(row.title, 255) };
}
function route(value: unknown): ChannelRoute {
  const row = object(value, ["route_id", "revision", "state", "plugin_id", "profile_id", "profile_revision",
    "chat_label", "direction", "allow_submit", "allow_reply", "allow_review", "listener"]);
  const listener = object(row.listener, ["state", "message"]);
  return { route_id: identity(row.route_id), revision: integer(row.revision, 1, Number.MAX_SAFE_INTEGER),
    state: oneOf(row.state, ["inactive", "enabled", "paused", "revoked"] as const), plugin_id: identity(row.plugin_id),
    profile_id: identity(row.profile_id), profile_revision: string(row.profile_revision, 255), chat_label: string(row.chat_label, 2048),
    direction: oneOf(row.direction, ["incoming", "self"] as const), allow_submit: boolean(row.allow_submit),
    allow_reply: boolean(row.allow_reply), allow_review: boolean(row.allow_review),
    listener: { state: string(listener.state, 128), message: string(listener.message, 4096, true) } };
}
function destination(value: unknown): ChannelDestination {
  const row = object(value, ["account_id", "chat_id", "participant_id", "direction", "settings_json", "label"]);
  return { account_id: string(row.account_id, 2048), chat_id: string(row.chat_id, 2048), participant_id: string(row.participant_id, 2048),
    direction: oneOf(row.direction, ["incoming", "self"] as const), settings_json: string(row.settings_json, 8192), label: string(row.label, 2048) };
}
function native(value: unknown): ChannelNativeStatus {
  const row = object(value, ["schema_version", "supported", "helper_state", "message", "settings_json", "checks", "actions"]);
  if (row.schema_version !== 1) invalid();
  const checks = array(row.checks, 16, value => {
    const item = object(value, ["id", "title", "state", "detail"]);
    return { id: identity(item.id), title: string(item.title, 255),
      state: oneOf(item.state, ["ready", "action_required", "unknown", "unavailable"] as const), detail: string(item.detail, 4096, true) };
  });
  const actions = array(row.actions, 16, value => {
    const item = object(value, ["id", "title", "description", "available"]);
    return { id: identity(item.id), title: string(item.title, 255), description: string(item.description, 4096, true), available: boolean(item.available) };
  });
  unique(checks.map(item => item.id)); unique(actions.map(item => item.id));
  const helper_state = oneOf(row.helper_state, ["missing", "identified", "incompatible", "unavailable"] as const);
  if (helper_state === "identified" && !row.settings_json) invalid();
  return { schema_version: 1, supported: boolean(row.supported), helper_state, message: string(row.message, 4096, true),
    settings_json: string(row.settings_json, 8192, true), checks, actions };
}
function review(value: unknown): ChannelSetupReview {
  const row = object(value, ["review_id", "title", "items", "expires_seconds"]);
  const reviewId = string(row.review_id, 255);
  if (!/^[A-Za-z0-9_-]+$/.test(reviewId)) invalid();
  return { review_id: reviewId, title: string(row.title, 255), expires_seconds: integer(row.expires_seconds, 1, 1800),
    items: array(row.items, 128, value => {
      const item = object(value, ["label", "value"]);
      return { label: string(item.label, 255), value: string(item.value, 16384, true) };
    }) };
}
function object(value: unknown, required: readonly string[], optional: readonly string[] = []): Record<string, unknown> {
  if (!value || typeof value !== "object" || Array.isArray(value)) return invalid();
  const row = value as Record<string, unknown>;
  if (required.some(key => !Object.hasOwn(row, key)) || Object.keys(row).some(key => ![...required, ...optional].includes(key))) invalid();
  return row;
}
function string(value: unknown, maximum: number, empty = false): string {
  if (typeof value !== "string" || value.length > maximum || (!empty && !value.trim()) || value.includes("\0")) return invalid();
  return value;
}
function identifier(value: unknown): value is string { return typeof value === "string" && /^[a-zA-Z0-9][a-zA-Z0-9._:-]{0,254}$/.test(value); }
function identity(value: unknown): string { return identifier(value) ? value : invalid(); }
function boolean(value: unknown): boolean { return typeof value === "boolean" ? value : invalid(); }
function integer(value: unknown, min: number, max: number): number {
  return typeof value === "number" && Number.isSafeInteger(value) && value >= min && value <= max ? value : invalid();
}
function oneOf<T extends string>(value: unknown, choices: readonly T[]): T { return choices.includes(value as T) ? value as T : invalid(); }
function array<T>(value: unknown, max: number, parse: (item: unknown) => T): T[] {
  return Array.isArray(value) && value.length <= max ? value.map(parse) : invalid();
}
function unique(values: readonly string[]) { if (new Set(values).size !== values.length) invalid(); }
function invalid(): never { throw new TypeError("Channel setup response is invalid."); }
