export type RelevanceAuthorizationRouteState =
  | "not_declared"
  | "not_participating"
  | "unavailable"
  | "permission_needed"
  | "authorized";

export type RelevanceAuthorizationRouteKind =
  | "not_participating"
  | "host_local_projection"
  | "authority_local_provider";

export type RelevanceAuthorizationDisclosureClass =
  | "query_content"
  | "query_vector";

export interface RelevanceAuthorizationFocus {
  readonly sessionId: string;
  readonly turnId?: string;
}

export interface RelevanceAuthorizationRoute {
  readonly sourcePluginId: string;
  readonly authorityId?: string;
  readonly authorityModeId?: string;
  readonly routeKind?: RelevanceAuthorizationRouteKind;
  readonly state: RelevanceAuthorizationRouteState;
  readonly reasonCode?: string;
  readonly authorityScopeDigest?: string;
  readonly disclosureClass?: RelevanceAuthorizationDisclosureClass;
  readonly destinationId?: string;
  readonly dataEgressClass?: string;
}

export interface RelevanceAuthorizationInspection {
  readonly routes: readonly RelevanceAuthorizationRoute[];
}

export type RelevanceMaintenanceAuthorizationState =
  | "unavailable"
  | "permission_needed"
  | "authorized";

export interface RelevanceMaintenanceAuthorizationRoute {
  readonly sourcePluginId: string;
  readonly state: RelevanceMaintenanceAuthorizationState;
  readonly reasonCode?: string;
  readonly authorityId?: string;
  readonly authorityModeId?: string;
  readonly authorityScopeDigest?: string;
  readonly destinationId?: string;
  readonly dataEgressClass?: string;
  readonly embeddingRecipientId?: string;
  readonly embeddingDataEgressClass?: string;
  readonly embeddingTargetDigest?: string;
  readonly embeddingBindingDigest?: string;
  readonly embeddingPermission?: RelevanceEmbeddingPermission;
  readonly settingsReview?: {
    readonly pluginId: string;
    readonly savedVersion: string;
    readonly currentVersion: string;
  };
}

export interface RelevanceEmbeddingPermission {
  readonly includesImages?: boolean;
  readonly callerPluginId: string;
  readonly providerId: string;
  readonly modelId: string;
  readonly dataEgressClass: string;
  readonly authorityScopeDigest: string;
  readonly bindingDigest: string;
}

export interface RelevanceMaintenanceAuthorizationInspection {
  readonly routes: readonly RelevanceMaintenanceAuthorizationRoute[];
}

export type RelevanceAuthorizationMutationFailureOutcome =
  | "conflict"
  | "refused"
  | "outcome_unknown";

/**
 * Grant and revoke commands are never retried automatically. An unknown
 * outcome must be reconciled by explicitly reading the current projection.
 */
export class RelevanceAuthorizationMutationError extends Error {
  readonly outcome: RelevanceAuthorizationMutationFailureOutcome;

  constructor(
    outcome: RelevanceAuthorizationMutationFailureOutcome,
    message: string,
  ) {
    super(message);
    this.name = "RelevanceAuthorizationMutationError";
    this.outcome = outcome;
  }
}

export interface RelevanceAuthorizationOperations {
  inspectRelevanceAuthorizations(options: {
    readonly focus: RelevanceAuthorizationFocus;
    readonly signal?: AbortSignal;
  }): Promise<RelevanceAuthorizationInspection>;

  grantRelevanceAuthorization(options: {
    readonly focus: RelevanceAuthorizationFocus;
    readonly sourcePluginId: string;
    readonly authorityScopeDigest: string;
    readonly authorizeExactScope: true;
    readonly signal?: AbortSignal;
  }): Promise<RelevanceAuthorizationInspection>;

  revokeRelevanceAuthorization(options: {
    readonly focus: RelevanceAuthorizationFocus;
    readonly sourcePluginId: string;
    readonly authorityScopeDigest: string;
    readonly revokeExactScope: true;
    readonly signal?: AbortSignal;
  }): Promise<RelevanceAuthorizationInspection>;

  inspectRelevanceMaintenanceAuthorizations(options?: {
    readonly sourcePluginId?: string;
    readonly signal?: AbortSignal;
  }): Promise<RelevanceMaintenanceAuthorizationInspection>;

  grantRelevanceMaintenanceAuthorization(options: {
    readonly sourcePluginId: string;
    readonly authorityScopeDigest: string;
    readonly authorizeExactScope: true;
    readonly signal?: AbortSignal;
  }): Promise<RelevanceMaintenanceAuthorizationInspection>;

  grantRelevanceEmbeddingAuthorization(options: {
    readonly sourcePluginId: string;
    readonly authorityScopeDigest: string;
    readonly embeddingBindingDigest: string;
    readonly authorizeExactScope: true;
    readonly signal?: AbortSignal;
  }): Promise<RelevanceMaintenanceAuthorizationInspection>;

  revokeRelevanceMaintenanceAuthorization(options: {
    readonly sourcePluginId: string;
    readonly authorityScopeDigest: string;
    readonly revokeExactScope: true;
    readonly signal?: AbortSignal;
  }): Promise<RelevanceMaintenanceAuthorizationInspection>;
}
