import { chooseProfileOption, profileButton, profileStep } from "../profiles/configuration/profileTestControls";

import { render } from "solid-js/web";

import { afterEach, beforeEach, vi } from "vitest";

import type { AgenticHostOperations } from "../../../contracts/agents/agentic";

import type { ManagedRuntimeReconciler, PluginLifecycleOperations } from "../../../contracts/plugins/pluginLifecycle";

import type { DomainRecordAuthority, DomainRecordAuthorityOperations } from "../../../contracts/records/domainRecordAuthorities";

import type { PluginSettingsList, PluginSettingsOperations, PluginSettingsSnapshot } from "../../../contracts/plugins/pluginSettings";

import type { OnboardingOperations } from "../../../contracts/onboarding/onboarding";

import { SystemSurface } from "./SystemSurface";

const PLUGIN_ID = "ai.branespace.example";

const DIGEST = `sha256:${"a".repeat(64)}`;

const COMPUTER_SELECTION_ID = `sha256:${"b".repeat(64)}`;

const FULL_RESTART_RECOVERY_MESSAGE =
  "Branespace restarted and restored the workspace. The earlier plugin command outcome was not verified. Review the current plugin state before making another change.";

const SEQUENTIAL_AGENT_PROVIDER_ID =
  "ai.branespace.core.agentic_engine.agent_run.sequential_trusted_host";

const activeDisposers: Array<() => void> = [];

let fetchMock: ReturnType<typeof vi.fn<typeof fetch>>;

function renderSystem(
  pluginSettings: PluginSettingsOperations | undefined,
  pluginLifecycle: PluginLifecycleOperations | undefined = undefined,
  compositionPresets: OnboardingOperations | undefined = undefined,
  agenticHost: AgenticHostOperations | undefined = undefined,
  domainRecordAuthorities: DomainRecordAuthorityOperations | undefined = undefined,
  onRunProfilesChanged: (() => void) | undefined = undefined,
  reconcileManagedRuntime: ManagedRuntimeReconciler | undefined = undefined,
) {
  const host = document.createElement("div");
  document.body.append(host);
  const disposeSolid = render(
    () => (
      <SystemSurface
        agenticHost={agenticHost}
        compositionPresets={compositionPresets}
        domainRecordAuthorities={domainRecordAuthorities}
        pluginLifecycle={pluginLifecycle}
        reconcileManagedRuntime={reconcileManagedRuntime}
        pluginSettings={pluginSettings}
        onRunProfilesChanged={onRunProfilesChanged}
      />
    ),
    host,
  );
  const dispose = () => {
    disposeSolid();
    host.remove();
  };
  activeDisposers.push(dispose);
  return { host: document.body, dispose };
}

function authorityOperations(
  overrides: Partial<DomainRecordAuthorityOperations>,
): DomainRecordAuthorityOperations {
  return {
    listDomainRecordAuthorities: vi.fn().mockResolvedValue({ authorities: [] }),
    inspectDomainRecordAuthority: vi.fn(),
    selectExternalDomainRecordAuthority: vi.fn(),
    selectLocalDomainRecordAuthority: vi.fn(),
    ...overrides,
  };
}

function blockedAuthority(blockerCode: string): DomainRecordAuthority {
  return {
    pluginId: PLUGIN_ID,
    pluginVersion: "1.0.0",
    manifestDigest: DIGEST,
    settingsRevision: "revision-1",
    selectedModeId: "local",
    recordTypeIds: ["ai.branespace.example.record.v1"],
    disclosureCodes: [
      "remote_canonical_ownership",
      "user_owned_remote_egress",
      "remote_record_mutation",
      "no_synchronization",
      "dataset_switch",
    ],
    modes: [
      {
        modeId: "local",
        kind: "core_local",
        selected: true,
        ready: true,
        blockerCodes: [],
      },
      {
        modeId: "remote",
        kind: "external_provider",
        selected: false,
        ready: false,
        blockerCodes: [blockerCode],
      },
    ],
  };
}

function readProjection(
  path: string,
  options: { restartPending?: boolean; updatePending?: boolean } = {},
): unknown {
  const lifecyclePresent =
    options.restartPending === true || options.updatePending === true;
  const sourceVersion = options.updatePending ? "1.1.0" : "1.0.0";
  if (path === "/api/v1/status") {
    return {
      healthy: true,
      checks: [{ name: "database", state: "pass", detail: "ready" }],
    };
  }
  if (path === "/api/v1/plugins") {
    return {
      app_home: "/not-rendered",
      source_roots: ["/not-rendered"],
      source_discovered_count: 1,
      source_error_count: 0,
      source_conflict_count: 0,
      source_errors: [],
      source_conflicts: [],
      lifecycle_record_count: lifecyclePresent ? 1 : 0,
      lifecycle_error: null,
      activation_error: null,
      entries: [
        {
          plugin_id: PLUGIN_ID,
          name: "Example plugin",
          version: sourceVersion,
          source_discovered: true,
          manifest_path: "/not-rendered/plugin.json",
          source_version: sourceVersion,
          source_manifest_digest: DIGEST,
          installed: lifecyclePresent,
          lifecycle_version: lifecyclePresent ? "1.0.0" : null,
          lifecycle_state: lifecyclePresent ? "enabled" : null,
          enabled: lifecyclePresent,
          activated: lifecyclePresent,
          runtime_loaded: false,
        },
      ],
    };
  }
  if (path === "/api/v1/plugins/preflight") {
    return {
      app_home: "/not-rendered",
      source_roots: ["/not-rendered"],
      source_discovered_count: 1,
      source_error_count: 0,
      source_conflict_count: 0,
      source_errors: [],
      source_conflicts: [],
      lifecycle_record_count: lifecyclePresent ? 1 : 0,
      lifecycle_error: null,
      eligible_count: lifecyclePresent ? 1 : 0,
      blocked_count: 0,
      skipped_count: 0,
      entries: lifecyclePresent
        ? [
            {
              plugin_id: PLUGIN_ID,
              name: "Example plugin",
              lifecycle_state: "enabled",
              lifecycle_version: "1.0.0",
              preflight_state: "eligible",
              manifest_version: sourceVersion,
              manifest_path: "/not-rendered/plugin.json",
              blockers: [],
            },
          ]
        : [],
    };
  }
  if (path === "/api/v1/plugins/runtime") {
    return {
      runtime_generation_id: "10000000-0000-4000-8000-000000000001",
      source_roots: ["/not-rendered"],
      source_error_count: 0,
      source_conflict_count: 0,
      loaded_plugin_count: 4,
      skipped_not_activated_count: 1,
      skipped_no_runtime_entrypoint_count: 0,
      failed_import_count: 0,
      failed_entrypoint_count: 0,
      failed_provider_validation_count: 0,
      active_provider_count: 5,
      provider_handler_count: 5,
      provider_contract_sidecar_count: 0,
      provider_contract_sidecar_omitted_count: 0,
      app_lifecycle_hook_count: 0,
      started: true,
      activated_plugin_count: 4,
      activated_plugin_omitted_count: 0,
      lifecycle_error: null,
      activation_error: null,
      app_lifecycle_ready_delivery: {
        signal_name: "app.lifecycle.ready",
        delivered_count: 0,
        skipped_count: 0,
        failed_count: 0,
        hook_results: [],
      },
      active_providers: [
        {
          provider_id: COMPACTION_SELECTION.compactionProviderId,
          provider_plugin_id: COMPACTION_SELECTION.compactionProviderPluginId,
          capability_name: "context.compact",
          risk_class: "high",
          handler_registered: true,
        },
        {
          provider_id: "ai.branespace.core.agentic_engine.agent_run",
          provider_plugin_id: "ai.branespace.core.agentic_engine",
          capability_name: "agent.run",
          risk_class: "high",
          handler_registered: true,
        },
        {
          provider_id: SEQUENTIAL_AGENT_PROVIDER_ID,
          provider_plugin_id: "ai.branespace.core.agentic_engine",
          capability_name: "agent.run",
          risk_class: "high",
          handler_registered: true,
        },
        {
          provider_id: "ai.example.provider.model.default",
          provider_plugin_id: "ai.example.provider.model",
          capability_name: "model.infer",
          risk_class: "high",
          handler_registered: true,
        },
        {
          provider_id: "ai.branespace.enterprise.embedding",
          provider_plugin_id: "ai.branespace.enterprise.provider",
          capability_name: "model.embed",
          risk_class: "high",
          handler_registered: true,
        },
      ],
      provider_contract_sidecars: [],
      plugin_results: [
        {
          plugin_id: COMPACTION_SELECTION.compactionProviderPluginId,
          state: "loaded",
          detail: "Runtime loaded.",
          provider_ids: [COMPACTION_SELECTION.compactionProviderId],
          provider_handler_ids: [COMPACTION_SELECTION.compactionProviderId],
        },
        {
          plugin_id: PLUGIN_ID,
          state: "skipped_not_activated",
          detail: "Plugin is not activated.",
          provider_ids: [],
          provider_handler_ids: [],
        },
        {
          plugin_id: "ai.branespace.core.agentic_engine",
          state: "loaded",
          detail: "Runtime loaded.",
          provider_ids: [
            "ai.branespace.core.agentic_engine.agent_run",
            SEQUENTIAL_AGENT_PROVIDER_ID,
          ],
          provider_handler_ids: [
            "ai.branespace.core.agentic_engine.agent_run",
            SEQUENTIAL_AGENT_PROVIDER_ID,
          ],
        },
        {
          plugin_id: "ai.example.provider.model",
          state: "loaded",
          detail: "Runtime loaded.",
          provider_ids: ["ai.example.provider.model.default"],
          provider_handler_ids: ["ai.example.provider.model.default"],
        },
        {
          plugin_id: "ai.branespace.enterprise.provider",
          state: "loaded",
          detail: "Runtime loaded.",
          provider_ids: ["ai.branespace.enterprise.embedding"],
          provider_handler_ids: ["ai.branespace.enterprise.embedding"],
        },
      ],
      activated_plugins: [
        {
          plugin_id: COMPACTION_SELECTION.compactionProviderPluginId,
          manifest_digest: DIGEST,
          runtime_artifact_revision: COMPUTER_SELECTION_ID,
        },
        {
          plugin_id: "ai.branespace.core.agentic_engine",
          manifest_digest: DIGEST,
          runtime_artifact_revision: COMPUTER_SELECTION_ID,
        },
        {
          plugin_id: "ai.example.provider.model",
          manifest_digest: DIGEST,
          runtime_artifact_revision: COMPUTER_SELECTION_ID,
        },
        {
          plugin_id: "ai.branespace.enterprise.provider",
          manifest_digest: DIGEST,
          runtime_artifact_revision: COMPUTER_SELECTION_ID,
        },
      ],
      app_lifecycle_hooks: [],
    };
  }
  if (path === "/api/v1/activated-plugin-contracts") {
    return {
      activated_plugin_count: 1,
      settings_schema_count: 1,
      lifecycle_error: null,
      activation_error: null,
      settings_schemas: [
        {
          plugin_id: PLUGIN_ID,
          schema: {
            type: "object",
            properties: { mode: { type: "string" } },
            additionalProperties: false,
          },
        },
      ],
      connection_type_count: 0,
      connection_types: [],
    };
  }
  if (path === "/api/v1/plugin-contracts") {
    return {
      capability_contract_catalog_structurally_valid: true,
      capability_contract_all_references_resolved: true,
      capability_contract_packages: [
        {
          source_root: "/not-rendered",
          manifest_path: "/not-rendered/contract.json",
          declared_steward_plugin_id: PLUGIN_ID,
          contract_id: "agent.run.model-only.v1",
          capability_name: "agent.run",
          contract_digest: DIGEST,
          profile_id: "model-only.v1",
          media_type: "application/json",
          semantic_profile_digest: DIGEST,
          request_schema_id: "agent.run.request.v1",
          request_schema_language: "json-schema",
          request_schema_digest: DIGEST,
          response_schema_id: "agent.run.response.v1",
          response_schema_language: "json-schema",
          response_schema_digest: DIGEST,
        },
      ],
    };
  }
  throw new Error(`Unexpected Core projection request: ${path}`);
}

function settingsList(snapshot: PluginSettingsSnapshot): PluginSettingsList {
  return { limit: 100, returnedCount: 1, snapshots: [snapshot] };
}

function settingsSnapshot(
  revision: string,
  mode: string,
): PluginSettingsSnapshot {
  return {
    pluginId: PLUGIN_ID,
    pluginVersion: "1.0.0",
    manifestDigest: DIGEST,
    revision,
    settings: { mode },
    createdAt: "2026-08-19T00:00:00Z",
    updatedAt: "2026-08-19T00:00:00Z",
  };
}

const COMPACTION_SELECTION = {
  compactionProviderId: "ai.example.context.compaction.default",
  compactionProviderPluginId: "ai.example.context.compaction",
};

function sequentialCompositionPreset() {
  return {
    ...COMPACTION_SELECTION,
    family: "agent.run.composition_preset.sequential_trusted_host.v5" as const,
    executionProfile:
      "agent.run.sequential.conversation_tools_trusted_host.v4" as const,
    presetId: "preset_11111111111111111111111111111111",
    displayName: "Research workstation",
    agentProviderId: SEQUENTIAL_AGENT_PROVIDER_ID,
    agentProviderPluginId: "ai.branespace.core.agentic_engine",
    modelProviderId: "ai.example.provider.model.default",
    modelProviderPluginId: "ai.example.provider.model",
    modelId: "gpt-5.6",
    memoryMode: "disabled" as const,
    memoryPluginId: null,
    memoryRecallProviderId: null,
    memoryObserveProviderId: null,
    memoryScopeId: null,
    computerSelectionId: COMPUTER_SELECTION_ID,
    imageGenerationProviderId: null,
    imageGenerationProviderPluginId: null,
    imageGenerationModelId: null,
    webSearchProviderId: null,
    webSearchProviderPluginId: null,
    webSearchModelId: null,
    revision: "rev_11111111111111111111111111111111",
    availability: "available" as const,
    availabilityReason: null,
  };
}

function nativeToolSequentialCompositionPreset() {
  return {
    ...sequentialCompositionPreset(),
    displayName: "Native tools workstation",
    imageGenerationProviderId: "ai.example.provider.model.image",
    imageGenerationProviderPluginId: "ai.example.provider.model",
    imageGenerationModelId: "gpt-image-1",
    webSearchProviderId: "ai.example.provider.model.web_search",
    webSearchProviderPluginId: "ai.example.provider.model",
    webSearchModelId: "gpt-5.6",
  };
}

function legacyV4SequentialCompositionPreset() {
  const { computerSelectionId: _computerSelectionId, ...current } =
    nativeToolSequentialCompositionPreset();
  return {
    ...current,
    family: "agent.run.composition_preset.sequential_trusted_host.v4" as const,
    computerResourceReference: "00000000-0000-4000-8000-000000000099",
    availability: "unavailable" as const,
    availabilityReason: "Computer selection needs updating.",
  };
}

function sequentialCompositionOptions() {
  return {
    hostGenerationId: "00000000-0000-4000-8000-000000000001",
    agentProviderId: SEQUENTIAL_AGENT_PROVIDER_ID,
    modelOptions: [
      {
        modelProviderId: "ai.example.provider.model.default",
        modelId: "gpt-5.6",
        modelProviderClass: "remote_service",
        modelDataEgressClass: "external",
      },
    ],
    memoryDisabledAvailable: true,
    memoryBoundOptions: [],
    computerOptions: [
      {
        computerSelectionId: COMPUTER_SELECTION_ID,
        resourceReference: "00000000-0000-4000-8000-000000000002",
        descriptor: {
          display_label: "This Mac",
          platform_family: "macos",
          architecture: "arm64",
        },
      },
    ],
  };
}

function jsonResponse(value: unknown): Response {
  return new Response(JSON.stringify(value), {
    status: 200,
    headers: { "Content-Type": "application/json" },
  });
}

function clickButton(root: ParentNode, label: string): void {
  const item = [...root.querySelectorAll<HTMLElement>('[role="menuitem"]')]
    .find((candidate) => candidate.textContent?.trim() === label);
  if (item) {
    item.focus();
    item.dispatchEvent(new KeyboardEvent("keydown", { key: "Enter", bubbles: true }));
    return;
  }
  const button = buttonByLabel(root, label);
  if (["menu", "true"].includes(button.getAttribute("aria-haspopup") ?? "")) {
    button.dispatchEvent(new KeyboardEvent("keydown", { key: "ArrowDown", bubbles: true }));
  } else button.click();
}

function profileCategoryTabs(root: ParentNode): HTMLElement {
  const tabs = root.querySelector<HTMLElement>('[role="tablist"][aria-label="Profile category"]');
  if (!tabs) throw new Error("Missing profile category tabs");
  return tabs;
}

function selectProfileCategory(root: ParentNode, value: string): void {
  const labels: Record<string, string> = { run: "Run profiles", embedding: "Embedding profiles", memory: "Memory collections", contracts: "Capability contracts" };
  const tab = [...profileCategoryTabs(root).querySelectorAll<HTMLButtonElement>('[role="tab"]')].find(item => item.textContent === labels[value]);
  if (!tab) throw new Error(`Missing profile category: ${value}`);
  tab.click();
}

function buttonByLabel(root: ParentNode, label: string): HTMLButtonElement {
  const button = Array.from(root.querySelectorAll("button")).find(candidate =>
    candidate.textContent?.trim() === label || candidate.getAttribute("aria-label") === label);
  return button ?? profileButton(root, label);
}

function describedTooltip(
  element: Element | null | undefined,
): HTMLElement | null {
  const descriptionId = element?.getAttribute("aria-describedby");
  return descriptionId ? document.getElementById(descriptionId) : null;
}

function lifecycleOperations(
  overrides: Partial<PluginLifecycleOperations>,
): PluginLifecycleOperations {
  const rejected = vi.fn(() => Promise.reject(new Error("unexpected operation")));
  return {
    installPlugin: overrides.installPlugin ?? rejected,
    enablePlugin: overrides.enablePlugin ?? rejected,
    disablePlugin: overrides.disablePlugin ?? rejected,
    uninstallPlugin: overrides.uninstallPlugin ?? rejected,
    activatePlugin: overrides.activatePlugin ?? rejected,
  };
}

function onboardingOperations(
  overrides: Partial<OnboardingOperations>,
): OnboardingOperations {
  const unexpected = vi.fn(() => Promise.reject(new Error("unexpected operation")));
  return {
    inspectOnboarding: overrides.inspectOnboarding ?? unexpected,
    applyChatOnlyOnboarding: overrides.applyChatOnlyOnboarding ?? unexpected,
    prepareProvider: overrides.prepareProvider ?? unexpected,
    applyOnboarding: overrides.applyOnboarding ?? unexpected,
    onboardConnection: overrides.onboardConnection ?? unexpected,
    listCompositionPresets:
      overrides.listCompositionPresets ??
      vi.fn().mockResolvedValue({ defaultPresetId: null, presets: [] }),
    createCompositionPreset: overrides.createCompositionPreset ?? unexpected,
    setDefaultCompositionPreset:
      overrides.setDefaultCompositionPreset ?? unexpected,
    replaceCompositionPreset: overrides.replaceCompositionPreset ?? unexpected,
    deleteCompositionPreset: overrides.deleteCompositionPreset ?? unexpected,
    clearDefaultCompositionPreset:
      overrides.clearDefaultCompositionPreset ?? unexpected,
    listSequentialCompositionPresets:
      overrides.listSequentialCompositionPresets ??
      vi.fn().mockResolvedValue({ defaultPresetId: null, presets: [] }),
    createSequentialCompositionPreset:
      overrides.createSequentialCompositionPreset ?? unexpected,
    setDefaultSequentialCompositionPreset:
      overrides.setDefaultSequentialCompositionPreset ?? unexpected,
    replaceSequentialCompositionPreset:
      overrides.replaceSequentialCompositionPreset ?? unexpected,
    deleteSequentialCompositionPreset:
      overrides.deleteSequentialCompositionPreset ?? unexpected,
    clearDefaultSequentialCompositionPreset:
      overrides.clearDefaultSequentialCompositionPreset ?? unexpected,
    listSequentialCompositionOptions:
      overrides.listSequentialCompositionOptions ?? unexpected,
    listEmbeddingTargetPresets:
      overrides.listEmbeddingTargetPresets ?? unexpected,
    createEmbeddingTargetPreset:
      overrides.createEmbeddingTargetPreset ?? unexpected,
    setDefaultEmbeddingTargetPreset:
      overrides.setDefaultEmbeddingTargetPreset ?? unexpected,
    replaceEmbeddingTargetPreset:
      overrides.replaceEmbeddingTargetPreset ?? unexpected,
    deleteEmbeddingTargetPreset:
      overrides.deleteEmbeddingTargetPreset ?? unexpected,
    clearDefaultEmbeddingTargetPreset:
      overrides.clearDefaultEmbeddingTargetPreset ?? unexpected,
  };
}

function embeddingPresetList() {
  return {
    defaultPresetId: null,
    presets: [
      {
        presetId: "embed_preset_00000000000000000000000000000001",
        displayName: "Organization embeddings",
        embeddingProviderId: "ai.branespace.enterprise.embedding",
        embeddingProviderPluginId: "ai.branespace.enterprise.provider",
        embeddingModelId: "org-embed-v1",
        revision: "rev_00000000000000000000000000000001",
        availability: "available" as const,
        availabilityReason: null,
        resolvedVectorSpaceDigest: DIGEST,
      },
    ],
  };
}

function compositionPreset() {
  return {
    ...COMPACTION_SELECTION,
    presetId: "preset_00000000000000000000000000000001",
    displayName: "OpenAI research",
    agentProviderId: "ai.branespace.core.agentic_engine.agent_run",
    agentProviderPluginId: "ai.branespace.core.agentic_engine",
    modelProviderId: "ai.example.provider.model.default",
    modelProviderPluginId: "ai.example.provider.model",
    modelId: "gpt-5.5",
    revision: "rev_00000000000000000000000000000001",
    availability: "available" as const,
    availabilityReason: null,
  };
}

function setInputValue(
  input: HTMLInputElement | HTMLTextAreaElement,
  value: string,
): void {
  input.value = value;
  input.dispatchEvent(new Event("input", { bubbles: true }));
}

async function waitForElement<T extends Element>(
  root: ParentNode,
  selector: string,
): Promise<T> {
  let element: T | null = null;
  await waitFor(() => {
    element = root.querySelector<T>(selector);
    return element !== null;
  });
  if (element === null) {
    throw new Error(`Missing element: ${selector}`);
  }
  return element;
}

async function waitForRunProviderSelection(root: ParentNode): Promise<void> {
  await waitFor(
    () =>
      root.querySelector<HTMLElement>('[aria-label="Agent provider"]')
        ?.dataset.value === "ai.branespace.core.agentic_engine.agent_run" &&
      root.querySelector<HTMLElement>(
        '[aria-label="Inference provider"]',
      )?.dataset.value === "ai.example.provider.model.default",
  );
}

async function waitFor(assertion: () => boolean | undefined): Promise<void> {
  for (let attempt = 0; attempt < 50; attempt += 1) {
    if (assertion()) {
      return;
    }
    await new Promise((resolve) => window.setTimeout(resolve, 0));
  }
  throw new Error("Timed out waiting for System interaction state.");
}

function deferred<T>() {
  let resolve!: (value: T | PromiseLike<T>) => void;
  const promise = new Promise<T>((settle) => {
    resolve = settle;
  });
  return { promise, resolve };
}

function finishProfileWizard(host: HTMLElement) {
  profileStep(host, "Review");
  const menuId = profileButton(host, "Go to profile step").getAttribute("aria-controls");
  const menu = menuId ? document.getElementById(menuId) : null;
  const modelStep = [...menu?.querySelectorAll<HTMLElement>('[role="menuitem"]') ?? []]
    .find(item => item.getAttribute("aria-label") === "Agent & model");
  if (modelStep) {
    modelStep.dispatchEvent(new KeyboardEvent("keydown", { key: "Enter", bubbles: true }));
    const compaction = host.querySelector<HTMLElement>('[aria-label="Context compaction"]');
    if (!compaction) throw new Error("Compaction provider choice is missing");
    chooseProfileOption(compaction, COMPACTION_SELECTION.compactionProviderId);
  }
  profileStep(host, "Review").dispatchEvent(new KeyboardEvent("keydown", { key: "Enter", bubbles: true }));
  return buttonByLabel(host, "Finish");
}

export function setupSystemSurfaceFixtures(): void {
  beforeEach(() => {
    document.body.replaceChildren();
    vi.stubGlobal("requestAnimationFrame", (callback: FrameRequestCallback) => {
      callback(0);
      return 1;
    });
    vi.stubGlobal("cancelAnimationFrame", vi.fn());
    vi.stubGlobal("ResizeObserver", class {
      observe() {}
      unobserve() {}
      disconnect() {}
    });
    fetchMock = vi.fn<typeof fetch>(async (input) =>
      jsonResponse(readProjection(String(input))),
    );
    vi.stubGlobal("fetch", fetchMock);
  });

  afterEach(async () => {
    for (const dispose of activeDisposers.splice(0)) {
      dispose();
    }
    // Let dialog focus and aria-hidden callbacks finish in this test's document.
    await new Promise<void>(resolve => window.setTimeout(resolve, 0));
    vi.unstubAllGlobals();
    document.body.replaceChildren();
  });
}

export {
  activeDisposers,
  authorityOperations,
  blockedAuthority,
  buttonByLabel,
  clickButton,
  compositionPreset,
  COMPUTER_SELECTION_ID,
  COMPACTION_SELECTION,
  deferred,
  describedTooltip,
  DIGEST,
  embeddingPresetList,
  fetchMock,
  finishProfileWizard,
  FULL_RESTART_RECOVERY_MESSAGE,
  jsonResponse,
  legacyV4SequentialCompositionPreset,
  lifecycleOperations,
  nativeToolSequentialCompositionPreset,
  onboardingOperations,
  PLUGIN_ID,
  profileCategoryTabs,
  readProjection,
  renderSystem,
  selectProfileCategory,
  SEQUENTIAL_AGENT_PROVIDER_ID,
  sequentialCompositionOptions,
  sequentialCompositionPreset,
  setInputValue,
  settingsList,
  settingsSnapshot,
  waitFor,
  waitForElement,
  waitForRunProviderSelection,
};
