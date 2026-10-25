import { vi } from "vitest";

import type { TrustedRouteClient } from "../transport/trustedRouteClient";
import { type AgenticPresenterAuthority } from "./agenticClient";

export const AGENT_PROVIDER = "ai.branespace.agent.default";

export const MODEL_PROVIDER = "ai.branespace.model.default";

export const EMBEDDING_PROVIDER = "ai.branespace.embedding.default";

export const MODEL_ID = "local-model:latest";

export const EMBEDDING_MODEL_ID = "pplx-embed-context-v1-4b";

export const VECTOR_SPACE_DIGEST = `sha256:${"b".repeat(64)}`;

export const PRESET_ID = `preset_${"a".repeat(32)}`;

export const PRESET_REVISION = `rev_${"c".repeat(32)}`;

export const SEQUENTIAL_PRESET_ID = `preset_${"d".repeat(32)}`;

export const SEQUENTIAL_PRESET_REVISION = `rev_${"e".repeat(32)}`;

export const SESSION_ID = "3aaaaaaa-0000-4000-8000-000000000003";

export const TURN_ID = "4aaaaaaa-0000-4000-8000-000000000004";

export const CHALLENGE_ID = "6aaaaaaa-0000-4000-8000-000000000006";

export const APPROVAL_ID = "7aaaaaaa-0000-4000-8000-000000000007";

export const ORIGINAL_PRESENTER_ID = "8aaaaaaa-0000-4000-8000-000000000008";

export const CURRENT_PRESENTER_ID = "9aaaaaaa-0000-4000-8000-000000000009";

export const APPROVAL_COMMITMENT = `hmac-sha256:${"a".repeat(64)}`;

export const SESSION_EXECUTION_PROFILE =
  "agent.run.single_move.conversation_history.model_only.v1" as const;

export const TOOL_EXECUTION_PROFILE =
  "agent.run.sequential.conversation_tools_trusted_host.v4" as const;

export function currentPresenterAuthority(): AgenticPresenterAuthority {
  return {
    currentMetadata: () => ({
      presenterSessionId: CURRENT_PRESENTER_ID,
      shellOrigin: "http://127.0.0.1:5173",
      actorId: "local.node.operator",
      authorityScope: "app_home:/tmp/branespace-dev",
      issuedAt: "2026-08-28T08:00:00Z",
      expiresAt: "2026-08-28T16:00:00Z",
    }),
    sign: vi.fn(async (unsigned) => ({
      ...unsigned,
      mac: `hmac-sha256:${"f".repeat(64)}`,
    })),
  };
}

export function routeClient(
  get: TrustedRouteClient["get"],
  post: TrustedRouteClient["post"],
  put: TrustedRouteClient["put"] = vi.fn(),
  remove: TrustedRouteClient["delete"] = vi.fn(),
  postBinary: TrustedRouteClient["postBinary"] = vi.fn(),
  stream?: NonNullable<TrustedRouteClient["stream"]>,
  getBinary?: NonNullable<TrustedRouteClient["getBinary"]>,
): TrustedRouteClient {
  return {
    get,
    getBinary,
    post,
    postBinary,
    put,
    delete: remove,
    postWithoutBody: vi.fn(),
    stream,
  };
}

export function sessionSummaryResponse() {
  return {
    session_id: SESSION_ID,
    title: "Continue even if this browser closes.",
    created_at: "2026-08-22T10:00:00.000Z",
    updated_at: "2026-08-22T10:00:01.000Z",
    turn_count: 1,
    latest_turn_id: TURN_ID,
    latest_turn_state: "running",
    active_turn_id: TURN_ID,
    active_turn_state: "running",
    archived: false,
    revision: 2,
  };
}

export function sequentialPresetCatalogResponse() {
  return {
    family: "agent.run.composition_preset.sequential_trusted_host.v1",
    execution_profile: "agent.run.sequential.trusted_host.v1",
    limit: 100,
    returned_count: 1,
    next_after_preset_id: null,
    default: {
      preset_id: SEQUENTIAL_PRESET_ID,
      preset_revision: SEQUENTIAL_PRESET_REVISION,
      set_at: "2026-08-27T10:00:00Z",
    },
    presets: [
      {
        family: "agent.run.composition_preset.sequential_trusted_host.v1",
        execution_profile: "agent.run.sequential.trusted_host.v1",
        preset_id: SEQUENTIAL_PRESET_ID,
        display_name: "Standard agent",
        agent_provider_id: AGENT_PROVIDER,
        agent_provider_plugin_id: "ai.branespace.agent",
        model_provider_id: MODEL_PROVIDER,
        model_provider_plugin_id: "ai.branespace.model",
        model_id: MODEL_ID,
        compaction_provider_id: null,
        compaction_provider_plugin_id: null,
        memory_mode: "bound",
        memory_plugin_id: "ai.branespace.memory",
        memory_recall_provider_id: "ai.branespace.memory.recall",
        memory_observe_provider_id: "ai.branespace.memory.observe",
        memory_scope_id: "default",
        computer_resource_reference: "aaaaaaaa-0000-4000-8000-00000000000a",
        revision: SEQUENTIAL_PRESET_REVISION,
        status: "active",
        created_at: "2026-08-27T10:00:00Z",
        updated_at: "2026-08-27T10:00:00Z",
        deleted_at: null,
        availability: "available",
        availability_reason: null,
      },
    ],
  };
}

export function computerOperationApprovalResponse() {
  return {
    schema_id: "agent.run.computer_operation_approval_query_result.v1",
    schema_version: 1,
    state: "pending",
    approval_id: APPROVAL_ID,
    packet: {
      schema_id: "agent.run.computer_operation_approval_packet.v1",
      schema_version: 1,
      approval_plan_commitment: APPROVAL_COMMITMENT,
      fingerprint: "aaaaaaaaaaaaaaaa",
      plan: {
        schema_id: "agent.run.computer_operation_approval_plan.v1",
        schema_version: 1,
        approval_id: APPROVAL_ID,
        invocation_id: "baaaaaaa-0000-4000-8000-00000000000b",
        job_id: "caaaaaaa-0000-4000-8000-00000000000c",
        run_id: "daaaaaaa-0000-4000-8000-00000000000d",
        delegation_id: "eaaaaaaa-0000-4000-8000-00000000000e",
        worker_generation_id: "faaaaaaa-0000-4000-8000-00000000000f",
        callback_ordinal: 1,
        predicate_ordinal: 1,
        approval_requirement: "per_operation",
        expected_delegation_revision: 1,
        operation_id: "1bbbbbbb-0000-4000-8000-000000000001",
        prospective_allowance_ordinal: 1,
        operation_request_commitment: `hmac-sha256:${"b".repeat(64)}`,
        resource_reference: "aaaaaaaa-0000-4000-8000-00000000000a",
        principal_class: "current_user",
        computer_output_flow_id:
          "computer.output_to_agent_bound_model_and_local_operator.v1",
        presenter_session_id: ORIGINAL_PRESENTER_ID,
        presenter_nonce: "A".repeat(43),
        issued_at: "2026-08-27T10:00:00Z",
        expires_at: "2026-08-27T10:05:00Z",
        request: {
          schema_version: 1,
          executable: "/usr/bin/env",
          arguments: ["lp", "-d", "HP30138B534DD6", "summary.pdf"],
          cwd: "/tmp/branespace-work/outputs",
        },
      },
    },
  };
}

export function sessionTurnResponse() {
  return {
    turn_id: TURN_ID,
    session_id: SESSION_ID,
    state: "running",
    revision: 2,
    selection: {
      preset_id: PRESET_ID,
      preset_revision: PRESET_REVISION,
      preset_display_name: "Local model",
      agent_provider_id: AGENT_PROVIDER,
      agent_provider_plugin_id: "ai.branespace.agent",
      model_provider_id: MODEL_PROVIDER,
      model_provider_plugin_id: "ai.branespace.model",
      model_id: MODEL_ID,
    },
    submitted_message_id: "5aaaaaaa-0000-4000-8000-000000000005",
    submitted_text_blocks: ["Continue even if this browser closes."],
    submitted_content_error: null,
    attachments: [
      {
        position: 1,
        artifact_id: `brane_${"e".repeat(32)}`,
        artifact_version_id: `brane_${"f".repeat(32)}`,
        content_object_id: "a".repeat(64),
        display_name: "workspace.png",
        media_type: "image/png",
        size_bytes: 4,
      },
    ],
    attachment_egress_confirmed: true,
    output_message_id: null,
    output_text_blocks: [],
    output_content_error: null,
    output_artifacts: [],
    output_artifacts_error: null,
    agent_run_invocation_id: null,
    job_id: null,
    run_id: null,
    move_id: null,
    reason_code: "dispatch_started",
    reason: "Core started durable turn execution.",
    provider_failure_code: null,
    accepted_event_sequence: 40,
    latest_event_sequence: 41,
    created_at: "2026-08-22T10:00:00.000Z",
    updated_at: "2026-08-22T10:00:01.000Z",
    started_at: "2026-08-22T10:00:01.000Z",
    terminal_at: null,
  };
}

export function outputArtifactResponse(position: number, displayName: string, sizeBytes: number) {
  const ordinal = position.toString(16);
  return {
    position,
    artifact_id: `brane_${ordinal.repeat(32)}`,
    artifact_version_id: `brane_${ordinal.repeat(31)}f`,
    content_object_id: ordinal.repeat(64),
    display_name: displayName,
    media_type: displayName.endsWith(".png") ? "image/png" : "text/plain",
    size_bytes: sizeBytes,
  };
}

export function sessionResponse() {
  return {
    session: sessionSummaryResponse(),
    turns: [sessionTurnResponse()],
    has_more: false,
    next_cursor: null,
  };
}

export function artifactImportResponse() {
  return {
    command_name: "kernel.artifacts.import",
    command_origin: "local.http",
    result_state: "completed",
    result_reason: "artifact import completed.",
    idempotency_state: "reserved",
    idempotency_reason: "command idempotency key reserved.",
    idempotency_record_state: "completed",
    idempotency_failure_category: null,
    idempotency_failure_reason: null,
    artifact_id: `brane_${"e".repeat(32)}`,
    artifact: {
      artifact_id: `brane_${"e".repeat(32)}`,
      version_id: `brane_${"f".repeat(32)}`,
      content_object_id: "a".repeat(64),
      content_size_bytes: 4,
      artifact_version_relation_id: `relation_${"b".repeat(32)}`,
      version_content_relation_id: `relation_${"c".repeat(32)}`,
      display_name: "workspace.png",
      media_type: "image/png",
    },
  };
}

export function importedArtifact() {
  return {
    artifactId: `brane_${"e".repeat(32)}`,
    versionId: `brane_${"f".repeat(32)}`,
    contentObjectId: "a".repeat(64),
    contentSizeBytes: 4,
    displayName: "workspace.png",
    mediaType: "image/png",
  };
}

export function compositionPresets() {
  return {
    family: "agent.run.composition_preset.model_only.v1",
    execution_profile: "agent.run.single_move.model_only.v1",
    limit: 100,
    returned_count: 1,
    next_after_preset_id: null,
    default: {
      preset_id: PRESET_ID,
      preset_revision: PRESET_REVISION,
      set_at: "2026-08-21T10:00:00Z",
    },
    presets: [
      {
        family: "agent.run.composition_preset.model_only.v1",
        execution_profile: "agent.run.single_move.model_only.v1",
        preset_id: PRESET_ID,
        display_name: "Local model",
        agent_provider_id: AGENT_PROVIDER,
        agent_provider_plugin_id: "ai.branespace.agent",
        model_provider_id: MODEL_PROVIDER,
        model_provider_plugin_id: "ai.branespace.model",
        model_id: MODEL_ID,
        compaction_provider_id: null,
        compaction_provider_plugin_id: null,
        revision: PRESET_REVISION,
        status: "active",
        created_at: "2026-08-21T10:00:00Z",
        updated_at: "2026-08-21T10:00:00Z",
        deleted_at: null,
        availability: "available",
        availability_reason: null,
      },
    ],
  };
}

export function providerAccountModels() {
  return {
    state: "ready",
    reason: null,
    requested_provider_id: MODEL_PROVIDER,
    provider_id: MODEL_PROVIDER,
    provider_plugin_id: "ai.branespace.model",
    capability_name: "model.infer",
    provider_class: "cloud_api",
    data_egress_class: "external_provider",
    connection_type_id: "ai.branespace.provider.openai.connection.account",
    provider_artifact_digest: `sha256:${"d".repeat(64)}`,
    models: [
      {
        model_id: "gpt-5.6",
        classification: "recommended",
        owned_by: "openai",
        created_at: 3,
        context_facts: null,
      },
      {
        model_id: "gpt-4.1",
        classification: "adapter_supported",
        owned_by: "openai",
        created_at: 2,
        context_facts: null,
      },
      {
        model_id: "text-embedding-3-small",
        classification: "account_available",
        owned_by: "openai",
        created_at: 1,
        context_facts: null,
      },
    ],
  };
}

export function modelAuthority(
  operation: "inspect" | "grant" | "revoke",
  state: "active" | "missing" | "revoked",
  executionProfile:
    | "agent.run.single_move.conversation_history.model_only.v1"
    | "agent.run.single_move.conversation_history.contextual.v1" =
    SESSION_EXECUTION_PROFILE,
) {
  return {
    operation,
    state,
    reason: `authority is ${state}`,
    agent_provider_id: AGENT_PROVIDER,
    agent_provider_plugin_id: "ai.branespace.agent",
    model_provider_id: MODEL_PROVIDER,
    model_provider_plugin_id: "ai.branespace.model",
    model_id: MODEL_ID,
    provider_class: "local_process",
    data_egress_class: "local_only",
    connection_type_id: null,
    caller_plugin_id: "ai.branespace.agent",
    capability_name: "model.infer",
    risk_class: "high",
    execution_profile: executionProfile,
    binding_digest: `sha256:${"1".repeat(64)}`,
    required_grants: [
      {
        kind: "leaf_model",
        state,
        authority_scope_schema_id: "model.infer.authority_scope.v1",
        authority_scope_digest: `sha256:${"2".repeat(64)}`,
      },
      {
        kind: "conversation_history",
        state,
        authority_scope_schema_id:
          "agent.run.conversation_context_egress_authority_scope.v2",
        authority_scope_digest: `sha256:${"3".repeat(64)}`,
      },
    ],
    conjunction_active: state === "active",
    already_granted: false,
    reactivated: false,
    grant_found: operation === "revoke",
    already_revoked: false,
  };
}

export function toolAuthoritySelection() {
  return {
    agentProviderId: AGENT_PROVIDER,
    expectedAgentProviderPluginId: "ai.branespace.agent",
    modelProviderId: MODEL_PROVIDER,
    expectedModelProviderPluginId: "ai.branespace.model",
    modelId: MODEL_ID,
    executionProfile: TOOL_EXECUTION_PROFILE,
    conversationAuthorityAgentProviderId:
      "ai.branespace.agent.conversation",
    expectedConversationAuthorityAgentProviderPluginId:
      "ai.branespace.agent",
    memoryMode: "bound",
    memoryPluginId: "ai.branespace.memory",
    memoryRecallProviderId: "ai.branespace.memory.recall",
    memoryObserveProviderId: "ai.branespace.memory.observe",
    memoryScopeId: "default",
    imageGenerationProviderId: "ai.branespace.provider.openai.image",
    imageGenerationProviderPluginId: "ai.branespace.provider.openai",
    imageGenerationModelId: "gpt-image-1",
    webSearchProviderId: "ai.branespace.provider.openai.web_search",
    webSearchProviderPluginId: "ai.branespace.provider.openai",
    webSearchModelId: "gpt-5.6",
  } as const;
}

export function toolAuthority(
  operation: "inspect" | "grant" | "revoke",
  state: "active" | "missing" | "revoked",
  revokedKind?:
    | "conversation_history"
    | "memory_retention"
    | "memory_embedding"
    | "image_generation"
    | "web_search",
  memoryBound = true,
  executionProfile: typeof TOOL_EXECUTION_PROFILE = TOOL_EXECUTION_PROFILE,
) {
  const grant = (
    kind:
      | "leaf_model"
      | "conversation_history"
      | "memory_retention"
      | "memory_embedding"
      | "image_generation"
      | "web_search",
    callerPluginId: string,
    capabilityName:
      | "model.infer"
      | "model.embed"
      | "image.generate"
      | "web.search",
    authorityScopeSchemaId: string,
    providerId: string,
    providerPluginId: string,
    modelId: string,
    digestCharacter: string,
  ) => ({
    kind,
    state:
      revokedKind === kind
        ? "revoked"
        : revokedKind === undefined
          ? state
          : "active",
    authority_scope_schema_id: authorityScopeSchemaId,
    authority_scope_digest: `sha256:${digestCharacter.repeat(64)}`,
    caller_plugin_id: callerPluginId,
    capability_name: capabilityName,
    risk_class: "high",
    provider_id: providerId,
    provider_plugin_id: providerPluginId,
    model_id: modelId,
    provider_class: "remote_service",
    data_egress_class: "external_provider",
    connection_type_id: "ai.branespace.provider.connection",
  });
  const grants = [
    grant(
      "leaf_model",
      "ai.branespace.agent",
      "model.infer",
      "model.infer.authority_scope.v1",
      MODEL_PROVIDER,
      "ai.branespace.model",
      MODEL_ID,
      "2",
    ),
    grant(
      "conversation_history",
      "ai.branespace.agent",
      "model.infer",
      "agent.run.conversation_context_egress_authority_scope.v2",
      MODEL_PROVIDER,
      "ai.branespace.model",
      MODEL_ID,
      "3",
    ),
    ...(memoryBound ? [
      grant(
        "memory_retention",
        "ai.branespace.memory",
        "model.infer",
        "model.infer.authority_scope.v1",
        "ai.branespace.provider.openai.memory-retention",
        "ai.branespace.provider.openai",
        "gpt-5.6",
        "6",
      ),
      grant(
        "memory_embedding",
        "ai.branespace.memory",
        "model.embed",
        "model.embed.authority_scope.v1",
        "ai.branespace.provider.openai.embedding",
        "ai.branespace.provider.openai",
        "text-embedding-3-small",
        "7",
      ),
    ] : []),
    grant(
      "image_generation",
      "ai.branespace.agent",
      "image.generate",
      "image.generate.authority_scope.v2",
      "ai.branespace.provider.openai.image",
      "ai.branespace.provider.openai",
      "gpt-image-1",
      "4",
    ),
    grant(
      "web_search",
      "ai.branespace.agent",
      "web.search",
      "web.search.authority_scope.v1",
      "ai.branespace.provider.openai.web_search",
      "ai.branespace.provider.openai",
      "gpt-5.6",
      "5",
    ),
  ];
  const conjunctionActive = grants.every((item) => item.state === "active");
  return {
    operation,
    state: conjunctionActive ? "active" : state,
    reason: `authority is ${state}`,
    agent_provider_id: AGENT_PROVIDER,
    agent_provider_plugin_id: "ai.branespace.agent",
    model_provider_id: MODEL_PROVIDER,
    model_provider_plugin_id: "ai.branespace.model",
    model_id: MODEL_ID,
    provider_class: "remote_service",
    data_egress_class: "external_provider",
    connection_type_id: "ai.branespace.provider.connection",
    caller_plugin_id: "ai.branespace.agent",
    capability_name: "model.infer",
    risk_class: "high",
    execution_profile: executionProfile,
    binding_digest: `sha256:${"1".repeat(64)}`,
    required_grants: grants,
    conjunction_active: conjunctionActive,
    already_granted: false,
    reactivated: false,
    grant_found: operation === "revoke",
    already_revoked: false,
  };
}

export function provider(
  providerId: string,
  pluginId: string,
  capabilityName: string,
  handlerRegistered: boolean,
) {
  return {
    provider_id: providerId,
    provider_plugin_id: pluginId,
    capability_name: capabilityName,
    risk_class: "high",
    handler_registered: handlerRegistered,
  };
}

export function modelOptions() {
  return {
    state: "ready",
    reason: null,
    requested_provider_id: MODEL_PROVIDER,
    provider_id: MODEL_PROVIDER,
    provider_plugin_id: "ai.branespace.model",
    capability_name: "model.infer",
    provider_class: "local_process",
    data_egress_class: "local_only",
    connection_type_id: null,
    provider_artifact_digest: null,
    options: [
      {
        model_id: MODEL_ID,
        availability: "available",
        context_facts: null,
        vector_space_digest: null,
        vector_space: null,
      },
    ],
  };
}

export function embeddingModelOptions() {
  return {
    state: "ready",
    reason: null,
    requested_provider_id: EMBEDDING_PROVIDER,
    provider_id: EMBEDDING_PROVIDER,
    provider_plugin_id: "ai.branespace.enterprise",
    capability_name: "model.embed",
    provider_class: "local_runtime",
    data_egress_class: "local_process",
    connection_type_id: "ai.example.enterprise.embedding",
    provider_artifact_digest: `sha256:${"a".repeat(64)}`,
    options: [
      {
        model_id: EMBEDDING_MODEL_ID,
        availability: "available",
        context_facts: null,
        vector_space_digest: VECTOR_SPACE_DIGEST,
        vector_space: {
          schema_id: "model.embed.vector_space.v1",
          provider_id: EMBEDDING_PROVIDER,
          provider_plugin_id: "ai.branespace.enterprise",
          model_id: EMBEDDING_MODEL_ID,
          dimensions: 2_560,
        },
      },
    ],
  };
}

export function completedSubmission() {
  return {
    command_name: "kernel.agent_runs.invoke",
    command_origin: "local.http",
    initiator_kind: "local_operator",
    initiator_id: "local.node.operator",
    capability_name: "agent.run",
    requested_agent_provider_id: AGENT_PROVIDER,
    requested_model_provider_id: MODEL_PROVIDER,
    selected_model_id: MODEL_ID,
    result_state: "completed",
    result_reason: "agent run completed.",
    idempotency_state: "reserved",
    idempotency_reason: "reserved",
    idempotency_record_state: "completed",
    idempotency_failure_category: null,
    idempotency_failure_reason: null,
    invocation_state: "succeeded",
    invocation_reason: "agent run completed.",
    agent_run_invocation_id: "agent-invocation-1",
    job_id: "job-1",
    run_id: "run-1",
    move_id: "move-1",
    child_model_invocation_id: "model-invocation-1",
    response: {
      schema_version: 1,
      job_id: "job-1",
      run_id: "run-1",
      move_id: "move-1",
      output: [{ type: "text", text: "real model output" }],
    },
    trace_event_id: "trace-event-1",
    trace_event_sequence: 42,
  };
}

export function legacyInspection(jobId: string) {
  return {
    app_home: "/not-rendered",
    job_id: jobId,
    inspection_state: "completed",
    inspection_reason: "agent run completed with canonical durable facts.",
    agent_run_invocation_id: "agent-invocation-1",
    run_id: "run-1",
    move_id: "move-1",
    child_model_invocation_id: "model-invocation-1",
    job_state: "completed",
    run_state: "completed",
    move_state: "completed",
    relation_id: "relation-1",
    outer_trace_event_id: "trace-event-1",
    failure_closure_event_id: null,
    errors: [],
  };
}

export function jsonResponse(value: unknown): Response {
  return new Response(JSON.stringify(value), {
    status: 200,
    headers: { "Content-Type": "application/json" },
  });
}
