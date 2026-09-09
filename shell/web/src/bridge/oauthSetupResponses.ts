import type { OAuthReview, OAuthSetupView } from "../contracts/oauthConnections";
import {
  invalidRemoteResponse, remoteConnectionIdentity, remoteIdentity, remoteInteger,
  remoteOneOf, remoteRecord, remoteString,
} from "./remoteToolResponses";

export function parseOAuthSetup(value: unknown, connectionId: string): OAuthSetupView {
  const hasRegistrations = value !== null && typeof value === "object" && Object.hasOwn(value, "registrations");
  const v = remoteRecord(value, ["schema_version", "connection_id", "request_id", "step", "options", "review",
    ...(hasRegistrations ? ["registrations"] : [])]);
  if (v.schema_version !== 1 || remoteConnectionIdentity(v.connection_id) !== connectionId) return invalidRemoteResponse();
  const step = remoteOneOf(v.step, ["idle", "registration", "options", "review"]);
  const registrations = v.registrations ?? null;
  const requestId = v.request_id === null ? null : remoteIdentity(v.request_id);
  if ((step === "idle") !== (requestId === null) || (step === "options") !== (v.options !== null) ||
      (step === "review") !== (v.review !== null) ||
      (step === "registration") !== (registrations !== null)) return invalidRemoteResponse();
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
  return Object.freeze({ connectionId, requestId, step, options, registrationOptions,
    review: v.review === null ? null : parseOAuthReview(v.review) });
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
