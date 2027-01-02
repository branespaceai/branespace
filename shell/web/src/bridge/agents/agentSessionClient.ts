import type { TrustedRouteClient } from "../transport/trustedRouteClient";
import type { RunRequestControls } from "../../contracts/agents/runRequestControls";
import { ApiClientError } from "../transport/apiClient";
import type {
  AgentSessionActivity,
  AgentSessionCatalog,
  AgentSessionCorpusRevisionObservation,
  AgentSessionCreateOutcome,
  AgentSessionDeletionOutcome,
  AgentSessionMutationOutcome,
  AgentSessionSummary,
  AgentSessionTurn,
  AgentSessionTurnCancellationOutcome,
  AgentSessionTurnSubmissionOutcome,
  AgentSessionView,
  ImportedLocalArtifact,
} from "../../contracts/agents/agentic";
import {
  requireArray,
  requireBoolean,
  requireBoundedText,
  requireExactRecord,
  requireIdentity,
  requireRecord,
  requireSequence,
  requireString,
} from "./agenticProjectionValidation";
import {
  MAX_SESSION_TITLE,
  parseAgentSessionActivity,
  parseAgentSessionView,
  parseMutation,
  parseSummary,
  parseTurn,
  parseAgentSessionTurnSubmission,
} from "./agentSessionProjections";

export { parseAgentSessionTurnSubmission } from "./agentSessionProjections";

const MAX_SESSIONS = 100;
const MAX_TURNS = 100;
const MAX_CORPUS_REVISION_WAIT_MILLISECONDS = 20_000;
const MAX_ARTIFACT_CONTENT_BYTES = 16 * 1024 * 1024;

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
  const candidate = requireRecord(value, "Agent session catalog");
  const record = requireExactRecord(value, ["sessions",
    ...(Object.hasOwn(candidate, "corpus_revision") ? ["corpus_revision"] : [])]);
  return {
    sessions: requireArray(record.sessions, "Agent sessions").map((item) =>
      parseSummary(item),
    ),
    corpusRevision: Object.hasOwn(record, "corpus_revision")
      ? requireSequence(record.corpus_revision, "Agent session catalog revision") : undefined,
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
  const candidate = requireRecord(value, "Agent session corpus revision");
  const record = requireExactRecord(value, [
    "revision", "changed", ...(Object.hasOwn(candidate, "feedback_only") ? ["feedback_only"] : []),
  ]);
  const revision = requireSequence(
    record.revision,
    "Agent session corpus revision",
  );
  const changed = requireBoolean(
    record.changed,
    "Agent session corpus changed state",
  );
  const feedbackOnly = Object.hasOwn(record, "feedback_only")
    ? requireBoolean(record.feedback_only, "Agent session corpus feedback-only state")
    : false;
  if (changed !== (revision > afterRevision) || (feedbackOnly && !changed)) {
    throw new TypeError("Agent session corpus revision result is inconsistent.");
  }
  return { revision, changed, feedbackOnly };
}

export async function createAgentSession(
  client: TrustedRouteClient,
  options: { idempotencyKey?: string; signal?: AbortSignal } = {},
): Promise<AgentSessionCreateOutcome> {
  const { idempotencyKey = crypto.randomUUID(), signal } = options;
  const value = await client.post("/api/v1/agent-sessions", {
    signal,
    headers: creationHeaders(idempotencyKey),
    maxResponseBytes: 262_144,
    body: {},
  });
  const record = requireExactRecord(value, ["session", "duplicate"]);
  return {
    session: parseSummary(record.session),
    duplicate: requireBoolean(record.duplicate, "Duplicate session result"),
  };
}

export async function readAgentSessionCreationReceipt(
  client: TrustedRouteClient,
  options: { idempotencyKey: string; signal?: AbortSignal },
): Promise<AgentSessionSummary | null> {
  const value = await client.get("/api/v1/agent-sessions/creation-receipt", {
    headers: creationHeaders(options.idempotencyKey),
    signal: options.signal,
    maxResponseBytes: 262_144,
    errorDetails: { 410: ["conversation_creation_deleted"] },
  });
  const record = requireExactRecord(value, ["session"]);
  return record.session === null ? null : parseSummary(record.session);
}

function creationHeaders(key: string): Record<string, string> {
  const value = requireString(key, 1, 128, "Conversation creation key");
  if (/[\r\n]/.test(value)) throw new TypeError("Conversation creation key is invalid.");
  return { "Idempotency-Key": value };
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
  // Transcript loading is separate. Core adds the latest turn to this bounded
  // page, so live updates need not materialize the full history on every tick.
  const query = new URLSearchParams({ limit: "1" });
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

type AgentSessionTurnSubmitOptions = {
  sessionId: string;
  presetId: string;
  presetRevision: string;
  sequentialPresetId?: string;
  sequentialPresetRevision?: string;
  runControls?: RunRequestControls;
  modelId?: string;
  goalTextBlocks: readonly string[];
  attachments?: readonly ImportedLocalArtifact[];
  attachmentEgressConfirmed?: boolean;
  signal?: AbortSignal;
};

export const SKILL_REFERENCE_HTTP = { 422: ["skill_reference_invalid"] } as const;

export function isSkillReferenceRejection(error: unknown): error is ApiClientError {
  return error instanceof ApiClientError && error.kind === "http" &&
    error.status === 422 && error.detailCode === "skill_reference_invalid";
}

export async function submitAgentSessionTurn(
  client: TrustedRouteClient,
  presenterSessionId: string | undefined,
  options: AgentSessionTurnSubmitOptions,
  idempotencyKey: string = crypto.randomUUID(),
): Promise<AgentSessionTurnSubmissionOutcome> {
  const request = validateAgentSessionTurnRequest(options);
  const headers: Record<string, string> = {
    "Idempotency-Key": idempotencyKey,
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
      errorDetails: SKILL_REFERENCE_HTTP,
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

export async function recoverAgentSessionTurnSubmission(
  client: TrustedRouteClient,
  options: { sessionId: string; agentProviderId: string; idempotencyKey: string; signal?: AbortSignal },
): Promise<AgentSessionTurnSubmissionOutcome | null> {
  const sessionId = requireIdentity(options.sessionId, "Agent session identity");
  const provider = requireIdentity(options.agentProviderId, "Agent provider identity");
  const query = new URLSearchParams({ agent_provider_id: provider });
  const record = requireExactRecord(await client.get(
    `/api/v1/agent-sessions/${encodeURIComponent(sessionId)}/turn-submission?${query}`,
    { signal: options.signal, headers: { "Idempotency-Key": options.idempotencyKey }, maxResponseBytes: 1_024 },
  ), ["turn_id"]);
  if (record.turn_id === null) return null;
  const turnId = requireIdentity(record.turn_id, "Accepted turn identity");
  const turn = await getAgentSessionTurn(client, { sessionId, turnId, signal: options.signal });
  if (turn.selection.agentProviderId !== provider) throw new TypeError("Accepted turn provider differs from its receipt.");
  return { turn, duplicate: true };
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
  const runControls = options.runControls === undefined ? undefined : buildOrdinaryRunControls(options.runControls);
  if (runControls !== undefined && sequentialPresetId === undefined) {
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
      ...(runControls === undefined ? {} : { run_defaults: runControls }),
      ...buildAgentSessionAttachmentRequest(options),
    },
  };
}

function buildOrdinaryRunControls(value: RunRequestControls) {
  const fields = requireExactRecord(value, ["computerAllowance", "delegationLifetimeSeconds", "responseOperators"]);
  const computer = fields.computerAllowance;
  const lifetime = fields.delegationLifetimeSeconds;
  if (typeof computer !== "number" || !Number.isSafeInteger(computer) || computer < 1 ||
    typeof lifetime !== "number" || !Number.isSafeInteger(lifetime) || lifetime < 1) {
    throw new TypeError("Agent run limits are invalid.");
  }
  const providers = fields.responseOperators;
  if (providers !== null && (!Array.isArray(providers) || providers.length > 32 ||
    providers.some((id) => typeof id !== "string" || !/^[A-Za-z0-9_.:-]{1,255}$/.test(id)))) {
    throw new TypeError("Response filters are invalid.");
  }
  return { computer_allowance: computer, delegation_lifetime_seconds: lifetime, response_operators: providers === null ? null : [...providers] };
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

/** Queue mutations carry intent only; exact input identity makes admission recoverable. */
export function createPendingInputOperations(
  client: TrustedRouteClient,
  metadata: () => import("../../contracts/governance/authority/shellAuthority").WebShellPresenterSessionMetadata,
  workspaceDocumentLifetime?: (sessionId: string) => AbortSignal | undefined,
): import("../../contracts/agents/pendingInputs").PendingInputOperations {
  const call = async (sessionId: string, suffix: string, body: unknown | undefined, signal?: AbortSignal) => {
    const parent = metadata();
    const id = requireIdentity(sessionId, "Conversation");
    const path = `/api/v1/agent-sessions/${encodeURIComponent(id)}/inputs${suffix}`;
    const options = { signal, maxResponseBytes: 4_194_304,
      headers: { "Branespace-Presenter-Session-Id": parent.presenterSessionId, Origin: parent.shellOrigin } };
    const value = body === undefined ? await client.get(path, options) : await client.post(path, { ...options, body });
    if (metadata().authorityScope !== parent.authorityScope) throw new Error("Conversation authority changed.");
    const result = requireExactRecord(value, ["control", "steering_turn_id", "items"]);
    const control = requireExactRecord(result.control, ["session_id", "revision", "paused", "reviewed_turn_id"]);
    if (control.session_id !== id) throw new TypeError("Queue conversation differs.");
    const items = requireArray(result.items, "Pending inputs");
    if (items.length > 16) throw new TypeError("Queue exceeds its bound.");
    return {
      revision: requireSequence(control.revision, "Queue revision"),
      paused: requireBoolean(control.paused, "Queue paused"),
      steeringTurnId: result.steering_turn_id === null ? null : requireIdentity(result.steering_turn_id, "Steering turn"),
      items: items.map((value): import("../../contracts/agents/pendingInputs").PendingInput => {
        const item = requireExactRecord(value, ["input_id", "session_id", "mode", "revision", "state", "position",
          "command_object_id", "request_digest", "target_turn_id", "turn_id", "reason", "command"]);
        if (item.session_id !== id || !["queue", "steer"].includes(String(item.mode)) ||
          !["pending", "dispatching", "running", "applied", "held"].includes(String(item.state))) throw new TypeError("Invalid pending input.");
        const command = requireRecord(item.command, "Captured input");
        const text = item.mode === "steer" ? requireBoundedText(command.text, 16_384, "Operator update")
          : requireArray(command.goal, "Queued prompt").map(block => requireBoundedText(requireRecord(block, "Text").text, 262_144, "Prompt")).join("\n\n");
        return { inputId: requireIdentity(item.input_id, "Input"), revision: requireSequence(item.revision, "Input revision"),
          mode: item.mode as "queue" | "steer", state: item.state as import("../../contracts/agents/pendingInputs").PendingInput["state"],
          text, turnId: item.turn_id === null ? null : requireIdentity(item.turn_id, "Input turn"),
          reason: item.reason === null ? null : requireBoundedText(item.reason, 128, "Input reason") };
      }),
    };
  };
  return {
    read: o => call(o.sessionId, "", undefined, o.signal),
    async enqueue(o) {
      if (workspaceDocumentLifetime?.(o.sessionId)?.aborted === false)
        throw new ApiClientError("Wait for the current app reply, then send your next message.", "invalid_request");
      return call(o.sessionId, "", o.command, o.signal);
    },
    edit: o => call(o.sessionId, `/${encodeURIComponent(requireIdentity(o.inputId, "Input"))}`,
      { revision: o.revision, action: o.action, ...(o.text === undefined ? {} : { text: o.text }) }, o.signal),
    control: o => call(o.sessionId, "/control", { revision: o.revision, paused: o.paused }, o.signal),
  };
}
