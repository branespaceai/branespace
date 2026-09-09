export type OAuthLifecycle = "absent" | "authorizing" | "ready" | "refreshing" |
  "action_required" | "disconnected" | "revoked" | "outcome_unknown";

export interface OAuthAuthorizationStatus {
  readonly connectionId: string;
  readonly authorizationId: string | null;
  readonly lifecycleState: OAuthLifecycle;
  readonly authorizationRevision: number;
  readonly leaseGeneration: number;
  readonly operationId: string | null;
  readonly operationDeadlineEpochMs: number | null;
  readonly operationStage: string | null;
  readonly outcome: "no_effect" | "succeeded" | "action_required" | "outcome_unknown" | null;
  readonly disconnectPending: boolean;
  readonly generation: number | null;
  readonly credentialRevision: number | null;
  readonly expiresAtEpochMs: number | null;
  readonly refreshAvailable: boolean;
}

export interface OAuthConnectionOperations {
  inspectOAuthAuthorization(options: {
    readonly connectionId: string;
    readonly signal?: AbortSignal;
  }): Promise<OAuthAuthorizationStatus>;
  inspectOAuthSetup(options: OAuthTarget): Promise<OAuthSetupView>;
  prepareOAuthSetup(options: OAuthTarget & {
    readonly sourceId: string;
    readonly expectedSourceRevision: number | null;
    readonly consumerClass?: "remote_mcp" | "typed_capability";
    readonly replaceExisting: boolean;
  }): Promise<OAuthSetupView>;
  selectOAuthSetup(options: OAuthTarget & {
    readonly requestId: string;
    readonly optionId: string;
    readonly allowRefresh: boolean;
  }): Promise<OAuthSetupView>;
  decideOAuthSetup(options: OAuthTarget & {
    readonly requestId: string;
    readonly review: OAuthReview;
    readonly decision: "approve" | "deny";
  }): Promise<OAuthSetupView>;
  disconnectOAuth(options: OAuthTarget & {
    readonly authorizationId: string;
    readonly expectedAuthorizationRevision: number;
    readonly expectedLeaseGeneration: number;
  }): Promise<OAuthAuthorizationStatus>;
  reconcileOAuth(options: OAuthTarget & { readonly operationId: string }): Promise<OAuthAuthorizationStatus>;
  cancelOAuth(options: OAuthTarget & { readonly operationId: string }): Promise<OAuthAuthorizationStatus>;
}

export interface OAuthTarget {
  readonly connectionId: string;
  readonly signal?: AbortSignal;
}

/** Exact host review metadata. The trusted Shell renders display_text verbatim. */
export interface OAuthReview {
  readonly phase: "metadata_discovery" | "browser_ceremony";
  readonly approval_id: string;
  readonly operation_id: string;
  readonly authorization_id: string;
  readonly challenge_id: string;
  readonly approval_record_digest: string;
  readonly trusted_rendering_digest: string;
  readonly options_snapshot_id: string;
  readonly options_snapshot_digest: string;
  readonly presenter_session_id: string;
  readonly nonce: string;
  readonly issued_at_epoch_ms: number;
  readonly expires_at_epoch_ms: number;
  readonly fingerprint: string;
  readonly rendering_schema_id: string;
  readonly display_text: string;
}

export interface OAuthSetupView {
  readonly connectionId: string;
  readonly requestId: string | null;
  readonly step: "idle" | "registration" | "options" | "review";
  readonly registrationOptions?: {
    readonly expiresAtEpochMs: number;
    readonly items: readonly {
      readonly optionId: string; readonly registrationId: string;
      readonly clientId: string; readonly issuer: string; readonly protectedResource: string;
    }[];
  } | null;
  readonly options: {
    readonly expiresAtEpochMs: number;
    readonly items: readonly { readonly optionId: string; readonly adapterId: string }[];
  } | null;
  readonly review: OAuthReview | null;
}
