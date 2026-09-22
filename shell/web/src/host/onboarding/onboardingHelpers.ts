import type { OnboardingProviderStatus, OnboardingSnapshot } from "../../contracts/onboarding/onboarding";
import type { DiscoveryRole, OnboardingActivity, OnboardingStepIndex } from "./OnboardingWizardView";

export function providerSettings(
  providerKey: string,
  organizationId: string,
  baseUrl: string,
): Readonly<Record<string, string>> {
  const settings: Record<string, string> = {};
  if (providerKey === "openai" && organizationId.trim()) {
    settings.organization_id = organizationId.trim();
  }
  if (providerKey === "ollama" && baseUrl.trim()) {
    settings.base_url = baseUrl.trim();
  }
  return settings;
}

export function discoveryRoleForStep(
  step: OnboardingStepIndex,
): DiscoveryRole | undefined {
  if (step === 1) return "inference";
  if (step === 2) return "embedding";
  return undefined;
}

export function modelDiscoveryActivity(
  roles: readonly DiscoveryRole[],
  inferenceProvider: OnboardingProviderStatus | undefined,
  embeddingProvider: OnboardingProviderStatus | undefined,
): OnboardingActivity {
  if (roles.length !== 1) {
    return {
      kind: "discovering_models",
      label: "Fetching available models from the selected providers…",
    };
  }
  const role = roles[0]!;
  const provider =
    role === "inference" ? inferenceProvider : embeddingProvider;
  return {
    kind: "discovering_models",
    label: `Fetching ${role} models${provider === undefined ? "" : ` from ${provider.label}`}…`,
    role,
    providerKey: provider?.providerKey,
  };
}

export function initialBaseUrl(
  provider: OnboardingProviderStatus | undefined,
): string {
  if (provider === undefined || provider.defaultConnectionAvailable) return "";
  return provider.suggestedBaseUrl ?? "";
}

export function validateApiKey(
  role: "Inference" | "Embedding",
  provider: OnboardingSnapshot["providers"][number],
  settings: Readonly<Record<string, string>>,
  value: string,
): string | undefined {
  if (!provider.requiredSecretNames.includes("api_key")) return undefined;
  if (value && value !== value.trim()) {
    return `${role} API key must not begin or end with whitespace.`;
  }
  if (value) return undefined;
  if (provider.defaultConnectionAvailable && Object.keys(settings).length === 0) {
    return undefined;
  }
  return `${role} API key is required for ${provider.label}.`;
}

export function message(caught: unknown): string {
  return caught instanceof Error
    ? caught.message
    : "Onboarding could not continue.";
}

export function messageWithoutSecrets(
  caught: unknown,
  secrets: readonly string[],
): string {
  if (secrets.some((secret) => secret.length > 0)) {
    if (message(caught) === "Onboarding outcome is unknown.") {
      return "Onboarding outcome is unknown.";
    }
    return "Onboarding operation failed without disclosing provider details.";
  }
  return message(caught);
}
