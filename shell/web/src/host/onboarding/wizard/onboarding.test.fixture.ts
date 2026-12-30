import { createComponent, createRoot, mergeProps, type ComponentProps } from "solid-js";
import { render } from "solid-js/web";
import { afterEach, beforeEach, onTestFinished, vi } from "vitest";
import { waitForDialogCleanup } from "../../../../test-support/dialogCleanup";

import type { AgenticHostOperations, AgenticViewOperations } from "../../../contracts/agents/agentic";
import type {
  OnboardingOperations,
  OnboardingSnapshot,
} from "../../../contracts/onboarding/onboarding";
import { createProviderSelection } from "../providers/providerSelection";
import { OnboardingWizard } from "./OnboardingWizard";
import type { PluginRegistryOperations } from "../../../contracts/plugins/pluginRegistry";

export const DIGEST = `sha256:${"a".repeat(64)}`;

export const PLUGIN_IDS = [
  "ai.branespace.core.models",
  "ai.branespace.core.agent_runtime",
  "ai.branespace.core.agentic_engine",
  "ai.branespace.provider.openai",
  "ai.branespace.provider.ollama",
] as const;

export const activeDisposers: Array<() => void> = [];

type WizardProps = ComponentProps<typeof OnboardingWizard>;

export function mountWizard(props: Pick<WizardProps, "operations"> & Partial<WizardProps>) {
  const container = document.createElement("div");
  document.body.append(container);
  const defaults = { agenticHost: undefined, registryOperations: registryOperations() };
  const dispose = render(() => createComponent(OnboardingWizard, mergeProps(defaults, props)), container);
  activeDisposers.push(() => {
    dispose();
    container.remove();
  });
  return document.body;
}

export function onboardingOperations(
  overrides: Partial<OnboardingOperations> = {
    inspectOnboarding: vi.fn().mockResolvedValue(onboardingSnapshot()),
  },
): OnboardingOperations {
  const unexpected = vi.fn(() => Promise.reject(new Error("unexpected operation")));
  return {
    inspectOnboarding: overrides.inspectOnboarding ?? unexpected,
    prepareProvider: overrides.prepareProvider ?? unexpected,
    applyOnboarding: overrides.applyOnboarding ?? unexpected,
    applyChatOnlyOnboarding: overrides.applyChatOnlyOnboarding ?? unexpected,
    onboardConnection: overrides.onboardConnection ?? vi.fn(),
    listCompositionPresets: overrides.listCompositionPresets ?? vi.fn().mockResolvedValue({
      defaultPresetId: null,
      presets: [],
    }),
    createCompositionPreset: overrides.createCompositionPreset ?? unexpected,
    setDefaultCompositionPreset:
      overrides.setDefaultCompositionPreset ?? unexpected,
    replaceCompositionPreset: unexpected,
    deleteCompositionPreset: unexpected,
    clearDefaultCompositionPreset: unexpected,
    listSequentialCompositionPresets: vi.fn().mockResolvedValue({
      defaultPresetId: null,
      presets: [],
    }),
    createSequentialCompositionPreset: unexpected,
    setDefaultSequentialCompositionPreset: unexpected,
    replaceSequentialCompositionPreset: unexpected,
    deleteSequentialCompositionPreset: unexpected,
    clearDefaultSequentialCompositionPreset: unexpected,
    listSequentialCompositionOptions: unexpected,
    listEmbeddingTargetPresets: overrides.listEmbeddingTargetPresets ?? vi.fn().mockResolvedValue({
      defaultPresetId: null,
      presets: [],
    }),
    createEmbeddingTargetPreset:
      overrides.createEmbeddingTargetPreset ?? unexpected,
    setDefaultEmbeddingTargetPreset:
      overrides.setDefaultEmbeddingTargetPreset ?? unexpected,
    replaceEmbeddingTargetPreset: unexpected,
    deleteEmbeddingTargetPreset: unexpected,
    clearDefaultEmbeddingTargetPreset: unexpected,
  };
}

export function registryOperations({
  displayName = "Official Branespace Registry",
  acquisitionUnavailableReason = "Browsing only.",
  timestamp = "2026-08-20T00:00:00.000Z",
} = {}): PluginRegistryOperations {
  const unexpected = vi.fn(() =>
    Promise.reject(new Error("unexpected registry operation")),
  );
  return {
    listPluginRegistries: vi.fn().mockResolvedValue({
      recommended: {
        kind: "official",
        displayName,
        baseUrl: "https://registry.branespace.ai",
        allowInsecureHttp: false,
      },
      acquisitionAvailable: false,
      acquisitionUnavailableReason,
      sources: [
        {
          sourceId: "registry_source_00000000000000000000000000000001",
          kind: "official",
          registryId: "ai.branespace.registry.official",
          displayName,
          baseUrl: "https://registry.branespace.ai",
          apiBaseUrl: "https://registry.branespace.ai/api/registry/v1",
          protocolVersion: "1.0",
          anonymousAccess: true,
          enabled: true,
          priority: 0,
          allowInsecureHttp: false,
          identityDigest: DIGEST,
          revision: "rev_00000000000000000000000000000001",
          status: "active",
          createdAt: timestamp,
          updatedAt: timestamp,
          deletedAt: null,
          acquisitionReady: false,
          acquisitionAvailable: false,
          acquisitionUnavailableReason,
          trustedKeys: [],
        },
      ],
    }),
    inspectPluginRegistry: unexpected,
    probePluginRegistry: unexpected,
    addPluginRegistry: unexpected,
    updatePluginRegistry: unexpected,
    deletePluginRegistry: unexpected,
    listPluginRegistryCatalog: unexpected,
  };
}

export const onboardingPlugin = (
  pluginId: string,
  label: string,
  readinessRequirement: "source" | "runtime" = "runtime",
) => ({
  pluginId,
  label,
  required: true,
  readinessRequirement,
  sourceDiscovered: true,
  installed: true,
  enabled: true,
  activated: true,
  runtimeLoaded: true,
});

export function onboardingSnapshot(
  options: {
    openAiDefaultConnectionAvailable?: boolean;
    ollamaDefaultConnectionAvailable?: boolean;
  } = {},
): OnboardingSnapshot {
  return {
    state: "needs_setup",
    chatOnlyState: "unavailable",
    suggestedInferenceProviderKey: "openai",
    suggestedEmbeddingProviderKey: "ollama",
    hasDefaultPreset: false,
    hasDefaultEmbeddingPreset: false,
    defaultInference: null,
    defaultEmbedding: null,
    readinessState: "indeterminate",
    readinessBlockers: [],
    restartRequired: false,
    agentPluginId: "ai.branespace.core.agentic_engine",
    agentProviderId: "ai.branespace.core.agentic_engine.agent_run",
    ollamaCliAvailable: true,
    ollamaDownloadUrl: "https://ollama.com/download",
    foundations: [
      onboardingPlugin("ai.branespace.core.models", "Core model contracts", "source"),
      onboardingPlugin(
        "ai.branespace.core.agent_runtime",
        "Core agent runtime contracts",
        "source",
      ),
      onboardingPlugin("ai.branespace.core.agentic_engine", "Agentic engine"),
    ],
    providers: [
      {
        ...onboardingPlugin("ai.branespace.provider.openai", "OpenAI"),
        providerKey: "openai",
        kind: "cloud",
        supportState: "supported",
        modelProviderId: "ai.branespace.provider.openai.default",
        embeddingProviderId: "ai.branespace.provider.openai.embedding",
        connectionTypeId: "ai.branespace.provider.openai.connection.account",
        requiredSecretNames: ["api_key"],
        connectionSettingsSchema: { type: "object", properties: { organization_id: { type: "string", title: "Organization ID" } } },
        connectionSecretRequirements: { api_key: { displayName: "API key", required: true } },
        suggestedModelIds: ["gpt-5.6", "gpt-5.5"],
        suggestedEmbeddingModelIds: ["text-embedding-3-small"],
        suggestedBaseUrl: null,
        connectionConfigured:
          options.openAiDefaultConnectionAvailable !== false,
        defaultConnectionAvailable:
          options.openAiDefaultConnectionAvailable !== false,
      },
      {
        ...onboardingPlugin("ai.branespace.provider.ollama", "Ollama"),
        providerKey: "ollama",
        kind: "local",
        supportState: "supported",
        modelProviderId: "ai.branespace.provider.ollama.local",
        embeddingProviderId: "ai.branespace.provider.ollama.embedding",
        connectionTypeId: "ai.branespace.provider.ollama.connection.runtime",
        requiredSecretNames: [],
        connectionSettingsSchema: { type: "object", properties: { base_url: { type: "string", title: "Ollama base URL", default: "http://127.0.0.1:11434" } } },
        connectionSecretRequirements: {},
        suggestedModelIds: [],
        suggestedEmbeddingModelIds: ["pplx-embed-context-v1-4B"],
        suggestedBaseUrl: "http://127.0.0.1:11434",
        connectionConfigured:
          options.ollamaDefaultConnectionAvailable !== false,
        defaultConnectionAvailable:
          options.ollamaDefaultConnectionAvailable !== false,
      },
    ],
  };
}

/** Core's readback after saving the suggested OpenAI and Ollama defaults. */
export function appliedOnboardingSnapshot(
  base = onboardingSnapshot(), inferencePresetId = "preset", embeddingPresetId = "embedding",
): OnboardingSnapshot {
  const inference = base.providers.find(item => item.providerKey === "openai")!;
  const embedding = base.providers.find(item => item.providerKey === "ollama")!;
  return {
    ...base, state: "configured", readinessState: "ready", hasDefaultPreset: true, hasDefaultEmbeddingPreset: true,
    defaultInference: {
      presetId: inferencePresetId, providerKey: inference.providerKey, providerId: inference.modelProviderId!,
      providerPluginId: inference.pluginId, modelId: inference.suggestedModelIds[0]!,
    },
    defaultEmbedding: {
      presetId: embeddingPresetId, providerKey: embedding.providerKey, providerId: embedding.embeddingProviderId!,
      providerPluginId: embedding.pluginId, modelId: embedding.suggestedEmbeddingModelIds[0]!,
    },
  };
}

export function labeledValue(root: ParentNode, label: string): string {
  return labeledControl(root, label).value;
}

export function labeledControl(
  root: ParentNode,
  label: string,
): HTMLInputElement | HTMLSelectElement {
  const wrapper = Array.from(root.querySelectorAll("label")).find((candidate) =>
    candidate.textContent?.includes(label),
  );
  const control = wrapper?.querySelector<HTMLInputElement | HTMLSelectElement>(
    "input, select",
  ) ?? (wrapper?.htmlFor ? document.getElementById(wrapper.htmlFor) as HTMLInputElement | null : null);
  if (control === null || control === undefined) {
    throw new Error(`Missing control: ${label}`);
  }
  return control;
}

export function agenticHost(
  overrides: Partial<AgenticViewOperations>,
): AgenticHostOperations {
  const unavailable = vi.fn(() => Promise.reject(new Error("unexpected operation")));
  const view = {
    importLocalArtifact: unavailable,
    listModelOnlyCompositionPresets: unavailable,
    inspectModelOnlyRunAuthority: unavailable,
    grantModelOnlyRunAuthority: unavailable,
    revokeModelOnlyRunAuthority: unavailable,
    listModelOptions:
      overrides.listModelOptions ??
      vi.fn(async (providerId) => ({
        state: "ready" as const,
        reason: null,
        requestedProviderId: providerId,
        providerId,
        providerPluginId: "ai.branespace.provider.openai",
        capabilityName: "model.infer",
        providerClass: "cloud_api",
        dataEgressClass: "external_provider",
        connectionTypeId: "ai.branespace.provider.openai.connection.account",
        providerArtifactDigest: `sha256:${"e".repeat(64)}`,
        options: [{ modelId: "gpt-5.6", availability: "available" }],
      })),
    listProviderAccountModels:
      overrides.listProviderAccountModels ?? unavailable,
    listEmbeddingModelOptions:
      overrides.listEmbeddingModelOptions ??
      vi.fn(async () => ({
        state: "unavailable" as const,
        reason: "not configured",
        requestedProviderId: "ai.branespace.provider.ollama.embedding",
        providerId: null,
        providerPluginId: null,
        capabilityName: null,
        providerClass: null,
        dataEgressClass: null,
        connectionTypeId: null,
        providerArtifactDigest: null,
        options: [],
      })),
    submitModelOnlyRun: unavailable,
    listDurableModelOnlyRuns: unavailable,
    ...overrides,
  } as AgenticViewOperations;
  return {
    sessionWorkspace: {
      readAgentSessionCreationReceipt: async () => null,
      waitForAgentSessionCorpusRevision: vi.fn(),
      listAgentSessions: vi.fn(),
      createAgentSession: vi.fn(),
      renameAgentSession: vi.fn(),
      archiveAgentSession: vi.fn(),
      restoreAgentSession: vi.fn(),
      deleteAgentSessionPermanently: vi.fn(),
    },
    bindAgenticView: () => view,
  };
}

export function pluginProjection(path: string): unknown {
  if (path === "/api/v1/plugins") {
    return {
      app_home: "/not-rendered",
      source_roots: ["/not-rendered"],
      source_discovered_count: PLUGIN_IDS.length,
      source_error_count: 0,
      source_conflict_count: 0,
      source_errors: [],
      source_conflicts: [],
      lifecycle_record_count: PLUGIN_IDS.length,
      lifecycle_error: null,
      activation_error: null,
      entries: PLUGIN_IDS.map((pluginId) => ({
        plugin_id: pluginId,
        name: pluginId,
        version: "1.0.0",
        source_discovered: true,
        manifest_path: "/not-rendered/plugin.json",
        source_version: "1.0.0",
        source_manifest_digest: DIGEST,
        installed: true,
        lifecycle_version: "1.0.0",
        lifecycle_state: "enabled",
        enabled: true,
        activated: true,
        runtime_loaded: true,
      })),
    };
  }
  if (path === "/api/v1/plugins/preflight") {
    return {
      entries: PLUGIN_IDS.map((pluginId) => ({
        plugin_id: pluginId,
        name: pluginId,
        lifecycle_state: "enabled",
        lifecycle_version: "1.0.0",
        preflight_state: "ready",
        manifest_version: "1.0.0",
        manifest_path: "/not-rendered/plugin.json",
        blockers: [],
      })),
    };
  }
  if (path === "/api/v1/plugins/runtime") {
    return {
      runtime_generation_id: "10000000-0000-4000-8000-000000000001",
      started: true,
      activated_plugin_count: PLUGIN_IDS.length,
      activated_plugin_omitted_count: 0,
      plugin_results: PLUGIN_IDS.map((pluginId) => ({
        plugin_id: pluginId,
        state: "loaded",
        detail: "Plugin runtime loaded.",
        provider_ids: [],
        provider_handler_ids: [],
      })),
      activated_plugins: PLUGIN_IDS.map((pluginId) => ({
        plugin_id: pluginId,
        manifest_digest: DIGEST,
        runtime_artifact_revision: null,
      })),
    };
  }
  throw new Error(`Unexpected Core projection request: ${path}`);
}

export function setLabeledInput(root: ParentNode, label: string, value: string): void {
  const input = labeledControl(root, label);
  input.value = value;
  input.dispatchEvent(new Event("input", { bubbles: true }));
}

export function advanceWizard(root: ParentNode, count = 3): void {
  const labels = ["Next: Inference", "Next: Embeddings", "Next: Review"];
  for (const label of labels.slice(0, count)) buttonByLabel(root, label).click();
}

export function buttonByLabel(root: ParentNode, label: string): HTMLButtonElement {
  const button = Array.from(root.querySelectorAll("button")).find(
    (candidate) =>
      candidate.textContent?.trim() === label ||
      candidate.getAttribute("aria-label") === label,
  );
  if (button === undefined) throw new Error(`Missing button: ${label}`);
  return button;
}

export function radioByValue(
  root: ParentNode,
  name: string,
  value: string,
): HTMLInputElement {
  const radio = root.querySelector<HTMLInputElement>(
    `input[type="radio"][name="${name}"][value="${value}"]`,
  );
  if (radio === null) throw new Error(`Missing radio: ${name}=${value}`);
  return radio;
}

export function jsonResponse(value: unknown): Response {
  return new Response(JSON.stringify(value), {
    status: 200,
    headers: { "Content-Type": "application/json" },
  });
}

export function deferred<T>(): {
  readonly promise: Promise<T>;
  readonly resolve: (value: T | PromiseLike<T>) => void;
  readonly reject: (reason?: unknown) => void;
} {
  let resolve!: (value: T | PromiseLike<T>) => void;
  let reject!: (reason?: unknown) => void;
  const promise = new Promise<T>((settle, fail) => {
    resolve = settle;
    reject = fail;
  });
  return { promise, resolve, reject };
}

export async function waitFor(assertion: () => boolean | undefined): Promise<void> {
  for (let attempt = 0; attempt < 75; attempt += 1) {
    if (assertion()) return;
    await new Promise((resolve) => window.setTimeout(resolve, 0));
  }
  throw new Error("Timed out waiting for onboarding interaction state.");
}

export function chooseLocalInference(host: ParentNode, modelId = "llama3.2") {
  host.querySelector<HTMLInputElement>('input[name="inference-providers"][value="ollama"]')!.click();
  const local = host.querySelector('[aria-label="Ollama inference options"]')!;
  buttonByLabel(local, "Enter model ID manually").click();
  setLabeledInput(local, "Inference model ID", modelId);
}

export function selectInferenceOnly(root: ParentNode, value: string): void {
  const choices = Array.from(root.querySelectorAll<HTMLInputElement>('input[name="inference-providers"]'));
  for (const choice of choices) if (choice.checked && choice.value !== value) choice.click();
  const target = choices.find((choice) => choice.value === value);
  if (!target) throw new Error(`Missing inference checkbox: ${value}`);
  if (!target.checked) target.click();
}

export function selectEmbeddingOnly(root: ParentNode, value: string): void {
  const choices = Array.from(root.querySelectorAll<HTMLInputElement>('input[name="embedding-providers"]'));
  for (const choice of choices) if (choice.checked && choice.value !== value) choice.click();
  const target = choices.find((choice) => choice.value === value);
  if (!target) throw new Error(`Missing embedding checkbox: ${value}`);
  if (!target.checked) target.click();
}

export function useOnboardingWizardTestSetup() {
  beforeEach(() => {
    vi.stubGlobal("ResizeObserver", class { observe() {} unobserve() {} disconnect() {} });
    document.body.replaceChildren();
    vi.stubGlobal(
      "fetch",
      vi.fn<typeof fetch>(async (input) =>
        jsonResponse(pluginProjection(String(input))),
      ),
    );
  });

  afterEach(async () => {
    vi.useRealTimers();
    for (const dispose of activeDisposers.splice(0)) dispose();
    await waitForDialogCleanup();
    vi.unstubAllGlobals();
    document.body.replaceChildren();
  });
}

export const permissionReviewAction = () => document.querySelector<HTMLButtonElement>(".permission-review__footer .ui-async-button");

export function inferenceSelection(value: OnboardingSnapshot) {
  return createRoot(dispose => {
    onTestFinished(dispose);
    const selection = createProviderSelection(() => value, "inference");
    selection.hydrate(value);
    return selection;
  });
}

export function runtimeStatus(state: import("../../../contracts/onboarding/runtimeSetup").RuntimeSetupStatus["state"]): import("../../../contracts/onboarding/runtimeSetup").RuntimeSetupStatus {
  return {
    schema_version: 1, operation_id: state === "idle" ? null : "11111111-1111-4111-8111-111111111111",
    state, plan_digest: state === "idle" ? null : `sha256:${"a".repeat(64)}`, interrupted_previous: false, progress: null,
    plan: state === "idle" ? null : {
      platform: "macos", architecture: "arm64", host_label: "Fixture Mac", runtime_state: "missing", runtime_version: "",
      runtime_path: "", install_path: "/fixture/Applications/Ollama.app", asset_name: "Ollama-darwin.zip",
      asset_url: "https://github.com/ollama/ollama/releases/download/v1.2.3/Ollama-darwin.zip", asset_sha256: `sha256:${"b".repeat(64)}`,
      release_version: "v1.2.3", inference_model: "qwen3:0.6b", embedding_model: "qwen3-embedding:0.6b", native_approval_required: false,
      inference_ready: false, embedding_ready: false, asset_bytes: 1024, inference_bytes: 2000, embedding_bytes: -1, free_disk_bytes: 999999999,
    },
  };
}
