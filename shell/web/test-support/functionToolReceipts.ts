import type {
  AgentSessionTurn,
  AgentSessionView,
} from "../src/contracts/agents/agentic";
import type { FunctionToolReceiptPage } from "../src/contracts/functionTools/functionToolReceipts";
import { TEXT_FUNCTION_TOOLS } from "../src/contracts/functionTools/functionTools";

export const receiptId = (n: number) =>
  `${String(n).padStart(8, "0")}-0000-4000-8000-000000000001`;
const at = "2026-09-08T10:01:00+00:00";
export const receiptTurn: AgentSessionTurn = {
  sessionId: receiptId(1),
  turnId: receiptId(2),
  executionProfile: TEXT_FUNCTION_TOOLS,
  state: "completed",
  revision: 4,
  selection: {
    presetDisplayName: "Deleted tool Profile",
    presetId: "preset_" + "1".repeat(32),
    presetRevision: "rev_" + "2".repeat(32),
    agentProviderId: "fixture.agent",
    agentProviderPluginId: "fixture.agent.plugin",
    modelProviderId: "fixture.model",
    modelProviderPluginId: "fixture.model.plugin",
    modelId: "fixture-model",
  },
  submittedMessageId: receiptId(3),
  submittedTextBlocks: ["Use this tool."],
  submittedContentError: null,
  attachments: [],
  attachmentEgressConfirmed: false,
  outputMessageId: receiptId(4),
  outputTextBlocks: ["The response completed."],
  outputContentError: null,
  outputArtifacts: [],
  outputArtifactsError: null,
  agentRunInvocationId: receiptId(5),
  jobId: receiptId(6),
  runId: receiptId(7),
  moveId: receiptId(8),
  reasonCode: "completed",
  reason: "Completed",
  providerFailureCode: null,
  acceptedEventSequence: 1,
  latestEventSequence: 99,
  createdAt: at,
  updatedAt: at,
  startedAt: at,
  terminalAt: at,
};
export const receiptPage: FunctionToolReceiptPage = {
  sessionId: receiptTurn.sessionId,
  turnId: receiptTurn.turnId,
  state: "completed",
  revision: 4,
  executionProfile: TEXT_FUNCTION_TOOLS,
  jobId: receiptTurn.jobId,
  runId: receiptTurn.runId,
  invocationId: receiptTurn.agentRunInvocationId,
  runClassification: "completed",
  knownAttemptCount: 1,
  knownUnsuccessfulCount: 1,
  completedWithToolLimitations: true,
  nativeToolActivity: [],
  nextAfterSequence: null,
  items: [
    {
      attemptId: receiptId(9),
      moveId: receiptId(10),
      sourceModelMoveId: receiptId(11),
      sequence: 81,
      displayName: "Echo <script>literal tool label</script>",
      bindingDigest: "sha256:" + "1".repeat(64),
      sourceClass: "remote_mcp",
      sourceId: "fixture.echo",
      connectionBindingDigest: "sha256:" + "2".repeat(64),
      settlement: "failed",
      effectCertainty: "no_effect",
      stage: "binding",
      reasonCode: "binding_drifted",
      recovery: "tool_disabled_for_run",
      nextAction: "review_tool_settings",
      observedAt: at,
      settledAt: at,
      rejectedAt: null,
    },
  ],
};

export function receiptPageResponse() {
  return {
    schema_id: "conversation.turn.tool_receipt_page.v1",
    schema_version: 1,
    session_id: receiptTurn.sessionId,
    turn_id: receiptTurn.turnId,
    state: "completed",
    revision: 4,
    execution_profile: TEXT_FUNCTION_TOOLS,
    job_id: receiptTurn.jobId,
    run_id: receiptTurn.runId,
    invocation_id: receiptTurn.agentRunInvocationId,
    run_classification: "completed",
    known_attempt_count: 1,
    known_unsuccessful_count: 1,
    completed_with_tool_limitations: true,
    native_tool_activity: [],
    next_after_sequence: null as number | null,
    items: [
      {
        attempt_id: receiptId(9),
        move_id: receiptId(10) as string | null,
        source_model_move_id: receiptId(11),
        sequence: 81,
        display_name: "Echo <script>literal tool label</script>",
        binding_digest: "sha256:" + "1".repeat(64),
        source_class: "remote_mcp",
        source_id: "fixture.echo",
        connection_binding_digest: "sha256:" + "2".repeat(64),
        settlement: "failed",
        effect_certainty: "no_effect",
        stage: "binding",
        reason_code: "binding_drifted",
        recovery: "tool_disabled_for_run",
        next_action: "review_tool_settings",
        observed_at: at,
        settled_at: at as string | null,
        rejected_at: null as string | null,
      },
    ],
  };
}

export function receiptSession(
  turns: readonly AgentSessionTurn[] = [receiptTurn],
): AgentSessionView {
  const latest = turns.at(-1)!;
  const active = ["queued", "running", "cancellation_requested"].includes(
    latest.state,
  );
  return {
    summary: {
      sessionId: latest.sessionId,
      title: "Receipt rehearsal",
      createdAt: at,
      updatedAt: at,
      turnCount: turns.length,
      latestTurnId: latest.turnId,
      latestTurnState: latest.state,
      activeTurnId: active ? latest.turnId : null,
      activeTurnState: active ? "running" : null,
      archived: false,
      revision: 1,
    },
    turns,
    hasMore: false,
    nextCursor: null,
  };
}
