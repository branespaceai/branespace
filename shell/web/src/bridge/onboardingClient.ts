import type {
  CompositionPreset,
  CompositionPresetList,
  ConnectionOnboardingInput,
  EmbeddingTargetPreset,
  EmbeddingTargetPresetCreateInput,
  EmbeddingTargetPresetList,
  OnboardingDefaultSelection,
  OnboardingOperations,
  OnboardingPluginStatus,
  OnboardingProviderStatus,
  OnboardingReadinessBlocker,
  OnboardingSnapshot,
  PresetCreateInput,
  SequentialCompositionComputerOption,
  SequentialCompositionOptions,
  SequentialCompositionMemoryMode,
  SequentialCompositionPreset,
  SequentialCompositionPresetCreateInput,
  SequentialCompositionPresetList,
} from "../contracts/onboarding";
import type { JsonValue } from "../contracts/pluginSettings";
import { ApiClientError } from "./apiClient";
import { createFunctionToolProfileOperations } from "./functionToolClient";
import type { TrustedRouteClient } from "./trustedRouteClient";

const MAX_RESPONSE_BYTES = 65_536;
const PRESET_ID = /^preset_[0-9a-f]{32}$/;
const REVISION = /^rev_[0-9a-f]{32}$/;
const COMPUTER_SELECTION_ID = /^sha256:[0-9a-f]{64}$/;
const SEQUENTIAL_PRESET_FAMILY_V1 =
  "agent.run.composition_preset.sequential_trusted_host.v1";
const SEQUENTIAL_PRESET_FAMILY_V2 =
  "agent.run.composition_preset.sequential_trusted_host.v2";
const SEQUENTIAL_PRESET_FAMILY_V3 =
  "agent.run.composition_preset.sequential_trusted_host.v3";
const SEQUENTIAL_PRESET_FAMILY_V4 =
  "agent.run.composition_preset.sequential_trusted_host.v4";
const SEQUENTIAL_PRESET_FAMILY_V5 =
  "agent.run.composition_preset.sequential_trusted_host.v5";
const SEQUENTIAL_PRESET_PROFILE_V1 = "agent.run.sequential.trusted_host.v1";
const SEQUENTIAL_PRESET_PROFILE_V2 =
  "agent.run.sequential.conversation_tools_trusted_host.v2";
const SEQUENTIAL_PRESET_PROFILE_V3 =
  "agent.run.sequential.conversation_tools_trusted_host.v3";
const SEQUENTIAL_PRESET_PROFILE_V4 =
  "agent.run.sequential.conversation_tools_trusted_host.v4";

export class SequentialPresetCompatibilityError extends TypeError {
  constructor() {
    super("Sequential composition preset family or execution profile is unsupported.");
    this.name = "SequentialPresetCompatibilityError";
  }
}

export class OnboardingCommandRejectedError extends Error {
  readonly failureCode: string;
  readonly completedSteps: readonly string[];

  constructor(failureCode: string, completedSteps: readonly string[]) {
    super(onboardingFailureMessage(failureCode));
    this.name = "OnboardingCommandRejectedError";
    this.failureCode = failureCode;
    this.completedSteps = completedSteps;
  }
}

export function createOnboardingOperations(
  client: TrustedRouteClient,
): OnboardingOperations {
  return Object.freeze({
    async inspectOnboarding(options: { signal?: AbortSignal } = {}) {
      return parseOnboarding(
        await client.get("/api/v1/onboarding", {
          signal: options.signal,
          maxResponseBytes: MAX_RESPONSE_BYTES,
        }),
      );
    },
    async prepareProvider(
      input: Parameters<OnboardingOperations["prepareProvider"]>[0],
    ) {
      const value = await client.post("/api/v1/onboarding/prepare-provider", {
          signal: input.signal,
          acceptedStatuses: [422],
          body: {
            provider_key: input.providerKey,
            settings: input.settings,
            secret_values: input.secretValues,
          },
          maxResponseBytes: MAX_RESPONSE_BYTES,
        });
      rejectOnboardingFailure(value);
      const response = exactRecord(
        value,
        [
          "schema_version",
          "state",
          "provider_key",
          "completed_steps",
          "restart_required",
        ],
        "Onboarding provider preparation response is invalid.",
      );
      if (number(response.schema_version) !== 1 || response.state !== "prepared") {
        throw new TypeError(
          "Onboarding provider preparation response version is unsupported.",
        );
      }
      return {
        state: "prepared" as const,
        providerKey: string(response.provider_key),
        completedSteps: array(response.completed_steps).map(string),
        restartRequired: boolean(response.restart_required),
      };
    },
    async applyOnboarding(
      input: Parameters<OnboardingOperations["applyOnboarding"]>[0],
    ) {
      const value = await client.post("/api/v1/onboarding/apply", {
          signal: input.signal,
          acceptedStatuses: [422],
          body: {
            inference: {
              provider_key: input.inference.providerKey,
              model_id: input.inference.modelId,
              settings: input.inference.settings,
              secret_values: input.inference.secretValues,
            },
            embedding: {
              provider_key: input.embedding.providerKey,
              model_id: input.embedding.modelId,
              settings: input.embedding.settings,
              secret_values: input.embedding.secretValues,
            },
          },
          maxResponseBytes: MAX_RESPONSE_BYTES,
        });
      rejectOnboardingFailure(value);
      const response = exactRecord(
        value,
        [
          "schema_version",
          "state",
          "completed_steps",
          "inference_preset_id",
          "embedding_preset_id",
          "restart_required",
        ],
        "Onboarding apply response is invalid.",
      );
      if (number(response.schema_version) !== 1 || response.state !== "configured") {
        throw new TypeError("Onboarding apply response version is unsupported.");
      }
      return {
        state: "configured" as const,
        completedSteps: array(response.completed_steps).map(string),
        inferencePresetId: string(response.inference_preset_id),
        embeddingPresetId: string(response.embedding_preset_id),
        restartRequired: boolean(response.restart_required),
      };
    },
    async onboardConnection(input: ConnectionOnboardingInput) {
      const response = record(
        await client.post("/api/v1/connections/onboard", {
          signal: input.signal,
          headers: { "Idempotency-Key": crypto.randomUUID() },
          body: {
            connection_type_id: input.connectionTypeId,
            display_name: input.displayName,
            settings: input.settings,
            secret_values: input.secretValues,
            explicit_secret_refs: {},
            set_default: true,
          },
          maxResponseBytes: MAX_RESPONSE_BYTES,
        }),
      );
      if (string(response.result_state) !== "completed" || response.connection === null) {
        throw new TypeError("Connection onboarding response is incomplete.");
      }
    },
    async listCompositionPresets(options: { signal?: AbortSignal } = {}) {
      return parsePresetList(
        await client.get("/api/v1/agent-run-composition-presets?limit=100", {
          signal: options.signal,
          maxResponseBytes: MAX_RESPONSE_BYTES,
        }),
      );
    },
    async createCompositionPreset(input: PresetCreateInput) {
      const response = record(
        await client.post("/api/v1/agent-run-composition-presets", {
          signal: input.signal,
          body: {
            display_name: input.displayName,
            agent_provider_id: input.agentProviderId,
            agent_provider_plugin_id: input.agentProviderPluginId,
            model_provider_id: input.modelProviderId,
            model_provider_plugin_id: input.modelProviderPluginId,
            model_id: input.modelId,
          },
          maxResponseBytes: MAX_RESPONSE_BYTES,
        }),
      );
      return parsePreset(response.preset);
    },
    async setDefaultCompositionPreset(input: {
      presetId: string;
      expectedRevision: string;
      signal?: AbortSignal;
    }) {
      const response = record(
        await client.put("/api/v1/agent-run-composition-presets/default", {
          signal: input.signal,
          body: {
            preset_id: input.presetId,
            expected_revision: input.expectedRevision,
          },
          maxResponseBytes: MAX_RESPONSE_BYTES,
        }),
      );
      if (response.default === null) {
        throw new TypeError("Composition preset default response is incomplete.");
      }
    },
    async replaceCompositionPreset(input: PresetCreateInput & { presetId: string; expectedRevision: string }) {
      const response = record(await client.put(`/api/v1/agent-run-composition-presets/${encodeURIComponent(input.presetId)}`, {
        signal: input.signal,
        body: {
          expected_revision: input.expectedRevision,
          display_name: input.displayName,
          agent_provider_id: input.agentProviderId,
          agent_provider_plugin_id: input.agentProviderPluginId,
          model_provider_id: input.modelProviderId,
          model_provider_plugin_id: input.modelProviderPluginId,
          model_id: input.modelId,
        },
        maxResponseBytes: MAX_RESPONSE_BYTES,
      }));
      return parsePreset(response.preset);
    },
    async deleteCompositionPreset(input: { presetId: string; expectedRevision: string; signal?: AbortSignal }) {
      await client.delete(`/api/v1/agent-run-composition-presets/${encodeURIComponent(input.presetId)}`, {
        signal: input.signal,
        body: { expected_revision: input.expectedRevision },
        maxResponseBytes: MAX_RESPONSE_BYTES,
      });
    },
    async clearDefaultCompositionPreset(input: { expectedPresetId: string | null; expectedPresetRevision: string | null; signal?: AbortSignal }) {
      await client.delete("/api/v1/agent-run-composition-presets/default", {
        signal: input.signal,
        body: {
          expected_preset_id: input.expectedPresetId,
          expected_preset_revision: input.expectedPresetRevision,
        },
        maxResponseBytes: MAX_RESPONSE_BYTES,
      });
    },
    async listSequentialCompositionPresets(
      options: { signal?: AbortSignal } = {},
    ) {
      return getSequentialCompositionPresets(client, options);
    },
    async createSequentialCompositionPreset(
      input: SequentialCompositionPresetCreateInput,
    ) {
      const response = record(
        rejectPresetConflict(
          await client.post("/api/v1/agent-run-sequential-composition-presets", {
            signal: input.signal,
            acceptedStatuses: [409],
            body: sequentialPresetBody(input),
            maxResponseBytes: MAX_RESPONSE_BYTES,
          }),
        ),
      );
      return parseSequentialPreset(response.preset);
    },
    async setDefaultSequentialCompositionPreset(input: {
      presetId: string;
      expectedRevision: string;
      signal?: AbortSignal;
    }) {
      const response = record(
        await client.put(
          "/api/v1/agent-run-sequential-composition-presets/default",
          {
            signal: input.signal,
            body: {
              preset_id: input.presetId,
              expected_revision: input.expectedRevision,
            },
            maxResponseBytes: MAX_RESPONSE_BYTES,
          },
        ),
      );
      if (response.default === null) {
        throw new TypeError(
          "Sequential composition preset default response is incomplete.",
        );
      }
    },
    async replaceSequentialCompositionPreset(
      input: SequentialCompositionPresetCreateInput & {
        presetId: string;
        expectedRevision: string;
      },
    ) {
      const response = record(
        await client.put(
          `/api/v1/agent-run-sequential-composition-presets/${encodeURIComponent(input.presetId)}`,
          {
            signal: input.signal,
            body: {
              expected_revision: input.expectedRevision,
              ...sequentialPresetBody(input),
            },
            maxResponseBytes: MAX_RESPONSE_BYTES,
          },
        ),
      );
      return parseSequentialPreset(response.preset);
    },
    async deleteSequentialCompositionPreset(input: {
      presetId: string;
      expectedRevision: string;
      signal?: AbortSignal;
    }) {
      await client.delete(
        `/api/v1/agent-run-sequential-composition-presets/${encodeURIComponent(input.presetId)}`,
        {
          signal: input.signal,
          body: { expected_revision: input.expectedRevision },
          maxResponseBytes: MAX_RESPONSE_BYTES,
        },
      );
    },
    async clearDefaultSequentialCompositionPreset(input: {
      expectedPresetId: string | null;
      expectedPresetRevision: string | null;
      signal?: AbortSignal;
    }) {
      await client.delete(
        "/api/v1/agent-run-sequential-composition-presets/default",
        {
          signal: input.signal,
          body: {
            expected_preset_id: input.expectedPresetId,
            expected_preset_revision: input.expectedPresetRevision,
          },
          maxResponseBytes: MAX_RESPONSE_BYTES,
        },
      );
    },
    async listSequentialCompositionOptions(
      input: Parameters<
        OnboardingOperations["listSequentialCompositionOptions"]
      >[0],
    ) {
      const query = new URLSearchParams();
      query.append("agent_provider_id", input.agentProviderId);
      if (input.memoryCandidate !== undefined) {
        query.append(
          "memory_recall_provider_id",
          input.memoryCandidate.memoryRecallProviderId,
        );
        query.append(
          "memory_observe_provider_id",
          input.memoryCandidate.memoryObserveProviderId,
        );
        query.append("memory_scope_id", input.memoryCandidate.memoryScopeId);
      }
      return parseSequentialCompositionOptions(
        await client.get(
          `/api/v1/agent-runs/sequential/composition-options?${query.toString()}`,
          {
            signal: input.signal,
            maxResponseBytes: 2_097_152,
          },
        ),
        input.agentProviderId,
      );
    },
    async listEmbeddingTargetPresets(options: { signal?: AbortSignal } = {}) {
      return parseEmbeddingPresetList(
        await client.get("/api/v1/model-embedding-target-presets?limit=100", {
          signal: options.signal,
          maxResponseBytes: MAX_RESPONSE_BYTES,
        }),
      );
    },
    async createEmbeddingTargetPreset(input: EmbeddingTargetPresetCreateInput) {
      const response = record(
        await client.post("/api/v1/model-embedding-target-presets", {
          signal: input.signal,
          body: embeddingPresetBody(input),
          maxResponseBytes: MAX_RESPONSE_BYTES,
        }),
      );
      return parseEmbeddingPreset(response.preset);
    },
    async setDefaultEmbeddingTargetPreset(input: {
      presetId: string;
      expectedRevision: string;
      signal?: AbortSignal;
    }) {
      const response = record(
        await client.put("/api/v1/model-embedding-target-presets/default", {
          signal: input.signal,
          body: {
            preset_id: input.presetId,
            expected_revision: input.expectedRevision,
          },
          maxResponseBytes: MAX_RESPONSE_BYTES,
        }),
      );
      if (response.default === null) {
        throw new TypeError("Embedding preset default response is incomplete.");
      }
    },
    async replaceEmbeddingTargetPreset(
      input: EmbeddingTargetPresetCreateInput & {
        presetId: string;
        expectedRevision: string;
      },
    ) {
      const response = record(
        await client.put(
          `/api/v1/model-embedding-target-presets/${encodeURIComponent(input.presetId)}`,
          {
            signal: input.signal,
            body: {
              expected_revision: input.expectedRevision,
              ...embeddingPresetBody(input),
            },
            maxResponseBytes: MAX_RESPONSE_BYTES,
          },
        ),
      );
      return parseEmbeddingPreset(response.preset);
    },
    async deleteEmbeddingTargetPreset(input: {
      presetId: string;
      expectedRevision: string;
      signal?: AbortSignal;
    }) {
      await client.delete(
        `/api/v1/model-embedding-target-presets/${encodeURIComponent(input.presetId)}`,
        {
          signal: input.signal,
          body: { expected_revision: input.expectedRevision },
          maxResponseBytes: MAX_RESPONSE_BYTES,
        },
      );
    },
    async clearDefaultEmbeddingTargetPreset(input: {
      expectedPresetId: string | null;
      expectedPresetRevision: string | null;
      signal?: AbortSignal;
    }) {
      await client.delete("/api/v1/model-embedding-target-presets/default", {
        signal: input.signal,
        body: {
          expected_preset_id: input.expectedPresetId,
          expected_preset_revision: input.expectedPresetRevision,
        },
        maxResponseBytes: MAX_RESPONSE_BYTES,
      });
    },
  });
}

export async function getSequentialCompositionPresets(
  client: TrustedRouteClient,
  options: { signal?: AbortSignal } = {},
): Promise<SequentialCompositionPresetList> {
  const catalog = parseSequentialPresetList(
    await client.get(
      "/api/v1/agent-run-sequential-composition-presets?limit=100",
      {
        signal: options.signal,
        maxResponseBytes: MAX_RESPONSE_BYTES,
      },
    ),
  );
  if (
    catalog.defaultPresetId !== null &&
    !catalog.presets.some((preset) => preset.presetId === catalog.defaultPresetId)
  ) {
    // The Agent default is shared, but this endpoint lists workspace profiles
    // only. Resolve the other supported document instead of trusting a dangling
    // pointer or requiring it to appear in the wrong catalog.
    const preset = await createFunctionToolProfileOperations(
      client,
    ).inspectFunctionToolProfile({
      presetId: catalog.defaultPresetId,
      signal: options.signal,
    });
    if (
      preset.status !== "active" ||
      preset.revision !== catalog.defaultPresetRevision
    ) {
      throw new TypeError("Sequential composition preset default correlation is invalid.");
    }
  }
  return { defaultPresetId: catalog.defaultPresetId, presets: catalog.presets };
}

function parseOnboarding(value: unknown): OnboardingSnapshot {
  const source = record(value);
  if (number(source.schema_version) !== 6 || string(source.contribution_id) !== "ai.branespace.shell.onboarding") {
    throw new TypeError("Onboarding response version is unsupported.");
  }
  const state = string(source.state);
  if (state !== "needs_setup" && state !== "configured") {
    throw new TypeError("Onboarding response state is invalid.");
  }
  const readinessState = string(source.readiness_state);
  if (
    readinessState !== "ready" &&
    readinessState !== "repair_required" &&
    readinessState !== "indeterminate"
  ) {
    throw new TypeError("Onboarding readiness state is invalid.");
  }
  return {
    state,
    hasDefaultPreset: boolean(source.has_default_preset),
    hasDefaultEmbeddingPreset: boolean(source.has_default_embedding_preset),
    defaultInference: parseDefaultSelection(source.default_inference),
    defaultEmbedding: parseDefaultSelection(source.default_embedding),
    readinessState,
    readinessBlockers: array(source.readiness_blockers).map(parseReadinessBlocker),
    restartRequired: boolean(source.restart_required),
    agentPluginId: string(source.agent_plugin_id),
    agentProviderId: string(source.agent_provider_id),
    ollamaCliAvailable: boolean(source.ollama_cli_available),
    ollamaDownloadUrl: url(source.ollama_download_url),
    foundations: array(source.foundations).map(parsePlugin),
    providers: array(source.providers).map(parseProvider),
  };
}

function parseReadinessBlocker(value: unknown): OnboardingReadinessBlocker {
  const source = exactRecord(
    value,
    ["plugin_id", "phase", "code"],
    "Onboarding readiness blocker is invalid.",
  );
  const phase = string(source.phase);
  if (
    phase !== "source" &&
    phase !== "lifecycle" &&
    phase !== "activation" &&
    phase !== "runtime"
  ) {
    throw new TypeError("Onboarding readiness blocker phase is invalid.");
  }
  const code = string(source.code);
  if (!/^[a-z][a-z0-9_]{0,63}$/.test(code)) {
    throw new TypeError("Onboarding readiness blocker code is invalid.");
  }
  return { pluginId: string(source.plugin_id), phase, code };
}

function rejectOnboardingFailure(value: unknown): void {
  const source = record(value);
  if (source.state !== "rejected") return;
  const rejected = exactRecord(
    source,
    ["schema_version", "state", "failure_code", "completed_steps"],
    "Onboarding rejection response is invalid.",
  );
  if (number(rejected.schema_version) !== 1) {
    throw new TypeError("Onboarding rejection response version is unsupported.");
  }
  const failureCode = string(rejected.failure_code);
  if (!/^[a-z][a-z0-9_]{0,63}$/.test(failureCode)) {
    throw new TypeError("Onboarding rejection code is invalid.");
  }
  throw new OnboardingCommandRejectedError(
    failureCode,
    array(rejected.completed_steps).map(string),
  );
}

function onboardingFailureMessage(failureCode: string): string {
  if (failureCode === "activation_runtime_artifact_drift") {
    return "A plugin's executable files changed under an already activated release version. Publish and activate a new plugin release, or restore the exact activated bytes; restarting or reauthorizing cannot repair this.";
  }
  if (failureCode === "runtime_expansion_unavailable") {
    return "Branespace could not publish the bounded onboarding runtime generation. Verify the exact activated plugin releases, then restart Branespace as an explicit recovery step.";
  }
  if (failureCode === "runtime_composition_unavailable") {
    return "Core could not assemble the default Agent profile from the currently active plugins and providers. Review setup readiness, then activate or repair the missing runtime before trying again.";
  }
  return "Core rejected onboarding. Review the current plugin source, lifecycle, and provider configuration before trying again.";
}

function parseDefaultSelection(
  value: unknown,
): OnboardingDefaultSelection | null {
  if (value === null) return null;
  const source = exactRecord(
    value,
    [
      "preset_id",
      "provider_key",
      "provider_id",
      "provider_plugin_id",
      "model_id",
    ],
    "Onboarding default selection is invalid.",
  );
  return {
    presetId: string(source.preset_id),
    providerKey: nullableString(source.provider_key),
    providerId: string(source.provider_id),
    providerPluginId: string(source.provider_plugin_id),
    modelId: string(source.model_id),
  };
}

function parsePlugin(value: unknown): OnboardingPluginStatus {
  const source = record(value);
  const readinessRequirement = string(source.readiness_requirement);
  if (readinessRequirement !== "source" && readinessRequirement !== "activation" && readinessRequirement !== "runtime") {
    throw new TypeError("Onboarding plugin readiness requirement is invalid.");
  }
  return {
    pluginId: string(source.plugin_id),
    label: string(source.label),
    required: boolean(source.required),
    readinessRequirement,
    sourceDiscovered: boolean(source.source_discovered),
    installed: nullableBoolean(source.installed),
    enabled: nullableBoolean(source.enabled),
    activated: boolean(source.activated),
    runtimeLoaded: boolean(source.runtime_loaded),
  };
}

function parseProvider(value: unknown): OnboardingProviderStatus {
  const source = record(value);
  const base = parsePlugin(value);
  const kind = string(source.kind);
  const supportState = string(source.support_state);
  if ((kind !== "cloud" && kind !== "local") || (supportState !== "supported" && supportState !== "contract_only")) {
    throw new TypeError("Onboarding provider classification is invalid.");
  }
  return {
    ...base,
    providerKey: string(source.provider_key),
    kind,
    supportState,
    modelProviderId: nullableString(source.model_provider_id),
    embeddingProviderId: nullableString(source.embedding_provider_id),
    connectionTypeId: string(source.connection_type_id),
    requiredSecretNames: array(source.required_secret_names).map(string),
    suggestedModelIds: array(source.suggested_model_ids).map(string),
    suggestedEmbeddingModelIds: array(source.suggested_embedding_model_ids).map(string),
    suggestedBaseUrl: nullableString(source.suggested_base_url),
    connectionConfigured: boolean(source.connection_configured),
    defaultConnectionAvailable: boolean(source.default_connection_available),
  };
}

function parsePresetList(value: unknown): CompositionPresetList {
  const source = record(value);
  const defaultRecord = source.default === null ? null : record(source.default);
  return {
    defaultPresetId: defaultRecord === null ? null : string(defaultRecord.preset_id),
    presets: array(source.presets).map(parsePreset),
  };
}

function parsePreset(value: unknown): CompositionPreset {
  const source = record(value);
  const availability = string(source.availability);
  if (availability !== "available" && availability !== "unavailable" && availability !== "indeterminate") {
    throw new TypeError("Composition preset availability is invalid.");
  }
  return {
    presetId: string(source.preset_id),
    displayName: string(source.display_name),
    agentProviderId: string(source.agent_provider_id),
    agentProviderPluginId: string(source.agent_provider_plugin_id),
    modelProviderId: string(source.model_provider_id),
    modelProviderPluginId: string(source.model_provider_plugin_id),
    modelId: string(source.model_id),
    revision: string(source.revision),
    availability,
    availabilityReason: nullableString(source.availability_reason),
  };
}

function sequentialPresetBody(input: SequentialCompositionPresetCreateInput) {
  return {
    display_name: input.displayName,
    agent_provider_id: input.agentProviderId,
    agent_provider_plugin_id: input.agentProviderPluginId,
    model_provider_id: input.modelProviderId,
    model_provider_plugin_id: input.modelProviderPluginId,
    model_id: input.modelId,
    memory_mode: input.memoryMode,
    memory_plugin_id: input.memoryPluginId,
    memory_recall_provider_id: input.memoryRecallProviderId,
    memory_observe_provider_id: input.memoryObserveProviderId,
    memory_scope_id: input.memoryScopeId,
    computer_resource_reference: input.computerResourceReference,
    image_generation_provider_id: input.imageGenerationProviderId,
    image_generation_provider_plugin_id:
      input.imageGenerationProviderPluginId,
    image_generation_model_id: input.imageGenerationModelId,
    web_search_provider_id: input.webSearchProviderId,
    web_search_provider_plugin_id: input.webSearchProviderPluginId,
    web_search_model_id: input.webSearchModelId,
  };
}

function parseSequentialPresetList(
  value: unknown,
): SequentialCompositionPresetList & {
  readonly defaultPresetRevision: string | null;
} {
  const source = exactRecord(
    value,
    [
      "family",
      "execution_profile",
      "limit",
      "returned_count",
      "next_after_preset_id",
      "default",
      "presets",
    ],
    "Sequential composition preset catalog is invalid.",
  );
  if (
    string(source.family) !== SEQUENTIAL_PRESET_FAMILY_V1 ||
    string(source.execution_profile) !== SEQUENTIAL_PRESET_PROFILE_V1 ||
    number(source.limit) !== 100 ||
    source.next_after_preset_id !== null
  ) {
    throw new TypeError(
      "Sequential composition preset catalog is invalid or truncated.",
    );
  }
  const presets = array(source.presets).map(parseSequentialPreset);
  if (number(source.returned_count) !== presets.length) {
    throw new TypeError("Sequential composition preset count is inconsistent.");
  }
  if (source.default === null) {
    return { defaultPresetId: null, defaultPresetRevision: null, presets };
  }
  const defaultRecord = exactRecord(
    source.default,
    ["preset_id", "preset_revision", "set_at"],
    "Sequential composition preset default is invalid.",
  );
  const defaultPresetId = patternedString(defaultRecord.preset_id, PRESET_ID);
  const defaultRevision = patternedString(defaultRecord.preset_revision, REVISION);
  string(defaultRecord.set_at);
  const defaultPreset = presets.find(
    (candidate) => candidate.presetId === defaultPresetId,
  );
  if (defaultPreset !== undefined && defaultPreset.revision !== defaultRevision) {
    throw new TypeError(
      "Sequential composition preset default correlation is invalid.",
    );
  }
  return { defaultPresetId, defaultPresetRevision: defaultRevision, presets };
}

function parseSequentialPreset(value: unknown): SequentialCompositionPreset {
  const candidate = record(value);
  const family = string(candidate.family);
  const v2 = family === SEQUENTIAL_PRESET_FAMILY_V2;
  const v3 = family === SEQUENTIAL_PRESET_FAMILY_V3;
  const v4 = family === SEQUENTIAL_PRESET_FAMILY_V4;
  const v5 = family === SEQUENTIAL_PRESET_FAMILY_V5;
  const toolAware = v2 || v3 || v4 || v5;
  if (!toolAware && family !== SEQUENTIAL_PRESET_FAMILY_V1) {
    throw new SequentialPresetCompatibilityError();
  }
  const source = exactRecord(
    value,
    [
      "family",
      "execution_profile",
      "preset_id",
      "display_name",
      "agent_provider_id",
      "agent_provider_plugin_id",
      "model_provider_id",
      "model_provider_plugin_id",
      "model_id",
      "memory_mode",
      "memory_plugin_id",
      "memory_recall_provider_id",
      "memory_observe_provider_id",
      "memory_scope_id",
      ...(v5 ? ["computer_selection_id"] : ["computer_resource_reference"]),
      ...(toolAware
        ? [
            "image_generation_provider_id",
            "image_generation_provider_plugin_id",
            "image_generation_model_id",
            "web_search_provider_id",
            "web_search_provider_plugin_id",
            "web_search_model_id",
          ]
        : []),
      "revision",
      "status",
      "created_at",
      "updated_at",
      "deleted_at",
      "availability",
      "availability_reason",
    ],
    "Sequential composition preset is invalid.",
  );
  const availabilityValue = string(source.availability);
  const memoryModeValue = string(source.memory_mode);
  if (
    availabilityValue !== "available" &&
    availabilityValue !== "unavailable" &&
    availabilityValue !== "indeterminate"
  ) {
    throw new TypeError("Sequential composition preset availability is invalid.");
  }
  const availability: "available" | "unavailable" | "indeterminate" =
    availabilityValue;
  if (memoryModeValue !== "disabled" && memoryModeValue !== "bound") {
    throw new TypeError("Sequential composition preset Memory mode is invalid.");
  }
  const memoryMode: SequentialCompositionMemoryMode = memoryModeValue;
  const memoryPluginId = nullableString(source.memory_plugin_id);
  const memoryRecallProviderId = nullableString(source.memory_recall_provider_id);
  const memoryObserveProviderId = nullableString(source.memory_observe_provider_id);
  const memoryScopeId = nullableString(source.memory_scope_id);
  const memoryValues = [
    memoryPluginId,
    memoryRecallProviderId,
    memoryObserveProviderId,
    memoryScopeId,
  ];
  if (
    (memoryMode === "disabled" && memoryValues.some((item) => item !== null)) ||
    (memoryMode === "bound" && memoryValues.some((item) => item === null))
  ) {
    throw new TypeError("Sequential composition preset Memory binding is invalid.");
  }
  const executionProfile = string(source.execution_profile);
  if (
    source.status !== "active" ||
    source.deleted_at !== null
  ) {
    throw new TypeError("Sequential composition preset lifecycle is invalid.");
  }
  string(source.created_at);
  string(source.updated_at);
  const common = {
    presetId: patternedString(source.preset_id, PRESET_ID),
    displayName: string(source.display_name),
    agentProviderId: string(source.agent_provider_id),
    agentProviderPluginId: string(source.agent_provider_plugin_id),
    modelProviderId: string(source.model_provider_id),
    modelProviderPluginId: string(source.model_provider_plugin_id),
    modelId: string(source.model_id),
    memoryMode,
    memoryPluginId,
    memoryRecallProviderId,
    memoryObserveProviderId,
    memoryScopeId,
    revision: patternedString(source.revision, REVISION),
    availability,
    availabilityReason: nullableString(source.availability_reason),
  };
  if (!toolAware) {
    if (executionProfile !== SEQUENTIAL_PRESET_PROFILE_V1) {
      throw new SequentialPresetCompatibilityError();
    }
    return {
      ...common,
      computerResourceReference: string(source.computer_resource_reference),
      family: SEQUENTIAL_PRESET_FAMILY_V1,
      executionProfile: SEQUENTIAL_PRESET_PROFILE_V1,
      imageGenerationProviderId: null,
      imageGenerationProviderPluginId: null,
      imageGenerationModelId: null,
      webSearchProviderId: null,
      webSearchProviderPluginId: null,
      webSearchModelId: null,
    };
  }
  if (
    (v2 &&
      executionProfile !== SEQUENTIAL_PRESET_PROFILE_V2 &&
      executionProfile !== SEQUENTIAL_PRESET_PROFILE_V3) ||
    ((v3 || v4 || v5) && executionProfile !== SEQUENTIAL_PRESET_PROFILE_V4)
  ) {
    throw new SequentialPresetCompatibilityError();
  }
  const imageGeneration = parseNullableProviderTriple(source, "image_generation");
  const webSearch = parseNullableProviderTriple(source, "web_search");
  const tools = {
    imageGenerationProviderId: imageGeneration.providerId,
    imageGenerationProviderPluginId: imageGeneration.providerPluginId,
    imageGenerationModelId: imageGeneration.modelId,
    webSearchProviderId: webSearch.providerId,
    webSearchProviderPluginId: webSearch.providerPluginId,
    webSearchModelId: webSearch.modelId,
  };
  if (v5) {
    return {
      ...common,
      ...tools,
      family: SEQUENTIAL_PRESET_FAMILY_V5,
      executionProfile: SEQUENTIAL_PRESET_PROFILE_V4,
      computerSelectionId: patternedString(
        source.computer_selection_id,
        COMPUTER_SELECTION_ID,
      ),
    };
  }
  const legacy = {
    ...common,
    computerResourceReference: string(source.computer_resource_reference),
  };
  if (v4) {
    return {
      ...legacy,
      ...tools,
      family: SEQUENTIAL_PRESET_FAMILY_V4,
      executionProfile: SEQUENTIAL_PRESET_PROFILE_V4,
    };
  }
  if (v3) {
    return {
      ...legacy,
      ...tools,
      family: SEQUENTIAL_PRESET_FAMILY_V3,
      executionProfile: SEQUENTIAL_PRESET_PROFILE_V4,
    };
  }
  return {
    ...legacy,
    ...tools,
    family: SEQUENTIAL_PRESET_FAMILY_V2,
    executionProfile:
      executionProfile === SEQUENTIAL_PRESET_PROFILE_V2
        ? SEQUENTIAL_PRESET_PROFILE_V2
        : SEQUENTIAL_PRESET_PROFILE_V3,
  };
}

function parseNullableProviderTriple(
  source: Record<string, unknown>,
  prefix: "image_generation" | "web_search",
): {
  readonly providerId: string | null;
  readonly providerPluginId: string | null;
  readonly modelId: string | null;
} {
  const providerId = nullableString(source[`${prefix}_provider_id`]);
  const providerPluginId = nullableString(
    source[`${prefix}_provider_plugin_id`],
  );
  const modelId = nullableString(source[`${prefix}_model_id`]);
  const values = [providerId, providerPluginId, modelId];
  if (
    values.some((item) => item === null) &&
    values.some((item) => item !== null)
  ) {
    throw new TypeError("Sequential composition provider binding is incomplete.");
  }
  return { providerId, providerPluginId, modelId };
}

function parseSequentialCompositionOptions(
  value: unknown,
  requestedAgentProviderId: string,
): SequentialCompositionOptions {
  const source = exactRecord(
    value,
    [
      "schema_id",
      "schema_version",
      "execution_profile",
      "host_generation_id",
      "agent_provider_id",
      "model_options",
      "memory_disabled_available",
      "memory_bound_options",
      "computer_options",
    ],
    "Sequential composition options response is invalid.",
  );
  if (
    string(source.schema_id) !==
      "agent.run.sequential.composition_options.v2" ||
    number(source.schema_version) !== 2 ||
    string(source.execution_profile) !==
      "agent.run.sequential.trusted_host.v1" ||
    string(source.agent_provider_id) !== requestedAgentProviderId
  ) {
    throw new TypeError("Sequential composition options response is invalid.");
  }
  return {
    hostGenerationId: string(source.host_generation_id),
    agentProviderId: requestedAgentProviderId,
    modelOptions: array(source.model_options).map((value) => {
      const option = exactRecord(
        value,
        [
          "model_provider_id",
          "model_id",
          "model_provider_class",
          "model_data_egress_class",
        ],
        "Sequential model option is invalid.",
      );
      return {
        modelProviderId: string(option.model_provider_id),
        modelId: string(option.model_id),
        modelProviderClass: string(option.model_provider_class),
        modelDataEgressClass: string(option.model_data_egress_class),
      };
    }),
    memoryDisabledAvailable: boolean(source.memory_disabled_available),
    memoryBoundOptions: array(source.memory_bound_options).map((value) => {
      const option = exactRecord(
        value,
        [
          "memory_recall_provider_id",
          "memory_observe_provider_id",
          "memory_plugin_id",
          "memory_scope_id",
        ],
        "Sequential Memory option is invalid.",
      );
      return {
        memoryRecallProviderId: string(option.memory_recall_provider_id),
        memoryObserveProviderId: string(option.memory_observe_provider_id),
        memoryPluginId: string(option.memory_plugin_id),
        memoryScopeId: string(option.memory_scope_id),
      };
    }),
    computerOptions: array(source.computer_options).map(
      (value): SequentialCompositionComputerOption => {
        const option = exactRecord(
          value,
          ["computer_selection_id", "resource_reference", "descriptor"],
          "Sequential computer option is invalid.",
        );
        return {
          computerSelectionId: patternedString(
            option.computer_selection_id,
            COMPUTER_SELECTION_ID,
          ),
          resourceReference: string(option.resource_reference),
          descriptor: jsonRecord(option.descriptor),
        };
      },
    ),
  };
}

function embeddingPresetBody(input: EmbeddingTargetPresetCreateInput) {
  return {
    display_name: input.displayName,
    embedding_provider_id: input.embeddingProviderId,
    embedding_provider_plugin_id: input.embeddingProviderPluginId,
    embedding_model_id: input.embeddingModelId,
  };
}

function parseEmbeddingPresetList(value: unknown): EmbeddingTargetPresetList {
  const source = record(value);
  const defaultRecord = source.default === null ? null : record(source.default);
  return {
    defaultPresetId: defaultRecord === null ? null : string(defaultRecord.preset_id),
    presets: array(source.presets).map(parseEmbeddingPreset),
  };
}

function parseEmbeddingPreset(value: unknown): EmbeddingTargetPreset {
  const source = record(value);
  const availability = string(source.availability);
  if (availability !== "available" && availability !== "unavailable" && availability !== "indeterminate") {
    throw new TypeError("Embedding preset availability is invalid.");
  }
  return {
    presetId: string(source.preset_id),
    displayName: string(source.display_name),
    embeddingProviderId: string(source.embedding_provider_id),
    embeddingProviderPluginId: string(source.embedding_provider_plugin_id),
    embeddingModelId: string(source.embedding_model_id),
    revision: string(source.revision),
    availability,
    availabilityReason: nullableString(source.availability_reason),
    resolvedVectorSpaceDigest: nullableDigest(source.resolved_vector_space_digest),
  };
}

function record(value: unknown): Record<string, unknown> {
  if (typeof value !== "object" || value === null || Array.isArray(value)) throw new TypeError("Local response is invalid.");
  return value as Record<string, unknown>;
}

function rejectPresetConflict(value: unknown): unknown {
  if (typeof value !== "object" || value === null || Array.isArray(value)) {
    return value;
  }
  const source = value as Record<string, unknown>;
  if (Object.keys(source).length !== 1 || !("detail" in source)) return value;
  const detail = string(source.detail);
  if (
    new TextEncoder().encode(detail).byteLength > 256 ||
    /[\u0000-\u001f\u007f]/u.test(detail)
  ) {
    throw new TypeError("Local profile conflict response is invalid.");
  }
  throw new ApiClientError(detail, "http", 409);
}
function exactRecord(
  value: unknown,
  keys: readonly string[],
  message: string,
): Record<string, unknown> {
  const source = record(value);
  const actual = Object.keys(source).sort();
  const expected = [...keys].sort();
  if (
    actual.length !== expected.length ||
    actual.some((key, index) => key !== expected[index])
  ) {
    throw new TypeError(message);
  }
  return source;
}
function array(value: unknown): unknown[] { if (!Array.isArray(value)) throw new TypeError("Local response list is invalid."); return value; }
function string(value: unknown): string { if (typeof value !== "string" || !value || value !== value.trim() || value.includes("\0")) throw new TypeError("Local response string is invalid."); return value; }
function patternedString(value: unknown, pattern: RegExp): string { const candidate = string(value); if (!pattern.test(candidate)) throw new TypeError("Local response identity is invalid."); return candidate; }
function nullableString(value: unknown): string | null { return value === null ? null : string(value); }
function nullableDigest(value: unknown): string | null { const candidate = nullableString(value); if (candidate !== null && !/^sha256:[0-9a-f]{64}$/.test(candidate)) throw new TypeError("Local response digest is invalid."); return candidate; }
function boolean(value: unknown): boolean { if (typeof value !== "boolean") throw new TypeError("Local response boolean is invalid."); return value; }
function nullableBoolean(value: unknown): boolean | null { return value === null ? null : boolean(value); }
function number(value: unknown): number { if (typeof value !== "number" || !Number.isSafeInteger(value)) throw new TypeError("Local response number is invalid."); return value; }
function url(value: unknown): string { const candidate = string(value); if (!candidate.startsWith("https://")) throw new TypeError("Local response URL is invalid."); return candidate; }
function jsonRecord(value: unknown): Record<string, JsonValue> {
  const source = record(value);
  return Object.fromEntries(
    Object.entries(source).map(([key, item]) => [key, jsonValue(item, 1)]),
  );
}
function jsonValue(value: unknown, depth: number): JsonValue {
  if (depth > 12) throw new TypeError("Local response JSON is too deeply nested.");
  if (value === null || typeof value === "string" || typeof value === "boolean") {
    return value;
  }
  if (typeof value === "number" && Number.isFinite(value)) return value;
  if (Array.isArray(value)) return value.map((item) => jsonValue(item, depth + 1));
  const source = record(value);
  return Object.fromEntries(
    Object.entries(source).map(([key, item]) => [key, jsonValue(item, depth + 1)]),
  );
}
