import type { AgentSessionTurnSubmissionOutcome, ImportedLocalArtifact } from "../agents/agentic";
import type { FunctionToolReadRequests } from "../functionTools/functionToolRuns";
import type { RoutingProfileOperations, RoutingTargetFamily } from "./routingProfiles";

export type RoutingSubmissionState = "reserved" | "classifying" | "selected" | "dispatching" | "submitted" | "failed" | "outcome_unknown" | "cancelled";
export interface RoutingTarget {
  readonly alias: string;
  readonly family: RoutingTargetFamily;
  readonly presetId: string;
  readonly presetRevision: string;
}
/** Canonical content-free route provenance; execution remains an ordinary turn. */
export interface RoutingSubmission {
  readonly attemptId: string;
  readonly sessionId: string;
  readonly routerProfileId: string;
  readonly routerProfileRevision: string;
  readonly revision: number;
  readonly state: RoutingSubmissionState;
  readonly reasonCode: string | null;
  readonly selectedTarget: RoutingTarget | null;
  readonly routerInvocationId: string | null;
  readonly classifierInvocationId: string | null;
  readonly contextCompaction?: { readonly timestamp: string; readonly progress: Readonly<Record<string, unknown>> } | null;
  readonly submission: AgentSessionTurnSubmissionOutcome | null;
}

export interface RoutingTurnInput {
  readonly sessionId: string;
  readonly routerProfileId: string;
  readonly expectedRevision: string;
  readonly goalTextBlocks: readonly string[];
  readonly attachments?: readonly ImportedLocalArtifact[];
  readonly attachmentEgressConfirmed?: boolean;
  readonly computerAllowance: number;
  readonly delegationLifetimeSeconds: number;
  readonly readRequests?: readonly FunctionToolReadRequests[];
  readonly responseOperators?: readonly string[];
  readonly signal?: AbortSignal;
}

type Request = { readonly sessionId: string; readonly signal?: AbortSignal };
export interface RoutingConversationOperations {
  readonly profiles: RoutingProfileOperations;
  submit(options: RoutingTurnInput): Promise<RoutingSubmission>;
  /** Observe the original retained submission; never resubmit or classify again. */
  recover(options: Request): Promise<RoutingSubmission | null>;
  /** Release only this view's canonical unknown receipt after explicit acknowledgement; no HTTP effect. */
  acknowledgeUnknown(options: { readonly sessionId: string; readonly attemptId: string }): void;
  cancel(options: Request & { readonly attemptId: string }): Promise<RoutingSubmission>;
  /** Read provenance after reopening. Direct turns return null; this grants no custody. */
  inspectTurn(options: Request & { readonly turnId: string }): Promise<RoutingSubmission | null>;
  clear(): void;
}
