import type { RuntimeSetupOperations } from "./runtimeSetup";
import type { JsonValue } from "../plugins/pluginSettings";

export interface OnboardingPluginStatus {
  readonly pluginId: string;
  readonly label: string;
  readonly required: boolean;
  readonly readinessRequirement: "source" | "activation" | "runtime";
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
  readonly embeddingProviderId: string | null;
  readonly connectionTypeId: string;
  readonly requiredSecretNames: readonly string[];
  readonly connectionSettingsSchema: JsonValue;
  readonly connectionSecretRequirements: Readonly<Record<string, { readonly displayName: string; readonly required: boolean }>>;
  readonly suggestedModelIds: readonly string[];
  readonly suggestedEmbeddingModelIds: readonly string[];
  readonly suggestedBaseUrl: string | null;
  readonly connectionConfigured: boolean;
  readonly defaultConnectionAvailable: boolean;
}

export interface OnboardingReadinessBlocker {
  readonly pluginId: string;
  readonly phase: "source" | "lifecycle" | "activation" | "runtime";
  readonly code: string;
}

export interface OnboardingSnapshot {
  readonly state: "needs_setup" | "configured";
  readonly chatOnlyState: "unavailable" | "available" | "profile_configured";
  readonly windowsSetupChoice?: boolean;
  readonly suggestedInferenceProviderKey?: string | null;
  readonly suggestedEmbeddingProviderKey?: string | null;
  readonly hasDefaultPreset: boolean;
  readonly hasDefaultEmbeddingPreset: boolean;
  readonly defaultInference: OnboardingDefaultSelection | null;
  readonly defaultEmbedding: OnboardingDefaultSelection | null;
  readonly readinessState: "ready" | "repair_required" | "indeterminate";
  readonly readinessBlockers: readonly OnboardingReadinessBlocker[];
  readonly restartRequired: boolean;
  readonly agentPluginId: string;
  readonly agentProviderId: string;
  readonly ollamaCliAvailable: boolean;
  readonly ollamaDownloadUrl: string;
  readonly foundations: readonly OnboardingPluginStatus[];
  readonly providers: readonly OnboardingProviderStatus[];
}

export interface OnboardingDefaultSelection {
  readonly presetId: string;
  readonly providerKey: string | null;
  readonly providerId: string;
  readonly providerPluginId: string;
  readonly modelId: string;
}

export interface CompositionPreset {
  readonly presetId: string;
  readonly displayName: string;
  readonly agentProviderId: string;
  readonly agentProviderPluginId: string;
  readonly modelProviderId: string;
  readonly modelProviderPluginId: string;
  readonly modelId: string;
  readonly supportsImageInput?: boolean;
  readonly compactionProviderId?: string | null;
  readonly compactionProviderPluginId?: string | null;
  readonly revision: string;
  readonly availability: "available" | "unavailable" | "indeterminate";
  readonly availabilityReason: string | null;
}

export interface CompositionPresetList {
  readonly defaultPresetId: string | null;
  readonly presets: readonly CompositionPreset[];
}

export type SequentialCompositionMemoryMode = "disabled" | "bound";

interface SequentialCompositionPresetBase {
  readonly presetId: string;
  readonly displayName: string;
  readonly agentProviderId: string;
  readonly agentProviderPluginId: string;
  readonly modelProviderId: string;
  readonly modelProviderPluginId: string;
  readonly modelId: string;
  readonly supportsImageInput?: boolean;
  readonly compactionProviderId?: string | null;
  readonly compactionProviderPluginId?: string | null;
  readonly memoryMode: SequentialCompositionMemoryMode;
  readonly memoryPluginId: string | null;
  readonly memoryRecallProviderId: string | null;
  readonly memoryObserveProviderId: string | null;
  readonly memoryScopeId: string | null;
  readonly revision: string;
  readonly availability: "available" | "unavailable" | "indeterminate";
  readonly availabilityReason: string | null;
}

interface SequentialCompositionPresetLegacyBase
  extends SequentialCompositionPresetBase {
  readonly computerResourceReference: string;
}

export interface SequentialCompositionPresetV1
  extends SequentialCompositionPresetLegacyBase {
  readonly family: "agent.run.composition_preset.sequential_trusted_host.v1";
  readonly executionProfile: "agent.run.sequential.trusted_host.v1";
  readonly imageGenerationProviderId: null;
  readonly imageGenerationProviderPluginId: null;
  readonly imageGenerationModelId: null;
  readonly webSearchProviderId: null;
  readonly webSearchProviderPluginId: null;
  readonly webSearchModelId: null;
}

export interface SequentialCompositionPresetV2
  extends SequentialCompositionPresetLegacyBase {
  readonly family: "agent.run.composition_preset.sequential_trusted_host.v2";
  readonly executionProfile:
    | "agent.run.sequential.conversation_tools_trusted_host.v2"
    | "agent.run.sequential.conversation_tools_trusted_host.v3";
  readonly imageGenerationProviderId: string | null;
  readonly imageGenerationProviderPluginId: string | null;
  readonly imageGenerationModelId: string | null;
  readonly webSearchProviderId: string | null;
  readonly webSearchProviderPluginId: string | null;
  readonly webSearchModelId: string | null;
}

export interface SequentialCompositionPresetV3
  extends SequentialCompositionPresetLegacyBase {
  readonly family: "agent.run.composition_preset.sequential_trusted_host.v3";
  readonly executionProfile: "agent.run.sequential.conversation_tools_trusted_host.v4";
  readonly imageGenerationProviderId: string | null;
  readonly imageGenerationProviderPluginId: string | null;
  readonly imageGenerationModelId: string | null;
  readonly webSearchProviderId: string | null;
  readonly webSearchProviderPluginId: string | null;
  readonly webSearchModelId: string | null;
}

export interface SequentialCompositionPresetV4
  extends SequentialCompositionPresetLegacyBase {
  readonly family: "agent.run.composition_preset.sequential_trusted_host.v4";
  readonly executionProfile: "agent.run.sequential.conversation_tools_trusted_host.v4";
  readonly imageGenerationProviderId: string | null;
  readonly imageGenerationProviderPluginId: string | null;
  readonly imageGenerationModelId: string | null;
  readonly webSearchProviderId: string | null;
  readonly webSearchProviderPluginId: string | null;
  readonly webSearchModelId: string | null;
}

export interface SequentialCompositionPresetV5
  extends SequentialCompositionPresetBase {
  readonly family: "agent.run.composition_preset.sequential_trusted_host.v5";
  readonly executionProfile: "agent.run.sequential.conversation_tools_trusted_host.v4";
  readonly computerSelectionId: string;
  readonly imageGenerationProviderId: string | null;
  readonly imageGenerationProviderPluginId: string | null;
  readonly imageGenerationModelId: string | null;
  readonly webSearchProviderId: string | null;
  readonly webSearchProviderPluginId: string | null;
  readonly webSearchModelId: string | null;
}

export type SequentialCompositionPreset =
  | SequentialCompositionPresetV1
  | SequentialCompositionPresetV2
  | SequentialCompositionPresetV3
  | SequentialCompositionPresetV4
  | SequentialCompositionPresetV5;

export interface SequentialCompositionPresetList {
  readonly defaultPresetId: string | null;
  readonly presets: readonly SequentialCompositionPreset[];
}

export interface SequentialCompositionModelOption {
  readonly modelProviderId: string;
  readonly modelId: string;
  readonly modelProviderClass: string;
  readonly modelDataEgressClass: string;
}

export interface SequentialCompositionMemoryOption {
  readonly memoryRecallProviderId: string;
  readonly memoryObserveProviderId: string;
  readonly memoryPluginId: string;
  readonly memoryScopeId: string;
}

export interface SequentialCompositionComputerOption {
  readonly resourceReference: string;
  readonly computerSelectionId: string;
  readonly descriptor: Readonly<Record<string, JsonValue>>;
}

export interface SequentialCompositionOptions {
  readonly hostGenerationId: string;
  readonly agentProviderId: string;
  readonly modelOptions: readonly SequentialCompositionModelOption[];
  readonly memoryDisabledAvailable: boolean;
  readonly memoryBoundOptions: readonly SequentialCompositionMemoryOption[];
  readonly computerOptions: readonly SequentialCompositionComputerOption[];
}

export interface EmbeddingTargetPreset {
  readonly presetId: string;
  readonly displayName: string;
  readonly embeddingProviderId: string;
  readonly embeddingProviderPluginId: string;
  readonly embeddingModelId: string;
  readonly revision: string;
  readonly availability: "available" | "unavailable" | "indeterminate";
  readonly availabilityReason: string | null;
  readonly resolvedVectorSpaceDigest: string | null;
}

export interface EmbeddingTargetPresetList {
  readonly defaultPresetId: string | null;
  readonly presets: readonly EmbeddingTargetPreset[];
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
  readonly compactionProviderId?: string | null;
  readonly compactionProviderPluginId?: string | null;
  readonly signal?: AbortSignal;
}

export interface EmbeddingTargetPresetCreateInput {
  readonly displayName: string;
  readonly embeddingProviderId: string;
  readonly embeddingProviderPluginId: string;
  readonly embeddingModelId: string;
  readonly signal?: AbortSignal;
}

export interface SequentialCompositionPresetCreateInput {
  readonly displayName: string;
  readonly agentProviderId: string;
  readonly agentProviderPluginId: string;
  readonly modelProviderId: string;
  readonly modelProviderPluginId: string;
  readonly modelId: string;
  readonly compactionProviderId?: string | null;
  readonly compactionProviderPluginId?: string | null;
  readonly memoryMode: SequentialCompositionMemoryMode;
  readonly memoryPluginId: string | null;
  readonly memoryRecallProviderId: string | null;
  readonly memoryObserveProviderId: string | null;
  readonly memoryScopeId: string | null;
  readonly computerResourceReference: string;
  readonly imageGenerationProviderId: string | null;
  readonly imageGenerationProviderPluginId: string | null;
  readonly imageGenerationModelId: string | null;
  readonly webSearchProviderId: string | null;
  readonly webSearchProviderPluginId: string | null;
  readonly webSearchModelId: string | null;
  readonly signal?: AbortSignal;
}

export interface NativeToolOption {
  readonly capabilityName: "image.generate" | "web.search";
  readonly providerId: string;
  readonly providerPluginId: string;
  readonly modelId: string;
  readonly compatibility?: "supported" | "unverified";
  readonly checkScopeDigest?: string | null;
  readonly catalogProviderId?: string | null;
  readonly evidence?: "checked" | "declared" | "suggested" | "account";
}

export interface NativeToolOptionsPage {
  readonly options: readonly NativeToolOption[];
  readonly catalogDigest: string;
  readonly nextCursor: string | null;
}

export type NativeToolSelection = Pick<NativeToolOption, "capabilityName" | "providerId" | "providerPluginId" | "modelId">;

export type NativeToolCompatibilityState = "supported" | "not_confirmed" | "outcome_unknown" | "unavailable" | "access_denied";

export interface FunctionModelTarget {
  readonly providerId: string;
  readonly providerPluginId: string;
  readonly modelId: string;
  readonly contractId: import("../functionTools/functionTools").FunctionToolOptions["modelContractId"];
}

export interface FunctionModelReview extends FunctionModelTarget {
  readonly connectionId: string;
  readonly scopeDigest: string;
}

export const reasoningLevels = ["default", "none", "minimal", "low", "medium", "high", "xhigh", "max"] as const;
export type ReasoningEffort = typeof reasoningLevels[number];
export interface ProfileReasoningScope {
  readonly family: "model-only" | "sequential" | "function-tools" | "routing";
  readonly profileId: string;
  readonly revision: string;
}
export interface ProfileReasoningOperations {
  read(scope: ProfileReasoningScope, signal: AbortSignal): Promise<ReasoningEffort | null>;
  save(scope: ProfileReasoningScope, expected: ReasoningEffort | null, effort: ReasoningEffort | null, signal: AbortSignal): Promise<ReasoningEffort | null>;
}

export interface WindowsPowerShellSelection {
  readonly state: "not_selected" | "selected" | "disabled" | "stale" | "unavailable";
  readonly computerSelectionId: string;
  readonly selectionRevision: number;
  readonly reviewToken: string | null;
  readonly executable: string | null;
  readonly executableRevision: string | null;
}

export interface WindowsPowerShellOperations {
  inspect(signal?: AbortSignal): Promise<WindowsPowerShellSelection | null>;
  reviewProfile(profile: WindowsShellProfile, signal?: AbortSignal): Promise<{
    required: boolean; selection: WindowsPowerShellSelection | null;
  }>;
  save(input: {
    choice: "powershell" | "disabled";
    reviewToken: string;
    expectedRevision: number;
    profile?: WindowsShellProfile;
    signal?: AbortSignal;
  }): Promise<WindowsPowerShellSelection>;
}

export interface WindowsShellProfile {
  readonly presetId: string;
  readonly presetRevision: string;
}

export interface OnboardingOperations {
  readonly windowsPowerShell?: WindowsPowerShellOperations;
  reviewFunctionModel?(input: FunctionModelTarget & { signal?: AbortSignal }): Promise<FunctionModelReview>;
  checkFunctionModel?(input: FunctionModelTarget & {
    readonly operationId: string;
    readonly expectedScopeDigest: string;
    readonly allowBillableCheck: true;
    readonly signal?: AbortSignal;
  }): Promise<{ readonly operationId: string; readonly state: NativeToolCompatibilityState }>;
  readonly profileReasoning?: ProfileReasoningOperations;
  readonly runtimeSetup?: RuntimeSetupOperations;
  listNativeToolOptions?(options?: { signal?: AbortSignal; cursor?: string | null; selections?: readonly NativeToolSelection[] }): Promise<NativeToolOptionsPage>;
  checkNativeToolCompatibility?(input: Omit<NativeToolOption, "compatibility" | "checkScopeDigest" | "catalogProviderId" | "evidence"> & {
    readonly operationId: string;
    readonly expectedScopeDigest: string;
    readonly allowBillableCheck: true;
    readonly signal?: AbortSignal;
  }): Promise<{ readonly operationId: string; readonly state: NativeToolCompatibilityState }>;
  inspectOnboarding(options?: { signal?: AbortSignal }): Promise<OnboardingSnapshot>;
  prepareProvider(input: {
    readonly providerKey: string;
    readonly settings: Readonly<Record<string, JsonValue>>;
    readonly secretValues: Readonly<Record<string, string>>;
    readonly signal?: AbortSignal;
  }): Promise<OnboardingProviderPreparationResult>;
  applyChatOnlyOnboarding(input: {
    readonly providerKey: string;
    readonly modelId: string;
    readonly signal?: AbortSignal;
  }): Promise<ChatOnlyApplyResult>;
  applyOnboarding(input: {
    readonly inference: OnboardingRoleInput;
    readonly embedding: OnboardingRoleInput;
    readonly signal?: AbortSignal;
  }): Promise<OnboardingApplyResult>;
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
  listSequentialCompositionPresets(options?: {
    signal?: AbortSignal;
  }): Promise<SequentialCompositionPresetList>;
  createSequentialCompositionPreset(
    input: SequentialCompositionPresetCreateInput,
  ): Promise<SequentialCompositionPreset>;
  setDefaultSequentialCompositionPreset(input: {
    presetId: string;
    expectedRevision: string;
    signal?: AbortSignal;
  }): Promise<void>;
  replaceSequentialCompositionPreset(
    input: SequentialCompositionPresetCreateInput & {
      presetId: string;
      expectedRevision: string;
    },
  ): Promise<SequentialCompositionPreset>;
  deleteSequentialCompositionPreset(input: {
    presetId: string;
    expectedRevision: string;
    signal?: AbortSignal;
  }): Promise<void>;
  clearDefaultSequentialCompositionPreset(input: {
    expectedPresetId: string | null;
    expectedPresetRevision: string | null;
    signal?: AbortSignal;
  }): Promise<void>;
  listSequentialCompositionOptions(input: {
    agentProviderId: string;
    exactModel?: { readonly modelProviderId: string; readonly modelId: string };
    memoryCandidate?: {
      readonly memoryRecallProviderId: string;
      readonly memoryObserveProviderId: string;
      readonly memoryScopeId: string;
    };
    signal?: AbortSignal;
  }): Promise<SequentialCompositionOptions>;
  listEmbeddingTargetPresets(options?: {
    signal?: AbortSignal;
  }): Promise<EmbeddingTargetPresetList>;
  createEmbeddingTargetPreset(
    input: EmbeddingTargetPresetCreateInput,
  ): Promise<EmbeddingTargetPreset>;
  setDefaultEmbeddingTargetPreset(input: {
    presetId: string;
    expectedRevision: string;
    signal?: AbortSignal;
  }): Promise<void>;
  replaceEmbeddingTargetPreset(
    input: EmbeddingTargetPresetCreateInput & {
      presetId: string;
      expectedRevision: string;
    },
  ): Promise<EmbeddingTargetPreset>;
  deleteEmbeddingTargetPreset(input: {
    presetId: string;
    expectedRevision: string;
    signal?: AbortSignal;
  }): Promise<void>;
  clearDefaultEmbeddingTargetPreset(input: {
    expectedPresetId: string | null;
    expectedPresetRevision: string | null;
    signal?: AbortSignal;
  }): Promise<void>;
}

export interface OnboardingRoleInput {
  readonly providerKey: string;
  readonly modelId: string;
  readonly settings: Readonly<Record<string, JsonValue>>;
  readonly secretValues: Readonly<Record<string, string>>;
}

export interface ChatOnlyApplyResult {
  readonly state: "profile_configured";
  readonly inferencePresetId: string;
}

export interface OnboardingApplyResult {
  readonly state: "configured";
  readonly completedSteps: readonly string[];
  readonly inferencePresetId: string;
  readonly embeddingPresetId: string;
  readonly restartRequired: boolean;
}

export interface OnboardingProviderPreparationResult {
  readonly state: "prepared";
  readonly providerKey: string;
  readonly completedSteps: readonly string[];
  readonly restartRequired: boolean;
}
