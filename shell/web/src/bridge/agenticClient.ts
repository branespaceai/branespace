import { ApiClientError, fetchJson } from "./apiClient";
import type { TrustedRouteClient } from "./trustedRouteClient";
import type {
  AgenticHostOperations,
  AgenticProvider,
  AgenticProviderCatalog,
  AgenticRuntimeOperations,
  AgenticViewAttribution,
  AgenticViewOperations,
  DurableModelOnlyAgentRun,
  DurableModelOnlyAgentRunCatalog,
  ModelOnlyAgentRunIntent,
  ModelOnlyAgentRunResult,
  ModelOnlyAgentRunSubmission,
  ModelOptionCatalog,
} from "../contracts/agentic";

const IDENTITY = /^[a-z0-9]+(?:[._-][a-z0-9]+)*$/;
const DIGEST = /^sha256:[0-9a-f]{64}$/;
const MAX_IDENTITY_LENGTH = 255;
const MAX_GOAL_BYTES = 16_384;
const MAX_COLLECTION = 2_048;
const MAX_OUTPUT_BLOCKS = 64;
const MAX_OUTPUT_BYTES = 1_048_576;
const EVENT_PAGE_LIMIT = 100;
const MAX_EVENT_PAGES = 50;
const MAX_HISTORY_RUNS = 50;
const MODEL_ONLY_PROFILE = "agent.run.single_move.model_only.v1";
const MODEL_ONLY_JOB_TYPE = "agent.run.v1";
const RUNTIME_SOURCE = "kernel.runtime";
const JOB_CREATED_EVENT = "kernel.job.created";
const AGENT_RUN_CAPABILITY = "agent.run";
const MODEL_INFER_CAPABILITY = "model.infer";

interface RetainedAttempt {
  readonly attemptId: string;
  readonly idempotencyKey: string;
  readonly attribution: AgenticViewAttribution;
  state: "dispatching" | "received" | "outcome_unknown";
}

export interface RevocableAgenticHostOperations {
  readonly operations: AgenticHostOperations;
  clear(): void;
}

export const agenticRuntimeOperations: AgenticRuntimeOperations = Object.freeze({
  async listProviders(options: { signal?: AbortSignal } = {}) {
    const value = await fetchJson<unknown>("/api/v1/plugins/runtime", {
      signal: options.signal,
      maxResponseBytes: 2_097_152,
    });
    return parseProviderCatalog(value);
  },
});

export function createAgenticHostOperations(
  client: TrustedRouteClient,
): RevocableAgenticHostOperations {
  const attempts = new Map<string, RetainedAttempt>();

  const operations: AgenticHostOperations = Object.freeze({
    bindAgenticView(attribution: AgenticViewAttribution): AgenticViewOperations {
      const exactAttribution = validateAttribution(attribution);
      const viewOperations: AgenticViewOperations = {
        listModelOptions(
          providerId: string,
          options: { signal?: AbortSignal } = {},
        ) {
          return listModelOptions(client, providerId, options.signal);
        },
        submitModelOnlyRun(options: {
          intent: ModelOnlyAgentRunIntent;
          signal?: AbortSignal;
        }) {
          return submitModelOnlyRun(
            client,
            exactAttribution,
            options.intent,
            attempts,
            options.signal,
          );
        },
        listDurableModelOnlyRuns(options = {}) {
          return listDurableModelOnlyRuns(client, options.signal);
        },
      };
      return Object.freeze(viewOperations);
    },
  });

  return {
    operations,
    clear() {
      attempts.clear();
    },
  };
}

async function listModelOptions(
  client: TrustedRouteClient,
  providerId: string,
  signal: AbortSignal | undefined,
): Promise<ModelOptionCatalog> {
  const exactProviderId = requireIdentity(providerId, "Model provider identity");
  return parseModelOptions(
    await client.get(
      `/api/v1/model-provider-options/${encodeURIComponent(exactProviderId)}?max_options=256`,
      {
        signal,
        acceptedStatuses: [503],
        maxResponseBytes: 2_097_152,
      },
    ),
    exactProviderId,
  );
}

async function submitModelOnlyRun(
  client: TrustedRouteClient,
  attribution: AgenticViewAttribution,
  intent: ModelOnlyAgentRunIntent,
  attempts: Map<string, RetainedAttempt>,
  signal: AbortSignal | undefined,
): Promise<ModelOnlyAgentRunSubmission> {
  const exactIntent = validateIntent(intent);
  const attemptId = crypto.randomUUID();
  const attempt: RetainedAttempt = {
    attemptId,
    idempotencyKey: crypto.randomUUID(),
    attribution,
    state: "dispatching",
  };
  attempts.set(attemptId, attempt);
  trimAttempts(attempts);

  try {
    const value = await client.post("/api/v1/agent-runs", {
      signal,
      headers: { "Idempotency-Key": attempt.idempotencyKey },
      acceptedStatuses: [409],
      maxResponseBytes: 2_097_152,
      body: {
        agent_provider_id: exactIntent.agentProviderId,
        model_provider_id: exactIntent.modelProviderId,
        model_id: exactIntent.modelId,
        request: {
          schema_version: 1,
          goal: [{ type: "text", text: exactIntent.goal }],
          metadata: {},
        },
      },
    });
    const result = parseAgentRunResult(value, exactIntent);
    if (result.resultState === "outcome_unknown") {
      attempt.state = "outcome_unknown";
      return { state: "outcome_unknown", attemptId, result };
    }
    attempt.state = "received";
    return { state: "received", attemptId, result };
  } catch (error) {
    if (
      error instanceof ApiClientError &&
      error.kind === "http" &&
      error.status !== undefined &&
      error.status < 500
    ) {
      attempts.delete(attemptId);
      throw error;
    }
    attempt.state = "outcome_unknown";
    return { state: "outcome_unknown", attemptId, result: null };
  }
}

async function listDurableModelOnlyRuns(
  client: TrustedRouteClient,
  signal: AbortSignal | undefined,
): Promise<DurableModelOnlyAgentRunCatalog> {
  let afterSequence = 0;
  let historyTruncated = false;
  const jobs = new Map<string, { jobId: string; createdAt: string }>();

  for (let pageIndex = 0; pageIndex < MAX_EVENT_PAGES; pageIndex += 1) {
    const page = parseEventPage(
      await client.get(
        `/api/v1/events?after_sequence=${afterSequence}&limit=${EVENT_PAGE_LIMIT}`,
        { signal, maxResponseBytes: 4_194_304 },
      ),
      afterSequence,
    );
    for (const event of page.events) {
      const job = modelOnlyJobFromEvent(event);
      if (job !== undefined) {
        jobs.set(job.jobId, job);
      }
    }
    const rowCount = page.events.length + page.invalidSequences.length;
    if (rowCount < EVENT_PAGE_LIMIT) {
      afterSequence = page.maximumSequence;
      break;
    }
    if (page.maximumSequence <= afterSequence) {
      throw new TypeError("Core event cursor did not advance.");
    }
    afterSequence = page.maximumSequence;
    if (pageIndex === MAX_EVENT_PAGES - 1) {
      historyTruncated = true;
    }
  }

  const orderedJobs = [...jobs.values()].sort(
    (left, right) =>
      left.createdAt.localeCompare(right.createdAt) ||
      left.jobId.localeCompare(right.jobId),
  );
  if (orderedJobs.length > MAX_HISTORY_RUNS) {
    historyTruncated = true;
  }
  const selected = orderedJobs.slice(-MAX_HISTORY_RUNS).reverse();
  const runs = await Promise.all(
    selected.map(async (job) => {
      try {
        return parseLegacyInspection(
          await client.get(`/api/v1/agent-runs/${encodeURIComponent(job.jobId)}`, {
            signal,
            maxResponseBytes: 2_097_152,
          }),
          job,
        );
      } catch (error) {
        if (error instanceof ApiClientError && error.status === 401) {
          throw error;
        }
        return unavailableInspection(job);
      }
    }),
  );
  return {
    runs,
    scannedThroughSequence: afterSequence,
    historyTruncated,
  };
}

function parseProviderCatalog(value: unknown): AgenticProviderCatalog {
  const record = requireRecord(value, "Plugin runtime");
  const providers = requireArray(record.active_providers, "Active providers").map(
    (value): AgenticProvider | undefined => {
      const item = requireExactRecord(value, [
        "provider_id",
        "provider_plugin_id",
        "capability_name",
        "risk_class",
        "handler_registered",
      ]);
      const capabilityName = requireString(
        item.capability_name,
        1,
        MAX_IDENTITY_LENGTH,
        "Provider capability",
      );
      if (
        item.handler_registered !== true ||
        (capabilityName !== AGENT_RUN_CAPABILITY &&
          capabilityName !== MODEL_INFER_CAPABILITY)
      ) {
        return undefined;
      }
      return {
        providerId: requireIdentity(item.provider_id, "Provider identity"),
        providerPluginId: requireIdentity(
          item.provider_plugin_id,
          "Provider plugin identity",
        ),
        capabilityName,
        riskClass: requireString(item.risk_class, 1, 64, "Provider risk"),
      };
    },
  );
  const exact = providers.filter(
    (provider): provider is AgenticProvider => provider !== undefined,
  );
  const sort = (left: AgenticProvider, right: AgenticProvider) =>
    left.providerId.localeCompare(right.providerId);
  return {
    runtimeStarted: requireBoolean(record.started, "Runtime started"),
    lifecycleError: requireNullableString(
      record.lifecycle_error,
      1_024,
      "Lifecycle error",
    ),
    activationError: requireNullableString(
      record.activation_error,
      1_024,
      "Activation error",
    ),
    agentProviders: exact
      .filter((provider) => provider.capabilityName === AGENT_RUN_CAPABILITY)
      .sort(sort),
    modelProviders: exact
      .filter((provider) => provider.capabilityName === MODEL_INFER_CAPABILITY)
      .sort(sort),
  };
}

function parseModelOptions(
  value: unknown,
  requestedProviderId: string,
): ModelOptionCatalog {
  const record = requireExactRecord(value, [
    "state",
    "reason",
    "requested_provider_id",
    "provider_id",
    "provider_plugin_id",
    "capability_name",
    "provider_class",
    "data_egress_class",
    "connection_type_id",
    "provider_artifact_digest",
    "options",
  ]);
  const state = requireString(record.state, 1, 32, "Model options state");
  if (state !== "ready" && state !== "unavailable") {
    throw new TypeError("Model options state is invalid.");
  }
  if (record.requested_provider_id !== requestedProviderId) {
    throw new TypeError("Model options provider correlation is invalid.");
  }
  const options = requireArray(record.options, "Model options").map((value) => {
    const item = requireExactRecord(value, [
      "model_id",
      "availability",
      "vector_space_digest",
      "vector_space",
    ]);
    if (item.vector_space_digest !== null || item.vector_space !== null) {
      throw new TypeError("Inference model option contains vector data.");
    }
    return {
      modelId: requireString(item.model_id, 1, 255, "Model identity"),
      availability: requireString(
        item.availability,
        1,
        64,
        "Model availability",
      ),
    };
  });
  if (state === "ready" && record.reason !== null) {
    throw new TypeError("Ready model options contain an unavailable reason.");
  }
  if (state === "unavailable" && options.length > 0) {
    throw new TypeError("Unavailable model options contain options.");
  }
  return {
    state,
    reason: requireNullableString(record.reason, 1_024, "Model options reason"),
    requestedProviderId,
    providerId: requireNullableIdentity(record.provider_id, "Provider identity"),
    providerPluginId: requireNullableIdentity(
      record.provider_plugin_id,
      "Provider plugin identity",
    ),
    capabilityName: requireNullableString(
      record.capability_name,
      255,
      "Provider capability",
    ),
    providerClass: requireNullableString(
      record.provider_class,
      255,
      "Provider class",
    ),
    dataEgressClass: requireNullableString(
      record.data_egress_class,
      255,
      "Data egress class",
    ),
    connectionTypeId: requireNullableString(
      record.connection_type_id,
      255,
      "Connection type",
    ),
    providerArtifactDigest: requireNullableDigest(
      record.provider_artifact_digest,
      "Provider artifact digest",
    ),
    options,
  };
}

function parseAgentRunResult(
  value: unknown,
  intent: ModelOnlyAgentRunIntent,
): ModelOnlyAgentRunResult {
  const record = requireExactRecord(value, [
    "command_name",
    "command_origin",
    "initiator_kind",
    "initiator_id",
    "capability_name",
    "requested_agent_provider_id",
    "requested_model_provider_id",
    "selected_model_id",
    "result_state",
    "result_reason",
    "idempotency_state",
    "idempotency_reason",
    "idempotency_record_state",
    "idempotency_failure_category",
    "idempotency_failure_reason",
    "invocation_state",
    "invocation_reason",
    "agent_run_invocation_id",
    "job_id",
    "run_id",
    "move_id",
    "child_model_invocation_id",
    "response",
    "trace_event_id",
    "trace_event_sequence",
  ]);
  if (
    record.command_name !== "kernel.agent_runs.invoke" ||
    record.command_origin !== "local.http" ||
    record.capability_name !== AGENT_RUN_CAPABILITY ||
    record.requested_agent_provider_id !== intent.agentProviderId ||
    record.requested_model_provider_id !== intent.modelProviderId ||
    record.selected_model_id !== intent.modelId
  ) {
    throw new TypeError("Agent Run response correlation is invalid.");
  }
  requireString(record.initiator_kind, 1, 64, "Initiator kind");
  requireString(record.initiator_id, 1, 255, "Initiator identity");
  for (const [value, label] of [
    [record.idempotency_state, "Idempotency state"],
    [record.idempotency_reason, "Idempotency reason"],
    [record.idempotency_record_state, "Idempotency record state"],
    [record.idempotency_failure_category, "Idempotency failure category"],
    [record.idempotency_failure_reason, "Idempotency failure reason"],
  ] as const) {
    requireNullableString(value, 1_024, label);
  }
  let output: readonly string[] | null = null;
  if (record.response !== null) {
    const response = requireExactRecord(record.response, [
      "schema_version",
      "job_id",
      "run_id",
      "move_id",
      "output",
    ]);
    if (response.schema_version !== 1) {
      throw new TypeError("Agent Run response schema is invalid.");
    }
    const responseJobId = requireString(response.job_id, 1, 255, "Response Job identity");
    const responseRunId = requireString(response.run_id, 1, 255, "Response Run identity");
    const responseMoveId = requireString(
      response.move_id,
      1,
      255,
      "Response Move identity",
    );
    if (
      (record.job_id !== null && record.job_id !== responseJobId) ||
      (record.run_id !== null && record.run_id !== responseRunId) ||
      (record.move_id !== null && record.move_id !== responseMoveId)
    ) {
      throw new TypeError("Agent Run response lifecycle correlation is invalid.");
    }
    output = parseOutput(response.output);
  }
  return {
    resultState: requireString(record.result_state, 1, 64, "Result state"),
    resultReason: requireString(record.result_reason, 1, 1_024, "Result reason"),
    invocationState: requireNullableString(
      record.invocation_state,
      64,
      "Invocation state",
    ),
    invocationReason: requireNullableString(
      record.invocation_reason,
      1_024,
      "Invocation reason",
    ),
    agentRunInvocationId: requireNullableString(
      record.agent_run_invocation_id,
      255,
      "Agent Run invocation",
    ),
    jobId: requireNullableString(record.job_id, 255, "Job identity"),
    runId: requireNullableString(record.run_id, 255, "Run identity"),
    moveId: requireNullableString(record.move_id, 255, "Move identity"),
    childModelInvocationId: requireNullableString(
      record.child_model_invocation_id,
      255,
      "Child model invocation",
    ),
    traceEventId: requireNullableString(
      record.trace_event_id,
      255,
      "Trace event",
    ),
    traceEventSequence: requireNullableSequence(record.trace_event_sequence),
    output,
  };
}

function parseOutput(value: unknown): readonly string[] {
  const blocks = requireArray(value, "Agent Run output");
  if (blocks.length > MAX_OUTPUT_BLOCKS) {
    throw new TypeError("Agent Run output exceeds Shell bounds.");
  }
  let bytes = 0;
  return blocks.map((value) => {
    const block = requireExactRecord(value, ["type", "text"]);
    if (block.type !== "text") {
      throw new TypeError("Agent Run output block is invalid.");
    }
    const text = requireBoundedText(block.text, MAX_OUTPUT_BYTES, "Output text");
    bytes += new TextEncoder().encode(text).byteLength;
    if (bytes > MAX_OUTPUT_BYTES) {
      throw new TypeError("Agent Run output exceeds Shell bounds.");
    }
    return text;
  });
}

interface ParsedEvent {
  readonly sequence: number;
  readonly eventType: string;
  readonly source: string;
  readonly payload: Record<string, unknown>;
  readonly createdAt: string;
}

function parseEventPage(value: unknown, afterSequence: number) {
  const record = requireExactRecord(value, [
    "app_home",
    "database_error",
    "after_sequence",
    "limit",
    "returned_count",
    "invalid_event_count",
    "events",
    "invalid_events",
  ]);
  if (
    record.database_error !== null ||
    record.after_sequence !== afterSequence ||
    record.limit !== EVENT_PAGE_LIMIT
  ) {
    throw new TypeError("Core event page is unavailable or uncorrelated.");
  }
  requireBoundedText(record.app_home, 4_096, "Core application home");
  const events = requireArray(record.events, "Events").map((value): ParsedEvent => {
    const event = requireExactRecord(value, [
      "sequence",
      "id",
      "event_type",
      "actor_id",
      "source",
      "payload",
      "created_at",
    ]);
    return {
      sequence: requireSequence(event.sequence, "Event sequence"),
      eventType: requireString(event.event_type, 1, 255, "Event type"),
      source: requireString(event.source, 1, 255, "Event source"),
      payload: requireRecord(event.payload, "Event payload"),
      createdAt: requireString(event.created_at, 1, 64, "Event timestamp"),
    };
  });
  const invalidSequences = requireArray(
    record.invalid_events,
    "Invalid events",
  ).map((value) => {
    const invalid = requireExactRecord(value, [
      "sequence",
      "event_id",
      "event_type",
      "created_at",
      "error",
    ]);
    requireString(invalid.event_id, 1, 255, "Invalid event identity");
    requireString(invalid.event_type, 1, 255, "Invalid event type");
    requireString(invalid.created_at, 1, 64, "Invalid event timestamp");
    requireString(invalid.error, 1, 1_024, "Invalid event diagnostic");
    return requireSequence(invalid.sequence, "Invalid event sequence");
  });
  if (
    record.returned_count !== events.length ||
    record.invalid_event_count !== invalidSequences.length
  ) {
    throw new TypeError("Core event counts are inconsistent.");
  }
  return {
    events,
    invalidSequences,
    maximumSequence: Math.max(
      afterSequence,
      ...events.map((event) => event.sequence),
      ...invalidSequences,
    ),
  };
}

function modelOnlyJobFromEvent(
  event: ParsedEvent,
): { jobId: string; createdAt: string } | undefined {
  if (event.eventType !== JOB_CREATED_EVENT || event.source !== RUNTIME_SOURCE) {
    return undefined;
  }
  const payload = event.payload;
  if (payload.job_type !== MODEL_ONLY_JOB_TYPE) {
    return undefined;
  }
  const metadata = requireRecord(payload.payload, "Agent Run job metadata");
  if (metadata.execution_profile !== MODEL_ONLY_PROFILE) {
    return undefined;
  }
  return {
    jobId: requireString(payload.job_id, 1, 255, "Agent Run Job identity"),
    createdAt: event.createdAt,
  };
}

function parseLegacyInspection(
  value: unknown,
  job: { jobId: string; createdAt: string },
): DurableModelOnlyAgentRun {
  const record = requireExactRecord(value, [
    "app_home",
    "job_id",
    "inspection_state",
    "inspection_reason",
    "agent_run_invocation_id",
    "run_id",
    "move_id",
    "child_model_invocation_id",
    "job_state",
    "run_state",
    "move_state",
    "relation_id",
    "outer_trace_event_id",
    "failure_closure_event_id",
    "errors",
  ]);
  if (record.job_id !== job.jobId) {
    throw new TypeError("Agent Run inspection correlation is invalid.");
  }
  const errors = requireArray(record.errors, "Inspection diagnostics");
  for (const error of errors) {
    requireString(error, 1, 1_024, "Inspection diagnostic");
  }
  return {
    jobId: job.jobId,
    createdAt: job.createdAt,
    inspectionState: requireString(
      record.inspection_state,
      1,
      64,
      "Inspection state",
    ),
    inspectionReason: requireString(
      record.inspection_reason,
      1,
      1_024,
      "Inspection reason",
    ),
    agentRunInvocationId: requireNullableString(
      record.agent_run_invocation_id,
      255,
      "Agent Run invocation",
    ),
    runId: requireNullableString(record.run_id, 255, "Run identity"),
    moveId: requireNullableString(record.move_id, 255, "Move identity"),
    childModelInvocationId: requireNullableString(
      record.child_model_invocation_id,
      255,
      "Child model invocation",
    ),
    jobState: requireNullableString(record.job_state, 64, "Job state"),
    runState: requireNullableString(record.run_state, 64, "Run state"),
    moveState: requireNullableString(record.move_state, 64, "Move state"),
    relationId: requireNullableString(record.relation_id, 255, "Relation"),
    outerTraceEventId: requireNullableString(
      record.outer_trace_event_id,
      255,
      "Outer trace event",
    ),
    failureClosureEventId: requireNullableString(
      record.failure_closure_event_id,
      255,
      "Failure closure event",
    ),
    diagnosticCount: errors.length,
  };
}

function unavailableInspection(job: {
  jobId: string;
  createdAt: string;
}): DurableModelOnlyAgentRun {
  return {
    jobId: job.jobId,
    createdAt: job.createdAt,
    inspectionState: "unavailable",
    inspectionReason: "Agent Run inspection request failed.",
    agentRunInvocationId: null,
    runId: null,
    moveId: null,
    childModelInvocationId: null,
    jobState: null,
    runState: null,
    moveState: null,
    relationId: null,
    outerTraceEventId: null,
    failureClosureEventId: null,
    diagnosticCount: 0,
  };
}

function validateAttribution(
  value: AgenticViewAttribution,
): AgenticViewAttribution {
  return Object.freeze({
    moduleId: requireIdentity(value.moduleId, "Frontend module identity"),
    viewId: requireString(value.viewId, 1, 255, "Frontend view identity"),
  });
}

function validateIntent(intent: ModelOnlyAgentRunIntent): ModelOnlyAgentRunIntent {
  const goal = requireBoundedText(intent.goal, MAX_GOAL_BYTES, "Agent Run goal");
  if (
    goal.trim().length === 0 ||
    goal.includes("\0") ||
    new TextEncoder().encode(goal).byteLength > MAX_GOAL_BYTES
  ) {
    throw new TypeError("Agent Run goal exceeds the Shell bound.");
  }
  return {
    agentProviderId: requireIdentity(
      intent.agentProviderId,
      "Agent provider identity",
    ),
    modelProviderId: requireIdentity(
      intent.modelProviderId,
      "Model provider identity",
    ),
    modelId: requireString(intent.modelId, 1, 255, "Model identity"),
    goal,
  };
}

function trimAttempts(attempts: Map<string, RetainedAttempt>): void {
  while (attempts.size > 100) {
    const oldest = attempts.keys().next().value as string | undefined;
    if (oldest === undefined) {
      return;
    }
    attempts.delete(oldest);
  }
}

function requireExactRecord(
  value: unknown,
  keys: readonly string[],
): Record<string, unknown> {
  const record = requireRecord(value, "Core projection");
  const actual = Object.keys(record);
  if (
    actual.length !== keys.length ||
    !keys.every((key) => Object.hasOwn(record, key))
  ) {
    throw new TypeError("Core projection shape is invalid.");
  }
  return record;
}

function requireRecord(value: unknown, label: string): Record<string, unknown> {
  if (typeof value !== "object" || value === null || Array.isArray(value)) {
    throw new TypeError(`${label} is invalid.`);
  }
  return value as Record<string, unknown>;
}

function requireArray(value: unknown, label: string): readonly unknown[] {
  if (!Array.isArray(value) || value.length > MAX_COLLECTION) {
    throw new TypeError(`${label} is invalid.`);
  }
  return value;
}

function requireString(
  value: unknown,
  minimum: number,
  maximum: number,
  label: string,
): string {
  if (
    typeof value !== "string" ||
    value.length < minimum ||
    value.length > maximum ||
    value !== value.trim() ||
    value.includes("\0")
  ) {
    throw new TypeError(`${label} is invalid.`);
  }
  return value;
}

function requireNullableString(
  value: unknown,
  maximum: number,
  label: string,
): string | null {
  return value === null ? null : requireString(value, 1, maximum, label);
}

function requireBoundedText(
  value: unknown,
  maximum: number,
  label: string,
): string {
  if (typeof value !== "string" || value.length > maximum) {
    throw new TypeError(`${label} is invalid.`);
  }
  return value;
}

function requireIdentity(value: unknown, label: string): string {
  const identity = requireString(value, 1, MAX_IDENTITY_LENGTH, label);
  if (!IDENTITY.test(identity)) {
    throw new TypeError(`${label} is invalid.`);
  }
  return identity;
}

function requireNullableIdentity(value: unknown, label: string): string | null {
  return value === null ? null : requireIdentity(value, label);
}

function requireNullableDigest(value: unknown, label: string): string | null {
  if (value === null) {
    return null;
  }
  const digest = requireString(value, 71, 71, label);
  if (!DIGEST.test(digest)) {
    throw new TypeError(`${label} is invalid.`);
  }
  return digest;
}

function requireBoolean(value: unknown, label: string): boolean {
  if (typeof value !== "boolean") {
    throw new TypeError(`${label} is invalid.`);
  }
  return value;
}

function requireSequence(value: unknown, label: string): number {
  if (
    typeof value !== "number" ||
    !Number.isSafeInteger(value) ||
    value < 0
  ) {
    throw new TypeError(`${label} is invalid.`);
  }
  return value;
}

function requireNullableSequence(value: unknown): number | null {
  return value === null ? null : requireSequence(value, "Trace event sequence");
}
