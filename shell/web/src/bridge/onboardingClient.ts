import type {
  CompositionPreset,
  CompositionPresetList,
  ConnectionOnboardingInput,
  OnboardingOperations,
  OnboardingPluginStatus,
  OnboardingProviderStatus,
  OnboardingSnapshot,
  PresetCreateInput,
} from "../contracts/onboarding";
import type { TrustedRouteClient } from "./trustedRouteClient";

const MAX_RESPONSE_BYTES = 65_536;

export function createOnboardingOperations(
  client: TrustedRouteClient,
): OnboardingOperations {
  return Object.freeze({
    async inspectOnboarding(options: { signal?: AbortSignal } = {}) {
      return parseOnboarding(
        await client.get("/api/v1/onboarding", {
          signal: options.signal,
          maxResponseBytes: MAX_RESPONSE_BYTES,
        }),
      );
    },
    async onboardConnection(input: ConnectionOnboardingInput) {
      const response = record(
        await client.post("/api/v1/connections/onboard", {
          signal: input.signal,
          headers: { "Idempotency-Key": crypto.randomUUID() },
          body: {
            connection_type_id: input.connectionTypeId,
            display_name: input.displayName,
            settings: input.settings,
            secret_values: input.secretValues,
            explicit_secret_refs: {},
            set_default: true,
          },
          maxResponseBytes: MAX_RESPONSE_BYTES,
        }),
      );
      if (string(response.result_state) !== "completed" || response.connection === null) {
        throw new TypeError("Connection onboarding response is incomplete.");
      }
    },
    async listCompositionPresets(options: { signal?: AbortSignal } = {}) {
      return parsePresetList(
        await client.get("/api/v1/agent-run-composition-presets?limit=100", {
          signal: options.signal,
          maxResponseBytes: MAX_RESPONSE_BYTES,
        }),
      );
    },
    async createCompositionPreset(input: PresetCreateInput) {
      const response = record(
        await client.post("/api/v1/agent-run-composition-presets", {
          signal: input.signal,
          body: {
            display_name: input.displayName,
            agent_provider_id: input.agentProviderId,
            agent_provider_plugin_id: input.agentProviderPluginId,
            model_provider_id: input.modelProviderId,
            model_provider_plugin_id: input.modelProviderPluginId,
            model_id: input.modelId,
          },
          maxResponseBytes: MAX_RESPONSE_BYTES,
        }),
      );
      return parsePreset(response.preset);
    },
    async setDefaultCompositionPreset(input: {
      presetId: string;
      expectedRevision: string;
      signal?: AbortSignal;
    }) {
      const response = record(
        await client.put("/api/v1/agent-run-composition-presets/default", {
          signal: input.signal,
          body: {
            preset_id: input.presetId,
            expected_revision: input.expectedRevision,
          },
          maxResponseBytes: MAX_RESPONSE_BYTES,
        }),
      );
      if (response.default === null) {
        throw new TypeError("Composition preset default response is incomplete.");
      }
    },
    async replaceCompositionPreset(input: PresetCreateInput & { presetId: string; expectedRevision: string }) {
      const response = record(await client.put(`/api/v1/agent-run-composition-presets/${encodeURIComponent(input.presetId)}`, {
        signal: input.signal,
        body: {
          expected_revision: input.expectedRevision,
          display_name: input.displayName,
          agent_provider_id: input.agentProviderId,
          agent_provider_plugin_id: input.agentProviderPluginId,
          model_provider_id: input.modelProviderId,
          model_provider_plugin_id: input.modelProviderPluginId,
          model_id: input.modelId,
        },
        maxResponseBytes: MAX_RESPONSE_BYTES,
      }));
      return parsePreset(response.preset);
    },
    async deleteCompositionPreset(input: { presetId: string; expectedRevision: string; signal?: AbortSignal }) {
      await client.delete(`/api/v1/agent-run-composition-presets/${encodeURIComponent(input.presetId)}`, {
        signal: input.signal,
        body: { expected_revision: input.expectedRevision },
        maxResponseBytes: MAX_RESPONSE_BYTES,
      });
    },
    async clearDefaultCompositionPreset(input: { expectedPresetId: string | null; expectedPresetRevision: string | null; signal?: AbortSignal }) {
      await client.delete("/api/v1/agent-run-composition-presets/default", {
        signal: input.signal,
        body: {
          expected_preset_id: input.expectedPresetId,
          expected_preset_revision: input.expectedPresetRevision,
        },
        maxResponseBytes: MAX_RESPONSE_BYTES,
      });
    },
  });
}

function parseOnboarding(value: unknown): OnboardingSnapshot {
  const source = record(value);
  if (number(source.schema_version) !== 1 || string(source.contribution_id) !== "ai.branespace.shell.onboarding") {
    throw new TypeError("Onboarding response version is unsupported.");
  }
  const state = string(source.state);
  if (state !== "needs_setup" && state !== "configured") {
    throw new TypeError("Onboarding response state is invalid.");
  }
  return {
    state,
    hasDefaultPreset: boolean(source.has_default_preset),
    restartRequired: boolean(source.restart_required),
    agentPluginId: string(source.agent_plugin_id),
    agentProviderId: string(source.agent_provider_id),
    ollamaCliAvailable: boolean(source.ollama_cli_available),
    ollamaDownloadUrl: url(source.ollama_download_url),
    foundations: array(source.foundations).map(parsePlugin),
    providers: array(source.providers).map(parseProvider),
  };
}

function parsePlugin(value: unknown): OnboardingPluginStatus {
  const source = record(value);
  return {
    pluginId: string(source.plugin_id),
    label: string(source.label),
    required: boolean(source.required),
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
    connectionTypeId: string(source.connection_type_id),
    requiredSecretNames: array(source.required_secret_names).map(string),
    suggestedModelIds: array(source.suggested_model_ids).map(string),
    connectionConfigured: boolean(source.connection_configured),
    defaultConnectionAvailable: boolean(source.default_connection_available),
  };
}

function parsePresetList(value: unknown): CompositionPresetList {
  const source = record(value);
  const defaultRecord = source.default === null ? null : record(source.default);
  return {
    defaultPresetId: defaultRecord === null ? null : string(defaultRecord.preset_id),
    presets: array(source.presets).map(parsePreset),
  };
}

function parsePreset(value: unknown): CompositionPreset {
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
    revision: string(source.revision),
    availability,
    availabilityReason: nullableString(source.availability_reason),
  };
}

function record(value: unknown): Record<string, unknown> {
  if (typeof value !== "object" || value === null || Array.isArray(value)) throw new TypeError("Local response is invalid.");
  return value as Record<string, unknown>;
}
function array(value: unknown): unknown[] { if (!Array.isArray(value)) throw new TypeError("Local response list is invalid."); return value; }
function string(value: unknown): string { if (typeof value !== "string" || !value || value !== value.trim() || value.includes("\0")) throw new TypeError("Local response string is invalid."); return value; }
function nullableString(value: unknown): string | null { return value === null ? null : string(value); }
function boolean(value: unknown): boolean { if (typeof value !== "boolean") throw new TypeError("Local response boolean is invalid."); return value; }
function nullableBoolean(value: unknown): boolean | null { return value === null ? null : boolean(value); }
function number(value: unknown): number { if (typeof value !== "number" || !Number.isSafeInteger(value)) throw new TypeError("Local response number is invalid."); return value; }
function url(value: unknown): string { const candidate = string(value); if (!candidate.startsWith("https://")) throw new TypeError("Local response URL is invalid."); return candidate; }
