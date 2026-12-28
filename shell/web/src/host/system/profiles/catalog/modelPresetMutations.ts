import type { Accessor, Setter } from "solid-js";
import type { AgenticProviderCatalog } from "../../../../contracts/agents/agentic";
import type {
  CompositionPresetList,
  EmbeddingTargetPresetList,
  OnboardingOperations,
  SequentialCompositionPresetList,
} from "../../../../contracts/onboarding/onboarding";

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
  readonly sequentialPresets: Accessor<SequentialCompositionPresetList | undefined>;
  readonly setSequentialPresetError: Setter<string | undefined>;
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

/** Preset creation, replacement and family actions share the controller's mutation fence. */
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

  const families = {
    composition: {
      catalog: compositionPresets,
      setError: setCompositionPresetError,
      setDefault: "setDefaultCompositionPreset",
      clearDefault: "clearDefaultCompositionPreset",
      remove: "deleteCompositionPreset",
    },
    sequential: {
      catalog: context.sequentialPresets,
      setError: context.setSequentialPresetError,
      setDefault: "setDefaultSequentialCompositionPreset",
      clearDefault: "clearDefaultSequentialCompositionPreset",
      remove: "deleteSequentialCompositionPreset",
    },
    embedding: {
      catalog: embeddingPresets,
      setError: setEmbeddingPresetError,
      setDefault: "setDefaultEmbeddingTargetPreset",
      clearDefault: "clearDefaultEmbeddingTargetPreset",
      remove: "deleteEmbeddingTargetPreset",
    },
  } as const;

  function presetActions(family: keyof typeof families) {
    const commands = families[family];

    async function setDefault(presetId: string, expectedRevision: string) {
      const operations = props.operations;
      if (operations === undefined || busyPresetId() !== undefined) return false;
      return performPresetMutation(operations, family, presetId, (signal) =>
        operations[commands.setDefault]({ presetId, expectedRevision, signal }),
      );
    }

    async function clearDefault(selected?: { readonly presetId: string; readonly revision: string }) {
      const operations = props.operations;
      const presets = commands.catalog();
      if (operations === undefined || presets === undefined || busyPresetId() !== undefined) {
        return false;
      }
      const defaultPreset = presets.presets.find(
        (preset) => preset.presetId === presets.defaultPresetId,
      ) ?? (selected?.presetId === presets.defaultPresetId ? selected : undefined);
      if (presets.defaultPresetId !== null && defaultPreset === undefined) {
        commands.setError("Refresh profiles before clearing this family default.");
        return false;
      }
      return performPresetMutation(operations, family, `${family}-clear-default`, (signal) =>
        operations[commands.clearDefault]({
          expectedPresetId: presets.defaultPresetId,
          expectedPresetRevision: defaultPreset?.revision ?? null,
          signal,
        }),
      );
    }

    async function confirmDelete(presetId: string, expectedRevision: string) {
      const operations = props.operations;
      if (operations === undefined || busyPresetId() !== undefined) return false;
      setDeleteConfirmation(undefined);
      return performPresetMutation(operations, family, presetId, (signal) =>
        operations[commands.remove]({ presetId, expectedRevision, signal }),
      );
    }

    async function requestDelete(presetId: string, revision: string) {
      if (props.operations === undefined || busyPresetId() !== undefined) return false;
      if (deleteConfirmation() !== presetId) {
        setDeleteConfirmation(presetId);
        return false;
      }
      return confirmDelete(presetId, revision);
    }

    return { setDefault, clearDefault, confirmDelete, requestDelete };
  }

  const composition = presetActions("composition");
  const sequential = presetActions("sequential");
  const embedding = presetActions("embedding");
  return {
    createCompositionPreset,
    replaceCompositionPreset,
    createEmbeddingPreset,
    replaceEmbeddingPreset,
    setDefaultEmbeddingPreset: embedding.setDefault,
    clearDefaultEmbeddingPreset: () => embedding.clearDefault(),
    confirmDeleteEmbeddingPreset: embedding.confirmDelete,
    deleteEmbeddingPreset: embedding.requestDelete,
    setDefaultCompositionPreset: composition.setDefault,
    clearDefaultCompositionPreset: () => composition.clearDefault(),
    confirmDeleteCompositionPreset: composition.confirmDelete,
    deleteCompositionPreset: composition.requestDelete,
    setDefaultSequentialPreset: sequential.setDefault,
    clearDefaultSequentialPreset: sequential.clearDefault,
    confirmDeleteSequentialPreset: sequential.confirmDelete,
    deleteSequentialPreset: sequential.requestDelete,
  };
}
