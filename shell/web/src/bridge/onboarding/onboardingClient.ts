import type { RuntimeSetupPlan, RuntimeSetupStatus, RuntimeSetupOperations } from "../../contracts/onboarding/runtimeSetup";
import type {
  ConnectionOnboardingInput,
  FunctionModelTarget,
  EmbeddingTargetPresetCreateInput,
  NativeToolOption,
  NativeToolOptionsPage,
  NativeToolCompatibilityState,
  OnboardingOperations,
  PresetCreateInput,
  SequentialCompositionPresetCreateInput,
  SequentialCompositionPresetList,
  WindowsPowerShellOperations,
  WindowsPowerShellSelection,
  WindowsShellProfile,
} from "../../contracts/onboarding/onboarding";
import { ApiClientError } from "../transport/apiClient";
import { createFunctionToolProfileOperations } from "../functionTools/profiles/functionToolClient";
import { profileReasoningOperations } from "../models/profileReasoning";
import type { TrustedRouteClient } from "../transport/trustedRouteClient";
import {
  parseOnboarding,
  parseChatOnlyApply,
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

function nativeToolIdentifier(value: unknown): string {
  const result = string(value);
  if (new TextEncoder().encode(result).length > 255 || /[\uD800-\uDFFF]/u.test(result)) {
    throw new TypeError("Native tool identifier is invalid.");
  }
  return result;
}

function nativeToolOperationId(value: unknown): string {
  if (typeof value !== "string" || !/^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/.test(value)) {
    throw new TypeError("Native tool check identity is invalid.");
  }
  return value;
}

function modelCheckTarget(input: FunctionModelTarget) {
  if (!["model.infer.tools.v1", "model.infer.contextual_tools.v1", "model.infer.contextual_tools.v2",
    "model.infer.contextual_tools.v3", "model.infer.contextual_tools.v4"].includes(input.contractId) ||
    /[\u0000-\u001f*]/u.test(input.modelId)) throw new TypeError("An exact function-tool model is required.");
  return { provider_id: nativeToolIdentifier(input.providerId), provider_plugin_id: nativeToolIdentifier(input.providerPluginId),
    model_id: nativeToolIdentifier(input.modelId), contract_id: input.contractId };
}

function checkScopeDigest(value: unknown): string {
  if (typeof value !== "string" || !/^sha256:[0-9a-f]{64}$/.test(value)) throw new TypeError("A reviewed check scope is required.");
  return value;
}

function checkReceipt(value: unknown, operationId: string) {
  const response = exactRecord(value, ["schema_version", "operation_id", "state"], "Model check response is invalid.");
  if (response.schema_version !== 1 || response.operation_id !== operationId ||
    !["supported", "not_confirmed", "outcome_unknown", "unavailable", "access_denied"].includes(response.state as string)) {
    throw new TypeError("Model check response is invalid.");
  }
  return Object.freeze({ operationId, state: response.state as NativeToolCompatibilityState });
}

function nativeToolCursor(value: unknown): { value: string; digest: string; offset: number } {
  const match = typeof value === "string" && /^(sha256:[0-9a-f]{64}):([1-9][0-9]{0,9})$/.exec(value);
  const offset = match ? Number(match[2]) : 0;
  if (!match || offset % 256 !== 0 || offset > 2_147_483_392) {
    throw new TypeError("Native tool page cursor is invalid.");
  }
  return { value: value as string, digest: match[1], offset };
}

export function createOnboardingOperations(
  client: TrustedRouteClient,
): OnboardingOperations {
  return Object.freeze({
    runtimeSetup: runtimeSetupOperations(client),
    windowsPowerShell: windowsPowerShellOperations(client),
    profileReasoning: profileReasoningOperations(client),
    async reviewFunctionModel(input: FunctionModelTarget & { signal?: AbortSignal }) {
      const target = modelCheckTarget(input);
      const response = exactRecord(await client.post("/api/v1/onboarding/function-models/review", {
        body: target, signal: input.signal, maxResponseBytes: MAX_RESPONSE_BYTES,
      }), ["capability_name", ...Object.keys(target), "connection_id", "scope_digest"], "Model review is invalid.");
      if (response.capability_name !== "model.infer" || Object.entries(target).some(([key, value]) => response[key] !== value)) {
        throw new TypeError("The reviewed model changed.");
      }
      return Object.freeze({ providerId: input.providerId, providerPluginId: input.providerPluginId,
        modelId: input.modelId, contractId: input.contractId, connectionId: nativeToolIdentifier(response.connection_id),
        scopeDigest: checkScopeDigest(response.scope_digest) });
    },
    async checkFunctionModel(input: Parameters<NonNullable<OnboardingOperations["checkFunctionModel"]>>[0]) {
      if (input.allowBillableCheck !== true) throw new TypeError("Explicit model check consent is required.");
      const operationId = nativeToolOperationId(input.operationId);
      const value = await client.post("/api/v1/onboarding/function-models/check", {
        body: { ...modelCheckTarget(input), operation_id: operationId, expected_scope_digest: checkScopeDigest(input.expectedScopeDigest),
          allow_billable_check: true }, signal: input.signal, maxResponseBytes: MAX_RESPONSE_BYTES,
      });
      return checkReceipt(value, operationId);
    },
    async listNativeToolOptions(options: NonNullable<Parameters<NonNullable<OnboardingOperations["listNativeToolOptions"]>>[0]> = {}): Promise<NativeToolOptionsPage> {
      const requested = options.cursor == null ? null : nativeToolCursor(options.cursor);
      const selections = options.selections?.map(item => ({
        capability_name: item.capabilityName, provider_id: nativeToolIdentifier(item.providerId),
        provider_plugin_id: nativeToolIdentifier(item.providerPluginId), model_id: nativeToolIdentifier(item.modelId),
      }));
      if (selections && (requested || !selections.length || selections.length > 2 ||
        new Set(selections.map(item => item.capability_name)).size !== selections.length)) throw new TypeError("Invalid saved tool selections.");
      const response = exactRecord(
        await client.post("/api/v1/onboarding/native-tool-options/query", {
          body: selections ? { selections } : requested ? { cursor: requested.value } : {},
          headers: { Accept: "application/json; profile=tool-model-evidence" },
          signal: options.signal,
          maxResponseBytes: 1_048_576,
        }),
        ["schema_version", "options", "catalog_digest", "next_cursor"],
        "Native tool options response is invalid.",
      );
      if (response.schema_version !== 1) throw new TypeError("Native tool options version is unsupported.");
      const catalogDigest = response.catalog_digest;
      if (typeof catalogDigest !== "string" || !/^sha256:[0-9a-f]{64}$/.test(catalogDigest) ||
        requested && requested.digest !== catalogDigest) {
        throw new TypeError("Native tool choices changed. Fetch choices again.");
      }
      const next = response.next_cursor === null ? null : nativeToolCursor(response.next_cursor);
      if (next && (next.digest !== catalogDigest || next.offset !== (requested?.offset ?? 0) + 256)) {
        throw new TypeError("Native tool continuation is invalid.");
      }
      const items = array(response.options);
      if (items.length > 512) throw new TypeError("Native tool options exceed their limit.");
      const seen = new Set<string>();
      const counts = { "image.generate": 0, "web.search": 0 };
      const parsed = items.map((item): NativeToolOption => {
        const raw = record(item);
        const fields = exactRecord(item,
          ["capability_name", "provider_id", "provider_plugin_id", "model_id", ...(Object.hasOwn(raw, "compatibility") ? ["compatibility"] : []),
            ...(["evidence", "catalog_provider_id"].filter(key => Object.hasOwn(raw, key))),
            ...(Object.hasOwn(raw, "check_scope_digest") ? ["check_scope_digest"] : [])],
          "Native tool option is invalid.",
        );
        if (fields.capability_name !== "image.generate" && fields.capability_name !== "web.search") {
          throw new TypeError("Native tool capability is unsupported.");
        }
        if (++counts[fields.capability_name] > 256) throw new TypeError("Native tool capability options exceed their limit.");
        const compatibility = fields.compatibility ?? "supported";
        if (compatibility !== "supported" && compatibility !== "unverified" || fields.compatibility === null) {
          throw new TypeError("Native tool compatibility is invalid.");
        }
        const checkScopeDigest = fields.check_scope_digest ?? null;
        if (checkScopeDigest !== null && (typeof checkScopeDigest !== "string" || !/^sha256:[0-9a-f]{64}$/.test(checkScopeDigest))) {
          throw new TypeError("Native tool check scope is invalid.");
        }
        const evidence = fields.evidence;
        if (evidence !== undefined && (evidence !== "checked" && evidence !== "declared" && evidence !== "suggested" && evidence !== "account" ||
          (evidence === "checked" || evidence === "declared") !== (compatibility === "supported"))) {
          throw new TypeError("Native tool option evidence is inconsistent.");
        }
        const option: NativeToolOption = {
          ...(evidence !== undefined ? { evidence } : {}),
          ...(fields.catalog_provider_id != null ? { catalogProviderId: nativeToolIdentifier(fields.catalog_provider_id) } : {}),
          capabilityName: fields.capability_name,
          providerId: nativeToolIdentifier(fields.provider_id),
          providerPluginId: nativeToolIdentifier(fields.provider_plugin_id),
          modelId: nativeToolIdentifier(fields.model_id),
          compatibility,
          checkScopeDigest,
        };
        const identity = JSON.stringify([option.capabilityName, option.providerId, option.providerPluginId, option.modelId]);
        if (seen.has(identity)) throw new TypeError("Native tool options contain duplicate identities.");
        seen.add(identity);
        return Object.freeze(option);
      });
      if (next && Math.max(counts["image.generate"], counts["web.search"]) !== 256) {
        throw new TypeError("Native tool continuation lacks a complete page.");
      }
      if (requested && parsed.length === 0) throw new TypeError("Native tool continuation is empty.");
      if (selections && (next || parsed.some(item => !selections.some(target =>
        target.capability_name === item.capabilityName && target.provider_id === item.providerId &&
        target.provider_plugin_id === item.providerPluginId && target.model_id === item.modelId)))) {
        throw new TypeError("The saved tool selection changed.");
      }
      return Object.freeze({ options: Object.freeze(parsed), catalogDigest, nextCursor: next?.value ?? null });
    },
    async checkNativeToolCompatibility(input: Parameters<NonNullable<OnboardingOperations["checkNativeToolCompatibility"]>>[0]) {
      const operationId = nativeToolOperationId(input.operationId);
      if (typeof input.expectedScopeDigest !== "string" || !/^sha256:[0-9a-f]{64}$/.test(input.expectedScopeDigest)) {
        throw new TypeError("Native tool check scope is required.");
      }
      if (input.allowBillableCheck !== true || !["image.generate", "web.search"].includes(input.capabilityName)) {
        throw new TypeError("Explicit native tool compatibility consent is required.");
      }
      const value = await client.post("/api/v1/onboarding/native-tool-options/check", {
        body: { operation_id: operationId, expected_scope_digest: input.expectedScopeDigest, capability_name: input.capabilityName,
          provider_id: nativeToolIdentifier(input.providerId), provider_plugin_id: nativeToolIdentifier(input.providerPluginId),
          model_id: nativeToolIdentifier(input.modelId), allow_billable_check: true },
        signal: input.signal, maxResponseBytes: MAX_RESPONSE_BYTES,
      });
      return checkReceipt(value, operationId);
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
    async applyChatOnlyOnboarding(input: Parameters<OnboardingOperations["applyChatOnlyOnboarding"]>[0]) {
      return parseChatOnlyApply(await client.post("/api/v1/onboarding/apply-chat-only", {
        signal: input.signal, acceptedStatuses: [422], maxResponseBytes: MAX_RESPONSE_BYTES,
        body: { provider_key: input.providerKey, model_id: input.modelId },
      }));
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
          headers: { Accept: "application/json; profile=model-input-support" },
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
            compaction_provider_id: input.compactionProviderId ?? null,
            compaction_provider_plugin_id: input.compactionProviderPluginId ?? null,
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
          compaction_provider_id: input.compactionProviderId ?? null,
          compaction_provider_plugin_id: input.compactionProviderPluginId ?? null,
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
        headers: { Accept: "application/json; profile=model-input-support" },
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
    compaction_provider_id: input.compactionProviderId ?? null,
    compaction_provider_plugin_id: input.compactionProviderPluginId ?? null,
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


function windowsPowerShellOperations(client: TrustedRouteClient): WindowsPowerShellOperations {
  const route = "/api/v1/onboarding/windows-powershell";
  function profileBody(profile: WindowsShellProfile) {
    if (!/^preset_[0-9a-f]{32}$/.test(profile.presetId) || !/^rev_[0-9a-f]{32}$/.test(profile.presetRevision))
      throw new TypeError("A current Agent profile is required.");
    return { preset_id: profile.presetId, preset_revision: profile.presetRevision };
  }
  function parse(value: unknown): WindowsPowerShellSelection | null {
    const invalid = "The current PowerShell selection could not be verified.";
    const response = exactRecord(value, ["schema_version", "selection"], invalid);
    if (response.schema_version !== 1) throw new TypeError(invalid);
    if (response.selection === null) return null;
    const item = exactRecord(response.selection, ["state", "computer_selection_id", "selection_revision", "review_token",
      "shell_profile_id", "dialect_id", "executable", "executable_revision"], invalid);
    const state = item.state as WindowsPowerShellSelection["state"];
    if (!["not_selected", "selected", "disabled", "stale", "unavailable"].includes(state) ||
      typeof item.selection_revision !== "number" || !Number.isSafeInteger(item.selection_revision) ||
      item.selection_revision < 0) throw new TypeError(invalid);
    const executable = item.executable === null ? null : string(item.executable);
    const executableRevision = item.executable_revision === null ? null : checkScopeDigest(item.executable_revision);
    const reviewToken = item.review_token === null ? null : checkScopeDigest(item.review_token);
    if (executable === null ? item.shell_profile_id !== null || item.dialect_id !== null || executableRevision !== null || state === "selected"
      : item.shell_profile_id !== "shell.windows.powershell.desktop.v1" || item.dialect_id !== "shell.powershell.desktop.v1" ||
        !executableRevision || !reviewToken || /[\u0000-\u001f\u007f]/u.test(executable)) throw new TypeError(invalid);
    return { state, computerSelectionId: checkScopeDigest(item.computer_selection_id), selectionRevision: item.selection_revision,
      executable, executableRevision, reviewToken };
  }
  return {
    async inspect(signal) { return parse(await client.get(route, { signal, maxResponseBytes: 8192 })); },
    async reviewProfile(profile, signal) {
      const body = await client.post(route + "/review-profile", { signal, maxResponseBytes: 8192, body: profileBody(profile) });
      const { required, ...response } = exactRecord(body, ["schema_version", "required", "selection"], "Invalid Computer review.");
      const selection = parse(response);
      if (typeof required !== "boolean" || (!required && selection !== null)) throw new TypeError("Invalid Computer review.");
      return { required, selection };
    },
    async save({ choice, reviewToken, expectedRevision, profile, signal }) {
      if (!["powershell", "disabled"].includes(choice) || !Number.isSafeInteger(expectedRevision) || expectedRevision < 0)
        throw new TypeError("Review the current PowerShell choice before saving.");
      const current = parse(await client.post(route, { signal, maxResponseBytes: 8192,
        body: { choice, review_token: checkScopeDigest(reviewToken), expected_revision: expectedRevision,
          ...(profile ? { profile: profileBody(profile) } : {}) } }));
      if (current?.state !== (choice === "powershell" ? "selected" : "disabled")) throw new TypeError("Refresh the saved PowerShell choice.");
      return current;
    },
  };
}

function runtimeSetupOperations(client: TrustedRouteClient): RuntimeSetupOperations {
  const route = "/api/v1/onboarding/runtime-setup";
  return {
    async inspect(options = {}) {
      return parseRuntimeSetup(await client.get(route, { signal: options.signal, maxResponseBytes: MAX_RESPONSE_BYTES }));
    },
    async review(input) {
      return parseRuntimeSetup(await client.post(`${route}/review`, {
        signal: input.signal, maxResponseBytes: MAX_RESPONSE_BYTES,
        body: { inference_model: input.inferenceModel, embedding_model: input.embeddingModel },
      }));
    },
    async approve(input) {
      const result = parseRuntimeSetup(await client.post(`${route}/approve`, {
        signal: input.signal, maxResponseBytes: MAX_RESPONSE_BYTES,
        body: { operation_id: input.operationId, plan_digest: input.planDigest, approve: true,
          acknowledge_interrupted: input.acknowledgeInterrupted },
      }));
      if (result.operation_id !== input.operationId) throw new TypeError("Runtime setup operation changed.");
      return result;
    },
    async cancel(input) {
      const result = parseRuntimeSetup(await client.post(`${route}/cancel`, {
        signal: input.signal, maxResponseBytes: MAX_RESPONSE_BYTES, body: { operation_id: input.operationId },
      }));
      if (result.operation_id !== input.operationId) throw new TypeError("Runtime setup operation changed.");
      return result;
    },
  };
}

function parseRuntimeSetup(value: unknown): RuntimeSetupStatus {
  const raw = exactRecord(value, ["schema_version", "operation_id", "state", "plan", "plan_digest", "progress", "interrupted_previous"], "Runtime setup status is invalid.");
  if (raw.schema_version !== 1 || typeof raw.state !== "string" || !["idle", "review", "review_expired", "running", "cancelling", "ready", "needs_attention", "cancelled", "outcome_unknown"].includes(raw.state)) {
    throw new TypeError("Runtime setup state is invalid.");
  }
  const text = (v: unknown) => {
    if (typeof v !== "string" || new TextEncoder().encode(v).length > 4096 || /[\u0000-\u001f\u007f\uD800-\uDFFF]/u.test(v)) throw new TypeError("Runtime setup text is invalid.");
    return v;
  };
  const count = (v: unknown, minimum = 0) => {
    if (typeof v !== "number" || !Number.isSafeInteger(v) || v < minimum) throw new TypeError("Runtime setup count is invalid.");
    return v;
  };
  let plan: RuntimeSetupPlan | null = null;
  if (raw.plan !== null) {
    const strings = ["platform", "architecture", "host_label", "runtime_state", "runtime_version", "runtime_path", "install_path", "asset_name", "asset_url", "asset_sha256", "release_version", "inference_model", "embedding_model"];
    const booleans = ["native_approval_required", "inference_ready", "embedding_ready"];
    const counts = ["asset_bytes", "inference_bytes", "embedding_bytes", "free_disk_bytes"];
    const p = exactRecord(raw.plan, [...strings, ...booleans, ...counts], "Runtime setup plan is invalid.");
    strings.forEach(k => text(p[k])); booleans.forEach(k => boolean(p[k])); counts.forEach(k => count(p[k], -1));
    if (!["macos", "windows", "linux", "unsupported"].includes(p.platform as string) || !["ready", "installed", "missing", "needs_attention"].includes(p.runtime_state as string)) throw new TypeError("Runtime setup plan is unsupported.");
    plan = Object.freeze({ ...p }) as unknown as RuntimeSetupPlan;
  }
  let progress: RuntimeSetupStatus["progress"] = null;
  if (raw.progress !== null) {
    const p = exactRecord(raw.progress, ["stage", "completed_bytes", "total_bytes", "model"], "Runtime setup progress is invalid.");
    const stage = text(p.stage);
    if (!["inspecting", "downloading", "installing", "starting", "pulling", "verifying"].includes(stage)) throw new TypeError("Runtime setup stage is invalid.");
    progress = { stage, completed_bytes: count(p.completed_bytes), total_bytes: count(p.total_bytes), model: text(p.model) };
  }
  const operationId = raw.operation_id === null ? null : nativeToolOperationId(raw.operation_id);
  const digest = raw.plan_digest === null ? null : text(raw.plan_digest);
  if (digest !== null && !/^sha256:[0-9a-f]{64}$/.test(digest) || (raw.state === "idle") !== (operationId === null) || (operationId !== null && (plan === null || digest === null)) || (raw.state === "idle" && (plan !== null || digest !== null || progress !== null))) {
    throw new TypeError("Runtime setup correlation is invalid.");
  }
  return Object.freeze({ schema_version: 1, operation_id: operationId, state: raw.state as RuntimeSetupStatus["state"], plan, plan_digest: digest, progress,
    interrupted_previous: boolean(raw.interrupted_previous) });
}
