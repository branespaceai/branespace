import type { Accessor, Setter } from "solid-js";
import type { AgenticProviderCatalog } from "../../../../contracts/agents/agentic";
import type { CompositionPresetList, EmbeddingTargetPresetList, OnboardingOperations } from "../../../../contracts/onboarding/onboarding";

interface ModelPresetMutationContext {
  readonly props: { readonly operations: OnboardingOperations | undefined };
  readonly agenticProviders: Accessor<AgenticProviderCatalog | undefined>;
  readonly agentProviderId: Accessor<string>;
  readonly modelProviderId: Accessor<string>;
  readonly modelId: Accessor<string>;
  readonly compactionProviderId: Accessor<string>;
  readonly compositionDisplayName: Accessor<string>;
  readonly setCompositionDisplayName: Setter<string>;
  readonly compositionPresets: Accessor<CompositionPresetList | undefined>;
  readonly setCompositionPresetError: Setter<string | undefined>;
  readonly embeddingProviderId: Accessor<string>;
  readonly embeddingModelId: Accessor<string>;
  readonly embeddingDisplayName: Accessor<string>;
  readonly setEmbeddingDisplayName: Setter<string>;
  readonly embeddingPresets: Accessor<EmbeddingTargetPresetList | undefined>;
  readonly setEmbeddingPresetError: Setter<string | undefined>;
  readonly busyPresetId: Accessor<string | undefined>;
  readonly deleteConfirmation: Accessor<string | undefined>;
  readonly setDeleteConfirmation: Setter<string | undefined>;
  readonly performPresetMutation: (
    operations: OnboardingOperations,
    family: "composition" | "sequential" | "embedding",
    busyId: string,
    operation: (
      signal: AbortSignal,
      confirmPartialMutation: () => void,
    ) => Promise<unknown>,
  ) => Promise<boolean>;
}

/** Model-only and embedding preset commands share the controller's mutation fence. */
export function createModelPresetMutations(context: ModelPresetMutationContext) {
  const {
    props,
    agenticProviders,
    agentProviderId,
    modelProviderId,
    modelId,
    compactionProviderId,
    compositionDisplayName,
    setCompositionDisplayName,
    compositionPresets,
    setCompositionPresetError,
    embeddingProviderId,
    embeddingModelId,
    embeddingDisplayName,
    setEmbeddingDisplayName,
    embeddingPresets,
    setEmbeddingPresetError,
    busyPresetId,
    deleteConfirmation,
    setDeleteConfirmation,
    performPresetMutation,
  } = context;

  async function createCompositionPreset(makeDefault = true): Promise<boolean> {
    const operations = props.operations;
    const providers = agenticProviders();
    const agentProvider = providers?.agentProviders.find(
      (candidate) => candidate.providerId === agentProviderId(),
    );
    const modelProvider = providers?.modelProviders.find(
      (candidate) => candidate.providerId === modelProviderId(),
    );
    const compactor = providers?.compactionProviders?.find(item => item.providerId === compactionProviderId());
    const selectedModelId = modelId().trim();
    if (
      operations === undefined ||
      agentProvider === undefined ||
      modelProvider === undefined || compactor === undefined ||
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
          compactionProviderId: compactor.providerId,
          compactionProviderPluginId: compactor.providerPluginId,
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
    const compactor = providers?.compactionProviders?.find(item => item.providerId === compactionProviderId());
    const selectedModelId = modelId().trim();
    if (
      operations === undefined ||
      agentProvider === undefined ||
      modelProvider === undefined || compactor === undefined ||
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
          compactionProviderId: compactor.providerId,
          compactionProviderPluginId: compactor.providerPluginId,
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

  return {
    createCompositionPreset,
    replaceCompositionPreset,
    createEmbeddingPreset,
    replaceEmbeddingPreset,
    setDefaultEmbeddingPreset,
    clearDefaultEmbeddingPreset,
    confirmDeleteEmbeddingPreset,
    deleteEmbeddingPreset,
    setDefaultCompositionPreset,
    clearDefaultCompositionPreset,
    confirmDeleteCompositionPreset,
    deleteCompositionPreset,
  };
}
