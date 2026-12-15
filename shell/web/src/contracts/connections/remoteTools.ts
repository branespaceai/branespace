export type RemoteAuthenticationClass = "none" | "static_bearer" | "oauth_bearer";

export interface RemoteSource {
  readonly sourceId: string;
  readonly originClass: "plugin_facet" | "custom_brane";
  readonly publicName: string;
  readonly state: "declared" | "active" | "disabled" | "deleted";
  readonly revision: number | null;
  readonly connectionTypeId: string;
  readonly endpointSettingField: string;
  readonly authenticationClass: RemoteAuthenticationClass;
  readonly connectionId: string | null;
  readonly ownerPluginId: string | null;
}

export interface RemoteSourcePage {
  readonly sources: readonly RemoteSource[];
  readonly limit: number;
  readonly returnedCount: number;
  readonly nextAfterSourceId: string | null;
}

export interface RemoteSourceMutation {
  readonly source: RemoteSource;
  readonly duplicate: boolean;
}

export interface RemoteTarget {
  readonly sourceId: string;
  readonly connectionId: string;
}

export interface RemoteClientOption {
  readonly optionId: string;
  readonly clientId: string;
  readonly publicName: string;
  readonly providerPluginId: string;
}

export interface RemoteClientOptions extends RemoteTarget {
  readonly snapshotId: string;
  readonly sourcePublicName: string;
  readonly authenticationClass: RemoteAuthenticationClass;
  readonly options: readonly RemoteClientOption[];
  readonly selectionRevision: number;
  readonly expiresInSeconds: number;
  /** Disclosure only. Review catalog access again after saving the selection for an actionable requirement. */
  readonly renewal?: RemoteCatalogAccess;
}

export interface RemoteClientSelection extends RemoteTarget {
  readonly selectionId: string | null;
  readonly revision: number;
  readonly state: "unselected" | "selected" | "cleared";
  readonly clientId: string | null;
  readonly providerPluginId: string | null;
}

export interface RemoteClientSelectionMutation {
  readonly selection: RemoteClientSelection;
  readonly duplicate: boolean;
}

/** Core-derived review; this is never an authority selected by the Shell. */
export interface StaticMcpRecipientReview {
  readonly schema_id: "agent.tool.static_mcp_recipient_review.v1";
  readonly schema_version: 1;
  readonly authority_requirement_id: string;
  readonly acceptance_digest: string;
  readonly canonical_request_digest: string;
  readonly trusted_rendering_digest: string;
  readonly fingerprint: string;
  readonly issued_at: string;
  readonly expires_at: string;
  readonly rendering: string;
}

export interface RemoteCatalogAccess extends RemoteTarget {
  readonly requirementId: string;
  readonly clientId: string;
  readonly endpoint: string;
  readonly authenticationClass: RemoteAuthenticationClass;
  readonly recipientReview?: StaticMcpRecipientReview;
  readonly selectionRevision: number;
  readonly grantRevision: number | null;
  readonly grantStatus: "missing" | "active" | "revoked";
  readonly callerPluginId: string;
  readonly capabilityName: "mcp.catalog.read";
  readonly riskClass: "high" | "critical";
  readonly authorityScopeDigest: string;
  readonly providerId: string;
  readonly providerPluginId: string;
  readonly networkPolicyClass: string;
  readonly dataEgressClass: string;
  readonly expiresInSeconds: number;
}

export interface RemoteCatalogAccessMutation extends RemoteTarget {
  readonly requirementId: string;
  readonly action: "authorize" | "revoke";
  readonly duplicate: boolean;
}

/** A fresh review may have a new handle and expiry while describing the same access. */
export function sameCatalogAccess(left: RemoteCatalogAccess, right: RemoteCatalogAccess): boolean {
  return left.sourceId === right.sourceId && left.connectionId === right.connectionId &&
    left.authorityScopeDigest === right.authorityScopeDigest && left.selectionRevision === right.selectionRevision &&
    left.grantRevision === right.grantRevision && left.grantStatus === right.grantStatus &&
    left.endpoint === right.endpoint && left.clientId === right.clientId &&
    left.authenticationClass === right.authenticationClass && left.providerPluginId === right.providerPluginId &&
    left.providerId === right.providerId && left.callerPluginId === right.callerPluginId &&
    left.networkPolicyClass === right.networkPolicyClass && left.dataEgressClass === right.dataEgressClass &&
    left.riskClass === right.riskClass;
}

export interface RemoteCatalogOperation extends RemoteTarget {
  readonly operationId: string;
  readonly status: "reserved" | "dispatch_started" | "observed" | "rejected" | "unavailable";
  readonly dispatchStatus: "started" | "not_started" | "unknown";
  readonly diagnosticCode: "provider_unavailable" | "catalog_invalid" |
    "catalog_limit_exceeded" | "endpoint_rejected" | "authorization_required" |
    "credential_reflection_blocked" | null;
  readonly expiresAtEpochMs: number | null;
  readonly duplicate: boolean;
  readonly catalogAvailable: boolean;
  /** Recorded discovery counts; unavailable in older Core projections. */
  readonly acceptedCount?: number | null;
  readonly rejectedCount?: number | null;
}

export interface RemoteCatalogLatest extends RemoteTarget {
  readonly operation: RemoteCatalogOperation | null;
}

interface RemoteRequest {
  readonly signal?: AbortSignal;
}

export interface RemoteTargetRequest extends RemoteTarget, RemoteRequest {}

export type RemoteCatalogLoadState = "permission_required" | "client_selection_required" |
  "oauth_reauthorization_required" | "oauth_recovery_required" | "catalog_caller_unavailable" |
  "outcome_unknown" | "unavailable" | "conflict" | "busy";

/** Presentation of existing Core command outcomes; never an approval or retry grant. */
export class RemoteCatalogLoadError extends Error {
  constructor(readonly state: RemoteCatalogLoadState, readonly rejectedOperation?: RemoteCatalogOperation) {
    super({
      permission_required: "Allow this connection to share its tool list before loading tools.",
      client_selection_required: "Confirm this connection’s connection method before loading tools.",
      oauth_reauthorization_required: "Sign in to this connection again before loading tools.",
      oauth_recovery_required: "Sign-in renewal could not be confirmed. Check this connection’s sign-in status.",
      catalog_caller_unavailable: "Tool discovery is unavailable. Review the Remote Tool Catalog Caller plugin in Settings → Plugins.",
      outcome_unknown: "The tool refresh result is unknown. Open connection setup to inspect the saved result.",
      unavailable: "Tools could not be loaded. Check this connection or try loading its tools again.",
      conflict: "This connection changed while loading tools. Open connection setup to review its current settings.",
      busy: "This connection’s tools are already being loaded. Wait for that check to finish.",
    }[state]);
    this.name = "RemoteCatalogLoadError";
  }
}

export interface RemoteSourceCreate extends RemoteRequest {
  readonly connectionId: string;
  readonly publicName: string;
  readonly endpointSettingField: string;
  readonly authenticationClass: RemoteAuthenticationClass;
  readonly idempotencyKey: string;
}

export interface RemoteSourceTransition extends RemoteRequest {
  readonly sourceId: string;
  readonly expectedRevision: number;
  readonly idempotencyKey: string;
}

export interface RemoteClientClear extends RemoteTargetRequest {
  readonly expectedRevision: number;
  readonly idempotencyKey: string;
}

export interface RemoteClientSave extends RemoteClientClear {
  readonly snapshotId: string;
  readonly optionId: string;
}

export interface RemoteCatalogCommand extends RemoteTargetRequest {
  readonly requirementId: string;
  readonly expectedSelectionRevision: number;
  readonly expectedGrantRevision: number | null;
  readonly idempotencyKey: string;
}

export interface RemoteCatalogAuthorization extends RemoteCatalogCommand {
  readonly recipientReview?: StaticMcpRecipientReview;
}

export interface RemoteCatalogDiscover extends RemoteCatalogCommand {
  readonly expectedGrantRevision: number;
}

export class RemoteCatalogAccessReviewError extends Error {
  constructor(readonly reason: "client_selection_required" | "oauth_reauthorization_required" | "catalog_caller_unavailable") {
    super(reason === "client_selection_required"
      ? "The connection changed. Review and confirm its connection method before reviewing catalog access."
      : reason === "oauth_reauthorization_required"
        ? "The connection changed since this account was authorized. Review sign-in and sign in again for the current connection."
        : "Catalog access needs an active, current Core Remote Tool Catalog Caller plugin. Open System → Settings → Plugins to review its installation, enable it, and activate its release. Then return here and review catalog access again. Your saved connection and sign-in are kept.");
    this.name = "RemoteCatalogAccessReviewError";
  }
}

export class RemoteToolMutationError extends Error {
  constructor(
    readonly outcome: "refused" | "conflict" | "outcome_unknown",
    readonly reason?: "oauth_runtime_unavailable" | "review_expired_after_refresh" | "oauth_recovery_required",
  ) {
    super(outcome === "refused" && reason === "oauth_runtime_unavailable"
      ? "OAuth sign-in support is unavailable. In System → Settings → Plugins, make sure an OAuth sign-in plugin is installed, enabled and activated. Complete any requested restart, then retry MCP setup. Your saved connection will be reused."
      : outcome === "outcome_unknown" && reason === "oauth_recovery_required"
        ? "Tool discovery did not start because sign-in renewal could not be confirmed. Check the sign-in result before continuing."
      : outcome === "outcome_unknown"
      ? "The request result is unknown. Inspect the saved state before continuing."
      : outcome === "conflict"
        ? "The saved state changed. Refresh and review it before continuing."
        : "The request was not accepted.");
    this.name = "RemoteToolMutationError";
  }
}

/** Fixed local Core routes; callers cannot supply endpoints or HTTP headers. */
export interface RemoteToolOperations {
  listRemoteSources(options?: RemoteRequest & {
    readonly limit?: number;
    readonly afterSourceId?: string;
  }): Promise<RemoteSourcePage>;
  inspectRemoteSource(options: RemoteRequest & { readonly sourceId: string }): Promise<RemoteSource>;
  createRemoteSource(options: RemoteSourceCreate): Promise<RemoteSourceMutation>;
  updateRemoteSource(options: RemoteSourceCreate & RemoteSourceTransition): Promise<RemoteSourceMutation>;
  disableRemoteSource(options: RemoteSourceTransition): Promise<RemoteSourceMutation>;
  deleteRemoteSource(options: RemoteSourceTransition): Promise<RemoteSourceMutation>;
  listRemoteClientOptions(options: RemoteTargetRequest & { readonly includeGatewayRenewal?: boolean }): Promise<RemoteClientOptions>;
  inspectRemoteClientSelection(options: RemoteTargetRequest): Promise<RemoteClientSelection>;
  saveRemoteClientSelection(options: RemoteClientSave): Promise<RemoteClientSelectionMutation>;
  clearRemoteClientSelection(options: RemoteClientClear): Promise<RemoteClientSelectionMutation>;
  reviewRemoteCatalogAccess(options: RemoteTargetRequest & {
    readonly requirementId?: string;
  }): Promise<RemoteCatalogAccess>;
  authorizeRemoteCatalog(options: RemoteCatalogAuthorization): Promise<RemoteCatalogAccessMutation>;
  revokeRemoteCatalog(options: RemoteCatalogCommand): Promise<RemoteCatalogAccessMutation>;
  discoverRemoteCatalog(options: RemoteCatalogDiscover): Promise<RemoteCatalogOperation>;
  /** Explicit Load/Refresh action. Reuses current contents and existing exact grants. */
  loadRemoteCatalog(options: RemoteTargetRequest & {
    readonly refresh?: boolean;
    readonly expectedAccess?: RemoteCatalogAccess;
  }): Promise<RemoteCatalogOperation>;
  inspectLatestRemoteCatalog(options: RemoteTargetRequest): Promise<RemoteCatalogLatest>;
  inspectRemoteCatalogOperation(options: RemoteTargetRequest & {
    readonly operationId: string;
  }): Promise<RemoteCatalogOperation>;
}
