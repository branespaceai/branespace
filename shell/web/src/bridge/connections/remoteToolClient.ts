import {
  RemoteCatalogAccessReviewError, RemoteToolMutationError,
  type RemoteCatalogCommand, type RemoteCatalogAuthorization, type RemoteCatalogAccess,
  type StaticMcpRecipientReview, type RemoteSourceCreate, type RemoteSourceTransition,
  type RemoteTargetRequest, type RemoteToolOperations,
} from "../../contracts/connections/remoteTools";
import { ApiClientError } from "../transport/apiClient";
import type { TrustedRouteClient } from "../transport/trustedRouteClient";
import { createRemoteCatalogLoading } from "./remoteCatalogLoading";
import {
  invalidRemoteResponse, matchRemoteTarget, parseRemoteCatalogAccess,
  parseRemoteCatalogLatest, parseRemoteCatalogMutation, parseRemoteCatalogOperation,
  parseRemoteClientMutation, parseRemoteClientOptions, parseRemoteClientSelection,
  parseRemoteSource, parseRemoteSourceMutation, parseRemoteSourcePage,
  remoteConnectionIdentity, remoteIdentity, remoteInteger, remoteOneOf,
  remoteSourceIdentity, remoteString,
} from "./remoteToolResponses";

const ROOT = "/api/v1/agent-tool-remote-sources";
const MAX_RESPONSE_BYTES = 262_144;
type Options<Name extends keyof RemoteToolOperations> = Parameters<RemoteToolOperations[Name]>[0];
type Request = { readonly signal?: AbortSignal };

export function createRemoteToolOperations(client: TrustedRouteClient, recipientSigner?: {
  sign(review: StaticMcpRecipientReview): Promise<Record<string, unknown>>;
}): RemoteToolOperations {
  const recipientReviews = new Map<string, RemoteCatalogAccess>();
  const uncertainAcceptances = new Map<string, { selector: string; review: StaticMcpRecipientReview; proof: Record<string, unknown> }>();
  function get<T>(path: string, options: Request, parse: (value: unknown) => T): Promise<T> {
    return client.get(path, { signal: options.signal, maxResponseBytes: MAX_RESPONSE_BYTES }).then(parse);
  }

  // Validation precedes dispatch; a malformed or lost response cannot prove no
  // effect. Keys belong to explicit user attempts, so this bridge never retries.
  async function command<T>(
    method: "post" | "put" | "delete", options: Request,
    prepare: () => { path: string; body: Record<string, unknown> },
    parse: (value: unknown) => T,
    catalogDiscovery = false,
  ): Promise<T> {
    let request: ReturnType<typeof prepare>;
    try { request = prepare(); } catch { throw new RemoteToolMutationError("refused"); }
    const errorDetails: Record<number, readonly string[]> = {
      409: ["remote_source_oauth_runtime_unavailable", ...(catalogDiscovery ? ["remote_catalog_review_expired_after_refresh"] : [])],
    };
    if (catalogDiscovery) errorDetails[503] = ["remote_catalog_oauth_recovery_required"];
    try {
      return parse(await client[method](request.path, {
        body: request.body, signal: options.signal, maxResponseBytes: MAX_RESPONSE_BYTES,
        errorDetails,
      }));
    } catch (error) {
      if (error instanceof ApiClientError && error.kind === "http") {
        if (catalogDiscovery && error.status === 503 && error.detailCode === "remote_catalog_oauth_recovery_required")
          throw new RemoteToolMutationError("outcome_unknown", "oauth_recovery_required");
        if (catalogDiscovery && error.status === 409 && error.detailCode === "remote_catalog_review_expired_after_refresh")
          throw new RemoteToolMutationError("conflict", "review_expired_after_refresh");
        if (error.status === 409 && error.detailCode === "remote_source_oauth_runtime_unavailable") {
          throw new RemoteToolMutationError("refused", "oauth_runtime_unavailable");
        }
        if (error.status === 409) throw new RemoteToolMutationError("conflict");
        if ([401, 403, 404, 422].includes(error.status ?? 0)) throw new RemoteToolMutationError("refused");
      }
      throw new RemoteToolMutationError("outcome_unknown");
    }
  }

  function transition(options: RemoteSourceTransition, action: "disable" | "delete") {
    return command(action === "disable" ? "post" : "delete", options, () => ({
      path: `${customSourcePath(options.sourceId)}${action === "disable" ? "/disable" : ""}`,
      body: { expected_revision: remoteInteger(options.expectedRevision, 1), idempotency_key: key(options.idempotencyKey) },
    }), (value) => sourceMutation(value, options.sourceId));
  }

  async function catalogCommand(options: RemoteCatalogAuthorization, action: "authorize" | "revoke") {
    let body: Record<string, unknown>;
    let path: string;
    try { body = grantBody(options); path = `${sourcePath(options.sourceId)}/catalog-authority`; }
    catch { throw new RemoteToolMutationError("refused"); }
    const selector = JSON.stringify({ path, body });
    let proof: Record<string, unknown> | undefined;
    if (action === "authorize") {
      const reviewed = recipientReviews.get(options.requirementId);
      const uncertain = uncertainAcceptances.get(options.requirementId);
      if (uncertain !== undefined) {
        if (uncertain.selector !== selector || uncertain.review !== options.recipientReview || options.signal?.aborted) {
          throw new RemoteToolMutationError("refused");
        }
        proof = uncertain.proof;
      } else if (reviewed !== undefined || options.recipientReview !== undefined) {
        try {
          if (reviewed === undefined || reviewed.recipientReview !== options.recipientReview ||
            options.recipientReview === undefined || recipientSigner === undefined || options.signal?.aborted ||
            uncertainAcceptances.size >= 16 ||
            reviewed.sourceId !== options.sourceId || reviewed.connectionId !== options.connectionId ||
            reviewed.selectionRevision !== options.expectedSelectionRevision || reviewed.grantRevision !== options.expectedGrantRevision ||
            Date.parse(options.recipientReview.expires_at) <= Date.now()) throw new Error();
          recipientReviews.delete(options.requirementId);
          proof = await recipientSigner.sign(options.recipientReview);
          if (options.signal?.aborted || Date.parse(options.recipientReview.expires_at) <= Date.now()) throw new Error();
        } catch { throw new RemoteToolMutationError("refused"); }
      }
    }
    try {
      const result = await command(action === "authorize" ? "put" : "delete", options, () => ({
        path, body: { ...body, ...(proof === undefined ? {} : { presenter_proof: proof }) },
      }), (value) => {
        const result = matchRemoteTarget(parseRemoteCatalogMutation(value), options);
        if (result.action !== action || result.requirementId !== options.requirementId) return invalidRemoteResponse();
        return result;
      });
      if (action === "authorize") uncertainAcceptances.delete(options.requirementId);
      return result;
    } catch (error) {
      if (proof !== undefined && options.recipientReview !== undefined &&
        error instanceof RemoteToolMutationError && error.outcome === "outcome_unknown") {
        uncertainAcceptances.set(options.requirementId, { selector, review: options.recipientReview, proof });
      }
      throw error;
    }
  }

  const operations = {
    async listRemoteSources(options: Options<"listRemoteSources"> = {}) {
      const limit = remoteInteger(options.limit ?? 50, 1, 100);
      const after = options.afterSourceId === undefined ? undefined : remoteSourceIdentity(options.afterSourceId);
      const query = new URLSearchParams({ limit: String(limit) });
      if (after !== undefined) query.set("after_source_id", after);
      return get(`${ROOT}?${query}`, options, (value) => {
        const result = parseRemoteSourcePage(value);
        if (result.limit !== limit || (after !== undefined && result.sources.some((source) => source.sourceId <= after))) return invalidRemoteResponse();
        return result;
      });
    },
    inspectRemoteSource(options: Options<"inspectRemoteSource">) {
      return get(sourcePath(options.sourceId), options, (value) => {
        const result = parseRemoteSource(value);
        if (result.sourceId !== options.sourceId) return invalidRemoteResponse();
        return result;
      });
    },
    createRemoteSource(options: RemoteSourceCreate) {
      return command("post", options, () => ({ path: ROOT, body: sourceBody(options) }), (value) => sourceMutation(value));
    },
    updateRemoteSource(options: Options<"updateRemoteSource">) {
      return command("put", options, () => ({ path: customSourcePath(options.sourceId),
        body: { ...sourceBody(options), expected_revision: remoteInteger(options.expectedRevision, 1) },
      }), (value) => sourceMutation(value, options.sourceId));
    },
    disableRemoteSource(options: RemoteSourceTransition) { return transition(options, "disable"); },
    deleteRemoteSource(options: RemoteSourceTransition) { return transition(options, "delete"); },
    listRemoteClientOptions(options: Options<"listRemoteClientOptions">) {
      const includeRenewal = options.includeGatewayRenewal === true;
      return client.get(targetPath(options, "remote-client-options"), {
        signal: options.signal, maxResponseBytes: MAX_RESPONSE_BYTES,
        ...(includeRenewal && { headers: { Prefer: "include-gateway-renewal" } }),
      }).then(value => matchRemoteTarget(parseRemoteClientOptions(value, includeRenewal), options));
    },
    inspectRemoteClientSelection(options: RemoteTargetRequest) {
      return get(targetPath(options, "remote-client-binding"), options,
        (value) => matchRemoteTarget(parseRemoteClientSelection(value), options));
    },
    saveRemoteClientSelection(options: Options<"saveRemoteClientSelection">) {
      return command("put", options, () => ({ path: `${sourcePath(options.sourceId)}/remote-client-binding`, body: {
        ...choiceBody(options), remote_client_options_snapshot_id: remoteIdentity(options.snapshotId), option_id: remoteIdentity(options.optionId),
      } }), (value) => {
        const result = parseRemoteClientMutation(value);
        matchRemoteTarget(result.selection, options);
        return result;
      });
    },
    clearRemoteClientSelection(options: Options<"clearRemoteClientSelection">) {
      return command("delete", options, () => ({ path: `${sourcePath(options.sourceId)}/remote-client-binding`, body: choiceBody(options) }), (value) => {
        const result = parseRemoteClientMutation(value);
        matchRemoteTarget(result.selection, options);
        return result;
      });
    },
    async reviewRemoteCatalogAccess(options: Options<"reviewRemoteCatalogAccess">) {
      const suffix = options.requirementId === undefined ? "" : `/${remoteIdentity(options.requirementId)}`;
      let value: unknown;
      try {
        value = await client.get(targetPath(options, `catalog-authority${suffix}`), {
          signal: options.signal, maxResponseBytes: MAX_RESPONSE_BYTES,
          errorDetails: { 409: ["remote_client_selection_required", "remote_oauth_reauthorization_required", "remote_catalog_caller_unavailable"] },
        });
      } catch (error) {
        if (error instanceof ApiClientError && error.kind === "http" && error.status === 409) {
          if (error.detailCode === "remote_client_selection_required")
            throw new RemoteCatalogAccessReviewError("client_selection_required");
          if (error.detailCode === "remote_oauth_reauthorization_required")
            throw new RemoteCatalogAccessReviewError("oauth_reauthorization_required");
          if (error.detailCode === "remote_catalog_caller_unavailable")
            throw new RemoteCatalogAccessReviewError("catalog_caller_unavailable");
        }
        throw error;
      }
      const result = matchRemoteTarget(parseRemoteCatalogAccess(value), options);
      if (options.requirementId !== undefined && result.requirementId !== options.requirementId) return invalidRemoteResponse();
      for (const [identity, reviewed] of recipientReviews) {
        if (Date.parse(reviewed.recipientReview!.expires_at) <= Date.now()) recipientReviews.delete(identity);
      }
      if (result.recipientReview !== undefined) {
        if (recipientReviews.size >= 16 && !recipientReviews.has(result.requirementId)) return invalidRemoteResponse();
        recipientReviews.set(result.requirementId, result);
      }
      return result;
    },
    authorizeRemoteCatalog(options: RemoteCatalogAuthorization) { return catalogCommand(options, "authorize"); },
    revokeRemoteCatalog(options: RemoteCatalogCommand) { return catalogCommand(options, "revoke"); },
    discoverRemoteCatalog(options: Options<"discoverRemoteCatalog">) {
      return command("post", options, () => ({ path: `${sourcePath(options.sourceId)}/catalog-operations`,
        body: { ...grantBody(options), expected_grant_revision: remoteInteger(options.expectedGrantRevision, 1) },
      }), (value) => matchRemoteTarget(parseRemoteCatalogOperation(value), options), true);
    },
    inspectLatestRemoteCatalog(options: RemoteTargetRequest) {
      return get(targetPath(options, "catalog-operations"), options, (value) => matchRemoteTarget(parseRemoteCatalogLatest(value), options));
    },
    inspectRemoteCatalogOperation(options: Options<"inspectRemoteCatalogOperation">) {
      return get(targetPath(options, `catalog-operations/${remoteIdentity(options.operationId)}`), options, (value) => {
        const result = matchRemoteTarget(parseRemoteCatalogOperation(value), options);
        if (result.operationId !== options.operationId) return invalidRemoteResponse();
        return result;
      });
    },
  };
  return Object.freeze({ ...operations, ...createRemoteCatalogLoading(operations) });
}

function sourcePath(sourceId: string): string {
  return `${ROOT}/${encodeURIComponent(remoteSourceIdentity(sourceId))}`;
}

function customSourcePath(sourceId: string): string {
  return sourcePath(remoteIdentity(sourceId));
}

function targetPath(options: RemoteTargetRequest, suffix: string): string {
  return `${sourcePath(options.sourceId)}/${suffix}?${new URLSearchParams({ connection_id: remoteConnectionIdentity(options.connectionId) })}`;
}

function key(value: string): string { return remoteString(value, 128); }

function choiceBody(options: Options<"clearRemoteClientSelection">): Record<string, unknown> {
  return { connection_id: remoteConnectionIdentity(options.connectionId), expected_revision: remoteInteger(options.expectedRevision),
    idempotency_key: key(options.idempotencyKey) };
}

function sourceBody(options: RemoteSourceCreate): Record<string, unknown> {
  return { connection_id: remoteConnectionIdentity(options.connectionId), public_name: remoteString(options.publicName, 128),
    endpoint_setting_field: remoteString(options.endpointSettingField, 128), authentication_class: remoteOneOf(options.authenticationClass, ["none", "static_bearer", "oauth_bearer"]),
    idempotency_key: key(options.idempotencyKey) };
}

function grantBody(options: RemoteCatalogCommand): Record<string, unknown> {
  return { connection_id: remoteConnectionIdentity(options.connectionId), authority_requirement_id: remoteIdentity(options.requirementId),
    expected_selection_revision: remoteInteger(options.expectedSelectionRevision, 1),
    expected_grant_revision: options.expectedGrantRevision === null ? null : remoteInteger(options.expectedGrantRevision, 1),
    idempotency_key: key(options.idempotencyKey) };
}

function sourceMutation(value: unknown, expectedSourceId?: string) {
  const result = parseRemoteSourceMutation(value);
  if (expectedSourceId !== undefined && result.source.sourceId !== expectedSourceId) return invalidRemoteResponse();
  return result;
}
