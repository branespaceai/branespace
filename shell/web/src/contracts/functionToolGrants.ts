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
  readonly grantStatus: "missing" | "active" | "revoked";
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

type Request = { readonly signal?: AbortSignal; readonly presetId: string };
type Command = Request & {
  readonly expectedPresetRevision: string;
  readonly idempotencyKey: string;
};
export interface FunctionToolGrantOperations extends RememberedToolConsentOperations {
  inspectFunctionToolGrants(
    options: Request & {
      readonly expectedRevision: string;
      readonly computerAllowance: number;
      readonly delegationLifetimeSeconds: number;
    },
  ): Promise<FunctionToolGrantReview>;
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
