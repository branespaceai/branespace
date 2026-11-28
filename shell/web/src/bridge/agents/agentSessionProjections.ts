/** Closed durable-session and transient-activity response projections. */

import type {
  AgentSessionAttachment,
  AgentSessionActivity,
  AgentSessionActivityKind,
  AgentSessionMutationOutcome,
  AgentSessionSelection,
  AgentSessionOutputArtifact,
  AgentSessionSummary,
  AgentSessionTurn,
  AgentSessionTokenUsage,
  AgentSessionTurnState,
  AgentSessionTurnSubmissionOutcome,
  AgentSessionView,
  ProviderFailureCode,
} from "../../contracts/agents/agentic";
import {
  requireArray,
  requireBoolean,
  requireBoundedText,
  requireExactRecord,
  requireFreeFormText,
  requireIdentity,
  requireNullableIdentity,
  requireNullableSequence,
  requireNullableString,
  requireRecord,
  requireSequence,
  requireString,
} from "./agenticProjectionValidation";

export const MAX_SESSION_TITLE = 80;
const MAX_TEXT_BLOCKS = 64;
const MAX_TEXT_BLOCK_BYTES = 1_048_576;
const MAX_REASON_BYTES = 4_096;
const MAX_TIMESTAMP_LENGTH = 32;
const MAX_OUTPUT_ARTIFACT_CONTENT_BYTES = 8 * 1024 * 1024;
const MAX_OUTPUT_ARTIFACT_AGGREGATE_BYTES = 16 * 1024 * 1024;
const TURN_STATES = new Set<AgentSessionTurnState>([
  "queued",
  "running",
  "cancellation_requested",
  "cancelled",
  "completed",
  "failed",
  "outcome_unknown",
]);
const PROVIDER_FAILURE_CODES = new Set<ProviderFailureCode>([
  "authentication_failed",
  "access_denied",
  "request_rejected",
  "resource_unavailable",
  "rate_or_quota_limited",
  "provider_unavailable",
  "timeout",
  "transport_failed",
  "provider_failed",
]);
const ACTIVITY_KINDS = new Set<AgentSessionActivityKind>([
  "status",
  "output_text_delta",
  "output_text_snapshot",
  "reasoning_summary",
  "tool_started",
  "tool_progress",
  "tool_completed",
  "tool_failed",
  "context_compaction",
]);
const ACTIVITY_SOURCE_CLASSES = new Set(["core", "agent", "model", "tool"]);

export function parseAgentSessionActivity(
  value: unknown,
  expectedSessionId: string,
): AgentSessionActivity {
  const record = requireExactRecord(value, [
    "session_id",
    "turn_id",
    "sequence",
    "timestamp",
    "kind",
    "source_class",
    "payload",
  ]);
  const sessionId = requireIdentity(
    record.session_id,
    "Agent activity session identity",
  );
  if (sessionId !== expectedSessionId) {
    throw new TypeError("Agent activity belongs to another session.");
  }
  const kind = requireString(record.kind, 1, 64, "Agent activity kind");
  if (!ACTIVITY_KINDS.has(kind as AgentSessionActivityKind)) {
    throw new TypeError("Agent activity kind is invalid.");
  }
  const timestamp = parseTimestamp(
    record.timestamp,
    "Agent activity timestamp",
  );
  const sourceClass = requireString(
    record.source_class,
    1,
    16,
    "Agent activity source class",
  );
  if (!ACTIVITY_SOURCE_CLASSES.has(sourceClass)) {
    throw new TypeError("Agent activity source class is invalid.");
  }
  const requiredSourceClass =
    kind === "output_text_delta"
      ? "model"
      : kind === "output_text_snapshot" || kind === "context_compaction"
        ? "core"
        : kind === "reasoning_summary"
          ? "agent"
          : kind.startsWith("tool_")
            ? "tool"
            : undefined;
  if (requiredSourceClass !== undefined && sourceClass !== requiredSourceClass) {
    throw new TypeError("Agent activity source class does not match its kind.");
  }
  const payload = parseActivityPayload(
    kind as AgentSessionActivityKind,
    record.payload,
  );
  return {
    sessionId,
    turnId: requireIdentity(record.turn_id, "Agent activity turn identity"),
    sequence: requireSequence(record.sequence, "Agent activity sequence"),
    timestamp,
    kind: kind as AgentSessionActivityKind,
    sourceClass: sourceClass as AgentSessionActivity["sourceClass"],
    payload,
  };
}

function parseActivityPayload(
  kind: AgentSessionActivityKind,
  value: unknown,
): Readonly<Record<string, unknown>> {
  if (kind === "context_compaction") return parseCompactionProgress(value);
  if (kind === "output_text_snapshot") {
    const payload = requireExactRecord(value, ["text_blocks"]);
    const blocks = requireArray(payload.text_blocks, "Agent output snapshot").map(
      (block) => requireBoundedText(block, 16_384, "Agent output snapshot block"),
    );
    if (
      !blocks.some((block) => block.length > 0) ||
      new TextEncoder().encode(JSON.stringify(payload)).length > 16_384
    ) {
      throw new TypeError("Agent output snapshot is invalid.");
    }
    return { text_blocks: blocks };
  }
  if (kind === "status") {
    const payload = requireExactRecord(value, ["message"]);
    return {
      message: requireFreeFormText(
        payload.message,
        16_384,
        "Agent activity message",
      ),
    };
  }
  if (kind === "output_text_delta") {
    const payload = requireExactRecord(value, ["text"]);
    return {
      text: requireFreeFormText(payload.text, 16_384, "Agent output delta", true),
    };
  }
  if (kind === "reasoning_summary") {
    const payload = requireExactRecord(value, ["summary"]);
    return {
      summary: requireFreeFormText(
        payload.summary,
        16_384,
        "Agent reasoning summary",
      ),
    };
  }
  const payload = requireExactRecord(value, ["tool_name", "summary"]);
  return {
    tool_name: requireFreeFormText(payload.tool_name, 255, "Agent tool name"),
    summary: requireFreeFormText(payload.summary, 16_384, "Agent tool summary"),
  };
}

export function parseCompactionProgress(value: unknown): Readonly<Record<string, unknown>> {
  const payload = requireRecord(value, "Context compaction progress");
  const allowed = new Set(["operation_id", "phase", "input_tokens", "prepared_tokens", "count_kind", "reason", "revision"]);
  if (Object.keys(payload).some((key) => !allowed.has(key))) {
    throw new TypeError("Context compaction progress shape is invalid.");
  }
  requireIdentity(payload.operation_id, "Context compaction operation");
  if (payload.revision !== undefined && (!Number.isSafeInteger(payload.revision) || (payload.revision as number) < 1)) {
    throw new TypeError("Context compaction revision is invalid.");
  }
  if (typeof payload.phase !== "string" || !["measuring", "compacting", "selecting", "completed", "failed", "cancelled", "interrupted", "outcome_unknown"].includes(payload.phase)) {
    throw new TypeError("Context compaction phase is invalid.");
  }
  for (const key of ["input_tokens", "prepared_tokens"]) {
    const count = payload[key];
    if (count !== undefined && (!Number.isSafeInteger(count) || (count as number) < 0)) {
      throw new TypeError("Context compaction token count is invalid.");
    }
  }
  if (payload.count_kind !== undefined && (typeof payload.count_kind !== "string" || !["measured", "estimated", "unsupported"].includes(payload.count_kind))) {
    throw new TypeError("Context compaction count kind is invalid.");
  }
  if (payload.reason !== undefined && (typeof payload.reason !== "string" || ![
    "context_budget_unavailable", "protected_context_exceeds_budget", "source_unit_exceeds_summary_budget",
    "summary_did_not_reduce_context", "summary_failed", "authority_changed", "cancelled",
    "process_interrupted", "provider_failed", "invalid_compaction_result", "outcome_unknown", "storage_busy",
    "context_progress_unavailable",
  ].includes(payload.reason))) {
    throw new TypeError("Context compaction reason is invalid.");
  }
  return payload;
}

export function parseAgentSessionView(
  value: unknown,
  sessionId: string,
): AgentSessionView {
  const record = requireExactRecord(value, [
    "session",
    "turns",
    "has_more",
    "next_cursor",
  ]);
  const summary = parseSummary(record.session);
  if (summary.sessionId !== sessionId) {
    throw new TypeError("Agent session projection identity does not match the request.");
  }
  const turns = requireArray(record.turns, "Agent session turns").map((item) =>
    parseTurn(item, sessionId),
  );
  return {
    summary,
    turns,
    hasMore: requireBoolean(record.has_more, "Agent session continuation"),
    nextCursor: requireNullableSequence(record.next_cursor),
  };
}

export function parseMutation(
  value: unknown,
  expectedSessionId: string,
): AgentSessionMutationOutcome {
  const record = requireExactRecord(value, ["session", "duplicate"]);
  const session = parseSummary(record.session);
  if (session.sessionId !== expectedSessionId) {
    throw new TypeError("Agent session mutation identity does not match the request.");
  }
  return {
    session,
    duplicate: requireBoolean(record.duplicate, "Duplicate session mutation result"),
  };
}

export function parseAgentSessionTurnSubmission(
  value: unknown,
  sessionId: string,
): AgentSessionTurnSubmissionOutcome {
  const record = requireExactRecord(value, ["turn", "duplicate"]);
  return {
    turn: parseTurn(record.turn, sessionId),
    duplicate: requireBoolean(record.duplicate, "Duplicate turn result"),
  };
}

export function parseSummary(value: unknown): AgentSessionSummary {
  const record = requireExactRecord(value, [
    "session_id",
    "title",
    "created_at",
    "updated_at",
    "turn_count",
    "latest_turn_id",
    "latest_turn_state",
    "active_turn_id",
    "active_turn_state",
    "archived",
    "revision",
  ]);
  const latestTurnState = parseNullableTurnState(record.latest_turn_state);
  const activeTurnState = parseNullableTurnState(record.active_turn_state);
  if (
    activeTurnState !== null &&
    activeTurnState !== "queued" &&
    activeTurnState !== "running" &&
    activeTurnState !== "cancellation_requested"
  ) {
    throw new TypeError("Active Agent session state is invalid.");
  }
  return {
    sessionId: requireIdentity(record.session_id, "Agent session identity"),
    title: requireString(record.title, 1, MAX_SESSION_TITLE, "Agent session title"),
    createdAt: parseTimestamp(record.created_at, "Agent session creation time"),
    updatedAt: parseTimestamp(record.updated_at, "Agent session update time"),
    turnCount: requireSequence(record.turn_count, "Agent session turn count"),
    latestTurnId: requireNullableIdentity(record.latest_turn_id, "Latest turn identity"),
    latestTurnState,
    activeTurnId: requireNullableIdentity(record.active_turn_id, "Active turn identity"),
    activeTurnState,
    archived: requireBoolean(record.archived, "Agent session archived state"),
    revision: requireSequence(record.revision, "Agent session revision"),
  };
}

export function parseTurn(value: unknown, expectedSessionId: string): AgentSessionTurn {
  const record = requireExactRecord(value, [
    "turn_id",
    "session_id",
    "state",
    "revision",
    "selection",
    "submitted_message_id",
    "submitted_text_blocks",
    "submitted_content_error",
    "attachments",
    "attachment_egress_confirmed",
    "output_message_id",
    "output_text_blocks",
    "output_content_error",
    "output_artifacts",
    "output_artifacts_error",
    ...(value !== null && typeof value === "object" && Object.hasOwn(value, "acquired_artifacts")
      ? ["acquired_artifacts", "acquired_artifacts_error"] : []),
    "agent_run_invocation_id",
    "job_id",
    "run_id",
    "move_id",
    "reason_code",
    "reason",
    "provider_failure_code",
    "accepted_event_sequence",
    "latest_event_sequence",
    "created_at",
    "updated_at",
    "started_at",
    "terminal_at",
    ...(value !== null && typeof value === "object" && Object.hasOwn(value, "token_usage")
      ? ["token_usage"] : []),
    ...(value !== null && typeof value === "object" && Object.hasOwn(value, "context_compaction")
      ? ["context_compaction"] : []),
    ...(value !== null &&
    typeof value === "object" &&
    Object.hasOwn(value, "execution_profile")
      ? ["execution_profile"]
      : []),
  ]);
  const sessionId = requireIdentity(record.session_id, "Turn session identity");
  if (sessionId !== expectedSessionId) {
    throw new TypeError("Agent session turn belongs to another session.");
  }
  const revision = requireSequence(record.revision, "Agent session turn revision");
  const acceptedEventSequence = requireSequence(
    record.accepted_event_sequence,
    "Accepted event sequence",
  );
  const latestEventSequence = requireSequence(
    record.latest_event_sequence,
    "Latest turn event sequence",
  );
  if (
    revision < 1 ||
    acceptedEventSequence < 1 ||
    latestEventSequence < acceptedEventSequence
  ) {
    throw new TypeError("Agent session turn sequence is invalid.");
  }
  return {
    turnId: requireIdentity(record.turn_id, "Agent session turn identity"),
    sessionId,
    state: parseTurnState(record.state),
    revision,
    executionProfile:
      record.execution_profile === undefined
        ? null
        : requireNullableIdentity(record.execution_profile, "Turn execution profile"),
    selection: parseSelection(record.selection),
    submittedMessageId: requireIdentity(
      record.submitted_message_id,
      "Submitted message identity",
    ),
    submittedTextBlocks: parseTextBlocks(
      record.submitted_text_blocks,
      "Submitted message blocks",
    ),
    submittedContentError: requireNullableString(
      record.submitted_content_error,
      MAX_REASON_BYTES,
      "Submitted content error",
    ),
    attachments: parseAttachments(record.attachments),
    attachmentEgressConfirmed: requireBoolean(
      record.attachment_egress_confirmed,
      "Attachment egress confirmation",
    ),
    outputMessageId: requireNullableIdentity(record.output_message_id, "Output message identity"),
    outputTextBlocks: parseTextBlocks(record.output_text_blocks, "Output message blocks"),
    outputContentError: requireNullableString(
      record.output_content_error,
      MAX_REASON_BYTES,
      "Output content error",
    ),
    outputArtifacts: parseOutputArtifacts(
      record.output_artifacts,
      sessionId,
      requireIdentity(record.turn_id, "Agent session turn identity"),
    ),
    outputArtifactsError: requireNullableString(
      record.output_artifacts_error,
      MAX_REASON_BYTES,
      "Output artifacts error",
    ),
    acquiredArtifacts: record.acquired_artifacts === undefined ? [] : parseOutputArtifacts(
      record.acquired_artifacts, sessionId,
      requireIdentity(record.turn_id, "Agent session turn identity"), "acquired",
    ),
    acquiredArtifactsError: record.acquired_artifacts === undefined ? null : requireNullableString(
      record.acquired_artifacts_error, MAX_REASON_BYTES, "Acquired artifacts error",
    ),
    ...(record.token_usage === undefined ? {} : { tokenUsage: parseTokenUsage(record.token_usage) }),
    contextCompaction: record.context_compaction === undefined || record.context_compaction === null
      ? null : parseDurableCompaction(record.context_compaction),
    agentRunInvocationId: requireNullableString(
      record.agent_run_invocation_id,
      255,
      "Agent Run invocation identity",
    ),
    jobId: requireNullableString(record.job_id, 255, "Agent Run Job identity"),
    runId: requireNullableString(record.run_id, 255, "Agent Run identity"),
    moveId: requireNullableString(record.move_id, 255, "Agent Move identity"),
    reasonCode: requireIdentity(record.reason_code, "Agent session turn reason code"),
    reason: requireString(record.reason, 1, MAX_REASON_BYTES, "Agent session turn reason"),
    providerFailureCode: parseNullableProviderFailureCode(record.provider_failure_code),
    acceptedEventSequence,
    latestEventSequence,
    createdAt: parseTimestamp(record.created_at, "Agent session turn creation time"),
    updatedAt: parseTimestamp(record.updated_at, "Agent session turn update time"),
    startedAt: parseNullableTimestamp(record.started_at, "Agent session turn start time"),
    terminalAt: parseNullableTimestamp(record.terminal_at, "Agent session turn terminal time"),
  };
}

export function parseDurableCompaction(value: unknown) {
  const record = requireExactRecord(value, ["timestamp", "progress"]);
  return {
    timestamp: parseTimestamp(record.timestamp, "Context compaction timestamp"),
    progress: parseCompactionProgress(record.progress),
  };
}

function parseTokenUsage(value: unknown): AgentSessionTokenUsage | null {
  if (value === null) return null;
  const record = requireExactRecord(value, [
    "input_tokens", "output_tokens", "total_tokens", "model_calls", "reported_calls", "unreported_calls",
  ]);
  const inputTokens = requireNullableSequence(record.input_tokens);
  const outputTokens = requireNullableSequence(record.output_tokens);
  const totalTokens = requireNullableSequence(record.total_tokens);
  const modelCalls = requireSequence(record.model_calls, "Model calls");
  const reportedCalls = requireSequence(record.reported_calls, "Reported model calls");
  const unreportedCalls = requireSequence(record.unreported_calls, "Incomplete model calls");
  const expectedTotal = inputTokens === null && outputTokens === null
    ? null : (inputTokens ?? 0) + (outputTokens ?? 0);
  if (totalTokens !== expectedTotal || reportedCalls > modelCalls || unreportedCalls > modelCalls ||
    reportedCalls + unreportedCalls < modelCalls ||
    (reportedCalls === 0) !== (totalTokens === null) ||
    (modelCalls > 0 && unreportedCalls === 0 && (inputTokens === null || outputTokens === null))) {
    throw new TypeError("Agent session token usage is inconsistent.");
  }
  return { inputTokens, outputTokens, totalTokens, modelCalls, reportedCalls, unreportedCalls };
}

function parseAttachments(value: unknown): readonly AgentSessionAttachment[] {
  const items = requireArray(value, "Agent session attachments");
  if (items.length > 8) {
    throw new TypeError("Agent session contains too many attachments.");
  }
  return items.map((value, index) => {
    const record = requireExactRecord(value, [
      "position",
      "artifact_id",
      "artifact_version_id",
      "content_object_id",
      "display_name",
      "media_type",
      "size_bytes",
      ...(value !== null && typeof value === "object" && Object.hasOwn(value, "is_first_appearance") ? ["is_first_appearance"] : []),
    ]);
    const position = requireSequence(record.position, "Attachment position");
    if (position !== index + 1) {
      throw new TypeError("Agent session attachment ordering is invalid.");
    }
    return {
      position,
      artifactId: requireIdentity(record.artifact_id, "Attachment artifact identity"),
      versionId: requireIdentity(record.artifact_version_id, "Attachment version identity"),
      contentObjectId: requireString(
        record.content_object_id,
        64,
        64,
        "Attachment content object",
      ),
      displayName: requireString(record.display_name, 1, 255, "Attachment name"),
      mediaType: requireString(record.media_type, 1, 127, "Attachment media type"),
      contentSizeBytes: requireSequence(record.size_bytes, "Attachment size"),
      ...(Object.hasOwn(record, "is_first_appearance") ? {
        isFirstAppearance: record.is_first_appearance === null ? null : requireBoolean(record.is_first_appearance, "Attachment first appearance"),
      } : {}),
    };
  });
}

function parseOutputArtifacts(
  value: unknown,
  sessionId: string,
  turnId: string,
  provenance: "output" | "acquired" = "output",
): readonly AgentSessionOutputArtifact[] {
  const items = requireArray(value, "Agent session output artifacts");
  if (items.length > (provenance === "acquired" ? 8 : 4)) {
    throw new TypeError("Agent session contains too many output artifacts.");
  }
  let aggregateSize = 0;
  let previousPosition = 0;
  const versions = new Set<string>();
  return items.map((value, index) => {
    const record = requireExactRecord(value, [
      "position",
      "artifact_id",
      "artifact_version_id",
      "content_object_id",
      "display_name",
      "media_type",
      "size_bytes",
    ]);
    const position = requireSequence(record.position, "Output artifact position");
    const contentSizeBytes = requireSequence(record.size_bytes, "Output artifact size");
    if (
      (provenance === "acquired" ? position <= previousPosition || position > 8 : position !== index + 1) ||
      contentSizeBytes > (provenance === "acquired" ? MAX_OUTPUT_ARTIFACT_AGGREGATE_BYTES : MAX_OUTPUT_ARTIFACT_CONTENT_BYTES)
    ) {
      throw new TypeError("Agent session output artifact ordering is invalid.");
    }
    previousPosition = position;
    const versionId = requireIdentity(record.artifact_version_id, "Artifact version");
    if (provenance === "acquired" && versions.has(versionId)) throw new TypeError("Acquired artifact versions repeat.");
    versions.add(versionId);
    aggregateSize += contentSizeBytes;
    if (aggregateSize > MAX_OUTPUT_ARTIFACT_AGGREGATE_BYTES) {
      throw new TypeError("Agent session output artifacts exceed their aggregate limit.");
    }
    return {
      position,
      sessionId,
      turnId,
      artifactId: requireIdentity(record.artifact_id, "Output artifact identity"),
      versionId: requireIdentity(record.artifact_version_id, "Output artifact version"),
      contentObjectId: requireString(
        record.content_object_id,
        64,
        64,
        "Output artifact content object",
      ),
      displayName: requireString(record.display_name, 1, 255, "Output artifact name"),
      mediaType: requireString(record.media_type, 1, 127, "Output artifact media type"),
      contentSizeBytes,
    };
  });
}

function parseSelection(value: unknown): AgentSessionSelection {
  const record = requireExactRecord(value, [
    "preset_id",
    "preset_revision",
    "preset_display_name",
    "agent_provider_id",
    "agent_provider_plugin_id",
    "model_provider_id",
    "model_provider_plugin_id",
    "model_id",
  ]);
  return {
    presetId: requireIdentity(record.preset_id, "Turn profile identity"),
    presetRevision: requireIdentity(record.preset_revision, "Turn profile revision"),
    presetDisplayName: requireString(
      record.preset_display_name,
      1,
      120,
      "Turn profile name",
    ),
    agentProviderId: requireIdentity(record.agent_provider_id, "Turn agent provider"),
    agentProviderPluginId: requireIdentity(
      record.agent_provider_plugin_id,
      "Turn agent plugin",
    ),
    modelProviderId: requireIdentity(record.model_provider_id, "Turn model provider"),
    modelProviderPluginId: requireIdentity(
      record.model_provider_plugin_id,
      "Turn model plugin",
    ),
    modelId: requireString(record.model_id, 1, 255, "Turn model identity"),
  };
}

function parseTextBlocks(value: unknown, label: string): readonly string[] {
  const blocks = requireArray(value, label);
  if (blocks.length > MAX_TEXT_BLOCKS) {
    throw new TypeError(`${label} is invalid.`);
  }
  return blocks.map((block) => requireBoundedText(block, MAX_TEXT_BLOCK_BYTES, label));
}

function parseTurnState(value: unknown): AgentSessionTurnState {
  const state = requireString(value, 1, 32, "Agent session turn state");
  if (!TURN_STATES.has(state as AgentSessionTurnState)) {
    throw new TypeError("Agent session turn state is invalid.");
  }
  return state as AgentSessionTurnState;
}

function parseNullableTurnState(value: unknown): AgentSessionTurnState | null {
  return value === null ? null : parseTurnState(value);
}

function parseNullableProviderFailureCode(value: unknown): ProviderFailureCode | null {
  if (value === null) return null;
  const code = requireString(value, 1, 64, "Provider failure code");
  if (!PROVIDER_FAILURE_CODES.has(code as ProviderFailureCode)) {
    throw new TypeError("Provider failure code is invalid.");
  }
  return code as ProviderFailureCode;
}

function parseTimestamp(value: unknown, label: string): string {
  const timestamp = requireString(value, 1, MAX_TIMESTAMP_LENGTH, label);
  if (!Number.isFinite(Date.parse(timestamp))) {
    throw new TypeError(`${label} is invalid.`);
  }
  return timestamp;
}

function parseNullableTimestamp(value: unknown, label: string): string | null {
  return value === null ? null : parseTimestamp(value, label);
}
