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
