import type {
  OnboardingApplyResult, OnboardingOperations, OnboardingRoleInput, OnboardingSnapshot,
} from "../../../contracts/onboarding/onboarding";

export class ProviderPreparationNeedsRestart extends Error {
  constructor() {
    super("An additional provider is saved, but could not be loaded. Restart Branespace, then review setup before finishing.");
  }
}

/** Compose existing Core operations without turning every provider into a default. */
export async function applyProviderSetup(input: {
  operations: OnboardingOperations;
  snapshot: OnboardingSnapshot;
  inference: readonly OnboardingRoleInput[];
  embedding: readonly OnboardingRoleInput[];
  inferenceDefault: string;
  embeddingDefault: string;
  signal: AbortSignal;
  prepared: (key: string) => void;
  defaultsApplied: () => void;
}): Promise<OnboardingApplyResult> {
  const primary = input.inference.find((row) => row.providerKey === input.inferenceDefault)!;
  const embeddingDefault = input.embedding.find((row) => row.providerKey === input.embeddingDefault)!;
  const additional = input.inference.filter((row) => row !== primary);
  const additionalEmbeddings = input.embedding.filter((row) => row !== embeddingDefault);
  // A provider has one connection, even when used by both model roles.
  const connections = new Map([...input.embedding, ...input.inference].map((row) => [row.providerKey, row]));
  const prepared = new Set<string>();
  const additionalKeys = new Set([...additional, ...additionalEmbeddings].map((row) => row.providerKey));
  additionalKeys.delete(primary.providerKey);
  for (const key of additionalKeys) {
    const row = connections.get(key)!;
    const provider = input.snapshot.providers.find((item) => item.providerKey === row.providerKey)!;
    if (!provider.runtimeLoaded || !provider.defaultConnectionAvailable ||
      Object.keys(row.settings).length || Object.keys(row.secretValues).length) {
      const result = await input.operations.prepareProvider({
        providerKey: row.providerKey, settings: row.settings, secretValues: row.secretValues, signal: input.signal,
      });
      input.prepared(row.providerKey);
      prepared.add(row.providerKey);
      if (result.restartRequired) {
        throw new ProviderPreparationNeedsRestart();
      }
    }
  }
  const initialRole = (row: OnboardingRoleInput, shared = false): OnboardingRoleInput => ({
    ...row,
    settings: shared || prepared.has(row.providerKey) ? {} : connections.get(row.providerKey)!.settings,
    secretValues: shared || prepared.has(row.providerKey) ? {} : connections.get(row.providerKey)!.secretValues,
  });
  // Apply once: Core owns the initial inference, embedding, and standard Agent defaults.
  const result = await input.operations.applyOnboarding({
    inference: initialRole(primary),
    embedding: initialRole(embeddingDefault, embeddingDefault.providerKey === primary.providerKey),
    signal: input.signal,
  });
  input.prepared(primary.providerKey);
  input.prepared(embeddingDefault.providerKey);
  input.defaultsApplied();
  if (additional.length) {
    // Additional exact models become selectable inference profiles, leaving the initial default intact.
    const listing = await input.operations.listCompositionPresets({ signal: input.signal });
    const primaryProfile = listing.presets.find((preset) => preset.presetId === result.inferencePresetId);
    for (const row of additional) {
      const provider = input.snapshot.providers.find((item) => item.providerKey === row.providerKey)!;
      const exists = listing.presets.some((preset) => preset.agentProviderId === input.snapshot.agentProviderId &&
        preset.agentProviderPluginId === input.snapshot.agentPluginId &&
        preset.modelProviderId === provider.modelProviderId &&
        preset.modelProviderPluginId === provider.pluginId && preset.modelId === row.modelId);
      if (!exists) {
        // Core owns the standard compactor selection; reuse that exact saved binding.
        if (!primaryProfile?.compactionProviderId || !primaryProfile.compactionProviderPluginId) {
          throw new Error("The saved primary profile's context compaction configuration could not be confirmed.");
        }
        await input.operations.createCompositionPreset({
          displayName: `${provider.label} — ${row.modelId}`,
          agentProviderId: input.snapshot.agentProviderId,
          agentProviderPluginId: input.snapshot.agentPluginId,
          modelProviderId: provider.modelProviderId!, modelProviderPluginId: provider.pluginId,
          modelId: row.modelId,
          compactionProviderId: primaryProfile.compactionProviderId,
          compactionProviderPluginId: primaryProfile.compactionProviderPluginId,
          signal: input.signal,
        });
      }
    }
  }
  if (additionalEmbeddings.length) {
    const listing = await input.operations.listEmbeddingTargetPresets({ signal: input.signal });
    for (const row of additionalEmbeddings) {
      const provider = input.snapshot.providers.find((item) => item.providerKey === row.providerKey)!;
      const exists = listing.presets.some((preset) => preset.embeddingProviderId === provider.embeddingProviderId &&
        preset.embeddingProviderPluginId === provider.pluginId && preset.embeddingModelId === row.modelId);
      if (!exists) await input.operations.createEmbeddingTargetPreset({
        displayName: `${provider.label} — ${row.modelId}`,
        embeddingProviderId: provider.embeddingProviderId!, embeddingProviderPluginId: provider.pluginId,
        embeddingModelId: row.modelId, signal: input.signal,
      });
    }
  }
  return result;
}
