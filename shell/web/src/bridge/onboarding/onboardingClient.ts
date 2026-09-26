import type {
  ConnectionOnboardingInput,
  EmbeddingTargetPresetCreateInput,
  NativeToolOption,
  OnboardingOperations,
  PresetCreateInput,
  SequentialCompositionPresetCreateInput,
  SequentialCompositionPresetList,
} from "../../contracts/onboarding/onboarding";
import { ApiClientError } from "../transport/apiClient";
import { createFunctionToolProfileOperations } from "../functionTools/profiles/functionToolClient";
import type { TrustedRouteClient } from "../transport/trustedRouteClient";
import {
  parseOnboarding,
  rejectOnboardingFailure,
  parsePresetList,
  parsePreset,
  parseSequentialPresetList,
  parseSequentialPreset,
  parseSequentialCompositionOptions,
  parseEmbeddingPresetList,
  parseEmbeddingPreset,
  record,
  exactRecord,
  array,
  string,
  boolean,
  number,
} from "./onboardingProjections";

export {
  OnboardingCommandRejectedError,
  SequentialPresetCompatibilityError,
} from "./onboardingProjections";

const MAX_RESPONSE_BYTES = 65_536;

export function createOnboardingOperations(
  client: TrustedRouteClient,
): OnboardingOperations {
  return Object.freeze({
    async listNativeToolOptions(options: { signal?: AbortSignal } = {}) {
      const response = exactRecord(
        await client.get("/api/v1/onboarding/native-tool-options", {
          signal: options.signal,
          maxResponseBytes: 262_144,
        }),
        ["schema_version", "options"],
        "Native tool options response is invalid.",
      );
      if (response.schema_version !== 1) throw new TypeError("Native tool options version is unsupported.");
      const items = array(response.options);
      if (items.length > 256) throw new TypeError("Native tool options exceed their limit.");
      const seen = new Set<string>();
      const identifier = (value: unknown) => {
        const result = string(value);
        if (new TextEncoder().encode(result).length > 255 || /[\uD800-\uDFFF]/u.test(result)) {
          throw new TypeError("Native tool identifier is invalid.");
        }
        return result;
      };
      return items.map((item): NativeToolOption => {
        const fields = exactRecord(item,
          ["capability_name", "provider_id", "provider_plugin_id", "model_id"],
          "Native tool option is invalid.",
        );
        if (fields.capability_name !== "image.generate" && fields.capability_name !== "web.search") {
          throw new TypeError("Native tool capability is unsupported.");
        }
        const option: NativeToolOption = {
          capabilityName: fields.capability_name,
          providerId: identifier(fields.provider_id),
          providerPluginId: identifier(fields.provider_plugin_id),
          modelId: identifier(fields.model_id),
        };
        const identity = JSON.stringify(option);
        if (seen.has(identity)) throw new TypeError("Native tool options contain duplicate identities.");
        seen.add(identity);
        return Object.freeze(option);
      });
    },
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
      if (input.exactModel !== undefined) {
        query.append("exact_model_provider_id", input.exactModel.modelProviderId);
        query.append("exact_model_id", input.exactModel.modelId);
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

function embeddingPresetBody(input: EmbeddingTargetPresetCreateInput) {
  return {
    display_name: input.displayName,
    embedding_provider_id: input.embeddingProviderId,
    embedding_provider_plugin_id: input.embeddingProviderPluginId,
    embedding_model_id: input.embeddingModelId,
  };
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
