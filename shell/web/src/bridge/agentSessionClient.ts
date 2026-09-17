import type { TrustedRouteClient } from "./trustedRouteClient";
import type { AgenticRunDefaults } from "../contracts/agenticRunDefaults";
import { ApiClientError } from "./apiClient";
import type {
  AgentSessionAttachment,
  AgentSessionActivity,
  AgentSessionActivityKind,
  AgentSessionCatalog,
  AgentSessionCorpusRevisionObservation,
  AgentSessionCreateOutcome,
  AgentSessionDeletionOutcome,
  AgentSessionMutationOutcome,
  AgentSessionSelection,
  AgentSessionOutputArtifact,
  AgentSessionSummary,
  AgentSessionTurn,
  AgentSessionTurnState,
  AgentSessionTurnCancellationOutcome,
  AgentSessionTurnSubmissionOutcome,
  AgentSessionView,
  ImportedLocalArtifact,
  ProviderFailureCode,
} from "../contracts/agentic";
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
  requireSequence,
  requireString,
} from "./agenticProjectionValidation";

const MAX_SESSION_TITLE = 80;
const MAX_TEXT_BLOCKS = 64;
const MAX_TEXT_BLOCK_BYTES = 1_048_576;
const MAX_REASON_BYTES = 4_096;
const MAX_TIMESTAMP_LENGTH = 32;
const MAX_SESSIONS = 100;
const MAX_TURNS = 100;
const MAX_CORPUS_REVISION_WAIT_MILLISECONDS = 20_000;
const MAX_ARTIFACT_CONTENT_BYTES = 16 * 1024 * 1024;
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
]);
const ACTIVITY_SOURCE_CLASSES = new Set(["core", "agent", "model", "tool"]);

export async function listAgentSessions(
  client: TrustedRouteClient,
  options: {
    limit?: number;
    includeArchived?: boolean;
    signal?: AbortSignal;
  } = {},
): Promise<AgentSessionCatalog> {
  const limit = boundedLimit(options.limit ?? 50, MAX_SESSIONS);
  const query = new URLSearchParams({ limit: String(limit) });
  if (options.includeArchived === true) query.set("include_archived", "true");
  const value = await client.get(`/api/v1/agent-sessions?${query.toString()}`, {
    signal: options.signal,
    maxResponseBytes: 1_048_576,
  });
  const record = requireExactRecord(value, ["sessions"]);
  return {
    sessions: requireArray(record.sessions, "Agent sessions").map((item) =>
      parseSummary(item),
    ),
  };
}

export async function waitForAgentSessionCorpusRevision(
  client: TrustedRouteClient,
  options: {
    afterRevision: number;
    waitMilliseconds?: number;
    signal?: AbortSignal;
  },
): Promise<AgentSessionCorpusRevisionObservation> {
  const afterRevision = nonNegativeSequence(options.afterRevision);
  const waitMilliseconds = boundedCorpusRevisionWait(
    options.waitMilliseconds ?? 15_000,
  );
  const query = new URLSearchParams({
    after_revision: String(afterRevision),
    wait_ms: String(waitMilliseconds),
  });
  const value = await client.get(
    `/api/v1/agent-sessions/corpus-revision?${query.toString()}`,
    {
      signal: options.signal,
      maxResponseBytes: 1_024,
    },
  );
  const record = requireExactRecord(value, ["revision", "changed"]);
  const revision = requireSequence(
    record.revision,
    "Agent session corpus revision",
  );
  const changed = requireBoolean(
    record.changed,
    "Agent session corpus changed state",
  );
  if (changed !== (revision > afterRevision)) {
    throw new TypeError("Agent session corpus revision result is inconsistent.");
  }
  return { revision, changed };
}

export async function createAgentSession(
  client: TrustedRouteClient,
  options: { signal?: AbortSignal } = {},
): Promise<AgentSessionCreateOutcome> {
  const value = await client.post("/api/v1/agent-sessions", {
    signal: options.signal,
    headers: { "Idempotency-Key": crypto.randomUUID() },
    maxResponseBytes: 262_144,
    body: {},
  });
  const record = requireExactRecord(value, ["session", "duplicate"]);
  return {
    session: parseSummary(record.session),
    duplicate: requireBoolean(record.duplicate, "Duplicate session result"),
  };
}

export async function getAgentSession(
  client: TrustedRouteClient,
  options: {
    sessionId: string;
    limit?: number;
    afterSequence?: number;
    signal?: AbortSignal;
  },
): Promise<AgentSessionView> {
  const sessionId = requireIdentity(options.sessionId, "Agent session identity");
  const limit = boundedLimit(options.limit ?? MAX_TURNS, MAX_TURNS);
  const query = new URLSearchParams({ limit: String(limit) });
  if (options.afterSequence !== undefined) {
    query.set("after_sequence", String(nonNegativeSequence(options.afterSequence)));
  }
  const value = await client.get(
    `/api/v1/agent-sessions/${encodeURIComponent(sessionId)}?${query.toString()}`,
    { signal: options.signal, maxResponseBytes: 4_194_304 },
  );
  return parseAgentSessionView(value, sessionId);
}

export async function getAgentSessionTurn(
  client: TrustedRouteClient,
  options: {
    sessionId: string;
    turnId: string;
    signal?: AbortSignal;
  },
): Promise<AgentSessionTurn> {
  const sessionId = requireIdentity(options.sessionId, "Agent session identity");
  const turnId = requireIdentity(options.turnId, "Agent session turn identity");
  const value = await client.get(
    `/api/v1/agent-sessions/${encodeURIComponent(sessionId)}/turns/${encodeURIComponent(turnId)}`,
    { signal: options.signal, maxResponseBytes: 2_097_152 },
  );
  const turn = parseTurn(value, sessionId);
  if (turn.turnId !== turnId) {
    throw new TypeError("Agent session turn identity does not match the request.");
  }
  return turn;
}

export async function getAgentSessionArtifactContent(
  client: TrustedRouteClient,
  options: {
    sessionId: string;
    turnId: string;
    artifact: ImportedLocalArtifact;
    signal?: AbortSignal;
  },
): Promise<Blob> {
  const getBinary = client.getBinary;
  if (getBinary === undefined) {
    throw new TypeError("Conversation artifact delivery is unavailable.");
  }
  const sessionId = requireIdentity(options.sessionId, "Agent session identity");
  const turnId = requireIdentity(options.turnId, "Agent session turn identity");
  const artifact = options.artifact;
  const versionId = requireIdentity(artifact.versionId, "Artifact version identity");
  if (
    !Number.isSafeInteger(artifact.contentSizeBytes) ||
    artifact.contentSizeBytes < 0 ||
    artifact.contentSizeBytes > MAX_ARTIFACT_CONTENT_BYTES
  ) {
    throw new TypeError("Conversation artifact content exceeds the Shell read bound.");
  }
  const blob = await getBinary(
    `/api/v1/agent-sessions/${encodeURIComponent(sessionId)}` +
      `/turns/${encodeURIComponent(turnId)}` +
      `/artifacts/${encodeURIComponent(versionId)}/content`,
    {
      signal: options.signal,
      maxResponseBytes: Math.max(1, artifact.contentSizeBytes),
    },
  );
  if (blob.size !== artifact.contentSizeBytes || blob.type !== artifact.mediaType) {
    throw new TypeError("Conversation artifact content does not match its durable selector.");
  }
  return blob;
}

export async function renameAgentSession(
  client: TrustedRouteClient,
  options: { sessionId: string; title: string; signal?: AbortSignal },
): Promise<AgentSessionMutationOutcome> {
  const sessionId = requireIdentity(options.sessionId, "Agent session identity");
  const title = requireString(options.title, 1, MAX_SESSION_TITLE, "Agent session title");
  const patch = client.patch;
  if (patch === undefined) throw new TypeError("Agent session rename is unavailable.");
  const value = await patch(
    `/api/v1/agent-sessions/${encodeURIComponent(sessionId)}`,
    {
      signal: options.signal,
      headers: { "Idempotency-Key": crypto.randomUUID() },
      maxResponseBytes: 262_144,
      body: { title },
    },
  );
  return parseMutation(value, sessionId);
}

export async function archiveAgentSession(
  client: TrustedRouteClient,
  options: { sessionId: string; signal?: AbortSignal },
): Promise<AgentSessionMutationOutcome> {
  const sessionId = requireIdentity(options.sessionId, "Agent session identity");
  const value = await client.delete(
    `/api/v1/agent-sessions/${encodeURIComponent(sessionId)}`,
    {
      signal: options.signal,
      headers: { "Idempotency-Key": crypto.randomUUID() },
      maxResponseBytes: 262_144,
      body: {},
    },
  );
  return parseMutation(value, sessionId);
}

export async function restoreAgentSession(
  client: TrustedRouteClient,
  options: { sessionId: string; signal?: AbortSignal },
): Promise<AgentSessionMutationOutcome> {
  const sessionId = requireIdentity(options.sessionId, "Agent session identity");
  const value = await client.postWithoutBody(
    `/api/v1/agent-sessions/${encodeURIComponent(sessionId)}/restore`,
    {
      signal: options.signal,
      headers: { "Idempotency-Key": crypto.randomUUID() },
      maxResponseBytes: 262_144,
    },
  );
  return parseMutation(value, sessionId);
}

export async function deleteAgentSessionPermanently(
  client: TrustedRouteClient,
  options: { sessionId: string; signal?: AbortSignal },
): Promise<AgentSessionDeletionOutcome> {
  const sessionId = requireIdentity(options.sessionId, "Agent session identity");
  const value = await client.postWithoutBody(
    `/api/v1/agent-sessions/${encodeURIComponent(sessionId)}/delete-permanently`,
    {
      signal: options.signal,
      headers: { "Idempotency-Key": crypto.randomUUID() },
      maxResponseBytes: 262_144,
    },
  );
  const record = requireExactRecord(value, [
    "session_id",
    "deleted",
    "duplicate",
    "content_cleanup_pending",
  ]);
  const responseSessionId = requireIdentity(
    record.session_id,
    "Deleted Agent session identity",
  );
  if (responseSessionId !== sessionId) {
    throw new TypeError("Agent session deletion identity does not match the request.");
  }
  const deleted = requireBoolean(record.deleted, "Agent session deleted state");
  if (!deleted) throw new TypeError("Agent session deletion was not confirmed.");
  return {
    sessionId,
    deleted: true,
    duplicate: requireBoolean(record.duplicate, "Duplicate session deletion result"),
    contentCleanupPending: requireBoolean(
      record.content_cleanup_pending,
      "Agent session content cleanup state",
    ),
  };
}

export async function cancelAgentSessionTurn(
  client: TrustedRouteClient,
  options: { sessionId: string; turnId: string; signal?: AbortSignal },
): Promise<AgentSessionTurnCancellationOutcome> {
  const sessionId = requireIdentity(options.sessionId, "Agent session identity");
  const turnId = requireIdentity(options.turnId, "Agent session turn identity");
  const value = await client.postWithoutBody(
    `/api/v1/agent-sessions/${encodeURIComponent(sessionId)}/turns/${encodeURIComponent(turnId)}/cancel`,
    {
      signal: options.signal,
      headers: { "Idempotency-Key": crypto.randomUUID() },
      maxResponseBytes: 2_097_152,
    },
  );
  const record = requireExactRecord(value, ["turn", "duplicate"]);
  const turn = parseTurn(record.turn, sessionId);
  if (turn.turnId !== turnId) {
    throw new TypeError("Cancelled Agent session turn identity does not match the request.");
  }
  return {
    turn,
    duplicate: requireBoolean(record.duplicate, "Duplicate cancellation result"),
  };
}

export async function streamAgentSession(
  client: TrustedRouteClient,
  options: {
    sessionId: string;
    activityAfterByTurn?: Readonly<Record<string, number>>;
    onSnapshot(snapshot: AgentSessionView): void;
    onActivity?(activity: AgentSessionActivity): void;
    signal?: AbortSignal;
  },
): Promise<void> {
  const sessionId = requireIdentity(options.sessionId, "Agent session identity");
  const stream = client.stream;
  if (stream === undefined) {
    throw new TypeError("Agent session lifecycle streaming is unavailable.");
  }
  const query = new URLSearchParams({ limit: String(MAX_TURNS) });
  const activityCursors = Object.entries(options.activityAfterByTurn ?? {});
  if (activityCursors.length > MAX_TURNS) {
    throw new TypeError("Agent activity cursor count is invalid.");
  }
  for (const [turnId, sequence] of activityCursors.sort(([left], [right]) =>
    left.localeCompare(right),
  )) {
    query.append(
      "activity_after",
      `${requireIdentity(turnId, "Agent activity cursor turn")}:${nonNegativeSequence(sequence)}`,
    );
  }
  return stream(
    `/api/v1/agent-sessions/${encodeURIComponent(sessionId)}/stream?${query.toString()}`,
    {
      signal: options.signal,
      headers: { "X-Branespace-Activity-Features": "output_text_snapshot" },
      maxEventBytes: 4_194_304,
      onEvent(event) {
        if (event.event === "unavailable") {
          throw new TypeError("Agent session lifecycle stream became unavailable.");
        }
        let value: unknown;
        try {
          value = JSON.parse(event.data) as unknown;
        } catch {
          throw new TypeError("Agent session lifecycle stream item is invalid.");
        }
        if (event.event === "session") {
          options.onSnapshot(parseAgentSessionView(value, sessionId));
          return;
        }
        if (event.event === "activity") {
          options.onActivity?.(parseAgentSessionActivity(value, sessionId));
        }
      },
    },
  );
}

function parseAgentSessionActivity(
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
      : kind === "output_text_snapshot"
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

function parseAgentSessionView(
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

function parseMutation(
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

type AgentSessionTurnSubmitOptions = {
  sessionId: string;
  presetId: string;
  presetRevision: string;
  sequentialPresetId?: string;
  sequentialPresetRevision?: string;
  runDefaults?: AgenticRunDefaults;
  modelId?: string;
  goalTextBlocks: readonly string[];
  attachments?: readonly ImportedLocalArtifact[];
  attachmentEgressConfirmed?: boolean;
  signal?: AbortSignal;
};

export async function submitAgentSessionTurn(
  client: TrustedRouteClient,
  presenterSessionId: string | undefined,
  options: AgentSessionTurnSubmitOptions,
): Promise<AgentSessionTurnSubmissionOutcome> {
  const request = validateAgentSessionTurnRequest(options);
  const headers: Record<string, string> = {
    "Idempotency-Key": crypto.randomUUID(),
  };
  if (presenterSessionId !== undefined) {
    headers["Branespace-Presenter-Session-Id"] = requireIdentity(
      presenterSessionId,
      "Presenter session identity",
    );
  }
  const value = await client.post(
    `/api/v1/agent-sessions/${encodeURIComponent(request.sessionId)}/turns`,
    {
      signal: options.signal,
      headers,
      maxResponseBytes: 2_097_152,
      body: request.body,
    },
  );
  try {
    return parseAgentSessionTurnSubmission(value, request.sessionId);
  } catch (error) {
    if (error instanceof TypeError) {
      // Reaching this point proves that Core returned a successful HTTP
      // response. The projection is unusable, but durable acceptance is no
      // longer uncertain and the Shell must reconcile instead of implying
      // that the command may need to be submitted again.
      throw new ApiClientError(
        "Core accepted the turn but returned an invalid projection.",
        "invalid_json",
        202,
      );
    }
    throw error;
  }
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

function validateAgentSessionTurnRequest(options: AgentSessionTurnSubmitOptions) {
  try {
    return buildAgentSessionTurnRequest(options);
  } catch (error) {
    if (error instanceof TypeError) {
      throw new ApiClientError(error.message, "invalid_request");
    }
    throw error;
  }
}

function buildAgentSessionTurnRequest(options: AgentSessionTurnSubmitOptions) {
  const sessionId = requireIdentity(options.sessionId, "Agent session identity");
  const presetId = requireIdentity(options.presetId, "Run profile identity");
  const presetRevision = requireIdentity(
    options.presetRevision,
    "Run profile revision",
  );
  const sequentialPresetId =
    options.sequentialPresetId === undefined
      ? undefined
      : requireIdentity(options.sequentialPresetId, "Autonomous profile identity");
  const sequentialPresetRevision =
    options.sequentialPresetRevision === undefined
      ? undefined
      : requireIdentity(
          options.sequentialPresetRevision,
          "Autonomous profile revision",
        );
  if ((sequentialPresetId === undefined) !== (sequentialPresetRevision === undefined)) {
    throw new TypeError("Autonomous profile selection is incomplete.");
  }
  const runDefaults = options.runDefaults === undefined ? undefined : buildOrdinaryRunDefaults(options.runDefaults);
  if (runDefaults !== undefined && sequentialPresetId === undefined) {
    throw new TypeError("Run limits require an Agent profile.");
  }
  const modelId =
    options.modelId === undefined
      ? undefined
      : requireString(options.modelId, 1, 255, "Model identity");
  if (
    !Array.isArray(options.goalTextBlocks) ||
    options.goalTextBlocks.length < 1 ||
    options.goalTextBlocks.length > 32
  ) {
    throw new TypeError("Agent session goal is invalid.");
  }
  const goal = options.goalTextBlocks.map((value) => {
    const text = requireBoundedText(
      value,
      16_384,
      "Agent session goal block",
    );
    if (text.length < 1 || text.includes("\0")) {
      throw new TypeError("Agent session goal block is invalid.");
    }
    return { type: "text" as const, text };
  });
  return {
    sessionId,
    body: {
      preset_id: presetId,
      preset_revision: presetRevision,
      sequential_preset_id: sequentialPresetId,
      sequential_preset_revision: sequentialPresetRevision,
      model_id: modelId,
      goal,
      ...(runDefaults === undefined ? {} : { run_defaults: runDefaults }),
      ...buildAgentSessionAttachmentRequest(options),
    },
  };
}

function buildOrdinaryRunDefaults(value: AgenticRunDefaults) {
  const fields = requireExactRecord(value, ["computerAllowance", "delegationLifetimeSeconds", "responseOperators"]);
  const computer = fields.computerAllowance;
  const lifetime = fields.delegationLifetimeSeconds;
  if (typeof computer !== "number" || !Number.isSafeInteger(computer) || computer < 1 || computer > 16 ||
    typeof lifetime !== "number" || !Number.isSafeInteger(lifetime) || lifetime < 1 || lifetime > 3600) {
    throw new TypeError("Agent run limits are invalid.");
  }
  if (fields.responseOperators !== null) throw new TypeError("Response filters are not supported for this Agent profile.");
  return { computer_allowance: computer, delegation_lifetime_seconds: lifetime, response_operators: null };
}

export function buildAgentSessionAttachmentRequest(
  options: Pick<AgentSessionTurnSubmitOptions, "attachments" | "attachmentEgressConfirmed">,
) {
  const attachments = (options.attachments ?? []).map((artifact, index) => ({
    position: index + 1,
    artifact_id: requireIdentity(artifact.artifactId, "Attachment artifact identity"),
    artifact_version_id: requireIdentity(
      artifact.versionId,
      "Attachment version identity",
    ),
    content_object_id: requireString(
      artifact.contentObjectId,
      64,
      64,
      "Attachment content object",
    ),
    display_name: requireString(
      artifact.displayName,
      1,
      255,
      "Attachment display name",
    ),
    media_type: requireString(artifact.mediaType, 1, 127, "Attachment media type"),
    content_size_bytes: artifact.contentSizeBytes,
  }));
  if (attachments.length > 8) {
    throw new TypeError("Agent session contains too many attachments.");
  }
  const attachmentEgressConfirmed = options.attachmentEgressConfirmed ?? false;
  if ((attachments.length > 0) !== attachmentEgressConfirmed) {
    throw new TypeError("Attachment egress must be confirmed for this turn.");
  }
  return {
    attachments: attachments.map((artifact) => ({
      position: artifact.position,
      artifact_id: artifact.artifact_id,
      artifact_version_id: artifact.artifact_version_id,
      content_object_id: artifact.content_object_id,
      display_name: artifact.display_name,
      media_type: artifact.media_type,
      size_bytes: artifact.content_size_bytes,
    })),
    attachment_egress_confirmed: attachmentEgressConfirmed,
  };
}

function parseSummary(value: unknown): AgentSessionSummary {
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

function parseTurn(value: unknown, expectedSessionId: string): AgentSessionTurn {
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
    };
  });
}

function parseOutputArtifacts(
  value: unknown,
  sessionId: string,
  turnId: string,
): readonly AgentSessionOutputArtifact[] {
  const items = requireArray(value, "Agent session output artifacts");
  if (items.length > 4) {
    throw new TypeError("Agent session contains too many output artifacts.");
  }
  let aggregateSize = 0;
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
      position !== index + 1 ||
      contentSizeBytes > MAX_OUTPUT_ARTIFACT_CONTENT_BYTES
    ) {
      throw new TypeError("Agent session output artifact ordering is invalid.");
    }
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

function boundedLimit(value: number, maximum: number): number {
  if (!Number.isSafeInteger(value) || value < 1 || value > maximum) {
    throw new TypeError("Agent session result limit is invalid.");
  }
  return value;
}

function nonNegativeSequence(value: number): number {
  if (!Number.isSafeInteger(value) || value < 0) {
    throw new TypeError("Agent session cursor is invalid.");
  }
  return value;
}

function boundedCorpusRevisionWait(value: number): number {
  if (
    !Number.isSafeInteger(value) ||
    value < 0 ||
    value > MAX_CORPUS_REVISION_WAIT_MILLISECONDS
  ) {
    throw new TypeError("Agent session corpus wait is invalid.");
  }
  return value;
}
