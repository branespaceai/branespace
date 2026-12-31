import { parsePluginRuntime } from "../plugins/pluginRuntimeInventoryParser";
import { parseContextFacts } from "../models/contextFacts";
import { splitModelAdvice } from "../models/modelAdvice";
import type {
  AgenticProvider,
  AgenticProviderCatalog,
  DurableModelOnlyAgentRun,
  ModelOnlyAgentRunIntent,
  ModelOnlyAgentRunResult,
  ModelOptionCatalog,
} from "../../contracts/agents/agentic";
import {
  MAX_IDENTITY_LENGTH,
  requireArray,
  requireBoolean,
  requireBoundedText,
  requireExactRecord,
  requireIdentity,
  requireNullableDigest,
  requireNullableIdentity,
  requireNullableSequence,
  requireNullableString,
  requireRecord,
  requireSequence,
  requireString,
} from "./agenticProjectionValidation";

const MAX_OUTPUT_BLOCKS = 64;

const MAX_OUTPUT_BYTES = 1_048_576;

export const EVENT_PAGE_LIMIT = 100;

const MODEL_ONLY_PROFILE = "agent.run.single_move.model_only.v1";

const MODEL_ONLY_JOB_TYPE = "agent.run.v1";

const RUNTIME_SOURCE = "kernel.runtime";

const JOB_CREATED_EVENT = "kernel.job.created";

const AGENT_RUN_CAPABILITY = "agent.run";

const MODEL_INFER_CAPABILITY = "model.infer";

const MODEL_EMBED_CAPABILITY = "model.embed";

const MEMORY_RECALL_CAPABILITY = "memory.recall";

const MEMORY_OBSERVE_CAPABILITY = "memory.observe";

export function parseProviderCatalog(value: unknown): AgenticProviderCatalog {
  const record = requireRecord(value, "Plugin runtime");
  // Partial inventories cannot establish that a provider lacks a contract.
  const runtime = record.started === true && record.lifecycle_error === null && record.activation_error === null &&
    record.provider_contract_sidecar_omitted_count === 0 && record.activated_plugin_omitted_count === 0 &&
    Array.isArray(record.provider_contract_sidecars) && record.provider_contract_sidecars.length
    ? parsePluginRuntime(value) : undefined;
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
          capabilityName !== MODEL_INFER_CAPABILITY &&
          capabilityName !== MODEL_EMBED_CAPABILITY &&
          capabilityName !== MEMORY_RECALL_CAPABILITY &&
          capabilityName !== MEMORY_OBSERVE_CAPABILITY &&
          capabilityName !== "memory.revectorize" &&
          capabilityName !== "context.compact")
      ) {
        return undefined;
      }
      const steward = capabilityName === AGENT_RUN_CAPABILITY ? "ai.branespace.core.agent_runtime"
        : capabilityName === MODEL_INFER_CAPABILITY ? "ai.branespace.core.models" : undefined;
      return {
        contractIds: steward && runtime ? runtime.providerContracts.filter(contract =>
          contract.providerId === item.provider_id && contract.providerPluginId === item.provider_plugin_id &&
          contract.capabilityName === capabilityName && contract.stewardPluginId === steward,
        ).map(contract => contract.contractId) : undefined,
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
    runtimeGenerationId: runtime?.generationId,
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
    embeddingProviders: exact
      .filter((provider) => provider.capabilityName === MODEL_EMBED_CAPABILITY)
      .sort(sort),
    memoryRecallProviders: exact
      .filter((provider) => provider.capabilityName === MEMORY_RECALL_CAPABILITY)
      .sort(sort),
    memoryRevectorizeProviders: exact
      .filter((provider) => provider.capabilityName === "memory.revectorize")
      .sort(sort),
    compactionProviders: exact.filter(provider => provider.capabilityName === "context.compact").sort(sort),
    memoryObserveProviders: exact
      .filter((provider) => provider.capabilityName === MEMORY_OBSERVE_CAPABILITY)
      .sort(sort),
  };
}

export function parseModelOptions(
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
    const { option, ...advice } = splitModelAdvice(value);
    const item = requireExactRecord(option, [
      "model_id",
      "availability",
      "vector_space_digest",
      "vector_space",
      "context_facts",
    ]);
    if (item.vector_space_digest !== null || item.vector_space !== null) {
      throw new TypeError("Inference model option contains vector data.");
    }
    const contextFacts = parseContextFacts(item.context_facts);
    if (advice.modelAdvice && (!contextFacts?.modelRevision || record.capability_name !== MODEL_INFER_CAPABILITY ||
        record.provider_class !== "local_runtime" || record.data_egress_class !== "local_process" ||
        item.availability !== "available")) {
      throw new TypeError("Model advice requires an available local inference model.");
    }
    return {
      ...advice,
      contextFacts,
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

export function parseAgentRunResult(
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

export function parseEventPage(value: unknown, afterSequence: number) {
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

export function modelOnlyJobFromEvent(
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

export function parseLegacyInspection(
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

export function unavailableInspection(job: {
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
