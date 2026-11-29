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
  readonly diagnosticCode?: "scope_changed" | "token_rejected" | "exchange_outcome_unknown" | "refresh_outcome_unknown" | null;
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
    readonly configureClient?: boolean;
  }): Promise<OAuthSetupView>;
  selectOAuthSetup(options: OAuthTarget & {
    readonly requestId: string;
    readonly optionId: string;
    readonly allowRefresh: boolean;
    readonly clientSetupInput?: OAuthClientSetupInput;
    readonly expectedClientSetupId?: string;
  }): Promise<OAuthSetupView>;
  decideOAuthSetup(options: OAuthTarget & {
    readonly requestId: string;
    readonly review: OAuthReview | OAuthClientSetupView;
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

export type OAuthClientSetupInput = { readonly cancel: true } | { readonly issuer: string } | {
  readonly method: "metadata_document" | "dynamic" | "manual";
  readonly client_id: string | null;
  readonly metadata_uri: string;
  readonly scopes: readonly string[];
  readonly adapter_release?: string;
};

export interface OAuthClientSetupView {
  readonly operation_id: string;
  readonly record_digest: string;
  readonly rendering_digest: string;
  readonly state: "metadata_review" | "reading_metadata" | "issuer_selection" | "client_configuration" | "registration_review" | "registering" | "ready" | "declined" | "failed_no_effect" | "outcome_unknown";
  readonly configuration?: {
    readonly adapters?: readonly { readonly adapter_id: string; readonly release_digest: string }[];
    readonly issuers: readonly string[];
    readonly issuer: string | null;
    readonly methods: readonly ("metadata_document" | "dynamic" | "manual")[];
    readonly metadata_uri: string;
    readonly scopes: readonly string[];
  } | null;
  readonly display_text: string;
  readonly presenter_session_id: string;
  readonly host_generation_id: string;
  readonly nonce: string;
  readonly issued_at_epoch_ms: number;
  readonly expires_at_epoch_ms: number;
  readonly reason: string | null;
}

export interface OAuthSetupView {
  readonly connectionId: string;
  readonly requestId: string | null;
  readonly step: "idle" | "registration_required" | "client_setup" | "registration" | "options" | "review";
  readonly clientSetup?: OAuthClientSetupView | null;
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
