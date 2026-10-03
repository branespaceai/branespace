import type { AgentSessionTurn, AgentSessionTurnState } from "../agents/agentic";
import {
  CONTEXTUAL_FUNCTION_TOOLS,
  OPTIONAL_CONTEXT_FUNCTION_TOOLS,
  INSTRUCTION_CONTEXT_FUNCTION_TOOLS,
  UNIFIED_FUNCTION_TOOLS,
  TEXT_FUNCTION_TOOLS,
} from "./functionTools";

export function isFunctionToolSessionTurn(turn: AgentSessionTurn): boolean {
  return (
    turn.executionProfile === TEXT_FUNCTION_TOOLS ||
    turn.executionProfile === CONTEXTUAL_FUNCTION_TOOLS ||
    turn.executionProfile === OPTIONAL_CONTEXT_FUNCTION_TOOLS ||
    turn.executionProfile === INSTRUCTION_CONTEXT_FUNCTION_TOOLS ||
    turn.executionProfile === UNIFIED_FUNCTION_TOOLS
  );
}

/** Metadata-only durable observations; no tool arguments or results. */
export interface FunctionToolReceipt {
  readonly attemptId: string;
  readonly moveId: string | null;
  readonly sourceModelMoveId: string;
  readonly sequence: number;
  readonly displayName: string;
  readonly bindingDigest: string | null;
  readonly sourceClass: "remote_mcp" | "typed_capability" | null;
  readonly sourceId: string | null;
  readonly connectionBindingDigest: string | null;
  readonly settlement: "succeeded" | "failed";
  readonly effectCertainty: "no_effect" | "confirmed";
  readonly stage:
    | "proposal"
    | "binding"
    | "authorization"
    | "connection"
    | "dispatch"
    | "response";
  readonly reasonCode: string | null;
  readonly recovery:
    | "repair_arguments"
    | "engine_may_replan"
    | "tool_disabled_for_run"
    | "user_action_required"
    | "stop";
  readonly nextAction:
    | "none"
    | "inspect_run"
    | "revise_request"
    | "review_tool_settings"
    | "review_authorization";
  readonly observedAt: string;
  readonly settledAt: string | null;
  readonly rejectedAt: string | null;
}

export interface NativeToolActivity {
  readonly kind:
    | "web_search"
    | "image_generation"
    | "computer_execution"
    | "computer_artifact_acquisition";
  readonly succeeded: number;
  readonly unsuccessful: number;
  readonly unresolved: number;
}

export interface FunctionToolReceiptPage {
  readonly sessionId: string;
  readonly turnId: string;
  readonly state: AgentSessionTurnState;
  readonly revision: number;
  readonly executionProfile: string;
  readonly jobId: string | null;
  readonly runId: string | null;
  readonly invocationId: string | null;
  readonly runClassification:
    | "running"
    | "completed"
    | "failed"
    | "cancelled"
    | "outcome_unknown"
    | "unavailable"
    | "structural_invalid"
    | null;
  readonly knownAttemptCount: number;
  readonly knownUnsuccessfulCount: number;
  readonly completedWithToolLimitations: boolean;
  readonly nativeToolActivity: readonly NativeToolActivity[];
  readonly items: readonly FunctionToolReceipt[];
  readonly nextAfterSequence: number | null;
}

export interface FunctionToolReceiptOperations {
  getTurnReceipts(options: {
    readonly sessionId: string;
    readonly turnId: string;
    readonly afterSequence?: number;
    readonly pageLimit?: number;
    readonly signal?: AbortSignal;
  }): Promise<FunctionToolReceiptPage>;
}
