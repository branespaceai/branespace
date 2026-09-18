export interface DefaultConnectionCredentialStatus {
  readonly schemaVersion: 1;
  readonly connectionTypeId: string;
  readonly requirementName: string;
  readonly configured: boolean;
}

export type DefaultConnectionCredentialMutation = "created" | "rotated";
export type ManagedProfileReconciliation =
  | "completed"
  | "not_applicable"
  | "required";

export interface DefaultConnectionCredentialMutationResult {
  readonly schemaVersion: 2;
  readonly connectionTypeId: string;
  readonly requirementName: string;
  readonly configured: true;
  readonly operation: DefaultConnectionCredentialMutation;
  readonly managedProfileReconciliation: ManagedProfileReconciliation;
}

export type DefaultConnectionCredentialMutationFailureOutcome =
  | "refused"
  | "outcome_unknown";

/**
 * Classifies whether a failed credential command is proven not to have run or
 * may already have changed the protected credential. The message is bounded
 * and never includes submitted credential material.
 */
export class DefaultConnectionCredentialMutationError extends Error {
  readonly outcome: DefaultConnectionCredentialMutationFailureOutcome;

  constructor(
    outcome: DefaultConnectionCredentialMutationFailureOutcome,
    message: string,
  ) {
    super(message);
    this.name = "DefaultConnectionCredentialMutationError";
    this.outcome = outcome;
  }
}

export interface DefaultConnectionCredentialOperations {
  inspectDefaultConnectionCredential(options: {
    readonly connectionTypeId: string;
    readonly requirementName: string;
    readonly signal?: AbortSignal;
  }): Promise<DefaultConnectionCredentialStatus>;

  configureDefaultConnectionCredential(options: {
    readonly connectionTypeId: string;
    readonly requirementName: string;
    readonly secretValue: string;
    readonly signal?: AbortSignal;
  }): Promise<DefaultConnectionCredentialMutationResult>;
}
