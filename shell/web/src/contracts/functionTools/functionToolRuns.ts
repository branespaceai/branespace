import type { AgentSessionTurnSubmissionOutcome, ImportedLocalArtifact } from "../agents/agentic";
import type { FunctionToolGrantOperations } from "./functionToolGrants";
import type { FunctionToolProfileOperations } from "./functionTools";
import type { FunctionToolReceiptOperations } from "./functionToolReceipts";

/** Core proved the submission key was unused after a pre-acceptance database wait. */
export class FunctionToolPreparationStorageBusyError extends Error {}

export interface FunctionToolRunSelection {
  readonly presetId: string;
  readonly presetRevision: string;
  readonly computerAllowance: number;
  readonly delegationLifetimeSeconds: number;
  readonly readRequests?: readonly FunctionToolReadRequests[];
  readonly responseOperators?: readonly string[];
}

export interface FunctionToolReadRequests {
  readonly bindingId: string;
  readonly maximumCallCount: number;
  readonly arguments: readonly Readonly<Record<string, unknown>>[];
}

export const TOOL_REMEMBER_SCOPES = Object.freeze([
  "request", "request_connection", "conversation", "conversation_connection", "profile",
] as const);
export type ToolRememberScope = typeof TOOL_REMEMBER_SCOPES[number];

export interface FunctionToolConsentReview {
  readonly rememberScopes?: readonly ToolRememberScope[];
  readonly reviewId: string;
  readonly fingerprint: string;
  readonly rendering: string;
  readonly expiresAt: string;
}

export interface FunctionToolInitialObservation {
  readonly revision: number;
  readonly state:
    | "preparing"
    | "prepared"
    | "running"
    | "finished"
    | "unavailable"
    | "outcome_unknown";
  readonly jobId: string | null;
  readonly runId: string | null;
  readonly toolPresenterReady: boolean;
  readonly review: FunctionToolConsentReview | null;
}

export interface FunctionToolOperationObservation {
  readonly revision: number;
  readonly state:
    | "idle"
    | "pending"
    | "approved"
    | "denied"
    | "expired"
    | "invalidated"
    | "unavailable"
    | "outcome_unknown"
    | "closed";
  readonly review: FunctionToolConsentReview | null;
}

export interface ComputerArtifactConsentReview extends Omit<FunctionToolConsentReview, "rememberScopes"> {
  readonly stage: "read" | "disclose";
}

export interface ComputerArtifactObservation {
  readonly revision: number;
  readonly state: FunctionToolOperationObservation["state"];
  readonly review: ComputerArtifactConsentReview | null;
}

export type FunctionToolDecisionState =
  | "pending"
  | "rejected"
  | "initialized"
  | "approved"
  | "denied"
  | "expired"
  | "invalidated"
  | "already_decided"
  | "unavailable"
  | "outcome_unknown";

export type FunctionToolRetirementState =
  | "retired"
  | "unavailable"
  | "outcome_unknown";

type TurnRequest = {
  readonly sessionId: string;
  readonly turnId: string;
  readonly signal?: AbortSignal;
};
type ObservationRequest = TurnRequest & {
  readonly afterRevision?: number;
  readonly waitMilliseconds?: number;
};
type DecisionRequest = TurnRequest & {
  readonly reviewId: string;
  readonly decision: "approve" | "deny";
};

/** Conversation-bound controls; no proof, key, packet or generic invocation escapes. */
export interface FunctionToolConversationOperations
  extends Pick<FunctionToolProfileOperations, "listFunctionToolProfiles">,
    Pick<FunctionToolGrantOperations, "inspectFunctionToolGrants" | "refreshFunctionToolCatalogs">,
    FunctionToolReceiptOperations {
  submit(
    options: FunctionToolRunSelection & {
      readonly sessionId: string;
      readonly goalTextBlocks: readonly string[];
      readonly attachments?: readonly ImportedLocalArtifact[];
      readonly attachmentEgressConfirmed?: boolean;
      readonly signal?: AbortSignal;
    },
  ): Promise<AgentSessionTurnSubmissionOutcome>;
  /** Read the exact uncertain submission retained by this view; never replay it. */
  recoverSubmission(options: {
    readonly sessionId: string;
    readonly signal?: AbortSignal;
  }): Promise<AgentSessionTurnSubmissionOutcome | null>;
  /** Attach through the original receipt and live presenter only.
   * An unattached view has no submission handoff. Pending approvals are observed independently. */
  recoverQueuedTurn?(options: TurnRequest): Promise<"attached" | "pending" | "unattached">;
  observeInitial(
    options: ObservationRequest,
  ): Promise<FunctionToolInitialObservation>;
  decideInitial(options: DecisionRequest): Promise<FunctionToolDecisionState>;
  observeOperation(
    options: ObservationRequest,
  ): Promise<FunctionToolOperationObservation>;
  decideOperation(options: DecisionRequest & { readonly rememberScope?: ToolRememberScope }): Promise<FunctionToolDecisionState>;
  observeComputerArtifact?(options: ObservationRequest): Promise<ComputerArtifactObservation>;
  decideComputerArtifact?(options: DecisionRequest): Promise<FunctionToolDecisionState>;
  retireToolPresenter(
    options: TurnRequest,
  ): Promise<FunctionToolRetirementState>;
  forgetTurn(options: TurnRequest): void;
  clear(): void;
}
