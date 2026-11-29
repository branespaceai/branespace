import type { OAuthClientSetupView, OAuthReview, OAuthSetupView } from "../../contracts/connections/oauthConnections";
import {
  invalidRemoteResponse, remoteConnectionIdentity, remoteIdentity, remoteInteger,
  remoteOneOf, remoteRecord, remoteString,
} from "./remoteToolResponses";

export function parseOAuthSetup(value: unknown, connectionId: string): OAuthSetupView {
  const hasRegistrations = value !== null && typeof value === "object" && Object.hasOwn(value, "registrations");
  const hasClientSetup = value !== null && typeof value === "object" && Object.hasOwn(value, "client_setup");
  const v = remoteRecord(value, ["schema_version", "connection_id", "request_id", "step", "options", "review",
    ...(hasRegistrations ? ["registrations"] : []), ...(hasClientSetup ? ["client_setup"] : [])]);
  if (v.schema_version !== 1 || remoteConnectionIdentity(v.connection_id) !== connectionId) return invalidRemoteResponse();
  const step = remoteOneOf(v.step, ["idle", "registration_required", "client_setup", "registration", "options", "review"]);
  const registrations = v.registrations ?? null;
  const clientSetup = v.client_setup == null ? null : parseClientSetup(v.client_setup);
  const requestId = v.request_id === null ? null : remoteIdentity(v.request_id);
  if ((step === "idle" || step === "registration_required") !== (requestId === null) || (step === "options") !== (v.options !== null) ||
      (step === "review") !== (v.review !== null) ||
      (step === "registration") !== (registrations !== null) ||
      (step === "client_setup") !== (clientSetup !== null) ||
      (clientSetup !== null && clientSetup.operation_id !== requestId)) return invalidRemoteResponse();
  let options: OAuthSetupView["options"] = null;
  if (v.options !== null) {
    const o = remoteRecord(v.options, ["expires_at_epoch_ms", "items"]);
    if (!Array.isArray(o.items) || o.items.length < 1 || o.items.length > 64) return invalidRemoteResponse();
    const items = o.items.map((raw) => {
      const item = remoteRecord(raw, ["option_id", "adapter_id"]);
      return Object.freeze({ optionId: remoteIdentity(item.option_id), adapterId: remoteString(item.adapter_id) });
    });
    if (new Set(items.map((item) => item.optionId)).size !== items.length) return invalidRemoteResponse();
    options = Object.freeze({ expiresAtEpochMs: remoteInteger(o.expires_at_epoch_ms, 1), items: Object.freeze(items) });
  }
  let registrationOptions: OAuthSetupView["registrationOptions"] = null;
  if (registrations !== null) {
    const o = remoteRecord(registrations, ["expires_at_epoch_ms", "items"]);
    if (!Array.isArray(o.items) || o.items.length < 1 || o.items.length > 64) return invalidRemoteResponse();
    const items = o.items.map((raw) => {
      const item = remoteRecord(raw, ["option_id", "registration_id", "client_id", "issuer", "protected_resource"]);
      return Object.freeze({
        optionId: remoteIdentity(item.option_id), registrationId: remoteIdentity(item.registration_id),
        clientId: remoteString(item.client_id, 1024), issuer: remoteString(item.issuer, 2048),
        protectedResource: remoteString(item.protected_resource, 2048),
      });
    });
    if (new Set(items.map((item) => item.optionId)).size !== items.length) return invalidRemoteResponse();
    registrationOptions = Object.freeze({
      expiresAtEpochMs: remoteInteger(o.expires_at_epoch_ms, 1), items: Object.freeze(items),
    });
  }
  return Object.freeze({ connectionId, requestId, step, options, registrationOptions, clientSetup,
    review: v.review === null ? null : parseOAuthReview(v.review) });
}

function parseClientSetup(value: unknown): OAuthClientSetupView {
  const hasConfiguration = value !== null && typeof value === "object" && Object.hasOwn(value, "configuration");
  const v = remoteRecord(value, ["operation_id", "record_digest", "rendering_digest", "state", "display_text",
    "presenter_session_id", "host_generation_id", "nonce", "issued_at_epoch_ms", "expires_at_epoch_ms", "reason", ...(hasConfiguration ? ["configuration"] : [])]);
  let configuration: OAuthClientSetupView["configuration"] = null;
  if (v.configuration != null) {
    const hasAdapters = typeof v.configuration === "object" && Object.hasOwn(v.configuration, "adapters");
    const c = remoteRecord(v.configuration, ["issuers", "issuer", "methods", "metadata_uri", "scopes", ...(hasAdapters ? ["adapters"] : [])]);
    const adapters = hasAdapters ? c.adapters : [];
    if (!Array.isArray(adapters) || adapters.length > 64) return invalidRemoteResponse();
    const metadataAdapters = adapters.map(item => {
      const adapter = remoteRecord(item, ["adapter_id", "release_digest"]);
      return Object.freeze({ adapter_id: remoteString(adapter.adapter_id, 255), release_digest: digest(adapter.release_digest) });
    });
    if (new Set(metadataAdapters.map(item => item.adapter_id)).size !== metadataAdapters.length
        || new Set(metadataAdapters.map(item => item.release_digest)).size !== metadataAdapters.length) return invalidRemoteResponse();
    if (!Array.isArray(c.issuers) || c.issuers.length > 16 || !Array.isArray(c.methods) || c.methods.length > 3 || !Array.isArray(c.scopes) || c.scopes.length > 64) return invalidRemoteResponse();
    configuration = Object.freeze({
      adapters: Object.freeze(metadataAdapters),
      issuers: Object.freeze(c.issuers.map(item => remoteString(item, 2048))),
      issuer: c.issuer === null ? null : remoteString(c.issuer, 2048),
      methods: Object.freeze(c.methods.map(item => remoteOneOf(item, ["metadata_document", "dynamic", "manual"]))),
      metadata_uri: remoteString(c.metadata_uri, 2048),
      scopes: Object.freeze(c.scopes.map(item => remoteString(item, 128))),
    });
  }
  const result: OAuthClientSetupView = {
    configuration,
    operation_id: remoteIdentity(v.operation_id), record_digest: digest(v.record_digest), rendering_digest: digest(v.rendering_digest),
    state: remoteOneOf(v.state, ["metadata_review", "reading_metadata", "issuer_selection", "client_configuration", "registration_review", "registering", "ready", "declined", "failed_no_effect", "outcome_unknown"]),
    display_text: typeof v.display_text === "string" && v.display_text.length <= 16384 ? v.display_text : invalidRemoteResponse(),
    presenter_session_id: remoteIdentity(v.presenter_session_id), host_generation_id: remoteIdentity(v.host_generation_id),
    nonce: hex(v.nonce, 64), issued_at_epoch_ms: remoteInteger(v.issued_at_epoch_ms, 1), expires_at_epoch_ms: remoteInteger(v.expires_at_epoch_ms, 1),
    reason: v.reason === null ? null : remoteOneOf(v.reason, ["declined", "expired", "source_changed", "unsupported_metadata", "client_metadata_unavailable", "network_unavailable", "registration_unconfirmed"]),
  };
  if (result.expires_at_epoch_ms <= result.issued_at_epoch_ms || result.expires_at_epoch_ms - result.issued_at_epoch_ms > 120000) return invalidRemoteResponse();
  return Object.freeze(result);
}

export function parseOAuthReview(value: unknown): OAuthReview {
  const v = remoteRecord(value, [
    "phase", "approval_id", "operation_id", "authorization_id", "challenge_id",
    "approval_record_digest", "trusted_rendering_digest", "options_snapshot_id",
    "options_snapshot_digest", "presenter_session_id", "nonce", "issued_at_epoch_ms",
    "expires_at_epoch_ms", "fingerprint", "rendering_schema_id", "display_text",
  ]);
  const result: OAuthReview = {
    phase: remoteOneOf(v.phase, ["metadata_discovery", "browser_ceremony"]),
    approval_id: remoteIdentity(v.approval_id), operation_id: remoteIdentity(v.operation_id),
    authorization_id: remoteIdentity(v.authorization_id), challenge_id: remoteIdentity(v.challenge_id),
    approval_record_digest: digest(v.approval_record_digest), trusted_rendering_digest: digest(v.trusted_rendering_digest),
    options_snapshot_id: remoteIdentity(v.options_snapshot_id), options_snapshot_digest: digest(v.options_snapshot_digest),
    presenter_session_id: remoteIdentity(v.presenter_session_id), nonce: hex(v.nonce, 64),
    issued_at_epoch_ms: remoteInteger(v.issued_at_epoch_ms, 1), expires_at_epoch_ms: remoteInteger(v.expires_at_epoch_ms, 1),
    fingerprint: hex(v.fingerprint, 16),
    rendering_schema_id: remoteString(v.rendering_schema_id),
    display_text: typeof v.display_text === "string" ? v.display_text : invalidRemoteResponse(),
  };
  const rendering = result.phase === "metadata_discovery" ? "metadata_discovery_terminal" : "ceremony_terminal";
  if (result.rendering_schema_id !== `connection.authorization.oauth.${rendering}.v1` ||
      result.fingerprint !== result.trusted_rendering_digest.slice(7, 23) ||
      result.expires_at_epoch_ms <= result.issued_at_epoch_ms ||
      result.expires_at_epoch_ms - result.issued_at_epoch_ms > 120_000 ||
      result.display_text.length < 1 || result.display_text.length > 65_536 ||
      !/^[\x09\x0a\x0d\x20-\x7e]+$/.test(result.display_text)) return invalidRemoteResponse();
  return Object.freeze(result);
}

function hex(value: unknown, length: number): string {
  const text = remoteString(value, length);
  if (text.length !== length || !/^[0-9a-f]+$/.test(text)) return invalidRemoteResponse();
  return text;
}

function digest(value: unknown): string {
  const text = remoteString(value, 71);
  if (!/^sha256:[0-9a-f]{64}$/.test(text)) return invalidRemoteResponse();
  return text;
}
