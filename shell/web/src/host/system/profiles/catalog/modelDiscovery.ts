import type { AgenticHostOperations, ModelOption } from "../../../../contracts/agents/agentic";

export function profileModelChoice(option: ModelOption) {
  const classifications: Record<string, string> = {
    recommended: "Account model · recommended by adapter",
    adapter_supported: "Adapter-supported · account availability unconfirmed",
    account_available: "Account model · compatibility unconfirmed",
    available: "Provider suggestion",
  };
  return {
    value: option.modelId, label: option.modelId,
    description: classifications[option.availability] ?? "Compatibility unconfirmed",
  };
}

/** Account membership is a suggestion; the provider still validates the exact target. */
export async function discoverProfileModels(
  host: AgenticHostOperations,
  providerId: string,
  signal: AbortSignal,
): Promise<{ options: readonly ModelOption[]; warning?: string }> {
  const view = host.bindAgenticView({
    moduleId: "ai.branespace.shell.system",
    viewId: "composition-preset-editor",
  });
  const compatible = await view.listModelOptions(providerId, { signal });
  if (compatible.state !== "ready") {
    throw new Error(compatible.reason ?? "Inference model discovery is unavailable.");
  }
  if (compatible.providerClass !== "cloud_api") return { options: compatible.options };
  try {
    const account = await view.listProviderAccountModels(providerId, { signal });
    if (account.state !== "ready") throw new Error("Account model discovery is unavailable.");
    return { options: account.models.map(item => ({ modelId: item.modelId, availability: item.classification })) };
  } catch (error) {
    if (signal.aborted) throw error;
    return {
      options: compatible.options,
      warning: "Account models could not be fetched. Showing provider suggestions; you can also enter an exact model ID. Your saved selection has been kept.",
    };
  }
}
