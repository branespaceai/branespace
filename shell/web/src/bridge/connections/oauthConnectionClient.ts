import type { OAuthAuthorizationStatus, OAuthClientSetupView, OAuthConnectionOperations, OAuthReview, OAuthTarget } from "../../contracts/connections/oauthConnections";
import type { WebShellPresenterSessionMetadata } from "../../contracts/governance/authority/shellAuthority";
import type { TrustedRouteClient } from "../transport/trustedRouteClient";
import { parseOAuthSetup } from "./oauthSetupResponses";
import {
  invalidRemoteResponse, remoteBoolean, remoteConnectionIdentity, remoteIdentity,
  remoteInteger, remoteOneOf, remoteRecord, remoteSourceIdentity,
} from "./remoteToolResponses";

type InspectOptions = Parameters<OAuthConnectionOperations["inspectOAuthAuthorization"]>[0];
type Options<K extends keyof OAuthConnectionOperations> = Parameters<OAuthConnectionOperations[K]>[0];

export function createOAuthConnectionOperations(client: TrustedRouteClient, presenter?: {
  current(): { metadata: WebShellPresenterSessionMetadata; generation: string };
  sign(review: OAuthReview | OAuthClientSetupView, decision: "approve" | "deny"): Promise<Record<string, unknown>>;
}): OAuthConnectionOperations {
  function identity() {
    if (presenter === undefined) throw new Error("OAuth presenter unavailable.");
    const { metadata, generation } = presenter.current();
    return { presenter_session_id: metadata.presenterSessionId, host_generation_id: generation };
  }
  async function setup(action: string, target: OAuthTarget, body: unknown) {
    const connectionId = remoteConnectionIdentity(target.connectionId);
    return parseOAuthSetup(await client.post(`/api/v1/connections/${connectionId}/oauth/${action}`, {
      body, signal: target.signal, maxResponseBytes: 262_144,
    }), connectionId);
  }
  async function action(name: string, target: OAuthTarget, body: unknown) {
    const connectionId = remoteConnectionIdentity(target.connectionId);
    return parseOAuthAuthorization(await client.post(`/api/v1/connections/${connectionId}/oauth/actions/${name}`, {
      body, signal: target.signal, maxResponseBytes: 4096,
    }), connectionId);
  }
  return Object.freeze({
    async inspectOAuthAuthorization(options: InspectOptions) {
      const connectionId = remoteConnectionIdentity(options.connectionId);
      return parseOAuthAuthorization(await client.get(`/api/v1/connections/${connectionId}/oauth`, {
        signal: options.signal, maxResponseBytes: 4096,
      }), connectionId);
    },
    inspectOAuthSetup(options: OAuthTarget) {
      return setup("inspect", options, { presenter: identity() });
    },
    prepareOAuthSetup(options: Options<"prepareOAuthSetup">) {
      const consumer = remoteOneOf(options.consumerClass ?? "remote_mcp", ["remote_mcp", "typed_capability"]);
      const revision = options.expectedSourceRevision === null ? null : remoteInteger(options.expectedSourceRevision, 1);
      if (consumer === "typed_capability" && revision !== null) throw new Error("Invalid OAuth consumer.");
      return setup("prepare", options, {
        presenter: identity(), source_id: remoteSourceIdentity(options.sourceId),
        expected_source_revision: revision, consumer_class: consumer,
        replace_existing: remoteBoolean(options.replaceExisting),
        ...(options.configureClient === undefined ? {} : { configure_client: remoteBoolean(options.configureClient) }),
      });
    },
    selectOAuthSetup(options: Options<"selectOAuthSetup">) {
      return setup("select", options, {
        presenter: identity(), request_id: remoteIdentity(options.requestId),
        option_id: remoteIdentity(options.optionId), allow_refresh: remoteBoolean(options.allowRefresh),
        ...(options.clientSetupInput === undefined ? {} : { client_setup_input: options.clientSetupInput }),
      });
    },
    async decideOAuthSetup(options: Options<"decideOAuthSetup">) {
      if (presenter === undefined) throw new Error("OAuth presenter unavailable.");
      remoteConnectionIdentity(options.connectionId);
      const requestId = remoteIdentity(options.requestId);
      const decision = remoteOneOf(options.decision, ["approve", "deny"]);
      const proof = await presenter.sign(options.review, decision);
      return setup("decide", options, { request_id: requestId, proof });
    },
    disconnectOAuth(options: Options<"disconnectOAuth">) {
      return action("disconnect", options, {
        authorization_id: remoteIdentity(options.authorizationId),
        expected_authorization_revision: remoteInteger(options.expectedAuthorizationRevision),
        expected_lease_generation: remoteInteger(options.expectedLeaseGeneration),
      });
    },
    reconcileOAuth(options: Options<"reconcileOAuth">) {
      return action("reconcile", options, { operation_id: remoteIdentity(options.operationId) });
    },
    cancelOAuth(options: Options<"cancelOAuth">) {
      return action("cancel", options, { operation_id: remoteIdentity(options.operationId) });
    },
  });
}

export function parseOAuthAuthorization(value: unknown, connectionId: string): OAuthAuthorizationStatus {
  const hasDiagnostic = typeof value === "object" && value !== null && Object.hasOwn(value, "diagnostic_code");
  const v = remoteRecord(value, [
    "schema_version", "connection_id", "authorization_id", "lifecycle_state",
    "authorization_revision", "lease_generation", "operation_id", "operation_stage", "operation_deadline_epoch_ms",
    "outcome", "disconnect_pending", "generation", "credential_revision",
    "expires_at_epoch_ms", "refresh_available",
    ...(hasDiagnostic ? ["diagnostic_code"] : []),
  ]);
  if (v.schema_version !== 1 || remoteConnectionIdentity(v.connection_id) !== connectionId) return invalidRemoteResponse();
  const result: OAuthAuthorizationStatus = {
    connectionId,
    authorizationId: v.authorization_id === null ? null : remoteIdentity(v.authorization_id),
    lifecycleState: remoteOneOf(v.lifecycle_state, ["absent", "authorizing", "ready", "refreshing",
      "action_required", "disconnected", "revoked", "outcome_unknown"]),
    authorizationRevision: remoteInteger(v.authorization_revision),
    leaseGeneration: remoteInteger(v.lease_generation),
    operationId: v.operation_id === null ? null : remoteIdentity(v.operation_id),
    operationDeadlineEpochMs: v.operation_deadline_epoch_ms === null ? null : remoteInteger(v.operation_deadline_epoch_ms, 1),
    operationStage: v.operation_stage === null ? null : remoteOneOf(v.operation_stage, [
      "reserved", "discovery_approval", "discovering", "ceremony_approval", "pending_callback",
      "exchanging", "refreshing", "reconciling", "disconnecting", "settled", "awaiting_writer",
    ]),
    outcome: v.outcome === null ? null : remoteOneOf(v.outcome, ["no_effect", "succeeded", "action_required", "outcome_unknown"]),
    diagnosticCode: !hasDiagnostic || v.diagnostic_code === null ? null : remoteOneOf(v.diagnostic_code, [
      "scope_changed", "token_rejected", "exchange_outcome_unknown", "refresh_outcome_unknown",
    ]),
    disconnectPending: remoteBoolean(v.disconnect_pending),
    generation: v.generation === null ? null : remoteInteger(v.generation, 1),
    credentialRevision: v.credential_revision === null ? null : remoteInteger(v.credential_revision, 1),
    expiresAtEpochMs: v.expires_at_epoch_ms === null ? null : remoteInteger(v.expires_at_epoch_ms, 1),
    refreshAvailable: remoteBoolean(v.refresh_available),
  };
  if ((result.generation === null) !== (result.credentialRevision === null) ||
      (result.credentialRevision === null) !== (result.expiresAtEpochMs === null) ||
      (result.credentialRevision === null && result.refreshAvailable) ||
      (result.operationId === null) !== (result.operationStage === null) ||
      (result.operationId === null) !== (result.operationDeadlineEpochMs === null) ||
      (result.diagnosticCode != null && (result.operationStage !== "settled" || result.disconnectPending ||
        !["action_required", "outcome_unknown"].includes(result.outcome ?? ""))) ||
      (result.authorizationId === null && (result.lifecycleState !== "absent" || result.authorizationRevision !== 0 ||
        result.leaseGeneration !== 0 || result.operationId !== null || result.credentialRevision !== null || result.disconnectPending))) {
    return invalidRemoteResponse();
  }
  return Object.freeze(result);
}
