import type { JsonValue } from "./pluginSettings";

export interface OnboardingPluginStatus {
  readonly pluginId: string;
  readonly label: string;
  readonly required: boolean;
  readonly sourceDiscovered: boolean;
  readonly installed: boolean | null;
  readonly enabled: boolean | null;
  readonly activated: boolean;
  readonly runtimeLoaded: boolean;
}

export interface OnboardingProviderStatus extends OnboardingPluginStatus {
  readonly providerKey: string;
  readonly kind: "cloud" | "local";
  readonly supportState: "supported" | "contract_only";
  readonly modelProviderId: string | null;
  readonly connectionTypeId: string;
  readonly requiredSecretNames: readonly string[];
  readonly suggestedModelIds: readonly string[];
  readonly connectionConfigured: boolean;
  readonly defaultConnectionAvailable: boolean;
}

export interface OnboardingSnapshot {
  readonly state: "needs_setup" | "configured";
  readonly hasDefaultPreset: boolean;
  readonly restartRequired: boolean;
  readonly agentPluginId: string;
  readonly agentProviderId: string;
  readonly ollamaCliAvailable: boolean;
  readonly ollamaDownloadUrl: string;
  readonly foundations: readonly OnboardingPluginStatus[];
  readonly providers: readonly OnboardingProviderStatus[];
}

export interface CompositionPreset {
  readonly presetId: string;
  readonly displayName: string;
  readonly agentProviderId: string;
  readonly agentProviderPluginId: string;
  readonly modelProviderId: string;
  readonly modelProviderPluginId: string;
  readonly modelId: string;
  readonly revision: string;
  readonly availability: "available" | "unavailable" | "indeterminate";
  readonly availabilityReason: string | null;
}

export interface CompositionPresetList {
  readonly defaultPresetId: string | null;
  readonly presets: readonly CompositionPreset[];
}

export interface ConnectionOnboardingInput {
  readonly connectionTypeId: string;
  readonly displayName: string;
  readonly settings: Readonly<Record<string, JsonValue>>;
  readonly secretValues: Readonly<Record<string, string>>;
  readonly signal?: AbortSignal;
}

export interface PresetCreateInput {
  readonly displayName: string;
  readonly agentProviderId: string;
  readonly agentProviderPluginId: string;
  readonly modelProviderId: string;
  readonly modelProviderPluginId: string;
  readonly modelId: string;
  readonly signal?: AbortSignal;
}

export interface OnboardingOperations {
  inspectOnboarding(options?: { signal?: AbortSignal }): Promise<OnboardingSnapshot>;
  onboardConnection(input: ConnectionOnboardingInput): Promise<void>;
  listCompositionPresets(options?: { signal?: AbortSignal }): Promise<CompositionPresetList>;
  createCompositionPreset(input: PresetCreateInput): Promise<CompositionPreset>;
  setDefaultCompositionPreset(input: {
    presetId: string;
    expectedRevision: string;
    signal?: AbortSignal;
  }): Promise<void>;
  replaceCompositionPreset(input: PresetCreateInput & {
    presetId: string;
    expectedRevision: string;
  }): Promise<CompositionPreset>;
  deleteCompositionPreset(input: {
    presetId: string;
    expectedRevision: string;
    signal?: AbortSignal;
  }): Promise<void>;
  clearDefaultCompositionPreset(input: {
    expectedPresetId: string | null;
    expectedPresetRevision: string | null;
    signal?: AbortSignal;
  }): Promise<void>;
}
