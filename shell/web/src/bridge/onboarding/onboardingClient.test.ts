import { describe, expect, test, vi } from "vitest";
import { createAgenticHostOperations } from "../agents/agenticClient";

import {
  createOnboardingOperations,
  OnboardingCommandRejectedError,
  SequentialPresetCompatibilityError,
} from "./onboardingClient";
import { ApiClientError } from "../transport/apiClient";
import { fixtureProfile, wire } from "../../../test-support/functionTools";
import type {
  TrustedRouteClient,
  TrustedRoutePostOptions,
} from "../transport/trustedRouteClient";

const unusedRoutes = () => ({
  postBinary: vi.fn(), put: vi.fn(), delete: vi.fn(), postWithoutBody: vi.fn(),
});

describe("onboarding trusted route client", () => {
  test("a saved commands-off decision is distinct from missing or stale PowerShell review", async () => {
    const client = sharedDefaultClient(fixtureProfile());
    const host = createAgenticHostOperations(client);
    const view = host.operations.bindAgenticView({ moduleId: "ai.branespace.shell.agentic", viewId: "conversation" });
    const target = { presetId: "preset_" + "1".repeat(32), presetRevision: "rev_" + "2".repeat(32) };
    const read = () => view.readComputerShellReview!(target, new AbortController().signal);
    for (const state of ["disabled", "stale", "not_selected", "unavailable", null]) {
      client.post.mockResolvedValueOnce({ schema_version: 1, required: true, selection: state && {
        state, computer_selection_id: "sha256:" + "3".repeat(64), selection_revision: 1, review_token: null,
        shell_profile_id: null, dialect_id: null, executable: null, executable_revision: null,
      } });
      expect(await read()).toBe(state === "disabled" ? "disabled" : "review_required");
    }
    host.clear();
  });

  test("reads only Core’s chat-only disposition and submits one provider/model without credentials", async () => {
    const client = sharedDefaultClient(fixtureProfile());
    const operations = createOnboardingOperations(client);
    client.get.mockResolvedValueOnce(onboarding());
    expect((await operations.inspectOnboarding()).chatOnlyState).toBe("unavailable");
    client.get.mockResolvedValueOnce({ ...onboarding(), chat_only_state: "available" });
    expect((await operations.inspectOnboarding()).chatOnlyState).toBe("available");
    client.get.mockResolvedValueOnce({ ...onboarding(), chat_only_state: "available", windows_setup_choice: true });
    expect((await operations.inspectOnboarding()).windowsSetupChoice).toBe(true);
    client.get.mockResolvedValueOnce({ ...onboarding(), windows_setup_choice: "yes" });
    await expect(operations.inspectOnboarding()).rejects.toThrow();
    client.get.mockResolvedValueOnce({ ...onboarding(), chat_only_state: "unknown" });
    await expect(operations.inspectOnboarding()).rejects.toThrow("chat-only state");
    client.get.mockResolvedValueOnce({ ...onboarding(), chat_only_state: "profile_configured" });
    await expect(operations.inspectOnboarding()).rejects.toThrow("no matching default");
    const id = "preset_" + "a".repeat(32);
    const input = { providerKey: "openai", modelId: "chat-model" };
    const accepted = { schema_version: 1, state: "profile_configured", inference_preset_id: id };
    client.post.mockResolvedValueOnce(accepted);
    await expect(operations.applyChatOnlyOnboarding(input)).resolves.toEqual({ state: "profile_configured", inferencePresetId: id });
    expect(client.post).toHaveBeenCalledExactlyOnceWith("/api/v1/onboarding/apply-chat-only", expect.objectContaining({ body: { provider_key: "openai", model_id: "chat-model" } }));
    for (const invalid of [{ ...accepted, state: "configured" }, { ...accepted, embedding_preset_id: id }, { ...accepted, inference_preset_id: "" }]) {
      client.post.mockResolvedValueOnce(invalid);
      await expect(operations.applyChatOnlyOnboarding(input)).rejects.toThrow();
    }
  });

  test("the conversation reads only the confirmed chat default through a live trusted host", async () => {
    const client = sharedDefaultClient(fixtureProfile());
    const host = createAgenticHostOperations(client);
    const view = host.operations.bindAgenticView({ moduleId: "ai.branespace.shell.agentic", viewId: "conversation" });
    const data = { ...onboarding(), has_default_preset: true, default_inference: { preset_id: "preset_" + "b".repeat(32),
      provider_key: "openai", provider_id: "openai.model", provider_plugin_id: "openai", model_id: "example" } };
    client.get.mockResolvedValueOnce({ ...data, chat_only_state: "available" });
    expect(await view.readChatOnlyPresetId!()).toBeNull();
    client.get.mockResolvedValueOnce({ ...data, chat_only_state: "profile_configured" });
    expect(await view.readChatOnlyPresetId!()).toBe(data.default_inference.preset_id);
    host.clear();
    await expect(view.readChatOnlyPresetId!()).rejects.toThrow("unavailable");
    expect(client.get).toHaveBeenCalledTimes(2);
    expect(client.post).not.toHaveBeenCalled();
  });

  test("requests and reads model-specific image support on Basic and Agent profiles", async () => {
    const client = sharedDefaultClient(fixtureProfile());
    const operations = createOnboardingOperations(client);
    const basic = { ...preset(), compaction_provider_id: null, compaction_provider_plugin_id: null };
    client.get.mockResolvedValueOnce({ default: null, presets: [{ ...basic, supports_image_input: true }, basic] });
    const listing = await operations.listCompositionPresets();
    expect(listing.presets.map(item => item.supportsImageInput)).toEqual([true, undefined]);
    const native = { ...sequentialPresetV6(), supports_image_input: false };
    client.get.mockResolvedValueOnce({
      family: "agent.run.composition_preset.sequential_trusted_host.v1", execution_profile: "agent.run.sequential.trusted_host.v1",
      limit: 100, returned_count: 1, next_after_preset_id: null, default: null, presets: [native],
    });
    expect((await operations.listSequentialCompositionPresets()).presets[0]?.supportsImageInput).toBe(false);
    for (const [, options] of client.get.mock.calls) {
      expect(options?.headers?.Accept).toBe("application/json; profile=model-input-support");
    }
    client.get.mockResolvedValueOnce({ default: null, presets: [{ ...basic, supports_image_input: "true" }] });
    await expect(operations.listCompositionPresets()).rejects.toThrow();
  });
  test("preserves the exact compactor when creating an additional inference profile", async () => {
    const saved = {
      ...preset(), model_provider_id: "ai.branespace.provider.ollama.local",
      model_provider_plugin_id: "ai.branespace.provider.ollama", model_id: "gemma4:latest",
      compaction_provider_id: "ai.branespace.context.compaction.default",
      compaction_provider_plugin_id: "ai.branespace.context.compaction",
    };
    const client = sharedDefaultClient(fixtureProfile());
    client.post.mockResolvedValue({ preset: saved });
    const created = await createOnboardingOperations(client).createCompositionPreset({
      displayName: "Ollama — gemma4:latest", agentProviderId: saved.agent_provider_id,
      agentProviderPluginId: saved.agent_provider_plugin_id, modelProviderId: saved.model_provider_id,
      modelProviderPluginId: saved.model_provider_plugin_id, modelId: saved.model_id,
      compactionProviderId: saved.compaction_provider_id,
      compactionProviderPluginId: saved.compaction_provider_plugin_id,
    });
    expect(client.post).toHaveBeenCalledExactlyOnceWith("/api/v1/agent-run-composition-presets", expect.objectContaining({
      body: {
        display_name: "Ollama — gemma4:latest", agent_provider_id: saved.agent_provider_id,
        agent_provider_plugin_id: saved.agent_provider_plugin_id, model_provider_id: saved.model_provider_id,
        model_provider_plugin_id: saved.model_provider_plugin_id, model_id: saved.model_id,
        compaction_provider_id: saved.compaction_provider_id,
        compaction_provider_plugin_id: saved.compaction_provider_plugin_id,
      },
    }));
    expect(created.compactionProviderId).toBe(saved.compaction_provider_id);
    expect(created.compactionProviderPluginId).toBe(saved.compaction_provider_plugin_id);
    expect(client.put).not.toHaveBeenCalled();
  });

  test("runtime setup refresh is read-only; approval uses exact reviewed identity and never retries", async () => {
    const idle = { schema_version: 1, operation_id: null, state: "idle", plan: null,
      plan_digest: null, progress: null, interrupted_previous: false };
    const client = sharedDefaultClient(fixtureProfile());
    client.get.mockResolvedValue(idle);
    const runtime = createOnboardingOperations(client).runtimeSetup!;
    await expect(runtime.inspect()).resolves.toEqual(idle);
    expect(client.get).toHaveBeenLastCalledWith("/api/v1/onboarding/runtime-setup", expect.anything());
    expect(client.post).not.toHaveBeenCalled();
    client.post.mockRejectedValue(new Error("response lost"));
    await expect(runtime.approve({ operationId: "11111111-1111-4111-8111-111111111111",
      planDigest: `sha256:${"a".repeat(64)}`, acknowledgeInterrupted: true })).rejects.toThrow("response lost");
    expect(client.post).toHaveBeenCalledOnce();
    expect(client.post).toHaveBeenCalledWith("/api/v1/onboarding/runtime-setup/approve", expect.objectContaining({
      body: { operation_id: "11111111-1111-4111-8111-111111111111", plan_digest: `sha256:${"a".repeat(64)}`,
        approve: true, acknowledge_interrupted: true },
    }));
  });

  test.each([
    { state: "invented" }, { schema_version: 2 }, { operation_id: "not-a-job" },
    { extra: "not-admitted" }, { plan_digest: `sha256:${"a".repeat(64)}` },
    { progress: { stage: "pulling", model: "model:tag", completed_bytes: -1, total_bytes: 2 } },
  ])("rejects malformed runtime setup status %j", async (invalid) => {
    const client = sharedDefaultClient(fixtureProfile());
    client.get.mockResolvedValue({ schema_version: 1, operation_id: null, state: "idle", plan: null,
      plan_digest: null, progress: null, interrupted_previous: false, ...invalid });
    await expect(createOnboardingOperations(client).runtimeSetup!.inspect()).rejects.toThrow();
    expect(client.post).not.toHaveBeenCalled();
  });

  test("resolves a shared Agent default outside the workspace-only catalog", async () => {
    const saved = fixtureProfile();
    const client = sharedDefaultClient(saved);
    const signal = new AbortController().signal;
    const result = await createOnboardingOperations(client).listSequentialCompositionPresets({ signal });
    expect(result).toEqual({ defaultPresetId: saved.presetId, presets: [] });
    expect(client.get).toHaveBeenCalledTimes(2);
    expect(client.get).toHaveBeenLastCalledWith(
      `/api/v1/agent-run-sequential-function-tool-composition-presets/${saved.presetId}`,
      expect.objectContaining({ signal }),
    );
    expect(client.put).not.toHaveBeenCalled();
    expect(client.post).not.toHaveBeenCalled();
  });

  test.each(["wrong identity", "wrong revision", "deleted", "wrong family", "missing"])(
    "rejects a shared Agent default with %s instead of accepting an unverified pointer",
    async (failure) => {
      const saved = fixtureProfile();
      const client = sharedDefaultClient(saved);
      const returned = {
        ...saved,
        ...(failure === "wrong identity" ? { presetId: `preset_${"a".repeat(32)}` } : {}),
        ...(failure === "wrong revision" ? { revision: `rev_${"a".repeat(32)}` } : {}),
        ...(failure === "deleted" ? { status: "deleted", deletedAt: saved.updatedAt } : {}),
        ...(failure === "wrong family" ? { family: "agent.run.composition_preset.sequential_trusted_host.v5" } : {}),
      };
      const readCatalog = client.get.getMockImplementation()!;
      client.get.mockImplementation(async (path, options) => {
        if (path.includes("function-tool")) {
          if (failure === "missing") throw new ApiClientError("Not found", "http", 404);
          return wire(returned);
        }
        return readCatalog(path, options);
      });
      await expect(createOnboardingOperations(client).listSequentialCompositionPresets()).rejects.toThrow();
      expect(client.get).toHaveBeenCalledTimes(2);
      expect(client.put).not.toHaveBeenCalled();
      expect(client.post).not.toHaveBeenCalled();
    },
  );

  test("retains revision correlation for a default present in the workspace catalog", async () => {
    const client = sharedDefaultClient(fixtureProfile());
    const saved = sequentialPreset();
    client.get.mockResolvedValue({
      family: "agent.run.composition_preset.sequential_trusted_host.v1",
      execution_profile: "agent.run.sequential.trusted_host.v1",
      limit: 100, returned_count: 1, next_after_preset_id: null, presets: [saved],
      default: { preset_id: saved.preset_id, preset_revision: `rev_${"a".repeat(32)}`, set_at: saved.updated_at },
    });
    await expect(createOnboardingOperations(client).listSequentialCompositionPresets()).rejects.toThrow("default correlation");
    expect(client.get).toHaveBeenCalledTimes(1);
  });

  test("keeps host preference keys distinct from plugin names, including an explicit empty choice", async () => {
    const client = sharedDefaultClient(fixtureProfile());
    const operations = createOnboardingOperations(client);
    const snapshot = onboarding();
    const providers = Array.from({ length: 16 }, (_, i) => ({
      ...snapshot.providers[0]!, provider_key: `key-${i}`, plugin_id: `org.example.adapter_${i}`,
      model_provider_id: `model.slot_${i}`, embedding_provider_id: `vector.slot_${i}`, connection_type_id: `connection.slot_${i}`,
    }));
    client.get.mockResolvedValueOnce({ ...snapshot, providers, suggested_inference_provider_key: "key-15", suggested_embedding_provider_key: "key-14" });
    const data = await operations.inspectOnboarding();
    expect(data.providers.map(row => row.providerKey)).toEqual(providers.map(row => row.provider_key));
    expect(data).toMatchObject({ suggestedInferenceProviderKey: "key-15", suggestedEmbeddingProviderKey: "key-14" });
    client.get.mockResolvedValueOnce({ ...snapshot, suggested_inference_provider_key: null });
    const partial = await operations.inspectOnboarding();
    expect([partial.suggestedInferenceProviderKey, partial.suggestedEmbeddingProviderKey]).toEqual([null, undefined]);
    client.get.mockResolvedValueOnce({ ...snapshot, suggested_embedding_provider_key: null });
    const mirror = await operations.inspectOnboarding();
    expect([mirror.suggestedInferenceProviderKey, mirror.suggestedEmbeddingProviderKey]).toEqual([undefined, null]);
  });

  test("reads the closed recommendation and submits credentials only in the onboarding body", async () => {
    const post = vi.fn(async (path: string, _options: TrustedRoutePostOptions) => {
      if (path === "/api/v1/onboarding/apply") {
        return {
          schema_version: 1,
          state: "configured",
          completed_steps: ["plugin:ai.branespace.provider.openai"],
          inference_preset_id: "preset_00000000000000000000000000000000",
          embedding_preset_id:
            "embed_preset_00000000000000000000000000000000",
          restart_required: false,
        };
      }
      if (path === "/api/v1/onboarding/prepare-provider") {
        return {
          schema_version: 1,
          state: "prepared",
          provider_key: "ollama",
          completed_steps: ["plugin:ai.branespace.provider.ollama:activated"],
          restart_required: true,
        };
      }
      if (path === "/api/v1/connections/onboard") {
        return { result_state: "completed", connection: { connection_id: "conn_test" } };
      }
      if (path === "/api/v1/model-embedding-target-presets") {
        return { preset: embeddingPreset() };
      }
      return { preset: preset() };
    });
    const client: TrustedRouteClient = {
      get: vi.fn(async () => onboarding()),
      post,
      postBinary: vi.fn(),
      put: vi.fn(async () => ({ default: { preset_id: "preset_00000000000000000000000000000000" } })),
      delete: vi.fn(),
      postWithoutBody: vi.fn(),
    };
    const operations = createOnboardingOperations(client);

    const snapshot = await operations.inspectOnboarding();
    expect(snapshot.providers.map((provider) => provider.supportState)).toEqual([
      "supported",
      "contract_only",
    ]);
    expect(snapshot.providers[0]?.embeddingProviderId).toBe(
      "ai.branespace.provider.openai.embedding",
    );
    expect(snapshot.providers[0]?.suggestedBaseUrl).toBeNull();
    expect(snapshot.hasDefaultEmbeddingPreset).toBe(false);

    const applied = await operations.applyOnboarding({
      inference: {
        providerKey: "openai",
        modelId: "gpt-5.5",
        settings: { organization_id: "org_test" },
        secretValues: { api_key: "test-only-secret" },
      },
      embedding: {
        providerKey: "ollama",
        modelId: "pplx-embed-context-v1-4b",
        settings: { base_url: "http://127.0.0.1:11434" },
        secretValues: {},
      },
    });
    expect(applied.state).toBe("configured");
    expect(post.mock.calls[0]?.[0]).toBe("/api/v1/onboarding/apply");
    expect(post.mock.calls[0]?.[1]).toEqual({
      signal: undefined,
      acceptedStatuses: [422],
      body: {
        inference: {
          provider_key: "openai",
          model_id: "gpt-5.5",
          settings: { organization_id: "org_test" },
          secret_values: { api_key: "test-only-secret" },
        },
        embedding: {
          provider_key: "ollama",
          model_id: "pplx-embed-context-v1-4b",
          settings: { base_url: "http://127.0.0.1:11434" },
          secret_values: {},
        },
      },
      maxResponseBytes: 65_536,
    });

    const prepared = await operations.prepareProvider({
      providerKey: "ollama",
      settings: { base_url: "http://127.0.0.1:11434" },
      secretValues: {},
    });
    expect(prepared.restartRequired).toBe(true);
    expect(post.mock.calls[1]?.[0]).toBe(
      "/api/v1/onboarding/prepare-provider",
    );
    expect(post.mock.calls[1]?.[1]).toEqual({
      signal: undefined,
      acceptedStatuses: [422],
      body: {
        provider_key: "ollama",
        settings: { base_url: "http://127.0.0.1:11434" },
        secret_values: {},
      },
      maxResponseBytes: 65_536,
    });

    await operations.onboardConnection({
      connectionTypeId: "ai.branespace.provider.openai.connection.account",
      displayName: "OpenAI",
      settings: {},
      secretValues: { api_key: "test-only-secret" },
    });
    expect(post.mock.calls[2]?.[0]).toBe("/api/v1/connections/onboard");
    expect(post.mock.calls[2]?.[1]).toMatchObject({
      body: {
        secret_values: { api_key: "test-only-secret" },
        explicit_secret_refs: {},
        set_default: true,
      },
    });

    const embedding = await operations.createEmbeddingTargetPreset({
      displayName: "Local embeddings",
      embeddingProviderId: "ai.branespace.provider.ollama.embedding",
      embeddingProviderPluginId: "ai.branespace.provider.ollama",
      embeddingModelId: "pplx-embed-context-v1-4b",
    });
    expect(embedding.embeddingModelId).toBe("pplx-embed-context-v1-4b");
    expect(post.mock.calls[3]?.[1]?.body).toEqual({
      display_name: "Local embeddings",
      embedding_provider_id: "ai.branespace.provider.ollama.embedding",
      embedding_provider_plugin_id: "ai.branespace.provider.ollama",
      embedding_model_id: "pplx-embed-context-v1-4b",
    });
  });

  test("parses exact durable defaults for a fresh shell session", async () => {
    const client: TrustedRouteClient = {
      get: vi.fn(async () => ({
        ...onboarding(),
        state: "configured",
        has_default_preset: true,
        has_default_embedding_preset: true,
        readiness_state: "ready",
        default_inference: {
          preset_id: "preset_00000000000000000000000000000001",
          provider_key: "openai",
          provider_id: "ai.branespace.provider.openai.default",
          provider_plugin_id: "ai.branespace.provider.openai",
          model_id: "gpt-5.5",
        },
        default_embedding: {
          preset_id: "embed_preset_00000000000000000000000000000001",
          provider_key: "ollama",
          provider_id: "ai.branespace.provider.ollama.embedding",
          provider_plugin_id: "ai.branespace.provider.ollama",
          model_id: "pplx-embed-context-v1-4B",
        },
      })),
      post: vi.fn(),
      ...unusedRoutes(),
    };

    const snapshot = await createOnboardingOperations(client).inspectOnboarding();

    expect(snapshot.defaultInference?.modelId).toBe("gpt-5.5");
    expect(snapshot.defaultEmbedding?.modelId).toBe(
      "pplx-embed-context-v1-4B",
    );
  });

  test.each([
    ["secret_backend_precondition_unavailable", "OS credential storage is unavailable"],
    ["provider_credentials_required", "Enter the required credentials"],
    ["activation_runtime_artifact_drift", "new plugin release"],
    ["activation_manifest_invalid", "invalid manifest"],
    ["runtime_restart_required", "load its activated release"],
    ["plugin_release_review_required", "Review and apply the replacement"],
  ])("preserves %s without exposing raw diagnostics", async (failureCode, explanation) => {
    const client: TrustedRouteClient = {
      get: vi.fn(),
      post: vi.fn(async () => ({
        schema_version: 1,
        state: "rejected",
        failure_code: failureCode,
        completed_steps: [
          "plugin:ai.branespace.core.agentic_engine:enabled",
        ],
        repair_plugin_ids: ["ai.branespace.core.agentic_engine"],
      })),
      ...unusedRoutes(),
    };

    const operation = createOnboardingOperations(client).applyOnboarding({
      inference: {
        providerKey: "openai",
        modelId: "gpt-5.5",
        settings: {},
        secretValues: {},
      },
      embedding: {
        providerKey: "ollama",
        modelId: "nomic-embed-text",
        settings: {},
        secretValues: {},
      },
    });

    const error = await operation.catch((caught: unknown) => caught);
    expect(error).toBeInstanceOf(OnboardingCommandRejectedError);
    expect(error).toMatchObject({
      failureCode,
      completedSteps: [
        "plugin:ai.branespace.core.agentic_engine:enabled",
      ],
      repairPluginIds: ["ai.branespace.core.agentic_engine"],
    });
    expect((error as Error).message).toContain(explanation);
    expect(client.post).toHaveBeenCalledWith(
      "/api/v1/onboarding/apply",
      expect.objectContaining({ acceptedStatuses: [422] }),
    );
  });

  test("manages durable sequential profiles and reads runtime-compatible options", async () => {
    const get = vi.fn<TrustedRouteClient["get"]>(async (path) => {
      if (path.startsWith("/api/v1/agent-run-sequential-composition-presets")) {
        return {
          family: "agent.run.composition_preset.sequential_trusted_host.v1",
          execution_profile: "agent.run.sequential.trusted_host.v1",
          limit: 100,
          returned_count: 1,
          next_after_preset_id: null,
          default: {
            preset_id: sequentialPreset().preset_id,
            preset_revision: sequentialPreset().revision,
            set_at: "2026-08-23T00:00:00.000Z",
          },
          presets: [sequentialPreset()],
        };
      }
      if (path.startsWith("/api/v1/agent-runs/sequential/composition-options?")) {
        return {
          schema_id: "agent.run.sequential.composition_options.v2",
          schema_version: 2,
          execution_profile: "agent.run.sequential.trusted_host.v1",
          host_generation_id: "00000000-0000-4000-8000-000000000001",
          agent_provider_id:
            "ai.branespace.core.agentic_engine.agent_run",
          model_options: [
            {
              model_provider_id: "ai.branespace.provider.openai.default",
              model_id: "gpt-5.6",
              model_provider_class: "remote_service",
              model_data_egress_class: "external",
            },
            {
              model_provider_id: "example.local",
              model_id: "local-model",
              model_provider_class: "local_runtime",
              model_data_egress_class: "local_process",
              model_advice: { parameter_count: null, memory_fit: "loaded" },
            },
          ],
          memory_disabled_available: true,
          memory_bound_options: [
            {
              memory_recall_provider_id: "ai.branespace.memory.default.recall",
              memory_observe_provider_id: "ai.branespace.memory.default.observe",
              memory_plugin_id: "ai.branespace.memory.default",
              memory_scope_id: "research",
            },
          ],
          computer_options: [
            {
              computer_selection_id: `sha256:${"a".repeat(64)}`,
              resource_reference: "00000000-0000-4000-8000-000000000002",
              descriptor: {
                display_label: "This Mac",
                platform_family: "macos",
                architecture: "arm64",
              },
            },
          ],
        };
      }
      return onboarding();
    });
    const post = vi.fn(
      async (_path: string, _options: TrustedRoutePostOptions) => ({
        preset: sequentialPreset(),
      }),
    );
    const put = vi.fn(async () => ({
      default: {
        preset_id: sequentialPreset().preset_id,
        preset_revision: sequentialPreset().revision,
        set_at: "2026-08-23T00:00:00.000Z",
      },
    }));
    const client: TrustedRouteClient = {
      get,
      post,
      postBinary: vi.fn(),
      put,
      delete: vi.fn(),
      postWithoutBody: vi.fn(),
    };
    const operations = createOnboardingOperations(client);

    const saved = await operations.listSequentialCompositionPresets();
    expect(saved.defaultPresetId).toBe(sequentialPreset().preset_id);
    expect(saved.presets[0]?.memoryScopeId).toBe("research");

    const options = await operations.listSequentialCompositionOptions({
      agentProviderId: "ai.branespace.core.agentic_engine.agent_run",
      exactModel: { modelProviderId: "ai.branespace.provider.openai.default", modelId: "account-only-model" },
      memoryCandidate: {
        memoryRecallProviderId: "ai.branespace.memory.default.recall",
        memoryObserveProviderId: "ai.branespace.memory.default.observe",
        memoryScopeId: "research",
      },
    });
    expect(options.modelOptions[0]?.modelId).toBe("gpt-5.6");
    expect(options.modelOptions[0]).not.toHaveProperty("modelAdvice");
    expect(options.modelOptions[1]?.modelAdvice).toStrictEqual({ parameterCount: null, memoryFit: "loaded" });
    expect(get).toHaveBeenCalledTimes(2);
    expect(get.mock.calls[0]?.[1]?.headers).toEqual({ Accept: "application/json; profile=model-input-support" });
    expect(get.mock.calls[1]?.[1]?.headers).toEqual({ Accept: "application/json; profile=model-advice" });
    expect(options.computerOptions[0]?.descriptor.display_label).toBe(
      "This Mac",
    );
    expect(options.computerOptions[0]?.computerSelectionId).toBe(
      `sha256:${"a".repeat(64)}`,
    );
    expect(get.mock.calls[1]?.[0]).toContain(
      "memory_scope_id=research",
    );
    expect(get.mock.calls[1]?.[0]).toContain("exact_model_provider_id=ai.branespace.provider.openai.default&exact_model_id=account-only-model");

    await operations.createSequentialCompositionPreset({
      ...options.modelOptions[1],
      displayName: "Research workstation",
      agentProviderId: "ai.branespace.core.agentic_engine.agent_run",
      agentProviderPluginId: "ai.branespace.core.agentic_engine",
      modelProviderId: "ai.branespace.provider.openai.default",
      modelProviderPluginId: "ai.branespace.provider.openai",
      modelId: "gpt-5.6",
      memoryMode: "bound",
      memoryPluginId: "ai.branespace.memory.default",
      memoryRecallProviderId: "ai.branespace.memory.default.recall",
      memoryObserveProviderId: "ai.branespace.memory.default.observe",
      memoryScopeId: "research",
      computerResourceReference: "00000000-0000-4000-8000-000000000002",
      imageGenerationProviderId: null,
      imageGenerationProviderPluginId: null,
      imageGenerationModelId: null,
      webSearchProviderId: null,
      webSearchProviderPluginId: null,
      webSearchModelId: null,
    });
    expect(post.mock.calls[0]?.[0]).toBe(
      "/api/v1/agent-run-sequential-composition-presets",
    );
    expect(post.mock.calls[0]?.[1]?.body).not.toHaveProperty("modelAdvice");
    expect(post.mock.calls[0]?.[1]?.body).not.toHaveProperty("model_advice");
    expect(post.mock.calls[0]?.[1]?.body).toMatchObject({
      memory_mode: "bound",
      memory_scope_id: "research",
      computer_resource_reference:
        "00000000-0000-4000-8000-000000000002",
      image_generation_provider_id: null,
      image_generation_provider_plugin_id: null,
      image_generation_model_id: null,
      web_search_provider_id: null,
      web_search_provider_plugin_id: null,
      web_search_model_id: null,
    });
  });

  test("parses the current v5 preset family while retaining v1-v4 history", async () => {
    const v1 = sequentialPreset();
    const v2 = sequentialPresetV2();
    const v3 = sequentialPresetV3();
    const v4 = sequentialPresetV4();
    const retainedV4 = sequentialPresetV5();
    const currentV5 = sequentialPresetV6();
    const client: TrustedRouteClient = {
      get: vi.fn(async () => ({
        family: "agent.run.composition_preset.sequential_trusted_host.v1",
        execution_profile: "agent.run.sequential.trusted_host.v1",
        limit: 100,
        returned_count: 6,
        next_after_preset_id: null,
        default: {
          preset_id: currentV5.preset_id,
          preset_revision: currentV5.revision,
          set_at: "2026-08-29T00:00:00.000Z",
        },
        presets: [v1, v2, v3, v4, retainedV4, currentV5],
      })),
      post: vi.fn(),
      ...unusedRoutes(),
    };

    const catalog = await createOnboardingOperations(
      client,
    ).listSequentialCompositionPresets();

    expect(catalog.defaultPresetId).toBe(currentV5.preset_id);
    expect(catalog.presets[0]).toMatchObject({
      family: "agent.run.composition_preset.sequential_trusted_host.v1",
      imageGenerationProviderId: null,
      webSearchProviderId: null,
    });
    expect(catalog.presets[1]).toMatchObject({
      family: "agent.run.composition_preset.sequential_trusted_host.v2",
      executionProfile:
        "agent.run.sequential.conversation_tools_trusted_host.v2",
      imageGenerationProviderId: "ai.branespace.provider.openai.image",
      imageGenerationProviderPluginId: "ai.branespace.provider.openai",
      imageGenerationModelId: "gpt-image-1",
      webSearchProviderId: "ai.branespace.provider.openai.web_search",
      webSearchProviderPluginId: "ai.branespace.provider.openai",
      webSearchModelId: "gpt-5.6",
    });
    expect(catalog.presets[2]).toMatchObject({
      family: "agent.run.composition_preset.sequential_trusted_host.v2",
      executionProfile:
        "agent.run.sequential.conversation_tools_trusted_host.v3",
      imageGenerationProviderId: "ai.branespace.provider.openai.image",
      webSearchProviderId: "ai.branespace.provider.openai.web_search",
    });
    expect(catalog.presets[3]).toMatchObject({
      family: "agent.run.composition_preset.sequential_trusted_host.v3",
      executionProfile:
        "agent.run.sequential.conversation_tools_trusted_host.v4",
      imageGenerationProviderId: "ai.branespace.provider.openai.image",
      webSearchProviderId: "ai.branespace.provider.openai.web_search",
    });
    expect(catalog.presets[4]).toMatchObject({
      family: "agent.run.composition_preset.sequential_trusted_host.v4",
      executionProfile:
        "agent.run.sequential.conversation_tools_trusted_host.v4",
      imageGenerationProviderId: "ai.branespace.provider.openai.image",
      webSearchProviderId: "ai.branespace.provider.openai.web_search",
    });
    expect(catalog.presets[5]).toMatchObject({
      family: "agent.run.composition_preset.sequential_trusted_host.v5",
      executionProfile:
        "agent.run.sequential.conversation_tools_trusted_host.v4",
      computerSelectionId: `sha256:${"b".repeat(64)}`,
      imageGenerationProviderId: "ai.branespace.provider.openai.image",
      webSearchProviderId: "ai.branespace.provider.openai.web_search",
    });

    vi.mocked(client.get).mockResolvedValueOnce({
      family: "agent.run.composition_preset.sequential_trusted_host.v1",
      execution_profile: "agent.run.sequential.trusted_host.v1",
      limit: 100,
      returned_count: 1,
      next_after_preset_id: null,
      default: null,
      presets: [
        {
          ...v2,
          image_generation_model_id: null,
        },
      ],
    });
    await expect(
      createOnboardingOperations(client).listSequentialCompositionPresets(),
    ).rejects.toThrow("provider binding is incomplete");

    vi.mocked(client.get).mockResolvedValueOnce({
      family: "agent.run.composition_preset.sequential_trusted_host.v1",
      execution_profile: "agent.run.sequential.trusted_host.v1",
      limit: 100,
      returned_count: 1,
      next_after_preset_id: null,
      default: null,
      presets: [
        {
          ...v4,
          execution_profile:
            "agent.run.sequential.conversation_tools_trusted_host.v5",
        },
      ],
    });
    await expect(
      createOnboardingOperations(client).listSequentialCompositionPresets(),
    ).rejects.toBeInstanceOf(SequentialPresetCompatibilityError);
  });

  test("preserves a bounded sequential profile conflict for the owning dialog", async () => {
    const post = vi.fn(
      async (_path: string, _options: TrustedRoutePostOptions): Promise<unknown> => ({
        detail: "Sequential composition preset identity conflict.",
      }),
    );
    const client: TrustedRouteClient = {
      get: vi.fn(),
      post,
      ...unusedRoutes(),
    };
    const input = {
      displayName: "Ollama qwen3.8 27b mxfp8",
      agentProviderId: "ai.branespace.core.agentic_engine.agent_run",
      agentProviderPluginId: "ai.branespace.core.agentic_engine",
      modelProviderId: "ai.branespace.provider.ollama.local",
      modelProviderPluginId: "ai.branespace.provider.ollama",
      modelId: "qwen3.8:27b-mxfp8",
      memoryMode: "disabled",
      memoryPluginId: null,
      memoryRecallProviderId: null,
      memoryObserveProviderId: null,
      memoryScopeId: null,
      computerResourceReference: "00000000-0000-4000-8000-000000000002",
      imageGenerationProviderId: null,
      imageGenerationProviderPluginId: null,
      imageGenerationModelId: null,
      webSearchProviderId: null,
      webSearchProviderPluginId: null,
      webSearchModelId: null,
    } as const;
    const operations = createOnboardingOperations(client);
    const operation = operations.createSequentialCompositionPreset(input);

    await expect(operation).rejects.toBeInstanceOf(ApiClientError);
    await expect(operation).rejects.toMatchObject({
      message: "Sequential composition preset identity conflict.",
      kind: "http",
      status: 409,
    });
    expect(post.mock.calls[0]?.[1]).toMatchObject({ acceptedStatuses: [409] });

    post.mockResolvedValueOnce({ detail: "x".repeat(257) });
    await expect(
      operations.createSequentialCompositionPreset(input),
    ).rejects.toThrow("Local profile conflict response is invalid.");

    post.mockResolvedValueOnce({ detail: "conflict\nprivate diagnostic" });
    await expect(
      operations.createSequentialCompositionPreset(input),
    ).rejects.toThrow("Local profile conflict response is invalid.");

    post.mockResolvedValueOnce({
      detail: "Sequential composition preset identity conflict.",
      diagnostic: "private diagnostic",
    });
    await expect(
      operations.createSequentialCompositionPreset(input),
    ).rejects.toThrow("Local response is invalid.");
  });
});

function onboarding() {
  const plugin = {
    plugin_id: "ai.branespace.core.models",
    label: "Models",
    required: true,
    readiness_requirement: "source",
    source_discovered: true,
    installed: true,
    enabled: true,
    activated: true,
    runtime_loaded: true,
  };
  return {
    schema_version: 7,
    contribution_id: "ai.branespace.shell.onboarding",
    state: "needs_setup",
    has_default_preset: false,
    has_default_embedding_preset: false,
    default_inference: null,
    default_embedding: null,
    readiness_state: "indeterminate",
    readiness_blockers: [],
    restart_required: false,
    agent_plugin_id: "ai.branespace.core.agentic_engine",
    agent_provider_id: "ai.branespace.core.agentic_engine.agent_run",
    ollama_cli_available: false,
    ollama_download_url: "https://ollama.com/download",
    foundations: [plugin],
    providers: [
      {
        ...plugin,
        provider_key: "openai",
        label: "OpenAI",
        readiness_requirement: "runtime",
        kind: "cloud",
        support_state: "supported",
        model_provider_id: "ai.branespace.provider.openai.default",
        embedding_provider_id: "ai.branespace.provider.openai.embedding",
        connection_type_id: "ai.branespace.provider.openai.connection.account",
        required_secret_names: ["api_key"],
        connection_settings_schema: {},
        connection_secret_requirements: { api_key: { display_name: "API key", required: true, kind: "api_key" } },
        suggested_model_ids: ["gpt-5.5"],
        suggested_embedding_model_ids: [
          "text-embedding-3-small",
          "text-embedding-3-large",
        ],
        suggested_base_url: null,
        connection_configured: false,
        default_connection_available: false,
      },
      {
        ...plugin,
        provider_key: "anthropic",
        label: "Anthropic",
        readiness_requirement: "runtime",
        kind: "cloud",
        support_state: "contract_only",
        model_provider_id: null,
        embedding_provider_id: null,
        connection_type_id: "ai.branespace.provider.anthropic.connection.account",
        required_secret_names: ["api_key"],
        connection_settings_schema: {},
        connection_secret_requirements: { api_key: { display_name: "API key", required: true, kind: "api_key" } },
        suggested_model_ids: [],
        suggested_embedding_model_ids: [],
        suggested_base_url: null,
        connection_configured: false,
        default_connection_available: false,
      },
    ],
  };
}

function embeddingPreset() {
  return {
    family: "model.embedding_target_preset.v1",
    preset_id: "embed_preset_00000000000000000000000000000000",
    display_name: "Local embeddings",
    embedding_provider_id: "ai.branespace.provider.ollama.embedding",
    embedding_provider_plugin_id: "ai.branespace.provider.ollama",
    embedding_model_id: "pplx-embed-context-v1-4b",
    revision: "rev_00000000000000000000000000000000",
    status: "active",
    created_at: "2026-08-20T00:00:00.000Z",
    updated_at: "2026-08-20T00:00:00.000Z",
    deleted_at: null,
    availability: "available",
    availability_reason: null,
    resolved_vector_space_digest: `sha256:${"a".repeat(64)}`,
  };
}

function preset() {
  return {
    preset_id: "preset_00000000000000000000000000000000",
    display_name: "OpenAI",
    agent_provider_id: "ai.branespace.core.agentic_engine.agent_run",
    agent_provider_plugin_id: "ai.branespace.core.agentic_engine",
    model_provider_id: "ai.branespace.provider.openai.default",
    model_provider_plugin_id: "ai.branespace.provider.openai",
    model_id: "gpt-5.5",
    revision: "rev_00000000000000000000000000000000",
    availability: "available",
    availability_reason: null,
  };
}

function sharedDefaultClient(saved: ReturnType<typeof fixtureProfile>) {
  return {
    get: vi.fn<TrustedRouteClient["get"]>(async (path) => path.includes("function-tool") ? wire(saved) : {
      family: "agent.run.composition_preset.sequential_trusted_host.v1",
      execution_profile: "agent.run.sequential.trusted_host.v1",
      limit: 100, returned_count: 0, next_after_preset_id: null, presets: [],
      default: { preset_id: saved.presetId, preset_revision: saved.revision, set_at: saved.updatedAt },
    }),
    post: vi.fn(), put: vi.fn(), delete: vi.fn(), postBinary: vi.fn(), postWithoutBody: vi.fn(),
  } satisfies TrustedRouteClient;
}

function sequentialPreset() {
  return {
    family: "agent.run.composition_preset.sequential_trusted_host.v1",
    execution_profile: "agent.run.sequential.trusted_host.v1",
    preset_id: "preset_11111111111111111111111111111111",
    display_name: "Research workstation",
    agent_provider_id: "ai.branespace.core.agentic_engine.agent_run",
    agent_provider_plugin_id: "ai.branespace.core.agentic_engine",
    model_provider_id: "ai.branespace.provider.openai.default",
    model_provider_plugin_id: "ai.branespace.provider.openai",
    model_id: "gpt-5.6",
    compaction_provider_id: null,
    compaction_provider_plugin_id: null,
    memory_mode: "bound",
    memory_plugin_id: "ai.branespace.memory.default",
    memory_recall_provider_id: "ai.branespace.memory.default.recall",
    memory_observe_provider_id: "ai.branespace.memory.default.observe",
    memory_scope_id: "research",
    computer_resource_reference: "00000000-0000-4000-8000-000000000002",
    revision: "rev_11111111111111111111111111111111",
    status: "active",
    created_at: "2026-08-23T00:00:00.000Z",
    updated_at: "2026-08-23T00:00:00.000Z",
    deleted_at: null,
    availability: "available",
    availability_reason: null,
  };
}

function sequentialPresetV2() {
  return {
    ...sequentialPreset(),
    family: "agent.run.composition_preset.sequential_trusted_host.v2",
    execution_profile:
      "agent.run.sequential.conversation_tools_trusted_host.v2",
    preset_id: "preset_22222222222222222222222222222222",
    revision: "rev_22222222222222222222222222222222",
    image_generation_provider_id: "ai.branespace.provider.openai.image",
    image_generation_provider_plugin_id: "ai.branespace.provider.openai",
    image_generation_model_id: "gpt-image-1",
    web_search_provider_id: "ai.branespace.provider.openai.web_search",
    web_search_provider_plugin_id: "ai.branespace.provider.openai",
    web_search_model_id: "gpt-5.6",
  };
}

function sequentialPresetV3() {
  return {
    ...sequentialPresetV2(),
    execution_profile:
      "agent.run.sequential.conversation_tools_trusted_host.v3",
    preset_id: "preset_33333333333333333333333333333333",
    revision: "rev_33333333333333333333333333333333",
  };
}

function sequentialPresetV4() {
  return {
    ...sequentialPresetV3(),
    family: "agent.run.composition_preset.sequential_trusted_host.v3",
    execution_profile:
      "agent.run.sequential.conversation_tools_trusted_host.v4",
    preset_id: "preset_44444444444444444444444444444444",
    revision: "rev_44444444444444444444444444444444",
  };
}

function sequentialPresetV5() {
  return {
    ...sequentialPresetV4(),
    family: "agent.run.composition_preset.sequential_trusted_host.v4",
    preset_id: "preset_55555555555555555555555555555555",
    revision: "rev_55555555555555555555555555555555",
  };
}

function sequentialPresetV6() {
  const {
    computer_resource_reference: _computerResourceReference,
    ...retainedV4
  } = sequentialPresetV5();
  return {
    ...retainedV4,
    family: "agent.run.composition_preset.sequential_trusted_host.v5",
    computer_selection_id: `sha256:${"b".repeat(64)}`,
    preset_id: "preset_66666666666666666666666666666666",
    revision: "rev_66666666666666666666666666666666",
  };
}
