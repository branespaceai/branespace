import {
  RemoteToolMutationError,
  type RemoteCatalogCommand, type RemoteSourceCreate, type RemoteSourceTransition,
  type RemoteTargetRequest, type RemoteToolOperations,
} from "../contracts/remoteTools";
import { ApiClientError } from "./apiClient";
import type { TrustedRouteClient } from "./trustedRouteClient";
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

export function createRemoteToolOperations(client: TrustedRouteClient): RemoteToolOperations {
  function get<T>(path: string, options: Request, parse: (value: unknown) => T): Promise<T> {
    return client.get(path, { signal: options.signal, maxResponseBytes: MAX_RESPONSE_BYTES }).then(parse);
  }

  // Validation precedes dispatch; a malformed or lost response cannot prove no
  // effect. Keys belong to explicit user attempts, so this bridge never retries.
  async function command<T>(
    method: "post" | "put" | "delete", options: Request,
    prepare: () => { path: string; body: Record<string, unknown> },
    parse: (value: unknown) => T,
  ): Promise<T> {
    let request: ReturnType<typeof prepare>;
    try { request = prepare(); } catch { throw new RemoteToolMutationError("refused"); }
    try {
      return parse(await client[method](request.path, {
        body: request.body, signal: options.signal, maxResponseBytes: MAX_RESPONSE_BYTES,
      }));
    } catch (error) {
      if (error instanceof ApiClientError && error.kind === "http") {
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

  function catalogCommand(options: RemoteCatalogCommand, action: "authorize" | "revoke") {
    return command(action === "authorize" ? "put" : "delete", options, () => ({
      path: `${sourcePath(options.sourceId)}/catalog-authority`, body: grantBody(options),
    }), (value) => {
      const result = matchRemoteTarget(parseRemoteCatalogMutation(value), options);
      if (result.action !== action || result.requirementId !== options.requirementId) return invalidRemoteResponse();
      return result;
    });
  }

  return Object.freeze({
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
    listRemoteClientOptions(options: RemoteTargetRequest) {
      return get(targetPath(options, "remote-client-options"), options,
        (value) => matchRemoteTarget(parseRemoteClientOptions(value), options));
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
    reviewRemoteCatalogAccess(options: Options<"reviewRemoteCatalogAccess">) {
      const suffix = options.requirementId === undefined ? "" : `/${remoteIdentity(options.requirementId)}`;
      return get(targetPath(options, `catalog-authority${suffix}`), options, (value) => {
        const result = matchRemoteTarget(parseRemoteCatalogAccess(value), options);
        if (options.requirementId !== undefined && result.requirementId !== options.requirementId) return invalidRemoteResponse();
        return result;
      });
    },
    authorizeRemoteCatalog(options: RemoteCatalogCommand) { return catalogCommand(options, "authorize"); },
    revokeRemoteCatalog(options: RemoteCatalogCommand) { return catalogCommand(options, "revoke"); },
    discoverRemoteCatalog(options: Options<"discoverRemoteCatalog">) {
      return command("post", options, () => ({ path: `${sourcePath(options.sourceId)}/catalog-operations`,
        body: { ...grantBody(options), expected_grant_revision: remoteInteger(options.expectedGrantRevision, 1) },
      }), (value) => matchRemoteTarget(parseRemoteCatalogOperation(value), options));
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
  });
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
    endpoint_setting_field: remoteString(options.endpointSettingField, 128), authentication_class: remoteOneOf(options.authenticationClass, ["none", "static_bearer"]),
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
