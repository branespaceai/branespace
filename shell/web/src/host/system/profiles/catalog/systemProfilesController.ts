import {
  createEffect,
  createSignal,
  onCleanup,
  onMount,
  untrack,
} from "solid-js";

import { ApiClientError } from "../../../../bridge/transport/apiClient";
import { FunctionToolProfileMutationError, type AgentToolSelection, type FunctionToolProfileOperations } from "../../../../contracts/functionTools/functionTools";
import { agenticRuntimeOperations } from "../../../../bridge/agents/agenticClient";
import type {
  AgenticHostOperations,
  AgenticProviderCatalog,
  EmbeddingModelOption,
  ModelOption,
} from "../../../../contracts/agents/agentic";
import type {
  CompositionPresetList,
  EmbeddingTargetPresetList,
  OnboardingOperations,
  SequentialCompositionOptions,
  SequentialCompositionPreset,
  SequentialCompositionPresetList,
} from "../../../../contracts/onboarding/onboarding";
import type { ContractProfileCatalog } from "../../../../contracts/plugins/pluginSystem";
import { profileErrorMessage } from "./SystemProfilePresentation";

const QUERY_DEADLINE_MS = 8_000;

export interface SystemProfilesControllerProps {
  profiles: ContractProfileCatalog | undefined;
  error: string | undefined;
  loading: boolean;
  operations: OnboardingOperations | undefined;
  agenticHost: AgenticHostOperations | undefined;
  onRunProfilesChanged?: () => void;
}

export function createSystemProfilesController(
  props: SystemProfilesControllerProps,
) {
  const [compositionPresets, setCompositionPresets] =
    createSignal<CompositionPresetList>();
  const [compositionPresetError, setCompositionPresetError] =
    createSignal<string>();
  const [sequentialPresets, setSequentialPresets] =
    createSignal<SequentialCompositionPresetList>();
  const [sequentialPresetError, setSequentialPresetError] =
    createSignal<string>();
  const [sequentialOptions, setSequentialOptions] =
    createSignal<SequentialCompositionOptions>();
  const [runFamily, setRunFamily] = createSignal<"sequential" | "model-only">(
    "sequential",
  );
  const [embeddingPresets, setEmbeddingPresets] =
    createSignal<EmbeddingTargetPresetList>();
  const [embeddingPresetError, setEmbeddingPresetError] = createSignal<string>();
  const [providerError, setProviderError] = createSignal<string>();
  const [agenticProviders, setAgenticProviders] =
    createSignal<AgenticProviderCatalog>();
  const [agentProviderId, setAgentProviderId] = createSignal("");
  const [modelProviderId, setModelProviderId] = createSignal("");
  const [modelId, setModelId] = createSignal("");
  const [compositionDisplayName, setCompositionDisplayName] = createSignal("");
  const [memoryMode, setMemoryMode] = createSignal<"disabled" | "bound">(
    "disabled",
  );
  const [memoryRecallProviderId, setMemoryRecallProviderId] = createSignal("");
  const [memoryObserveProviderId, setMemoryObserveProviderId] = createSignal("");
  const [memoryScopeId, setMemoryScopeId] = createSignal("default");
  const [computerSelectionId, setComputerSelectionId] =
    createSignal("");
  const [modelOptions, setModelOptions] = createSignal<readonly ModelOption[]>([]);
  const [embeddingProviderId, setEmbeddingProviderId] = createSignal("");
  const [embeddingModelId, setEmbeddingModelId] = createSignal("");
  const [embeddingDisplayName, setEmbeddingDisplayName] = createSignal("");
  const [embeddingOptions, setEmbeddingOptions] = createSignal<
    readonly EmbeddingModelOption[]
  >([]);
  const [providersLoading, setProvidersLoading] = createSignal(false);
  const [presetsLoading, setPresetsLoading] = createSignal(false);
  const [busyPresetId, setBusyPresetId] = createSignal<string>();
  const [deleteConfirmation, setDeleteConfirmation] = createSignal<string>();
  const [agenda, setAgenda] = createSignal<
    "run" | "embedding" | "contracts" | "memory"
  >("run");
  let providerController: AbortController | undefined;
  let presetController: AbortController | undefined;
  let mutationController: AbortController | undefined;
  let optionController: AbortController | undefined;
  let presetSequence = 0;
  let disposed = false;

  onMount(() => {
    void refreshProviders();
  });

  onCleanup(() => {
    disposed = true;
    presetSequence += 1;
    providerController?.abort();
    presetController?.abort();
    mutationController?.abort();
    optionController?.abort();
  });

  createEffect(() => {
    const operations = props.operations;
    mutationController?.abort();
    mutationController = undefined;
    setBusyPresetId(undefined);
    if (operations === undefined) {
      presetSequence += 1;
      presetController?.abort();
      presetController = undefined;
      setCompositionPresets(undefined);
      setSequentialPresets(undefined);
      setEmbeddingPresets(undefined);
      setPresetsLoading(false);
      setCompositionPresetError(undefined);
      setSequentialPresetError(undefined);
      setEmbeddingPresetError(undefined);
      return;
    }
    void refreshPresets(operations);
  });

  async function refreshProviders() {
    providerController?.abort();
    const controller = new AbortController();
    providerController = controller;
    const timeout = window.setTimeout(
      () => controller.abort(),
      QUERY_DEADLINE_MS,
    );
    setProviderError(undefined);
    setProvidersLoading(true);
    try {
      const catalog = await agenticRuntimeOperations.listProviders({
        signal: controller.signal,
      });
      if (providerController !== controller) return;
      setAgenticProviders(catalog);
      const agentProviders = catalog.agentProviders;
      if (
        agentProviders.length > 0 &&
        !agentProviders.some((provider) => provider.providerId === agentProviderId())
      ) {
        setAgentProviderId(agentProviders[0]?.providerId ?? "");
      }
      const modelProviders = catalog.modelProviders;
      if (
        modelProviders.length > 0 &&
        !modelProviders.some((provider) => provider.providerId === modelProviderId())
      ) {
        setModelProviderId(modelProviders[0]?.providerId ?? "");
        setModelId("");
        setModelOptions([]);
      }
      const embeddingProviders = catalog.embeddingProviders;
      if (
        embeddingProviders.length > 0 &&
        !embeddingProviders.some(
          (provider) => provider.providerId === embeddingProviderId(),
        )
      ) {
        setEmbeddingProviderId(embeddingProviders[0]?.providerId ?? "");
        setEmbeddingModelId("");
        setEmbeddingOptions([]);
      }
      const recallProviders = catalog.memoryRecallProviders;
      if (
        recallProviders.length > 0 &&
        !recallProviders.some(
          (provider) => provider.providerId === memoryRecallProviderId(),
        )
      ) {
        const recall = recallProviders[0];
        setMemoryRecallProviderId(recall?.providerId ?? "");
        const matchingObserve = catalog.memoryObserveProviders.find(
          (provider) =>
            provider.providerPluginId === recall?.providerPluginId,
        );
        setMemoryObserveProviderId(matchingObserve?.providerId ?? "");
      }
    } catch (error) {
      if (providerController === controller) {
        setAgenticProviders(undefined);
        setProviderError(profileErrorMessage(error));
      }
    } finally {
      window.clearTimeout(timeout);
      if (providerController === controller) {
        providerController = undefined;
        setProvidersLoading(false);
      }
    }
  }

  async function refreshPresets(
    operations = props.operations,
    failureMessage?: string,
  ) {
    if (operations === undefined) return;
    const sequence = presetSequence + 1;
    presetSequence = sequence;
    presetController?.abort();
    const controller = new AbortController();
    presetController = controller;
    const timeout = window.setTimeout(
      () => controller.abort(),
      QUERY_DEADLINE_MS,
    );
    setPresetsLoading(true);
    setCompositionPresetError(undefined);
    setSequentialPresetError(undefined);
    setEmbeddingPresetError(undefined);
    try {
      const firstLoad = untrack(
        () =>
          compositionPresets() === undefined &&
          sequentialPresets() === undefined,
      );
      const [inference, sequential, embedding] = await Promise.all([
        operations.listCompositionPresets({ signal: controller.signal }),
        operations.listSequentialCompositionPresets({ signal: controller.signal }),
        operations.listEmbeddingTargetPresets({ signal: controller.signal }),
      ]);
      if (sequence !== presetSequence) return;
      setCompositionPresets(inference);
      setSequentialPresets(sequential);
      setEmbeddingPresets(embedding);
      const defaultSequential = sequential.presets.find(
        (preset) => preset.presetId === sequential.defaultPresetId,
      );
      const defaultComposition = inference.presets.find(
        (preset) => preset.presetId === inference.defaultPresetId,
      );
      if (firstLoad && defaultSequential !== undefined) {
        setRunFamily("sequential");
        setAgentProviderId(defaultSequential.agentProviderId);
        setModelProviderId(defaultSequential.modelProviderId);
        setModelId(defaultSequential.modelId);
        setMemoryMode(defaultSequential.memoryMode);
        setMemoryRecallProviderId(
          defaultSequential.memoryRecallProviderId ?? "",
        );
        setMemoryObserveProviderId(
          defaultSequential.memoryObserveProviderId ?? "",
        );
        setMemoryScopeId(defaultSequential.memoryScopeId ?? "default");
        setComputerSelectionId(
          defaultSequential.family ===
            "agent.run.composition_preset.sequential_trusted_host.v5"
            ? defaultSequential.computerSelectionId
            : "",
        );
      } else if (firstLoad && defaultComposition !== undefined) {
        setRunFamily("model-only");
        setAgentProviderId(defaultComposition.agentProviderId);
        setModelProviderId(defaultComposition.modelProviderId);
        setModelId(defaultComposition.modelId);
        setModelOptions([]);
      }
      const defaultEmbedding = embedding.presets.find(
        (preset) => preset.presetId === embedding.defaultPresetId,
      );
      if (defaultEmbedding !== undefined) {
        setEmbeddingProviderId(defaultEmbedding.embeddingProviderId);
        setEmbeddingModelId(defaultEmbedding.embeddingModelId);
        setEmbeddingOptions([]);
      }
    } catch (error) {
      if (sequence === presetSequence) {
        const message = failureMessage ?? profileErrorMessage(error);
        setCompositionPresetError(message);
        setSequentialPresetError(message);
        setEmbeddingPresetError(message);
      }
    } finally {
      window.clearTimeout(timeout);
      if (presetController === controller) {
        presetController = undefined;
      }
      if (sequence === presetSequence) {
        setPresetsLoading(false);
      }
    }
  }

  async function discoverEmbeddingOptions() {
    const host = props.agenticHost;
    const providerId = embeddingProviderId();
    if (host === undefined || !providerId || busyPresetId() !== undefined) {
      return;
    }
    setBusyPresetId("embedding-options");
    setEmbeddingPresetError(undefined);
    try {
      const catalog = await host
        .bindAgenticView({
          moduleId: "ai.branespace.shell.system",
          viewId: "embedding-preset-editor",
        })
        .listEmbeddingModelOptions(providerId);
      if (catalog.state !== "ready") {
        throw new Error(
          catalog.reason ?? "Embedding model discovery is unavailable.",
        );
      }
      setEmbeddingOptions(catalog.options);
      if (!embeddingModelId() && catalog.options[0] !== undefined) {
        setEmbeddingModelId(catalog.options[0].modelId);
      }
    } catch (error) {
      setEmbeddingPresetError(profileErrorMessage(error));
    } finally {
      setBusyPresetId(undefined);
    }
  }

  async function discoverModelOptions() {
    const host = props.agenticHost;
    const providerId = modelProviderId();
    if (host === undefined || !providerId || busyPresetId() !== undefined) return;
    setBusyPresetId("composition-options");
    setCompositionPresetError(undefined);
    try {
      const catalog = await host
        .bindAgenticView({
          moduleId: "ai.branespace.shell.system",
          viewId: "composition-preset-editor",
        })
        .listModelOptions(providerId);
      if (catalog.state !== "ready") {
        throw new Error(
          catalog.reason ?? "Inference model discovery is unavailable.",
        );
      }
      setModelOptions(catalog.options);
      if (!modelId() && catalog.options[0] !== undefined) {
        setModelId(catalog.options[0].modelId);
      }
    } catch (error) {
      setCompositionPresetError(profileErrorMessage(error));
    } finally {
      setBusyPresetId(undefined);
    }
  }

  async function discoverSequentialOptions(
    includeMemory: boolean,
    allowDefaultComputerSelection = true,
  ) {
    const operations = props.operations;
    const providerId = agentProviderId();
    if (
      operations === undefined ||
      !providerId ||
      busyPresetId() !== undefined
    ) {
      return;
    }
    const memoryCandidate = includeMemory
      ? {
          memoryRecallProviderId: memoryRecallProviderId(),
          memoryObserveProviderId: memoryObserveProviderId(),
          memoryScopeId: memoryScopeId().trim(),
        }
      : undefined;
    if (
      includeMemory &&
      (!memoryCandidate?.memoryRecallProviderId ||
        !memoryCandidate.memoryObserveProviderId ||
        !memoryCandidate.memoryScopeId)
    ) {
      setSequentialPresetError(
        "Choose matching Memory providers and enter a collection name before validation.",
      );
      return;
    }

    setBusyPresetId("sequential-options");
    setSequentialPresetError(undefined);
    optionController?.abort();
    const controller = new AbortController();
    optionController = controller;
    const timeout = window.setTimeout(
      () => controller.abort(),
      QUERY_DEADLINE_MS,
    );
    try {
      const options = await operations.listSequentialCompositionOptions({
        agentProviderId: providerId,
        memoryCandidate,
        signal: controller.signal,
      });
      if (optionController !== controller) return;
      if (includeMemory && options.memoryBoundOptions.length === 0) {
        throw new Error(
          "That Memory provider and collection are not compatible with this Agent profile.",
        );
      }
      setSequentialOptions(options);
      const selectedModelStillAvailable = options.modelOptions.some(
        (option) =>
          option.modelProviderId === modelProviderId() &&
          option.modelId === modelId(),
      );
      if (!selectedModelStillAvailable) {
        const first = options.modelOptions[0];
        setModelProviderId(first?.modelProviderId ?? "");
        setModelId(first?.modelId ?? "");
      }
      if (
        !options.computerOptions.some(
          (option) =>
            option.computerSelectionId === computerSelectionId(),
        )
      ) {
        setComputerSelectionId(
          allowDefaultComputerSelection
            ? (options.computerOptions[0]?.computerSelectionId ?? "")
            : "",
        );
      }
    } catch (error) {
      if (optionController === controller) {
        setSequentialOptions(undefined);
        setSequentialPresetError(profileErrorMessage(error));
      }
    } finally {
      window.clearTimeout(timeout);
      if (optionController === controller) optionController = undefined;
      if (!disposed) setBusyPresetId(undefined);
    }
  }

  async function createSequentialPreset(
    makeDefault = true, tools?: AgentToolSelection, toolOperations?: FunctionToolProfileOperations,
  ): Promise<boolean> {
    const operations = props.operations;
    const providers = agenticProviders();
    const options = sequentialOptions();
    const agentProvider = providers?.agentProviders.find(
      (candidate) => candidate.providerId === agentProviderId(),
    );
    const modelOption = options?.modelOptions.find(
      (candidate) =>
        candidate.modelProviderId === modelProviderId() &&
        candidate.modelId === modelId(),
    );
    const modelProvider = providers?.modelProviders.find(
      (candidate) => candidate.providerId === modelOption?.modelProviderId,
    );
    const computer = options?.computerOptions.find(
      (candidate) =>
        candidate.computerSelectionId === computerSelectionId(),
    );
    const memory =
      memoryMode() === "bound"
        ? options?.memoryBoundOptions.find(
            (candidate) =>
              candidate.memoryRecallProviderId === memoryRecallProviderId() &&
              candidate.memoryObserveProviderId === memoryObserveProviderId() &&
              candidate.memoryScopeId === memoryScopeId().trim(),
          )
        : undefined;
    if (
      operations === undefined || (tools !== undefined && toolOperations === undefined) ||
      agentProvider === undefined ||
      modelProvider === undefined ||
      modelOption === undefined ||
      computer === undefined ||
      (memoryMode() === "bound" && memory === undefined) ||
      busyPresetId() !== undefined
    ) {
      setSequentialPresetError(
        "Discover compatible options and complete each required capability before saving.",
      );
      return false;
    }
    const succeeded = await performPresetMutation(
      operations,
      "sequential",
      "sequential-create",
      async (signal, confirmPartialMutation) => {
        const input = {
          displayName:
            compositionDisplayName().trim() || "Agent",
          agentProviderId: agentProvider.providerId,
          agentProviderPluginId: agentProvider.providerPluginId,
          modelProviderId: modelProvider.providerId,
          modelProviderPluginId: modelProvider.providerPluginId,
          modelId: modelOption.modelId,
          memoryMode: memoryMode(),
          memoryPluginId: memory?.memoryPluginId ?? null,
          memoryRecallProviderId: memory?.memoryRecallProviderId ?? null,
          memoryObserveProviderId: memory?.memoryObserveProviderId ?? null,
          memoryScopeId: memory?.memoryScopeId ?? null,
          computerResourceReference: computer.resourceReference,
          imageGenerationProviderId: null,
          imageGenerationProviderPluginId: null,
          imageGenerationModelId: null,
          webSearchProviderId: null,
          webSearchProviderPluginId: null,
          webSearchModelId: null,
          signal,
        };
        const preset = tools
          ? (await toolOperations!.createFunctionToolProfile({ ...input, ...tools })).preset
          : await operations.createSequentialCompositionPreset(input);
        confirmPartialMutation();
        if (makeDefault) {
          await operations.setDefaultSequentialCompositionPreset({
            presetId: preset.presetId,
            expectedRevision: preset.revision,
            signal,
          });
        }
      },
    );
    if (succeeded) setCompositionDisplayName("");
    return succeeded;
  }

  async function replaceSequentialPreset(
    preset: SequentialCompositionPreset,
    tools?: AgentToolSelection, toolOperations?: FunctionToolProfileOperations,
  ): Promise<boolean> {
    const operations = props.operations;
    const providers = agenticProviders();
    const options = sequentialOptions();
    const agentProvider = providers?.agentProviders.find(
      (candidate) => candidate.providerId === agentProviderId(),
    );
    const modelOption = options?.modelOptions.find(
      (candidate) =>
        candidate.modelProviderId === modelProviderId() &&
        candidate.modelId === modelId(),
    );
    const modelProvider = providers?.modelProviders.find(
      (candidate) => candidate.providerId === modelOption?.modelProviderId,
    );
    const computer = options?.computerOptions.find(
      (candidate) =>
        candidate.computerSelectionId === computerSelectionId(),
    );
    const memory =
      memoryMode() === "bound"
        ? options?.memoryBoundOptions.find(
            (candidate) =>
              candidate.memoryRecallProviderId === memoryRecallProviderId() &&
              candidate.memoryObserveProviderId === memoryObserveProviderId() &&
              candidate.memoryScopeId === memoryScopeId().trim(),
          )
        : undefined;
    if (
      operations === undefined || (tools !== undefined && toolOperations === undefined) ||
      agentProvider === undefined ||
      modelProvider === undefined ||
      modelOption === undefined ||
      computer === undefined ||
      (memoryMode() === "bound" && memory === undefined) ||
      busyPresetId() !== undefined
    ) {
      setSequentialPresetError(
        "Discover compatible options and complete each required capability before saving.",
      );
      return false;
    }
    return performPresetMutation(
      operations,
      "sequential",
      preset.presetId,
      async (signal) => {
        const input = {
          presetId: preset.presetId,
          expectedRevision: preset.revision,
          displayName:
            compositionDisplayName().trim() || "Agent",
          agentProviderId: agentProvider.providerId,
          agentProviderPluginId: agentProvider.providerPluginId,
          modelProviderId: modelProvider.providerId,
          modelProviderPluginId: modelProvider.providerPluginId,
          modelId: modelOption.modelId,
          memoryMode: memoryMode(),
          memoryPluginId: memory?.memoryPluginId ?? null,
          memoryRecallProviderId: memory?.memoryRecallProviderId ?? null,
          memoryObserveProviderId: memory?.memoryObserveProviderId ?? null,
          memoryScopeId: memory?.memoryScopeId ?? null,
          computerResourceReference: computer.resourceReference,
          imageGenerationProviderId: preset.imageGenerationProviderId,
          imageGenerationProviderPluginId:
            preset.imageGenerationProviderPluginId,
          imageGenerationModelId: preset.imageGenerationModelId,
          webSearchProviderId: preset.webSearchProviderId,
          webSearchProviderPluginId: preset.webSearchProviderPluginId,
          webSearchModelId: preset.webSearchModelId,
          signal,
        };
        return tools
          ? toolOperations!.replaceFunctionToolProfile({ ...input, ...tools })
          : operations.replaceSequentialCompositionPreset(input);
      },
    );
  }

  async function setDefaultSequentialPreset(
    presetId: string,
    revision: string,
  ): Promise<boolean> {
    const operations = props.operations;
    if (operations === undefined || busyPresetId() !== undefined) return false;
    return performPresetMutation(
      operations,
      "sequential",
      presetId,
      (signal) =>
        operations.setDefaultSequentialCompositionPreset({
          presetId,
          expectedRevision: revision,
          signal,
        }),
    );
  }

  async function clearDefaultSequentialPreset(selected?: { readonly presetId: string; readonly revision: string }): Promise<boolean> {
    const operations = props.operations;
    const presets = sequentialPresets();
    if (
      operations === undefined ||
      presets === undefined ||
      busyPresetId() !== undefined
    ) {
      return false;
    }
    const defaultPreset = presets.presets.find(
      (preset) => preset.presetId === presets.defaultPresetId,
    ) ?? (selected?.presetId === presets.defaultPresetId ? selected : undefined);
    if (presets.defaultPresetId !== null && defaultPreset === undefined) {
      setSequentialPresetError(
        "Refresh profiles before clearing this family default.",
      );
      return false;
    }
    return performPresetMutation(
      operations,
      "sequential",
      "sequential-clear-default",
      (signal) =>
        operations.clearDefaultSequentialCompositionPreset({
          expectedPresetId: presets.defaultPresetId,
          expectedPresetRevision: defaultPreset?.revision ?? null,
          signal,
        }),
    );
  }

  async function confirmDeleteSequentialPreset(
    presetId: string,
    expectedRevision: string,
  ): Promise<boolean> {
    const operations = props.operations;
    if (operations === undefined || busyPresetId() !== undefined) return false;
    setDeleteConfirmation(undefined);
    return performPresetMutation(
      operations,
      "sequential",
      presetId,
      (signal) =>
        operations.deleteSequentialCompositionPreset({
          presetId,
          expectedRevision,
          signal,
        }),
    );
  }

  async function deleteSequentialPreset(
    presetId: string,
    revision: string,
  ): Promise<boolean> {
    const operations = props.operations;
    if (operations === undefined || busyPresetId() !== undefined) return false;
    if (deleteConfirmation() !== presetId) {
      setDeleteConfirmation(presetId);
      return false;
    }
    return confirmDeleteSequentialPreset(presetId, revision);
  }

  async function createCompositionPreset(makeDefault = true): Promise<boolean> {
    const operations = props.operations;
    const providers = agenticProviders();
    const agentProvider = providers?.agentProviders.find(
      (candidate) => candidate.providerId === agentProviderId(),
    );
    const modelProvider = providers?.modelProviders.find(
      (candidate) => candidate.providerId === modelProviderId(),
    );
    const selectedModelId = modelId().trim();
    if (
      operations === undefined ||
      agentProvider === undefined ||
      modelProvider === undefined ||
      !selectedModelId ||
      busyPresetId() !== undefined
    ) {
      setCompositionPresetError(
        "Choose an Agent provider, inference provider, and model before saving.",
      );
      return false;
    }
    const succeeded = await performPresetMutation(
      operations,
      "composition",
      "composition-create",
      async (signal, confirmPartialMutation) => {
        const preset = await operations.createCompositionPreset({
          displayName: compositionDisplayName().trim() || "Agentic composition preset",
          agentProviderId: agentProvider.providerId,
          agentProviderPluginId: agentProvider.providerPluginId,
          modelProviderId: modelProvider.providerId,
          modelProviderPluginId: modelProvider.providerPluginId,
          modelId: selectedModelId,
          signal,
        });
        confirmPartialMutation();
        if (makeDefault) {
          await operations.setDefaultCompositionPreset({
            presetId: preset.presetId,
            expectedRevision: preset.revision,
            signal,
          });
        }
      },
    );
    if (succeeded) setCompositionDisplayName("");
    return succeeded;
  }

  async function replaceCompositionPreset(
    presetId: string,
    expectedRevision: string,
  ): Promise<boolean> {
    const operations = props.operations;
    const providers = agenticProviders();
    const agentProvider = providers?.agentProviders.find(
      (candidate) => candidate.providerId === agentProviderId(),
    );
    const modelProvider = providers?.modelProviders.find(
      (candidate) => candidate.providerId === modelProviderId(),
    );
    const selectedModelId = modelId().trim();
    if (
      operations === undefined ||
      agentProvider === undefined ||
      modelProvider === undefined ||
      !selectedModelId ||
      busyPresetId() !== undefined
    ) {
      setCompositionPresetError(
        "Choose an Agent provider, inference provider, and model before saving.",
      );
      return false;
    }
    return performPresetMutation(
      operations,
      "composition",
      presetId,
      (signal) =>
        operations.replaceCompositionPreset({
          presetId,
          expectedRevision,
          displayName:
            compositionDisplayName().trim() || "Agentic composition preset",
          agentProviderId: agentProvider.providerId,
          agentProviderPluginId: agentProvider.providerPluginId,
          modelProviderId: modelProvider.providerId,
          modelProviderPluginId: modelProvider.providerPluginId,
          modelId: selectedModelId,
          signal,
        }),
    );
  }

  async function createEmbeddingPreset(makeDefault = true): Promise<boolean> {
    const operations = props.operations;
    const provider = agenticProviders()?.embeddingProviders.find(
      (candidate) => candidate.providerId === embeddingProviderId(),
    );
    if (
      operations === undefined ||
      provider === undefined ||
      !embeddingModelId().trim() ||
      busyPresetId() !== undefined
    ) {
      setEmbeddingPresetError(
        "Choose an embedding provider and model before saving.",
      );
      return false;
    }
    const succeeded = await performPresetMutation(
      operations,
      "embedding",
      "embedding-create",
      async (signal) => {
        const preset = await operations.createEmbeddingTargetPreset({
          displayName:
            embeddingDisplayName().trim() ||
            `${provider.providerId} — ${embeddingModelId().trim()}`,
          embeddingProviderId: provider.providerId,
          embeddingProviderPluginId: provider.providerPluginId,
          embeddingModelId: embeddingModelId().trim(),
          signal,
        });
        if (makeDefault) {
          await operations.setDefaultEmbeddingTargetPreset({
            presetId: preset.presetId,
            expectedRevision: preset.revision,
            signal,
          });
        }
      },
    );
    if (succeeded) setEmbeddingDisplayName("");
    return succeeded;
  }

  async function replaceEmbeddingPreset(
    presetId: string,
    expectedRevision: string,
  ): Promise<boolean> {
    const operations = props.operations;
    const provider = agenticProviders()?.embeddingProviders.find(
      (candidate) => candidate.providerId === embeddingProviderId(),
    );
    const selectedModelId = embeddingModelId().trim();
    if (
      operations === undefined ||
      provider === undefined ||
      !selectedModelId ||
      busyPresetId() !== undefined
    ) {
      setEmbeddingPresetError(
        "Choose an embedding provider and model before saving.",
      );
      return false;
    }
    return performPresetMutation(
      operations,
      "embedding",
      presetId,
      (signal) =>
        operations.replaceEmbeddingTargetPreset({
          presetId,
          expectedRevision,
          displayName:
            embeddingDisplayName().trim() ||
            `${provider.providerId} — ${selectedModelId}`,
          embeddingProviderId: provider.providerId,
          embeddingProviderPluginId: provider.providerPluginId,
          embeddingModelId: selectedModelId,
          signal,
        }),
    );
  }

  async function setDefaultEmbeddingPreset(
    presetId: string,
    revision: string,
  ): Promise<boolean> {
    const operations = props.operations;
    if (operations === undefined || busyPresetId() !== undefined) return false;
    return performPresetMutation(
      operations,
      "embedding",
      presetId,
      (signal) =>
        operations.setDefaultEmbeddingTargetPreset({
          presetId,
          expectedRevision: revision,
          signal,
        }),
    );
  }

  async function clearDefaultEmbeddingPreset(): Promise<boolean> {
    const operations = props.operations;
    const presets = embeddingPresets();
    if (
      operations === undefined ||
      presets === undefined ||
      busyPresetId() !== undefined
    ) {
      return false;
    }
    const defaultPreset = presets.presets.find(
      (preset) => preset.presetId === presets.defaultPresetId,
    );
    if (presets.defaultPresetId !== null && defaultPreset === undefined) {
      setEmbeddingPresetError(
        "Refresh profiles before clearing this family default.",
      );
      return false;
    }
    return performPresetMutation(
      operations,
      "embedding",
      "embedding-clear-default",
      (signal) =>
        operations.clearDefaultEmbeddingTargetPreset({
          expectedPresetId: presets.defaultPresetId,
          expectedPresetRevision: defaultPreset?.revision ?? null,
          signal,
        }),
    );
  }

  async function confirmDeleteEmbeddingPreset(
    presetId: string,
    expectedRevision: string,
  ): Promise<boolean> {
    const operations = props.operations;
    if (operations === undefined || busyPresetId() !== undefined) return false;
    setDeleteConfirmation(undefined);
    return performPresetMutation(
      operations,
      "embedding",
      presetId,
      (signal) =>
        operations.deleteEmbeddingTargetPreset({
          presetId,
          expectedRevision,
          signal,
        }),
    );
  }

  async function deleteEmbeddingPreset(
    presetId: string,
    revision: string,
  ): Promise<boolean> {
    const operations = props.operations;
    if (operations === undefined || busyPresetId() !== undefined) return false;
    if (deleteConfirmation() !== presetId) {
      setDeleteConfirmation(presetId);
      return false;
    }
    return confirmDeleteEmbeddingPreset(presetId, revision);
  }

  async function setDefaultCompositionPreset(
    presetId: string,
    revision: string,
  ): Promise<boolean> {
    const operations = props.operations;
    if (operations === undefined || busyPresetId() !== undefined) return false;
    return performPresetMutation(
      operations,
      "composition",
      presetId,
      (signal) =>
        operations.setDefaultCompositionPreset({
          presetId,
          expectedRevision: revision,
          signal,
        }),
    );
  }

  async function clearDefaultCompositionPreset(): Promise<boolean> {
    const operations = props.operations;
    const presets = compositionPresets();
    if (
      operations === undefined ||
      presets === undefined ||
      busyPresetId() !== undefined
    ) {
      return false;
    }
    const defaultPreset = presets.presets.find(
      (preset) => preset.presetId === presets.defaultPresetId,
    );
    if (presets.defaultPresetId !== null && defaultPreset === undefined) {
      setCompositionPresetError(
        "Refresh profiles before clearing this family default.",
      );
      return false;
    }
    return performPresetMutation(
      operations,
      "composition",
      "composition-clear-default",
      (signal) =>
        operations.clearDefaultCompositionPreset({
          expectedPresetId: presets.defaultPresetId,
          expectedPresetRevision: defaultPreset?.revision ?? null,
          signal,
        }),
    );
  }

  async function confirmDeleteCompositionPreset(
    presetId: string,
    expectedRevision: string,
  ): Promise<boolean> {
    const operations = props.operations;
    if (operations === undefined || busyPresetId() !== undefined) return false;
    setDeleteConfirmation(undefined);
    return performPresetMutation(
      operations,
      "composition",
      presetId,
      (signal) =>
        operations.deleteCompositionPreset({
          presetId,
          expectedRevision,
          signal,
        }),
    );
  }

  async function deleteCompositionPreset(
    presetId: string,
    revision: string,
  ): Promise<boolean> {
    const operations = props.operations;
    if (operations === undefined || busyPresetId() !== undefined) return false;
    if (deleteConfirmation() !== presetId) {
      setDeleteConfirmation(presetId);
      return false;
    }
    return confirmDeleteCompositionPreset(presetId, revision);
  }

  async function performPresetMutation(
    operations: OnboardingOperations,
    family: "composition" | "sequential" | "embedding",
    busyId: string,
    operation: (
      signal: AbortSignal,
      confirmPartialMutation: () => void,
    ) => Promise<unknown>,
  ): Promise<boolean> {
    if (busyPresetId() !== undefined) return false;
    let confirmedPartialMutation = false;
    let runProfilesInvalidated = false;
    const invalidateRunProfiles = () => {
      if (
        family === "embedding" ||
        disposed ||
        runProfilesInvalidated
      ) {
        return;
      }
      runProfilesInvalidated = true;
      props.onRunProfilesChanged?.();
    };
    setBusyPresetId(busyId);
    if (family === "embedding") {
      setEmbeddingPresetError(undefined);
    } else if (family === "sequential") {
      setSequentialPresetError(undefined);
    } else {
      setCompositionPresetError(undefined);
    }
    mutationController?.abort();
    const controller = new AbortController();
    mutationController = controller;
    const timeout = window.setTimeout(
      () => controller.abort(),
      QUERY_DEADLINE_MS,
    );
    try {
      await operation(controller.signal, () => {
        confirmedPartialMutation = true;
      });
      invalidateRunProfiles();
      await refreshPresets(
        operations,
        "Change saved, but profiles could not be refreshed. Refresh profiles to inspect the saved state.",
      );
      return !disposed;
    } catch (error) {
      if (!disposed) {
        const shouldInvalidateRunProfiles =
          confirmedPartialMutation || presetMutationMayHaveChangedState(error);
        try {
          await reconcilePresetFailure(operations, family, error);
        } finally {
          if (shouldInvalidateRunProfiles) {
            invalidateRunProfiles();
          }
        }
      }
      return false;
    } finally {
      window.clearTimeout(timeout);
      if (mutationController === controller) {
        mutationController = undefined;
      }
      if (!disposed) {
        setBusyPresetId(undefined);
      }
    }
  }

  async function reconcilePresetFailure(
    operations: OnboardingOperations,
    family: "composition" | "sequential" | "embedding",
    error: unknown,
  ) {
    const failure = error instanceof FunctionToolProfileMutationError ? error.message : profileErrorMessage(error);
    await refreshPresets(operations);
    if (family === "embedding") {
      setEmbeddingPresetError(failure);
    } else if (family === "sequential") {
      setSequentialPresetError(failure);
    } else {
      setCompositionPresetError(failure);
    }
  }

  return {
    agenda,
    agentProviderId,
    agenticProviders,
    busyPresetId,
    compositionDisplayName,
    compositionPresetError,
    compositionPresets,
    computerSelectionId,
    clearDefaultCompositionPreset,
    clearDefaultEmbeddingPreset,
    clearDefaultSequentialPreset,
    confirmDeleteCompositionPreset,
    confirmDeleteEmbeddingPreset,
    confirmDeleteSequentialPreset,
    createCompositionPreset,
    createEmbeddingPreset,
    createSequentialPreset,
    deleteCompositionPreset,
    deleteConfirmation,
    deleteEmbeddingPreset,
    deleteSequentialPreset,
    discoverEmbeddingOptions,
    discoverModelOptions,
    discoverSequentialOptions,
    embeddingDisplayName,
    embeddingModelId,
    embeddingOptions,
    embeddingPresetError,
    embeddingPresets,
    embeddingProviderId,
    memoryMode,
    memoryObserveProviderId,
    memoryRecallProviderId,
    memoryScopeId,
    modelId,
    modelOptions,
    modelProviderId,
    providerError,
    providersLoading,
    refreshPresets,
    refreshProviders,
    presetsLoading,
    replaceCompositionPreset,
    replaceEmbeddingPreset,
    replaceSequentialPreset,
    runFamily,
    sequentialOptions,
    sequentialPresetError,
    sequentialPresets,
    setAgenda,
    setAgentProviderId,
    setCompositionDisplayName,
    setCompositionPresetError,
    setComputerSelectionId,
    setDefaultCompositionPreset,
    setDefaultEmbeddingPreset,
    setDefaultSequentialPreset,
    setEmbeddingDisplayName,
    setEmbeddingModelId,
    setEmbeddingOptions,
    setEmbeddingPresetError,
    setEmbeddingProviderId,
    setMemoryMode,
    setMemoryObserveProviderId,
    setMemoryRecallProviderId,
    setMemoryScopeId,
    setModelId,
    setModelOptions,
    setModelProviderId,
    setRunFamily,
    setSequentialOptions,
    setSequentialPresetError,
    invalidateSequentialOptions() {
      setSequentialOptions(undefined);
    },
  };
}

function presetMutationMayHaveChangedState(error: unknown): boolean {
  if (error instanceof FunctionToolProfileMutationError) return error.outcome === "outcome_unknown";
  if (error instanceof ApiClientError && error.kind === "invalid_request") {
    return false;
  }
  return !(
    error instanceof ApiClientError &&
    error.kind === "http" &&
    error.status !== undefined &&
    error.status < 500
  );
}

export type SystemProfilesController = ReturnType<
  typeof createSystemProfilesController
>;
