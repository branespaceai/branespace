import type { RunRequestControls, RunRequestControlsSnapshot, RunRequestControlsSource } from "../../../contracts/agents/runRequestControls";
import { vi } from "vitest";
import type { ModelOnlyCompositionPresetCatalog, ModelOnlyCompositionPreset, ModelOnlyRunAuthority, AgentSessionExecutionProfile, ModelOptionCatalog } from "../../../contracts/agents/agentic";
import type { SequentialCompositionPresetList, SequentialCompositionPresetV5, SequentialCompositionPresetV4 } from "../../../contracts/onboarding/onboarding";


export const AGENT_PROVIDER = "ai.branespace.core.agentic_engine.agent_run";
export const SEQUENTIAL_AGENT_PROVIDER =
  "ai.branespace.core.agentic_engine.agent_run.sequential_trusted_host";
export const AGENT_PLUGIN = "ai.branespace.core.agentic_engine";
export const MODEL_PROVIDER = "ai.branespace.provider.openai.default";
export const MODEL_PLUGIN = "ai.branespace.provider.openai";
export const MODEL_ID = "gpt-5.6";
export const OLLAMA_MODEL_PROVIDER = "ai.branespace.provider.ollama.default";
export const OLLAMA_MODEL_PLUGIN = "ai.branespace.provider.ollama";
export const QWEN_MODEL_ID = "qwen3.8:27b-mxfp8";
export const PRESET_ID = `preset_${"a".repeat(32)}`;
export const SEQUENTIAL_PRESET_ID = `preset_${"d".repeat(32)}`;
export const SEQUENTIAL_PRESET_REVISION = `rev_${"e".repeat(32)}`;
export const QWEN_SEQUENTIAL_PRESET_ID = `preset_${"6".repeat(32)}`;
export const QWEN_SEQUENTIAL_PRESET_REVISION = `rev_${"6".repeat(32)}`;

export function runControlsFixture(initial?: RunRequestControls) {
  let snapshot: RunRequestControlsSnapshot | undefined = initial ? { revision: 1, controls: initial, policyRevision: 1, selectionRevision: 1 } : undefined;
  const listeners = new Set<() => void>();
  const refresh = vi.fn<RunRequestControlsSource["refresh"]>(async () => {
    if (!snapshot) throw new Error("Fixture settings unavailable");
    return snapshot;
  });
  const source: RunRequestControlsSource = {
    getSnapshot: () => snapshot,
    refresh,
    subscribe(listener) { listeners.add(listener); return { dispose() { listeners.delete(listener); } }; },
  };
  return { source, refresh, publish(controls: RunRequestControls | undefined) {
    snapshot = controls ? { revision: (snapshot?.revision ?? 0) + 1, controls, policyRevision: (snapshot?.revision ?? 0) + 1, selectionRevision: (snapshot?.revision ?? 0) + 1 } : undefined;
    for (const listener of listeners) listener();
    return snapshot;
  } };
}

export function defaultCatalog(): ModelOnlyCompositionPresetCatalog {
  return { defaultPresetId: PRESET_ID, presets: [preset()] };
}

export function defaultSequentialCatalog(): SequentialCompositionPresetList {
  const candidate = (
    presetId: string,
    revision: string,
    modelId: string,
  ) => ({
    family: "agent.run.composition_preset.sequential_trusted_host.v5" as const,
    executionProfile:
      "agent.run.sequential.conversation_tools_trusted_host.v4" as const,
    presetId,
    displayName: `Agent profile — ${modelId}`,
    agentProviderId: SEQUENTIAL_AGENT_PROVIDER,
    agentProviderPluginId: AGENT_PLUGIN,
    modelProviderId: MODEL_PROVIDER,
    modelProviderPluginId: MODEL_PLUGIN,
    modelId,
    memoryMode: "disabled" as const,
    memoryPluginId: null,
    memoryRecallProviderId: null,
    memoryObserveProviderId: null,
    memoryScopeId: null,
    computerSelectionId: `sha256:${"a".repeat(64)}`,
    imageGenerationProviderId: null,
    imageGenerationProviderPluginId: null,
    imageGenerationModelId: null,
    webSearchProviderId: null,
    webSearchProviderPluginId: null,
    webSearchModelId: null,
    revision,
    availability: "available" as const,
    availabilityReason: null,
  });
  return {
    defaultPresetId: SEQUENTIAL_PRESET_ID,
    presets: [
      candidate(SEQUENTIAL_PRESET_ID, SEQUENTIAL_PRESET_REVISION, MODEL_ID),
      candidate(`preset_${"5".repeat(32)}`, `rev_${"5".repeat(32)}`, "gpt-5.5"),
      candidate(`preset_${"4".repeat(32)}`, `rev_${"4".repeat(32)}`, "gpt-4.1"),
    ],
  };
}

export function toolSequentialCatalog(): SequentialCompositionPresetList {
  const candidate = sequentialPresetV5({
    memoryMode: "bound",
    memoryPluginId: "ai.branespace.memory",
    memoryRecallProviderId: "ai.branespace.memory.recall",
    memoryObserveProviderId: "ai.branespace.memory.observe",
    memoryScopeId: "default",
    imageGenerationProviderId: "ai.branespace.provider.openai.image",
    imageGenerationProviderPluginId: MODEL_PLUGIN,
    imageGenerationModelId: "gpt-image-1",
    webSearchProviderId: "ai.branespace.provider.openai.web_search",
    webSearchProviderPluginId: MODEL_PLUGIN,
    webSearchModelId: "gpt-5.6",
  });
  return {
    defaultPresetId: candidate.presetId,
    presets: [candidate],
  };
}

export function sequentialPresetV5(
  overrides: Partial<SequentialCompositionPresetV5> = {},
): SequentialCompositionPresetV5 {
  const current = defaultSequentialCatalog().presets[0];
  if (
    current === undefined ||
    current.family !== "agent.run.composition_preset.sequential_trusted_host.v5"
  ) {
    throw new Error("Expected a current autonomous profile fixture.");
  }
  return {
    ...current,
    family: "agent.run.composition_preset.sequential_trusted_host.v5",
    executionProfile:
      "agent.run.sequential.conversation_tools_trusted_host.v4",
    imageGenerationProviderId: null,
    imageGenerationProviderPluginId: null,
    imageGenerationModelId: null,
    webSearchProviderId: null,
    webSearchProviderPluginId: null,
    webSearchModelId: null,
    ...overrides,
  };
}

export function sequentialPresetV4(
  overrides: Partial<SequentialCompositionPresetV4> = {},
): SequentialCompositionPresetV4 {
  const current = sequentialPresetV5();
  return {
    presetId: current.presetId,
    displayName: current.displayName,
    agentProviderId: current.agentProviderId,
    agentProviderPluginId: current.agentProviderPluginId,
    modelProviderId: current.modelProviderId,
    modelProviderPluginId: current.modelProviderPluginId,
    modelId: current.modelId,
    memoryMode: current.memoryMode,
    memoryPluginId: current.memoryPluginId,
    memoryRecallProviderId: current.memoryRecallProviderId,
    memoryObserveProviderId: current.memoryObserveProviderId,
    memoryScopeId: current.memoryScopeId,
    family: "agent.run.composition_preset.sequential_trusted_host.v4",
    executionProfile:
      "agent.run.sequential.conversation_tools_trusted_host.v4",
    computerResourceReference: "aaaaaaaa-0000-4000-8000-00000000000a",
    imageGenerationProviderId: current.imageGenerationProviderId,
    imageGenerationProviderPluginId:
      current.imageGenerationProviderPluginId,
    imageGenerationModelId: current.imageGenerationModelId,
    webSearchProviderId: current.webSearchProviderId,
    webSearchProviderPluginId: current.webSearchProviderPluginId,
    webSearchModelId: current.webSearchModelId,
    revision: current.revision,
    availability: current.availability,
    availabilityReason: current.availabilityReason,
    ...overrides,
  };
}

export function preset(
  overrides: Partial<ModelOnlyCompositionPreset> = {},
): ModelOnlyCompositionPreset {
  return {
    presetId: PRESET_ID,
    displayName: "OpenAI inference — gpt-5.6",
    agentProviderId: AGENT_PROVIDER,
    agentProviderPluginId: AGENT_PLUGIN,
    modelProviderId: MODEL_PROVIDER,
    modelProviderPluginId: MODEL_PLUGIN,
    modelId: MODEL_ID,
    revision: `rev_${"b".repeat(32)}`,
    availability: "available",
    availabilityReason: null,
    ...overrides,
  };
}

export function authority(
  operation: ModelOnlyRunAuthority["operation"],
  state: ModelOnlyRunAuthority["state"],
  modelId = MODEL_ID,
  executionProfile: AgentSessionExecutionProfile =
    "agent.run.single_move.conversation_history.model_only.v1",
): ModelOnlyRunAuthority {
  return {
    operation,
    state,
    reason: `authority is ${state}`,
    agentProviderId: AGENT_PROVIDER,
    agentProviderPluginId: AGENT_PLUGIN,
    modelProviderId: MODEL_PROVIDER,
    modelProviderPluginId: MODEL_PLUGIN,
    modelId,
    providerClass: "cloud_api",
    dataEgressClass: "external_provider",
    connectionTypeId: "ai.branespace.provider.openai",
    callerPluginId: AGENT_PLUGIN,
    capabilityName: "model.infer",
    riskClass: "high",
    executionProfile,
    bindingDigest: `sha256:${"1".repeat(64)}`,
    requiredGrants: [
      {
        kind: "leaf_model",
        state,
        authorityScopeSchemaId: "model.infer.authority_scope.v1",
        authorityScopeDigest: `sha256:${"2".repeat(64)}`,
      },
      {
        kind: "conversation_history",
        state,
        authorityScopeSchemaId:
          "agent.run.conversation_context_egress_authority_scope.v2",
        authorityScopeDigest: `sha256:${"3".repeat(64)}`,
      },
    ],
    conjunctionActive: state === "active",
    alreadyGranted: false,
    reactivated: false,
    grantFound: state === "revoked",
    alreadyRevoked: false,
  };
}

export function historyRevokedAuthority(
  modelId = MODEL_ID,
  executionProfile: AgentSessionExecutionProfile =
    "agent.run.single_move.conversation_history.model_only.v1",
): ModelOnlyRunAuthority {
  const value = authority("revoke", "revoked", modelId, executionProfile);
  return {
    ...value,
    requiredGrants: [
      { ...value.requiredGrants[0]!, state: "active" },
      { ...value.requiredGrants[1]!, state: "revoked" },
    ],
    conjunctionActive: false,
  };
}

export function toolAuthority(
  operation: ModelOnlyRunAuthority["operation"],
  executionProfile: AgentSessionExecutionProfile,
  states: Readonly<
    Record<
      | "leaf_model"
      | "conversation_history"
      | "memory_retention"
      | "memory_embedding"
      | "image_generation"
      | "web_search",
      "active" | "missing" | "revoked"
    >
  >,
): ModelOnlyRunAuthority {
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
    authorityScopeSchemaId:
      | "model.infer.authority_scope.v1"
      | "model.embed.authority_scope.v1"
      | "agent.run.conversation_context_egress_authority_scope.v2"
      | "image.generate.authority_scope.v1"
      | "image.generate.authority_scope.v2"
      | "web.search.authority_scope.v1",
    providerId: string,
    providerPluginId: string,
    modelId: string,
    digestCharacter: string,
  ) => ({
    kind,
    state: states[kind],
    authorityScopeSchemaId,
    authorityScopeDigest: `sha256:${digestCharacter.repeat(64)}`,
    callerPluginId,
    capabilityName,
    riskClass: "high" as const,
    providerId,
    providerPluginId,
    modelId,
    providerClass: "cloud_api",
    dataEgressClass: "external_provider",
    connectionTypeId: "ai.branespace.provider.openai.connection.account",
  });
  const requiredGrants = [
    grant(
      "leaf_model",
      AGENT_PLUGIN,
      "model.infer",
      "model.infer.authority_scope.v1",
      MODEL_PROVIDER,
      MODEL_PLUGIN,
      MODEL_ID,
      "2",
    ),
    grant(
      "conversation_history",
      AGENT_PLUGIN,
      "model.infer",
      "agent.run.conversation_context_egress_authority_scope.v2",
      MODEL_PROVIDER,
      MODEL_PLUGIN,
      MODEL_ID,
      "3",
    ),
    grant(
      "memory_retention",
      "ai.branespace.memory",
      "model.infer",
      "model.infer.authority_scope.v1",
      "ai.branespace.provider.openai.memory-retention",
      MODEL_PLUGIN,
      MODEL_ID,
      "6",
    ),
    grant(
      "memory_embedding",
      "ai.branespace.memory",
      "model.embed",
      "model.embed.authority_scope.v1",
      "ai.branespace.provider.openai.embedding",
      MODEL_PLUGIN,
      "text-embedding-3-small",
      "7",
    ),
    grant(
      "image_generation",
      AGENT_PLUGIN,
      "image.generate",
      executionProfile ===
        "agent.run.sequential.conversation_tools_trusted_host.v3" ||
      executionProfile ===
        "agent.run.sequential.conversation_contextual_tools_trusted_host.v3" ||
      executionProfile ===
        "agent.run.sequential.conversation_tools_trusted_host.v4" ||
      executionProfile ===
        "agent.run.sequential.conversation_contextual_tools_trusted_host.v4" ||
      executionProfile ===
        "agent.run.sequential.conversation_contextual_tools_trusted_host.v5"
        ? "image.generate.authority_scope.v2"
        : "image.generate.authority_scope.v1",
      "ai.branespace.provider.openai.image",
      MODEL_PLUGIN,
      "gpt-image-1",
      "4",
    ),
    grant(
      "web_search",
      AGENT_PLUGIN,
      "web.search",
      "web.search.authority_scope.v1",
      "ai.branespace.provider.openai.web_search",
      MODEL_PLUGIN,
      "gpt-5.6",
      "5",
    ),
  ];
  const conjunctionActive = requiredGrants.every(
    (candidate) => candidate.state === "active",
  );
  return {
    operation,
    state: conjunctionActive
      ? "active"
      : requiredGrants.some((candidate) => candidate.state === "missing")
        ? "missing"
        : "revoked",
    reason: "tool authority",
    agentProviderId: SEQUENTIAL_AGENT_PROVIDER,
    agentProviderPluginId: AGENT_PLUGIN,
    modelProviderId: MODEL_PROVIDER,
    modelProviderPluginId: MODEL_PLUGIN,
    modelId: MODEL_ID,
    providerClass: "cloud_api",
    dataEgressClass: "external_provider",
    connectionTypeId: "ai.branespace.provider.openai.connection.account",
    callerPluginId: AGENT_PLUGIN,
    capabilityName: "model.infer",
    riskClass: "high",
    executionProfile,
    bindingDigest: `sha256:${"1".repeat(64)}`,
    requiredGrants,
    conjunctionActive,
    alreadyGranted: false,
    reactivated: false,
    grantFound: operation === "revoke",
    alreadyRevoked: false,
  };
}

export function defaultModelOptions(): ModelOptionCatalog {
  return {
    state: "ready",
    reason: null,
    requestedProviderId: MODEL_PROVIDER,
    providerId: MODEL_PROVIDER,
    providerPluginId: MODEL_PLUGIN,
    capabilityName: "model.infer",
    providerClass: "cloud_api",
    dataEgressClass: "external_provider",
    connectionTypeId: "ai.branespace.provider.openai.connection.account",
    providerArtifactDigest: `sha256:${"c".repeat(64)}`,
    options: [
      { modelId: "gpt-5.6", availability: "available" },
      { modelId: "gpt-5.5", availability: "available" },
    ],
  };
}
