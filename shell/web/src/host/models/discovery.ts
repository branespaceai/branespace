import type { AgenticViewOperations, ModelOption, ModelOptionCatalog } from "../../contracts/agents/agentic";

type DiscoveryOperations = Pick<AgenticViewOperations, "listModelOptions" | "listProviderAccountModels">;

export function modelOptionChoice(option: ModelOption): { value: string; label: string; description: string; disabled?: boolean } {
  const classifications: Record<string, string> = {
    recommended: "Account model · recommended by adapter",
    adapter_supported: "Adapter-supported · account availability unconfirmed",
    account_available: "Account model · compatibility unconfirmed",
    available: "Provider suggestion",
    unavailable: "Unavailable",
  };
  return {
    value: option.modelId, label: option.modelId,
    description: classifications[option.availability] ?? "Compatibility unconfirmed",
    disabled: !["available", "recommended", "adapter_supported", "account_available"].includes(option.availability),
  };
}

/** Account membership suggests candidates; saving still validates the exact target. */
export async function discoverInferenceModels(
  operations: DiscoveryOperations,
  providerId: string,
  signal: AbortSignal,
): Promise<ModelOptionCatalog & { warning?: string }> {
  const compatible = await operations.listModelOptions(providerId, { signal });
  signal.throwIfAborted();
  if (compatible.state !== "ready" || compatible.requestedProviderId !== providerId ||
      compatible.providerId !== providerId || !compatible.providerPluginId || compatible.capabilityName !== "model.infer") {
    throw new Error("Inference model discovery is unavailable.");
  }
  if (compatible.providerClass !== "cloud_api") return compatible;
  try {
    const account = await operations.listProviderAccountModels(providerId, { signal });
    signal.throwIfAborted();
    if (account.state !== "ready" || account.requestedProviderId !== providerId || account.providerId !== providerId ||
        account.providerPluginId !== compatible.providerPluginId || account.capabilityName !== compatible.capabilityName) {
      throw new Error("Account model discovery is unavailable.");
    }
    return { ...compatible, options: account.models.map(item => ({ modelId: item.modelId, availability: item.classification })) };
  } catch (error) {
    if (signal.aborted) throw error;
    return {
      ...compatible,
      warning: "Account models could not be fetched. Showing provider suggestions; you can also enter an exact model ID. Your saved selection has been kept.",
    };
  }
}
