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
    readonly reason?: "oauth_runtime_unavailable" | "review_expired_after_refresh",
  ) {
    super(outcome === "refused" && reason === "oauth_runtime_unavailable"
      ? "OAuth sign-in support is not loaded or current in this Core process. Review its plugin in Settings → Plugins. If a development-server restart is pending, restart Core before retrying MCP setup. Your saved connection will be reused."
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
  listRemoteClientOptions(options: RemoteTargetRequest): Promise<RemoteClientOptions>;
  inspectRemoteClientSelection(options: RemoteTargetRequest): Promise<RemoteClientSelection>;
  saveRemoteClientSelection(options: RemoteClientSave): Promise<RemoteClientSelectionMutation>;
  clearRemoteClientSelection(options: RemoteClientClear): Promise<RemoteClientSelectionMutation>;
  reviewRemoteCatalogAccess(options: RemoteTargetRequest & {
    readonly requirementId?: string;
  }): Promise<RemoteCatalogAccess>;
  authorizeRemoteCatalog(options: RemoteCatalogAuthorization): Promise<RemoteCatalogAccessMutation>;
  revokeRemoteCatalog(options: RemoteCatalogCommand): Promise<RemoteCatalogAccessMutation>;
  discoverRemoteCatalog(options: RemoteCatalogDiscover): Promise<RemoteCatalogOperation>;
  inspectLatestRemoteCatalog(options: RemoteTargetRequest): Promise<RemoteCatalogLatest>;
  inspectRemoteCatalogOperation(options: RemoteTargetRequest & {
    readonly operationId: string;
  }): Promise<RemoteCatalogOperation>;
}
