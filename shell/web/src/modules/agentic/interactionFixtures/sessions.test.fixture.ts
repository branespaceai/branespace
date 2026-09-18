import type { AgentSessionView, AgentSessionTurn, ModelOnlyAgentRunSubmission, DurableModelOnlyAgentRunCatalog, AgenticViewOperations, AgentSessionActivity, LocalArtifactImportOutcome } from "../../../contracts/agents/agentic";
import { PRESET_ID, AGENT_PROVIDER, AGENT_PLUGIN, MODEL_PROVIDER, MODEL_PLUGIN, MODEL_ID } from "./profiles.test.fixture";
import { CONVERSATION_TOOL_PROFILE } from "../../../../test-support/functionToolConversation";

export const SESSION_ID = "3aaaaaaa-0000-4000-8000-000000000003";

export function emptySession(): AgentSessionView {
  return {
    summary: {
      sessionId: SESSION_ID,
      title: "New session",
      createdAt: "2026-08-22T10:00:00.000Z",
      updatedAt: "2026-08-22T10:00:00.000Z",
      turnCount: 0,
      latestTurnId: null,
      latestTurnState: null,
      activeTurnId: null,
      activeTurnState: null,
      archived: false,
      revision: 1,
    },
    turns: [],
    hasMore: false,
    nextCursor: null,
  };
}

export function emptySessionFor(sessionId: string): AgentSessionView {
  const view = emptySession();
  return {
    ...view,
    summary: { ...view.summary, sessionId },
  };
}

export function completedTurnForSession(
  sessionId: string,
  turnId: string,
  submittedMessageId: string,
  outputMessageId: string,
): AgentSessionTurn {
  return {
    ...completedSessionTurn(["John von Neumann"], completedSubmission()),
    sessionId,
    turnId,
    submittedMessageId,
    outputMessageId,
  };
}

export function completedSessionTurn(
  submittedTextBlocks: readonly string[],
  submission: ModelOnlyAgentRunSubmission,
): AgentSessionTurn {
  if (submission.state !== "received") {
    throw new TypeError("Expected a completed test submission.");
  }
  const result = submission.result;
  return {
    turnId: "4aaaaaaa-0000-4000-8000-000000000004",
    sessionId: SESSION_ID,
    state: result.resultState === "completed" ? "completed" : "failed",
    revision: 3,
    selection: {
      presetId: PRESET_ID,
      presetRevision: `rev_${"b".repeat(32)}`,
      presetDisplayName: "OpenAI inference — gpt-5.6",
      agentProviderId: AGENT_PROVIDER,
      agentProviderPluginId: AGENT_PLUGIN,
      modelProviderId: MODEL_PROVIDER,
      modelProviderPluginId: MODEL_PLUGIN,
      modelId: MODEL_ID,
    },
    submittedMessageId: "5aaaaaaa-0000-4000-8000-000000000005",
    submittedTextBlocks,
    submittedContentError: null,
    attachments: [],
    attachmentEgressConfirmed: false,
    outputMessageId: "6aaaaaaa-0000-4000-8000-000000000006",
    outputTextBlocks: result.output ?? [],
    outputContentError: null,
    outputArtifacts: [],
    outputArtifactsError: null,
    agentRunInvocationId: result.agentRunInvocationId,
    jobId: result.jobId,
    runId: result.runId,
    moveId: result.moveId,
    reasonCode: result.resultState,
    reason: result.resultReason,
    providerFailureCode: null,
    acceptedEventSequence: 40,
    latestEventSequence: 42,
    createdAt: "2026-08-22T10:01:00.000Z",
    updatedAt: "2026-08-22T10:01:02.000Z",
    startedAt: "2026-08-22T10:01:01.000Z",
    terminalAt: "2026-08-22T10:01:02.000Z",
  };
}

export function functionToolSessionTurn(state: "queued" | "failed"): AgentSessionTurn {
  const profile = CONVERSATION_TOOL_PROFILE;
  return {
    ...completedSessionTurn(["hi"], completedSubmission()),
    state,
    executionProfile: profile.executionProfile,
    selection: {
      presetId: profile.presetId, presetRevision: profile.revision,
      presetDisplayName: profile.displayName, agentProviderId: profile.agentProviderId,
      agentProviderPluginId: profile.agentProviderPluginId, modelProviderId: profile.modelProviderId,
      modelProviderPluginId: profile.modelProviderPluginId, modelId: profile.modelId,
    },
    agentRunInvocationId: null, jobId: null, runId: null, moveId: null,
    outputMessageId: null, outputTextBlocks: [], startedAt: null,
    revision: state === "queued" ? 1 : 3,
    terminalAt: state === "queued" ? null : "2026-08-22T10:01:02.000Z",
    reasonCode: state === "queued" ? "accepted" : "function_tool_initial_unavailable",
    reason: state === "queued" ? "Accepted for preparation." : "The function-tool Run could not start. Review its Profile and permissions.",
  };
}

export function sessionWithTurn(
  view: AgentSessionView,
  turn: AgentSessionTurn,
): AgentSessionView {
  const active =
    turn.state === "queued" ||
    turn.state === "running" ||
    turn.state === "cancellation_requested";
  return {
    summary: {
      ...view.summary,
      title: turn.submittedTextBlocks[0] ?? view.summary.title,
      updatedAt: turn.updatedAt,
      turnCount: 1,
      latestTurnId: turn.turnId,
      latestTurnState: turn.state,
      activeTurnId: active ? turn.turnId : null,
      activeTurnState: active ? turn.state : null,
    },
    turns: [turn],
    hasMore: false,
    nextCursor: null,
  };
}

export function emptyHistory(): DurableModelOnlyAgentRunCatalog {
  return { runs: [], scannedThroughSequence: 0, historyTruncated: false };
}

export function completedSubmission(): ModelOnlyAgentRunSubmission {
  return {
    state: "received",
    attemptId: "attempt-1",
    result: {
      resultState: "completed",
      resultReason: "agent run completed.",
      invocationState: "succeeded",
      invocationReason: "agent run completed.",
      agentRunInvocationId: "agent-invocation-1",
      jobId: "job-1",
      runId: "run-1",
      moveId: "move-1",
      childModelInvocationId: "model-invocation-1",
      traceEventId: "trace-event-1",
      traceEventSequence: 42,
      output: ["real model output"],
    },
  };
}

export function pendingComputerOperationApproval(): Awaited<
  ReturnType<
    NonNullable<
      AgenticViewOperations["getAgentSessionComputerOperationApproval"]
    >
  >
> {
  return {
    state: "pending",
    operation: {
      approvalId: "7aaaaaaa-0000-4000-8000-000000000007",
      executable: "/usr/bin/env",
      arguments: ["lp", "-d", "HP30138B534DD6", "summary.pdf"],
      cwd: "/tmp/branespace-work/outputs",
      resourceReference: "aaaaaaaa-0000-4000-8000-00000000000a",
      principalClass: "current_user",
      fingerprint: "aaaaaaaaaaaaaaaa",
      expiresAt: "2026-08-27T10:05:00Z",
    },
  };
}

export function sessionActivity(
  turnId: string,
  sequence: number,
  message: string,
): AgentSessionActivity {
  return {
    sessionId: SESSION_ID,
    turnId,
    sequence,
    timestamp: "2026-08-23T10:00:00.000Z",
    kind: "status",
    sourceClass: "agent",
    payload: { message },
  };
}

export function completedArtifactImport(content: Blob): LocalArtifactImportOutcome {
  return {
    resultState: "completed",
    resultReason: "artifact import completed.",
    artifactId: `brane_${"e".repeat(32)}`,
    artifact: {
      artifactId: `brane_${"e".repeat(32)}`,
      versionId: `brane_${"f".repeat(32)}`,
      contentObjectId: "a".repeat(64),
      contentSizeBytes: content.size,
      displayName: content instanceof File ? content.name : "artifact.bin",
      mediaType: content.type || "application/octet-stream",
    },
  };
}
