import type { FunctionToolProfile } from "./functionTools";

export interface RememberedToolConsent {
  readonly consentId: string;
  readonly profileId: string;
  readonly conversationId: string | null;
  readonly revision: number;
  readonly state: "active" | "revoked";
  readonly scope: "conversation" | "profile";
  readonly toolName: string;
  readonly sourceId: string;
}
export interface RememberedToolConsentOperations {
  listRememberedToolConsents(options: { presetId: string; afterId?: string; signal?: AbortSignal }): Promise<{ approvals: readonly RememberedToolConsent[]; nextCursor: string | null }>;
  revokeRememberedToolConsent(options: { presetId: string; consentId: string; expectedRevision: number; signal?: AbortSignal }): Promise<RememberedToolConsent>;
}

export type FunctionToolGrantRole =
  | "model_tools"
  | "conversation_context"
  | "context_compaction"
  | "compaction_summary"
  | "agent_use"
  | "leaf_effect"
  | "native_image_generation"
  | "native_web_search"
  | "memory_retention"
  | "memory_embedding";

export interface FunctionToolGrantRequirement {
  readonly requirementId: string;
  readonly role: FunctionToolGrantRole;
  readonly grant: {
    readonly callerPluginId: string;
    readonly capabilityName: string;
    readonly riskClass: "low" | "medium" | "high" | "critical";
    readonly authorityScopeSchemaId: string;
    readonly authorityScopeDigest: string;
  };
  readonly grantStatus: "missing" | "active" | "revoked" | "historical";
  readonly grantRevision: number | null;
  readonly toolBindingId: string | null;
  readonly destination: string;
  readonly effectClass: string;
  readonly dataEgressClass: string;
  readonly operationApprovalClass: "per_operation" | "run_delegated" | null;
  readonly revocationScope: "all_exact_grant_dependents";
  readonly authenticationClass: "none" | "static_bearer" | "oauth_bearer" | null;
}

export interface FunctionToolGrantReview {
  readonly grantRequirementsSnapshotId: string;
  readonly presetId: string;
  readonly presetRevision: string;
  readonly bindingDigest: string;
  readonly requirements: readonly FunctionToolGrantRequirement[];
  readonly expiresInSeconds: number;
  readonly presenterSessionId: string;
  readonly computerSelectionId: string;
  readonly computerResourceReference: string;
  readonly computerDisplayLabel: string;
  readonly computerAllowance: number;
  readonly delegationLifetimeSeconds: number;
  readonly predicateCount: 1;
  readonly computerApprovalClass: "per_operation";
}

export interface FunctionToolGrantMutation {
  readonly presetId: string;
  readonly presetRevision: string;
  readonly operation: "authorize_all" | "revoke";
  readonly duplicate: boolean;
}

export class FunctionToolGrantMutationError extends Error {
  constructor(readonly state: "refused" | "conflict" | "outcome_unknown") {
    super("Profile permission command could not be confirmed.");
    this.name = "FunctionToolGrantMutationError";
  }
}

/** Core requires review of saved tools or their model provider before access. */
export class FunctionToolProfileToolsChangedError extends Error {
  constructor() {
    super("Tools or their model provider changed. Review and save this profile’s tools before continuing.");
    this.name = "FunctionToolProfileToolsChangedError";
  }
}

type Request = { readonly signal?: AbortSignal; readonly presetId: string };
type AccessQuery = Request & {
  readonly expectedRevision: string;
  readonly computerAllowance: number;
  readonly delegationLifetimeSeconds: number;
};
export class FunctionToolCatalogReadinessError extends Error {
  constructor(
    readonly state: "unavailable" | "expired" | "authorization_required" | "client_selection_required" | "oauth_reauthorization_required" | "oauth_recovery_required" | "catalog_caller_unavailable" | "conflict" | "outcome_unknown",
    readonly idempotencyKey?: string,
    readonly target?: { readonly sourceId: string; readonly connectionId: string },
  ) {
    super({
      expired: "Tool information has expired. Refresh tools to review current permissions.",
      unavailable: "Tool options could not be refreshed. Check the connection's Tools setup before continuing.",
      authorization_required: "Catalog access is required. Review access in the connection's Tools setup before continuing.",
      client_selection_required: "The connection changed. Open its Tools setup and confirm the connection method, then review profile permissions again.",
      oauth_reauthorization_required: "The connection changed since this account was authorized. Open its Tools setup and sign in again, then review profile permissions again.",
      oauth_recovery_required: "The connection’s sign-in renewal could not be confirmed, so its tools were not refreshed. Open connection setup and choose “Check sign-in result”, then review profile permissions again.",
      catalog_caller_unavailable: "Catalog access needs an active, current Core Remote Tool Catalog Caller plugin. Open System → Settings → Plugins to review its installation, enable it, and activate its release. Then review profile permissions again.",
      conflict: "The profile or connection changed. Review the current selection before continuing.",
      outcome_unknown: "The tool refresh result is unknown. Inspect the connection's Tools setup before continuing.",
    }[state]);
    this.name = "FunctionToolCatalogReadinessError";
  }
}
type Command = Request & {
  readonly expectedPresetRevision: string;
  readonly idempotencyKey: string;
};
export interface FunctionToolGrantOperations extends RememberedToolConsentOperations {
  /** A live count, or the last explicit review when Core only supports on-demand checks. */
  inspectFunctionToolAccessStatus?(options: AccessQuery): Promise<number | { readonly lastReviewedPending: number | null }>;
  refreshFunctionToolCatalogs(
    options: Request & {
      readonly expectedRevision: string;
      /** Send-only hint; Core still admits the Run using current authority. */
      readonly reuseRecentReadiness?: boolean;
    },
  ): Promise<void>;
  inspectFunctionToolGrants(options: AccessQuery & { readonly profile?: FunctionToolProfile }): Promise<FunctionToolGrantReview>;
  authorizeFunctionToolGrants(
    options: Command & { readonly snapshotId: string },
  ): Promise<FunctionToolGrantMutation>;
  revokeFunctionToolGrant(
    options: Command & {
      readonly requirementId: string;
      readonly expectedGrantRevision: number;
    },
  ): Promise<FunctionToolGrantMutation>;
}
