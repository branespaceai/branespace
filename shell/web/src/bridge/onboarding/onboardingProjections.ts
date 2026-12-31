/** Closed onboarding, readiness and saved-profile response projections. */

import type {
  CompositionPreset,
  CompositionPresetList,
  EmbeddingTargetPreset,
  EmbeddingTargetPresetList,
  OnboardingDefaultSelection,
  OnboardingPluginStatus,
  OnboardingProviderStatus,
  OnboardingReadinessBlocker,
  OnboardingSnapshot,
  SequentialCompositionComputerOption,
  SequentialCompositionOptions,
  SequentialCompositionMemoryMode,
  SequentialCompositionPreset,
  SequentialCompositionPresetList,
} from "../../contracts/onboarding/onboarding";
import type { JsonValue } from "../../contracts/plugins/pluginSettings";
import { splitModelAdvice } from "../models/modelAdvice";

const PRESET_ID = /^preset_[0-9a-f]{32}$/;
const REVISION = /^rev_[0-9a-f]{32}$/;
const COMPUTER_SELECTION_ID = /^sha256:[0-9a-f]{64}$/;
const SEQUENTIAL_PRESET_FAMILY_V1 =
  "agent.run.composition_preset.sequential_trusted_host.v1";
const SEQUENTIAL_PRESET_FAMILY_V2 =
  "agent.run.composition_preset.sequential_trusted_host.v2";
const SEQUENTIAL_PRESET_FAMILY_V3 =
  "agent.run.composition_preset.sequential_trusted_host.v3";
const SEQUENTIAL_PRESET_FAMILY_V4 =
  "agent.run.composition_preset.sequential_trusted_host.v4";
const SEQUENTIAL_PRESET_FAMILY_V5 =
  "agent.run.composition_preset.sequential_trusted_host.v5";
const SEQUENTIAL_PRESET_PROFILE_V1 = "agent.run.sequential.trusted_host.v1";
const SEQUENTIAL_PRESET_PROFILE_V2 =
  "agent.run.sequential.conversation_tools_trusted_host.v2";
const SEQUENTIAL_PRESET_PROFILE_V3 =
  "agent.run.sequential.conversation_tools_trusted_host.v3";
const SEQUENTIAL_PRESET_PROFILE_V4 =
  "agent.run.sequential.conversation_tools_trusted_host.v4";

export class SequentialPresetCompatibilityError extends TypeError {
  constructor() {
    super("Sequential composition preset family or execution profile is unsupported.");
    this.name = "SequentialPresetCompatibilityError";
  }
}

export class OnboardingCommandRejectedError extends Error {
  readonly failureCode: string;
  readonly completedSteps: readonly string[];
  readonly repairPluginIds: readonly string[];

  constructor(failureCode: string, completedSteps: readonly string[], repairPluginIds: readonly string[] = []) {
    super(onboardingFailureMessage(failureCode));
    this.name = "OnboardingCommandRejectedError";
    this.failureCode = failureCode;
    this.completedSteps = completedSteps;
    this.repairPluginIds = repairPluginIds;
  }
}

export function parseOnboarding(value: unknown): OnboardingSnapshot {
  const source = record(value);
  if (number(source.schema_version) !== 7 || string(source.contribution_id) !== "ai.branespace.shell.onboarding") {
    throw new TypeError("Onboarding response version is unsupported.");
  }
  const state = string(source.state);
  if (state !== "needs_setup" && state !== "configured") {
    throw new TypeError("Onboarding response state is invalid.");
  }
  // Older Core releases do not advertise this choice.
  const chatOnlyState = Object.hasOwn(source, "chat_only_state") ? source.chat_only_state : "unavailable";
  if (chatOnlyState !== "unavailable" && chatOnlyState !== "available" && chatOnlyState !== "profile_configured") {
    throw new TypeError("Onboarding chat-only state is invalid.");
  }
  const readinessState = string(source.readiness_state);
  if (
    readinessState !== "ready" &&
    readinessState !== "repair_required" &&
    readinessState !== "indeterminate"
  ) {
    throw new TypeError("Onboarding readiness state is invalid.");
  }
  const defaultInference = parseDefaultSelection(source.default_inference);
  if (chatOnlyState === "profile_configured" && (!defaultInference?.providerKey || !PRESET_ID.test(defaultInference.presetId) || source.has_default_preset !== true)) {
    throw new TypeError("The configured chat profile has no matching default.");
  }
  return {
    state,
    chatOnlyState,
    windowsSetupChoice: Object.hasOwn(source, "windows_setup_choice") && boolean(source.windows_setup_choice),
    ...(Object.hasOwn(source, "suggested_inference_provider_key")
      ? { suggestedInferenceProviderKey: nullableString(source.suggested_inference_provider_key) }
      : {}),
    ...(Object.hasOwn(source, "suggested_embedding_provider_key")
      ? { suggestedEmbeddingProviderKey: nullableString(source.suggested_embedding_provider_key) }
      : {}),
    hasDefaultPreset: boolean(source.has_default_preset),
    hasDefaultEmbeddingPreset: boolean(source.has_default_embedding_preset),
    defaultInference,
    defaultEmbedding: parseDefaultSelection(source.default_embedding),
    readinessState,
    readinessBlockers: array(source.readiness_blockers).map(parseReadinessBlocker),
    restartRequired: boolean(source.restart_required),
    agentPluginId: string(source.agent_plugin_id),
    agentProviderId: string(source.agent_provider_id),
    ollamaCliAvailable: boolean(source.ollama_cli_available),
    ollamaDownloadUrl: url(source.ollama_download_url),
    foundations: array(source.foundations).map(parsePlugin),
    providers: array(source.providers).map(parseProvider),
  };
}

export function parseChatOnlyApply(value: unknown) {
  rejectOnboardingFailure(value);
  const response = exactRecord(value, ["schema_version", "state", "inference_preset_id"], "Chat-only setup response is invalid.");
  if (number(response.schema_version) !== 1 || response.state !== "profile_configured") {
    throw new TypeError("Chat-only setup response is unsupported.");
  }
  return { state: "profile_configured" as const, inferencePresetId: patternedString(response.inference_preset_id, PRESET_ID) };
}

function parseReadinessBlocker(value: unknown): OnboardingReadinessBlocker {
  const source = exactRecord(
    value,
    ["plugin_id", "phase", "code"],
    "Onboarding readiness blocker is invalid.",
  );
  const phase = string(source.phase);
  if (
    phase !== "source" &&
    phase !== "lifecycle" &&
    phase !== "activation" &&
    phase !== "runtime"
  ) {
    throw new TypeError("Onboarding readiness blocker phase is invalid.");
  }
  const code = string(source.code);
  if (!/^[a-z][a-z0-9_]{0,63}$/.test(code)) {
    throw new TypeError("Onboarding readiness blocker code is invalid.");
  }
  return { pluginId: string(source.plugin_id), phase, code };
}

export function rejectOnboardingFailure(value: unknown): void {
  const source = record(value);
  if (source.state !== "rejected") return;
  const rejected = exactRecord(
    source,
    ["schema_version", "state", "failure_code", "completed_steps",
      ...(Object.hasOwn(source, "repair_plugin_ids") ? ["repair_plugin_ids"] : [])],
    "Onboarding rejection response is invalid.",
  );
  if (number(rejected.schema_version) !== 1) {
    throw new TypeError("Onboarding rejection response version is unsupported.");
  }
  const failureCode = string(rejected.failure_code);
  if (!/^[a-z][a-z0-9_]{0,63}$/.test(failureCode)) {
    throw new TypeError("Onboarding rejection code is invalid.");
  }
  const repairPluginIds = Object.hasOwn(rejected, "repair_plugin_ids")
    ? array(rejected.repair_plugin_ids).map(string) : [];
  if (repairPluginIds.length > 32 || new Set(repairPluginIds).size !== repairPluginIds.length ||
      repairPluginIds.some(id => !/^[a-z][a-z0-9_]*(?:\.[a-z][a-z0-9_]*)*$/.test(id) || id.length > 255)) {
    throw new TypeError("Onboarding repair targets are invalid.");
  }
  throw new OnboardingCommandRejectedError(
    failureCode,
    array(rejected.completed_steps).map(string),
    repairPluginIds,
  );
}

export function onboardingFailureMessage(failureCode: string, fallback?: string): string {
  if (failureCode === "chat_only_unavailable") return "Chat-only setup is unavailable on the current Windows account. Reopen setup to check the available choices.";
  if (failureCode === "chat_setup_unavailable") return "Core could not verify the chat setup prerequisites. Check the provider and its active plugins in Settings.";
  if (failureCode === "chat_profile_changed") return "The saved Basic Inference Profile changed. Review it in Settings → Profiles before choosing a default.";
  if (failureCode === "provider_preparation_required") return "Configure the selected inference provider connection before saving the chat profile.";
  if (failureCode === "provider_credentials_required") {
    return "Enter the required credentials for this provider. If you changed a saved connection, enter its credentials again.";
  }
  if (failureCode === "outcome_unknown") {
    return "Onboarding outcome is unknown. Check the saved setup before submitting another change.";
  }
  if (failureCode === "secret_backend_precondition_unavailable") {
    return "OS credential storage is unavailable. Ensure the native credential service or OS keyring is running and unlocked on the computer running Branespace.";
  }
  if (failureCode === "activation_manifest_invalid") {
    return "A required plugin has an invalid manifest and could not be activated. Update or repair the affected plugin before continuing setup.";
  }
  if (failureCode === "activation_runtime_artifact_drift") {
    return "A plugin's executable files changed under an already activated release version. Publish and activate a new plugin release, or restore the exact activated bytes; restarting or reauthorizing cannot repair this.";
  }
  if (failureCode === "runtime_expansion_unavailable") {
    return "Branespace could not publish the bounded onboarding runtime generation. Verify the exact activated plugin releases, then restart Branespace as an explicit recovery step.";
  }
  if (failureCode === "runtime_restart_required") {
    return "An activated plugin is not loaded in this Core session. Review the affected plugin and load its activated release, then check setup again. Your saved configuration is preserved.";
  }
  if (failureCode === "plugin_release_review_required") {
    return "A different plugin release is available locally. Review and apply the replacement in Plugins, then check setup again. Setup has not changed your saved configuration.";
  }
  if (failureCode === "plugin_agent_activity") {
    return "An agent is still working. Wait for all agents to finish, then continue setup. No setup changes were applied.";
  }
  if (failureCode === "plugin_activity_unavailable") {
    return "Branespace could not confirm whether an agent is still working. Check its operational status, then try setup again. No setup changes were applied.";
  }
  if (failureCode === "plugin_source_unavailable") {
    return "A required plugin source is unavailable. Review the affected plugin and restore its source before continuing setup.";
  }
  if (failureCode === "runtime_composition_unavailable") {
    return "Core could not assemble the default Agent profile. Some settings may already be saved. Check that the selected providers are running and their models are available. Review any plugin warnings before saving again.";
  }
  if (failureCode === "managed_sequential_preset_unavailable") {
    return "The default Agent profile was customized or could not be updated automatically. Review or update it in Settings → Profiles.";
  }
  if (failureCode === "plugin_activation_failed") {
    return "A required plugin could not be activated. Review the affected plugin in Settings → Plugins before continuing setup.";
  }
  if (failureCode === "host_platform_unsupported") {
    return "Local computer execution is not supported on this host platform.";
  }
  if (failureCode === "onboarding_storage_unavailable") {
    return "Onboarding configuration storage is unavailable. Check Core storage status before trying again.";
  }
  return fallback ?? "Core rejected onboarding. Review the current plugin source, lifecycle, and provider configuration before trying again.";
}

function parseDefaultSelection(
  value: unknown,
): OnboardingDefaultSelection | null {
  if (value === null) return null;
  const source = exactRecord(
    value,
    [
      "preset_id",
      "provider_key",
      "provider_id",
      "provider_plugin_id",
      "model_id",
    ],
    "Onboarding default selection is invalid.",
  );
  return {
    presetId: string(source.preset_id),
    providerKey: nullableString(source.provider_key),
    providerId: string(source.provider_id),
    providerPluginId: string(source.provider_plugin_id),
    modelId: string(source.model_id),
  };
}

function parsePlugin(value: unknown): OnboardingPluginStatus {
  const source = record(value);
  const readinessRequirement = string(source.readiness_requirement);
  if (readinessRequirement !== "source" && readinessRequirement !== "activation" && readinessRequirement !== "runtime") {
    throw new TypeError("Onboarding plugin readiness requirement is invalid.");
  }
  return {
    pluginId: string(source.plugin_id),
    label: string(source.label),
    required: boolean(source.required),
    readinessRequirement,
    sourceDiscovered: boolean(source.source_discovered),
    installed: nullableBoolean(source.installed),
    enabled: nullableBoolean(source.enabled),
    activated: boolean(source.activated),
    runtimeLoaded: boolean(source.runtime_loaded),
  };
}

function parseProvider(value: unknown): OnboardingProviderStatus {
  const source = record(value);
  const base = parsePlugin(value);
  const kind = string(source.kind);
  const supportState = string(source.support_state);
  if ((kind !== "cloud" && kind !== "local") || (supportState !== "supported" && supportState !== "contract_only")) {
    throw new TypeError("Onboarding provider classification is invalid.");
  }
  return {
    ...base,
    providerKey: string(source.provider_key),
    kind,
    supportState,
    modelProviderId: nullableString(source.model_provider_id),
    embeddingProviderId: nullableString(source.embedding_provider_id),
    connectionTypeId: string(source.connection_type_id),
    requiredSecretNames: array(source.required_secret_names).map(string),
    connectionSettingsSchema: jsonRecord(source.connection_settings_schema),
    connectionSecretRequirements: Object.fromEntries(Object.entries(record(source.connection_secret_requirements)).map(([name, value]) => {
      const requirement = record(value);
      return [name, { displayName: string(requirement.display_name), required: boolean(requirement.required) }];
    })),
    suggestedModelIds: array(source.suggested_model_ids).map(string),
    suggestedEmbeddingModelIds: array(source.suggested_embedding_model_ids).map(string),
    suggestedBaseUrl: nullableString(source.suggested_base_url),
    connectionConfigured: boolean(source.connection_configured),
    defaultConnectionAvailable: boolean(source.default_connection_available),
  };
}

export function parsePresetList(value: unknown): CompositionPresetList {
  const source = record(value);
  const defaultRecord = source.default === null ? null : record(source.default);
  return {
    defaultPresetId: defaultRecord === null ? null : string(defaultRecord.preset_id),
    presets: array(source.presets).map(parsePreset),
  };
}

export function parsePreset(value: unknown): CompositionPreset {
  const source = record(value);
  const availability = string(source.availability);
  if (availability !== "available" && availability !== "unavailable" && availability !== "indeterminate") {
    throw new TypeError("Composition preset availability is invalid.");
  }
  return {
    presetId: string(source.preset_id),
    displayName: string(source.display_name),
    agentProviderId: string(source.agent_provider_id),
    agentProviderPluginId: string(source.agent_provider_plugin_id),
    modelProviderId: string(source.model_provider_id),
    modelProviderPluginId: string(source.model_provider_plugin_id),
    modelId: string(source.model_id),
    compactionProviderId: nullableString(source.compaction_provider_id),
    supportsImageInput: source.supports_image_input === undefined ? undefined : boolean(source.supports_image_input),
    compactionProviderPluginId: nullableString(source.compaction_provider_plugin_id),
    revision: string(source.revision),
    availability,
    availabilityReason: nullableString(source.availability_reason),
  };
}

export function parseSequentialPresetList(
  value: unknown,
): SequentialCompositionPresetList & {
  readonly defaultPresetRevision: string | null;
} {
  const source = exactRecord(
    value,
    [
      "family",
      "execution_profile",
      "limit",
      "returned_count",
      "next_after_preset_id",
      "default",
      "presets",
    ],
    "Sequential composition preset catalog is invalid.",
  );
  if (
    string(source.family) !== SEQUENTIAL_PRESET_FAMILY_V1 ||
    string(source.execution_profile) !== SEQUENTIAL_PRESET_PROFILE_V1 ||
    number(source.limit) !== 100 ||
    source.next_after_preset_id !== null
  ) {
    throw new TypeError(
      "Sequential composition preset catalog is invalid or truncated.",
    );
  }
  const presets = array(source.presets).map(parseSequentialPreset);
  if (number(source.returned_count) !== presets.length) {
    throw new TypeError("Sequential composition preset count is inconsistent.");
  }
  if (source.default === null) {
    return { defaultPresetId: null, defaultPresetRevision: null, presets };
  }
  const defaultRecord = exactRecord(
    source.default,
    ["preset_id", "preset_revision", "set_at"],
    "Sequential composition preset default is invalid.",
  );
  const defaultPresetId = patternedString(defaultRecord.preset_id, PRESET_ID);
  const defaultRevision = patternedString(defaultRecord.preset_revision, REVISION);
  string(defaultRecord.set_at);
  const defaultPreset = presets.find(
    (candidate) => candidate.presetId === defaultPresetId,
  );
  if (defaultPreset !== undefined && defaultPreset.revision !== defaultRevision) {
    throw new TypeError(
      "Sequential composition preset default correlation is invalid.",
    );
  }
  return { defaultPresetId, defaultPresetRevision: defaultRevision, presets };
}

export function parseSequentialPreset(value: unknown): SequentialCompositionPreset {
  const candidate = record(value);
  const family = string(candidate.family);
  const v2 = family === SEQUENTIAL_PRESET_FAMILY_V2;
  const v3 = family === SEQUENTIAL_PRESET_FAMILY_V3;
  const v4 = family === SEQUENTIAL_PRESET_FAMILY_V4;
  const v5 = family === SEQUENTIAL_PRESET_FAMILY_V5;
  const toolAware = v2 || v3 || v4 || v5;
  if (!toolAware && family !== SEQUENTIAL_PRESET_FAMILY_V1) {
    throw new SequentialPresetCompatibilityError();
  }
  const source = exactRecord(
    value,
    [
      "family",
      "execution_profile",
      "preset_id",
      "display_name",
      "agent_provider_id",
      "agent_provider_plugin_id",
      "model_provider_id",
      "model_provider_plugin_id",
      "model_id",
      "compaction_provider_id",
      "compaction_provider_plugin_id",
      "memory_mode",
      "memory_plugin_id",
      "memory_recall_provider_id",
      "memory_observe_provider_id",
      "memory_scope_id",
      ...(v5 ? ["computer_selection_id"] : ["computer_resource_reference"]),
      ...(toolAware
        ? [
            "image_generation_provider_id",
            "image_generation_provider_plugin_id",
            "image_generation_model_id",
            "web_search_provider_id",
            "web_search_provider_plugin_id",
            "web_search_model_id",
          ]
        : []),
      "revision",
      "status",
      "created_at",
      "updated_at",
      "deleted_at",
      "availability",
      "availability_reason",
      ...(v5 && "supports_image_input" in candidate ? ["supports_image_input"] : []),
    ],
    "Sequential composition preset is invalid.",
  );
  const availabilityValue = string(source.availability);
  const memoryModeValue = string(source.memory_mode);
  if (
    availabilityValue !== "available" &&
    availabilityValue !== "unavailable" &&
    availabilityValue !== "indeterminate"
  ) {
    throw new TypeError("Sequential composition preset availability is invalid.");
  }
  const availability: "available" | "unavailable" | "indeterminate" =
    availabilityValue;
  if (memoryModeValue !== "disabled" && memoryModeValue !== "bound") {
    throw new TypeError("Sequential composition preset Memory mode is invalid.");
  }
  const memoryMode: SequentialCompositionMemoryMode = memoryModeValue;
  const memoryPluginId = nullableString(source.memory_plugin_id);
  const memoryRecallProviderId = nullableString(source.memory_recall_provider_id);
  const memoryObserveProviderId = nullableString(source.memory_observe_provider_id);
  const memoryScopeId = nullableString(source.memory_scope_id);
  const memoryValues = [
    memoryPluginId,
    memoryRecallProviderId,
    memoryObserveProviderId,
    memoryScopeId,
  ];
  if (
    (memoryMode === "disabled" && memoryValues.some((item) => item !== null)) ||
    (memoryMode === "bound" && memoryValues.some((item) => item === null))
  ) {
    throw new TypeError("Sequential composition preset Memory binding is invalid.");
  }
  const executionProfile = string(source.execution_profile);
  if (
    source.status !== "active" ||
    source.deleted_at !== null
  ) {
    throw new TypeError("Sequential composition preset lifecycle is invalid.");
  }
  string(source.created_at);
  string(source.updated_at);
  const common = {
    presetId: patternedString(source.preset_id, PRESET_ID),
    displayName: string(source.display_name),
    agentProviderId: string(source.agent_provider_id),
    agentProviderPluginId: string(source.agent_provider_plugin_id),
    modelProviderId: string(source.model_provider_id),
    modelProviderPluginId: string(source.model_provider_plugin_id),
    modelId: string(source.model_id),
    supportsImageInput: source.supports_image_input === undefined ? undefined : boolean(source.supports_image_input),
    compactionProviderId: nullableString(source.compaction_provider_id),
    compactionProviderPluginId: nullableString(source.compaction_provider_plugin_id),
    memoryMode,
    memoryPluginId,
    memoryRecallProviderId,
    memoryObserveProviderId,
    memoryScopeId,
    revision: patternedString(source.revision, REVISION),
    availability,
    availabilityReason: nullableString(source.availability_reason),
  };
  if (!toolAware) {
    if (executionProfile !== SEQUENTIAL_PRESET_PROFILE_V1) {
      throw new SequentialPresetCompatibilityError();
    }
    return {
      ...common,
      computerResourceReference: string(source.computer_resource_reference),
      family: SEQUENTIAL_PRESET_FAMILY_V1,
      executionProfile: SEQUENTIAL_PRESET_PROFILE_V1,
      imageGenerationProviderId: null,
      imageGenerationProviderPluginId: null,
      imageGenerationModelId: null,
      webSearchProviderId: null,
      webSearchProviderPluginId: null,
      webSearchModelId: null,
    };
  }
  if (
    (v2 &&
      executionProfile !== SEQUENTIAL_PRESET_PROFILE_V2 &&
      executionProfile !== SEQUENTIAL_PRESET_PROFILE_V3) ||
    ((v3 || v4 || v5) && executionProfile !== SEQUENTIAL_PRESET_PROFILE_V4)
  ) {
    throw new SequentialPresetCompatibilityError();
  }
  const imageGeneration = parseNullableProviderTriple(source, "image_generation");
  const webSearch = parseNullableProviderTriple(source, "web_search");
  const tools = {
    imageGenerationProviderId: imageGeneration.providerId,
    imageGenerationProviderPluginId: imageGeneration.providerPluginId,
    imageGenerationModelId: imageGeneration.modelId,
    webSearchProviderId: webSearch.providerId,
    webSearchProviderPluginId: webSearch.providerPluginId,
    webSearchModelId: webSearch.modelId,
  };
  if (v5) {
    return {
      ...common,
      ...tools,
      family: SEQUENTIAL_PRESET_FAMILY_V5,
      executionProfile: SEQUENTIAL_PRESET_PROFILE_V4,
      computerSelectionId: patternedString(
        source.computer_selection_id,
        COMPUTER_SELECTION_ID,
      ),
    };
  }
  const legacy = {
    ...common,
    computerResourceReference: string(source.computer_resource_reference),
  };
  if (v4) {
    return {
      ...legacy,
      ...tools,
      family: SEQUENTIAL_PRESET_FAMILY_V4,
      executionProfile: SEQUENTIAL_PRESET_PROFILE_V4,
    };
  }
  if (v3) {
    return {
      ...legacy,
      ...tools,
      family: SEQUENTIAL_PRESET_FAMILY_V3,
      executionProfile: SEQUENTIAL_PRESET_PROFILE_V4,
    };
  }
  return {
    ...legacy,
    ...tools,
    family: SEQUENTIAL_PRESET_FAMILY_V2,
    executionProfile:
      executionProfile === SEQUENTIAL_PRESET_PROFILE_V2
        ? SEQUENTIAL_PRESET_PROFILE_V2
        : SEQUENTIAL_PRESET_PROFILE_V3,
  };
}

function parseNullableProviderTriple(
  source: Record<string, unknown>,
  prefix: "image_generation" | "web_search",
): {
  readonly providerId: string | null;
  readonly providerPluginId: string | null;
  readonly modelId: string | null;
} {
  const providerId = nullableString(source[`${prefix}_provider_id`]);
  const providerPluginId = nullableString(
    source[`${prefix}_provider_plugin_id`],
  );
  const modelId = nullableString(source[`${prefix}_model_id`]);
  const values = [providerId, providerPluginId, modelId];
  if (
    values.some((item) => item === null) &&
    values.some((item) => item !== null)
  ) {
    throw new TypeError("Sequential composition provider binding is incomplete.");
  }
  return { providerId, providerPluginId, modelId };
}

export function parseSequentialCompositionOptions(
  value: unknown,
  requestedAgentProviderId: string,
): SequentialCompositionOptions {
  const source = exactRecord(
    value,
    [
      "schema_id",
      "schema_version",
      "execution_profile",
      "host_generation_id",
      "agent_provider_id",
      "model_options",
      "memory_disabled_available",
      "memory_bound_options",
      "computer_options",
    ],
    "Sequential composition options response is invalid.",
  );
  if (
    string(source.schema_id) !==
      "agent.run.sequential.composition_options.v2" ||
    number(source.schema_version) !== 2 ||
    string(source.execution_profile) !==
      "agent.run.sequential.trusted_host.v1" ||
    string(source.agent_provider_id) !== requestedAgentProviderId
  ) {
    throw new TypeError("Sequential composition options response is invalid.");
  }
  return {
    hostGenerationId: string(source.host_generation_id),
    agentProviderId: requestedAgentProviderId,
    modelOptions: array(source.model_options).map((value) => {
      const { option: row, ...advice } = splitModelAdvice(value);
      const option = exactRecord(
        row,
        [
          "model_provider_id",
          "model_id",
          "model_provider_class",
          "model_data_egress_class",
        ],
        "Sequential model option is invalid.",
      );
      if (advice.modelAdvice && (option.model_provider_class !== "local_runtime" ||
          option.model_data_egress_class !== "local_process")) {
        throw new TypeError("Model advice requires a local inference model.");
      }
      return {
        ...advice,
        modelProviderId: string(option.model_provider_id),
        modelId: string(option.model_id),
        modelProviderClass: string(option.model_provider_class),
        modelDataEgressClass: string(option.model_data_egress_class),
      };
    }),
    memoryDisabledAvailable: boolean(source.memory_disabled_available),
    memoryBoundOptions: array(source.memory_bound_options).map((value) => {
      const option = exactRecord(
        value,
        [
          "memory_recall_provider_id",
          "memory_observe_provider_id",
          "memory_plugin_id",
          "memory_scope_id",
        ],
        "Sequential Memory option is invalid.",
      );
      return {
        memoryRecallProviderId: string(option.memory_recall_provider_id),
        memoryObserveProviderId: string(option.memory_observe_provider_id),
        memoryPluginId: string(option.memory_plugin_id),
        memoryScopeId: string(option.memory_scope_id),
      };
    }),
    computerOptions: array(source.computer_options).map(
      (value): SequentialCompositionComputerOption => {
        const option = exactRecord(
          value,
          ["computer_selection_id", "resource_reference", "descriptor"],
          "Sequential computer option is invalid.",
        );
        return {
          computerSelectionId: patternedString(
            option.computer_selection_id,
            COMPUTER_SELECTION_ID,
          ),
          resourceReference: string(option.resource_reference),
          descriptor: jsonRecord(option.descriptor),
        };
      },
    ),
  };
}

export function parseEmbeddingPresetList(value: unknown): EmbeddingTargetPresetList {
  const source = record(value);
  const defaultRecord = source.default === null ? null : record(source.default);
  return {
    defaultPresetId: defaultRecord === null ? null : string(defaultRecord.preset_id),
    presets: array(source.presets).map(parseEmbeddingPreset),
  };
}

export function parseEmbeddingPreset(value: unknown): EmbeddingTargetPreset {
  const source = record(value);
  const availability = string(source.availability);
  if (availability !== "available" && availability !== "unavailable" && availability !== "indeterminate") {
    throw new TypeError("Embedding preset availability is invalid.");
  }
  return {
    presetId: string(source.preset_id),
    displayName: string(source.display_name),
    embeddingProviderId: string(source.embedding_provider_id),
    embeddingProviderPluginId: string(source.embedding_provider_plugin_id),
    embeddingModelId: string(source.embedding_model_id),
    revision: string(source.revision),
    availability,
    availabilityReason: nullableString(source.availability_reason),
    resolvedVectorSpaceDigest: nullableDigest(source.resolved_vector_space_digest),
  };
}

export function record(value: unknown): Record<string, unknown> {
  if (typeof value !== "object" || value === null || Array.isArray(value)) throw new TypeError("Local response is invalid.");
  return value as Record<string, unknown>;
}

export function exactRecord(
  value: unknown,
  keys: readonly string[],
  message: string,
): Record<string, unknown> {
  const source = record(value);
  const actual = Object.keys(source).sort();
  const expected = [...keys].sort();
  if (
    actual.length !== expected.length ||
    actual.some((key, index) => key !== expected[index])
  ) {
    throw new TypeError(message);
  }
  return source;
}
export function array(value: unknown): unknown[] { if (!Array.isArray(value)) throw new TypeError("Local response list is invalid."); return value; }
export function string(value: unknown): string { if (typeof value !== "string" || !value || value !== value.trim() || value.includes("\0")) throw new TypeError("Local response string is invalid."); return value; }
function patternedString(value: unknown, pattern: RegExp): string { const candidate = string(value); if (!pattern.test(candidate)) throw new TypeError("Local response identity is invalid."); return candidate; }
function nullableString(value: unknown): string | null { return value === null ? null : string(value); }
function nullableDigest(value: unknown): string | null { const candidate = nullableString(value); if (candidate !== null && !/^sha256:[0-9a-f]{64}$/.test(candidate)) throw new TypeError("Local response digest is invalid."); return candidate; }
export function boolean(value: unknown): boolean { if (typeof value !== "boolean") throw new TypeError("Local response boolean is invalid."); return value; }
function nullableBoolean(value: unknown): boolean | null { return value === null ? null : boolean(value); }
export function number(value: unknown): number { if (typeof value !== "number" || !Number.isSafeInteger(value)) throw new TypeError("Local response number is invalid."); return value; }
function url(value: unknown): string { const candidate = string(value); if (!candidate.startsWith("https://")) throw new TypeError("Local response URL is invalid."); return candidate; }
function jsonRecord(value: unknown): Record<string, JsonValue> {
  const source = record(value);
  return Object.fromEntries(
    Object.entries(source).map(([key, item]) => [key, jsonValue(item, 1)]),
  );
}
function jsonValue(value: unknown, depth: number): JsonValue {
  if (depth > 12) throw new TypeError("Local response JSON is too deeply nested.");
  if (value === null || typeof value === "string" || typeof value === "boolean") {
    return value;
  }
  if (typeof value === "number" && Number.isFinite(value)) return value;
  if (Array.isArray(value)) return value.map((item) => jsonValue(item, depth + 1));
  const source = record(value);
  return Object.fromEntries(
    Object.entries(source).map(([key, item]) => [key, jsonValue(item, depth + 1)]),
  );
}
