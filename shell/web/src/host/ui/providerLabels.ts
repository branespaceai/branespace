import type { ModelAdvice, ModelOption } from "../../contracts/agents/agentic";

// A caution threshold for a fresh Agent suggestion, never a compatibility rule.
const smallModelLimit = 3_000_000_000;

export function isSmallAgentModel(advice?: ModelAdvice | null): boolean {
  return advice?.parameterCount != null && advice.parameterCount <= smallModelLimit;
}

export function suggestAgentModel(options: readonly Pick<ModelOption, "modelId" | "modelAdvice">[]): string {
  let best: { modelId: string; size: number; direct: boolean; accelerated: boolean } | undefined;
  for (const { modelId, modelAdvice } of options) {
    if (!modelAdvice) continue;
    const { parameterCount: size, memoryFit, supportsThinking } = modelAdvice;
    if (size === null || size <= smallModelLimit ||
        (memoryFit !== "estimated" && memoryFit !== "loaded" && memoryFit !== "accelerated")) continue;
    // At equal size prefer a direct response within the generation budget.
    // A warm model should not crowd out a larger suitable candidate.
    const direct = supportsThinking === false;
    const accelerated = memoryFit === "accelerated";
    if (!best || size > best.size ||
        (size === best.size && (direct !== best.direct ? direct : accelerated && !best.accelerated))) {
      best = { modelId, size, direct, accelerated };
    }
  }
  return best?.modelId ?? "";
}

export function agentModelCaution(advice?: ModelAdvice | null): string {
  if (!advice) return "";
  return [
    isSmallAgentModel(advice) && "This small model may miss instructions. Review commands and arguments before approving them.",
    advice.memoryFit === "tight" && "Memory may be tight for this model.",
  ].filter(Boolean).join(" ");
}

export function agentModelHint(advice?: ModelAdvice | null): string {
  if (!advice) return "";
  const fit = {
    estimated: "The model is estimated to fit in memory.",
    tight: "",
    unknown: "Memory fit is unknown.",
    loaded: "The runtime reports this model is loaded.",
    accelerated: "The runtime reports this model in GPU memory for hardware acceleration.",
  }[advice.memoryFit];
  return [agentModelCaution(advice), fit].filter(Boolean).join(" ");
}

export function providerDisplayName(
  providerId: string,
  pluginId: string,
): string {
  const haystack = `${providerId} ${pluginId}`.toLowerCase();
  if (haystack.includes("openai")) return "OpenAI";
  if (haystack.includes("ollama")) return "Ollama";
  if (haystack.includes("agentic_engine")) {
    return "Branespace Agentic Engine";
  }
  const meaningfulParts = pluginId
    .split(".")
    .filter(
      (part) =>
        part !== "ai" &&
        part !== "branespace" &&
        part !== "provider" &&
        part !== "core",
    )
    .slice(-2);
  const providerTail = providerId.split(".").at(-1);
  if (
    providerTail &&
    providerTail !== "default" &&
    !meaningfulParts.includes(providerTail)
  ) {
    meaningfulParts.push(providerTail);
  }
  return humanizeCapability(meaningfulParts.join(".") || providerId);
}

interface ProviderLabel {
  readonly providerId: string;
  readonly providerPluginId: string;
  readonly displayName?: string;
}

function displayName(provider: ProviderLabel): string {
  const declared = provider.displayName?.trim();
  return declared && declared !== provider.providerId && declared !== provider.providerPluginId
    ? declared : providerDisplayName(provider.providerId, provider.providerPluginId);
}

export function providerOptionLabel(provider: ProviderLabel, peers: readonly ProviderLabel[]): string {
  const base = displayName(provider);
  if (
    provider.providerPluginId === "ai.branespace.core.agentic_engine" &&
    provider.providerId === "ai.branespace.core.agentic_engine.agent_run.sequential_trusted_host"
  ) {
    return `${base} — Full agentic engine`;
  }
  const duplicates = peers.filter(peer => displayName(peer) === base);
  if (duplicates.length < 2) return base;
  const suffix = provider.providerId.split(".").at(-1);
  if (duplicates.filter(peer => peer.providerId.split(".").at(-1) === suffix).length > 1)
    return `${base} (${provider.providerId})`;
  return suffix ? `${base} — ${humanizeCapability(suffix)}` : base;
}

export function humanizeCapability(value: string): string {
  return value
    .split(/[._-]+/u)
    .filter(Boolean)
    .map((part) => part[0]?.toUpperCase() + part.slice(1))
    .join(" ");
}
