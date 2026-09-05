import {
  For,
  Show,
  createEffect,
  createMemo,
  createSignal,
  onCleanup,
  onMount,
  type JSX,
} from "solid-js";

import { ApiClientError } from "../bridge/apiClient";
import {
  fetchActivatedSettingsCatalog,
  fetchContractProfiles,
  fetchPluginInventory,
} from "../bridge/pluginSystemClient";
import type {
  ContractProfileCatalog,
  PluginInventory,
} from "../contracts/pluginSystem";
import type {
  ActivatedSettingsCatalog,
} from "../contracts/pluginSystem";
import type {
  JsonValue,
  PluginSettingsList,
  PluginSettingsOperations,
  PluginSettingsSnapshot,
} from "../contracts/pluginSettings";
import type {
  PluginLifecycleOperation,
  PluginLifecycleOperations,
} from "../contracts/pluginLifecycle";
import type {
  OnboardingOperations,
} from "../contracts/onboarding";
import type { AgenticHostOperations } from "../contracts/agentic";
import type { PluginLifecycleProjection } from "../contracts/pluginSystem";
import type { PluginRegistryOperations } from "../contracts/pluginRegistry";
import type { ConnectionOperations } from "../contracts/connections";
import type { BrowserBindingOperations } from "../bridge/browserBindingClient";
import type { DomainRecordAuthorityOperations } from "../contracts/domainRecordAuthorities";
import type {
  RelevanceAuthorizationFocus,
  RelevanceAuthorizationOperations,
} from "../contracts/relevanceAuthorizations";
import { RegistryManager } from "./RegistryManager";
import { SystemBrowsersPanel } from "./SystemBrowsersPanel";
import { SystemConnectionsPanel } from "./SystemConnectionsPanel";
import { SystemDomainRecordAuthoritiesPanel } from "./SystemDomainRecordAuthoritiesPanel";
import { SystemHealthPanel } from "./SystemHealthPanel";
import { SystemOverviewPanel } from "./SystemOverviewPanel";
import { SystemPluginSettingsPanel } from "./SystemPluginSettingsPanel";
import { SystemRelevancePermissionsPanel } from "./SystemRelevancePermissionsPanel";
import {
  SystemPluginsPanel,
  lifecycleOperationLabel,
} from "./SystemPluginsPanel";
import { SystemProfilesPanel } from "./SystemProfilesPanel";
import { UiTooltip } from "./UiPrimitives";

export type SystemSection =
  | "overview"
  | "health"
  | "registries"
  | "plugins"
  | "connections"
  | "browsers"
  | "data-authority"
  | "permissions"
  | "settings"
  | "profiles";

export interface SystemSectionRequest {
  readonly id: number;
  readonly section: SystemSection;
}

export interface SystemInventoryState {
  readonly inventory: PluginInventory | undefined;
  readonly error: string | undefined;
  readonly loading: boolean;
}

const SYSTEM_SECTIONS: readonly {
  id: SystemSection;
  label: string;
}[] = [
  { id: "overview", label: "Overview" },
  { id: "health", label: "Health" },
  { id: "registries", label: "Registries" },
  { id: "plugins", label: "Plugins" },
  { id: "connections", label: "Connections" },
  { id: "browsers", label: "Browsers" },
  { id: "data-authority", label: "Data Authority" },
  { id: "permissions", label: "Permissions" },
  { id: "profiles", label: "Profiles" },
  { id: "settings", label: "Settings" },
];
const QUERY_DEADLINE_MS = 8_000;
const MAX_DRAFT_BYTES = 65_536;

interface SystemSurfaceProps {
  pluginLifecycle: PluginLifecycleOperations | undefined;
  pluginSettings: PluginSettingsOperations | undefined;
  compositionPresets?: OnboardingOperations;
  agenticHost?: AgenticHostOperations;
  pluginRegistries?: PluginRegistryOperations;
  connections?: ConnectionOperations;
  browserBindings?: Partial<BrowserBindingOperations>;
  domainRecordAuthorities?: DomainRecordAuthorityOperations;
  relevanceAuthorizations?: RelevanceAuthorizationOperations;
  relevanceAuthorizationFocus?: RelevanceAuthorizationFocus;
  sectionRequest?: SystemSectionRequest;
  coreConfigurationRevision?: number;
  onClose?: () => void;
  onInventoryStateChange?: (state: SystemInventoryState) => void;
  onRunProfilesChanged?: () => void;
  onRelevanceAuthorizationChanged?: () => void;
}

export function SystemSurface(props: SystemSurfaceProps) {
  const [section, setSection] = createSignal<SystemSection>("overview");
  const [inventory, setInventory] = createSignal<PluginInventory>();
  const [inventoryError, setInventoryError] = createSignal<string>();
  const [settingsCatalog, setSettingsCatalog] =
    createSignal<ActivatedSettingsCatalog>();
  const [settingsCatalogError, setSettingsCatalogError] = createSignal<string>();
  const [profiles, setProfiles] = createSignal<ContractProfileCatalog>();
  const [profilesError, setProfilesError] = createSignal<string>();
  const [systemLoading, setSystemLoading] = createSignal(false);
  const [settingsList, setSettingsList] = createSignal<PluginSettingsList>();
  const [settingsError, setSettingsError] = createSignal<string>();
  const [settingsLoading, setSettingsLoading] = createSignal(false);
  const [saving, setSaving] = createSignal(false);
  const [saveStatus, setSaveStatus] = createSignal<string>();
  const [lifecycleBusyPluginId, setLifecycleBusyPluginId] =
    createSignal<string>();
  const [lifecycleError, setLifecycleError] = createSignal<string>();
  const [lifecycleStatus, setLifecycleStatus] = createSignal<string>();
  const [lifecycleFeedbackPluginId, setLifecycleFeedbackPluginId] =
    createSignal<string>();
  const [activationConfirmation, setActivationConfirmation] =
    createSignal<string>();
  const [selectedPluginId, setSelectedPluginId] = createSignal<string>();
  const [drafts, setDrafts] = createSignal<Record<string, string>>({});
  let systemSequence = 0;
  let settingsSequence = 0;
  let queryController: AbortController | undefined;
  let settingsController: AbortController | undefined;
  let saveController: AbortController | undefined;
  let lifecycleController: AbortController | undefined;
  let lifecycleSequence = 0;
  let previousSectionRequest = props.sectionRequest?.id ?? 0;
  let previousCoreConfigurationRevision =
    props.coreConfigurationRevision ?? 0;

  const settingsSnapshots = createMemo(
    () =>
      new Map(
        (settingsList()?.snapshots ?? []).map((snapshot) => [
          snapshot.pluginId,
          snapshot,
        ]),
      ),
  );
  const activatedSchemas = createMemo(() => settingsCatalog()?.schemas ?? []);
  const selectedSnapshot = createMemo(() => {
    const pluginId = selectedPluginId();
    return pluginId === undefined ? undefined : settingsSnapshots().get(pluginId);
  });
  const selectedDraft = createMemo(() => {
    const pluginId = selectedPluginId();
    return pluginId === undefined ? "" : (drafts()[pluginId] ?? "{}");
  });

  onMount(() => {
    void refreshSystem();
  });
  onCleanup(() => {
    systemSequence += 1;
    settingsSequence += 1;
    queryController?.abort();
    settingsController?.abort();
    saveController?.abort();
    lifecycleSequence += 1;
    lifecycleController?.abort();
  });

  createEffect(() => {
    const request = props.sectionRequest;
    if (request !== undefined && request.id !== previousSectionRequest) {
      previousSectionRequest = request.id;
      setSection(request.section);
    }
  });

  createEffect(() => {
    const revision = props.coreConfigurationRevision ?? 0;
    if (revision === previousCoreConfigurationRevision) return;
    previousCoreConfigurationRevision = revision;
    void refreshSystem();
    const operations = props.pluginSettings;
    if (operations !== undefined) {
      void refreshSettings(operations, false);
    }
  });

  createEffect(() => {
    if (props.pluginLifecycle === undefined) {
      lifecycleSequence += 1;
      lifecycleController?.abort();
      lifecycleController = undefined;
      setLifecycleBusyPluginId(undefined);
      setActivationConfirmation(undefined);
    }
  });

  createEffect(() => {
    const operations = props.pluginSettings;
    if (operations === undefined) {
      settingsSequence += 1;
      settingsController?.abort();
      settingsController = undefined;
      saveController?.abort();
      saveController = undefined;
      setSettingsList(undefined);
      setSettingsLoading(false);
      setSaving(false);
      setSettingsError(undefined);
      return;
    }
    void refreshSettings(operations, false);
  });

  createEffect(() => {
    const schemas = activatedSchemas();
    if (
      schemas.length > 0 &&
      !schemas.some((schema) => schema.pluginId === selectedPluginId())
    ) {
      setSelectedPluginId(schemas[0]?.pluginId);
    }
    if (schemas.length === 0) {
      setSelectedPluginId(undefined);
    }
    initializeDrafts(schemas.map((schema) => schema.pluginId));
  });

  async function refreshSystem() {
    const sequence = systemSequence + 1;
    systemSequence = sequence;
    queryController?.abort();
    const controller = new AbortController();
    queryController = controller;
    const timeout = window.setTimeout(
      () => controller.abort(),
      QUERY_DEADLINE_MS,
    );
    setSystemLoading(true);
    setInventoryError(undefined);
    setSettingsCatalogError(undefined);
    setProfilesError(undefined);
    props.onInventoryStateChange?.({
      inventory: inventory(),
      error: undefined,
      loading: true,
    });
    const [inventoryResult, settingsCatalogResult, profilesResult] =
      await Promise.allSettled([
        fetchPluginInventory({ signal: controller.signal }),
        fetchActivatedSettingsCatalog({ signal: controller.signal }),
        fetchContractProfiles({ signal: controller.signal }),
      ]);
    window.clearTimeout(timeout);
    if (sequence !== systemSequence) {
      return;
    }
    const nextInventory =
      inventoryResult.status === "fulfilled"
        ? inventoryResult.value
        : undefined;
    const nextInventoryError =
      inventoryResult.status === "fulfilled"
        ? undefined
        : systemErrorMessage(inventoryResult.reason);
    if (nextInventory !== undefined) {
      setInventory(nextInventory);
    } else {
      setInventory(undefined);
      setInventoryError(nextInventoryError);
    }
    if (settingsCatalogResult.status === "fulfilled") {
      setSettingsCatalog(settingsCatalogResult.value);
    } else {
      setSettingsCatalog(undefined);
      setSettingsCatalogError(systemErrorMessage(settingsCatalogResult.reason));
    }
    if (profilesResult.status === "fulfilled") {
      setProfiles(profilesResult.value);
    } else {
      setProfiles(undefined);
      setProfilesError(systemErrorMessage(profilesResult.reason));
    }
    setSystemLoading(false);
    props.onInventoryStateChange?.({
      inventory: nextInventory,
      error: nextInventoryError,
      loading: false,
    });
  }

  async function refreshSettings(
    operations: PluginSettingsOperations,
    preserveDrafts: boolean,
  ) {
    const sequence = settingsSequence + 1;
    settingsSequence = sequence;
    settingsController?.abort();
    const controller = new AbortController();
    settingsController = controller;
    const timeout = window.setTimeout(
      () => controller.abort(),
      QUERY_DEADLINE_MS,
    );
    setSettingsLoading(true);
    if (!preserveDrafts) {
      setSettingsError(undefined);
    }
    try {
      const current = await operations.listPluginSettings({
        signal: controller.signal,
      });
      if (sequence !== settingsSequence) {
        return;
      }
      setSettingsList(current);
      initializeDrafts(
        activatedSchemas().map((schema) => schema.pluginId),
        current.snapshots,
        preserveDrafts,
      );
    } catch (error) {
      if (sequence === settingsSequence) {
        setSettingsList(undefined);
        setSettingsError(systemErrorMessage(error));
      }
    } finally {
      window.clearTimeout(timeout);
      if (settingsController === controller) {
        settingsController = undefined;
      }
      if (sequence === settingsSequence) {
        setSettingsLoading(false);
      }
    }
  }

  function initializeDrafts(
    pluginIds: readonly string[],
    snapshots: readonly PluginSettingsSnapshot[] =
      settingsList()?.snapshots ?? [],
    preserve = true,
  ) {
    const snapshotById = new Map(
      snapshots.map((snapshot) => [snapshot.pluginId, snapshot]),
    );
    setDrafts((current) => {
      const next = { ...current };
      for (const pluginId of pluginIds) {
        if (!preserve || next[pluginId] === undefined) {
          next[pluginId] = formatSettings(
            snapshotById.get(pluginId)?.settings ?? {},
          );
        }
      }
      return next;
    });
  }

  async function saveSelectedSettings() {
    const operations = props.pluginSettings;
    const pluginId = selectedPluginId();
    if (operations === undefined || pluginId === undefined || saving()) {
      return;
    }
    setSaving(true);
    setSaveStatus(undefined);
    setSettingsError(undefined);
    saveController?.abort();
    const controller = new AbortController();
    saveController = controller;
    const timeout = window.setTimeout(
      () => controller.abort(),
      QUERY_DEADLINE_MS,
    );
    let document: Readonly<Record<string, JsonValue>>;
    try {
      document = parseSettingsDraft(selectedDraft());
    } catch (error) {
      setSettingsError(systemErrorMessage(error));
      setSaving(false);
      window.clearTimeout(timeout);
      if (saveController === controller) {
        saveController = undefined;
      }
      return;
    }

    try {
      const replaced = await operations.replacePluginSettings({
        pluginId,
        expectedRevision: selectedSnapshot()?.revision ?? null,
        settings: document,
        signal: controller.signal,
      });
      const current = settingsList();
      const snapshots = [
        ...(current?.snapshots ?? []).filter(
          (snapshot) => snapshot.pluginId !== replaced.pluginId,
        ),
        replaced,
      ].sort((left, right) => left.pluginId.localeCompare(right.pluginId));
      setSettingsList({
        limit: current?.limit ?? 100,
        returnedCount: snapshots.length,
        snapshots,
      });
      setDrafts((draftState) => ({
        ...draftState,
        [pluginId]: formatSettings(replaced.settings),
      }));
      setSaveStatus("Settings saved from the current Core revision.");
    } catch (error) {
      if (error instanceof ApiClientError && error.status === 409) {
        await refreshSettings(operations, true);
        setSettingsError(
          "Core has a newer settings revision. The current revision was refreshed and your draft was preserved; review it before saving again.",
        );
      } else {
        setSettingsError(systemErrorMessage(error));
      }
    } finally {
      window.clearTimeout(timeout);
      if (saveController === controller) {
        saveController = undefined;
        setSaving(false);
      }
    }
  }

  async function runPluginLifecycle(
    plugin: PluginLifecycleProjection,
    operation: PluginLifecycleOperation,
  ) {
    const operations = props.pluginLifecycle;
    if (operations === undefined || lifecycleBusyPluginId() !== undefined) {
      return;
    }
    if (
      operation === "activate" &&
      activationConfirmation() !== plugin.pluginId
    ) {
      setActivationConfirmation(plugin.pluginId);
      setLifecycleFeedbackPluginId(undefined);
      setLifecycleError(undefined);
      setLifecycleStatus(undefined);
      return;
    }

    const sequence = lifecycleSequence + 1;
    lifecycleSequence = sequence;
    lifecycleController?.abort();
    const controller = new AbortController();
    lifecycleController = controller;
    const timeout = window.setTimeout(
      () => controller.abort(),
      QUERY_DEADLINE_MS,
    );
    setLifecycleBusyPluginId(plugin.pluginId);
    setActivationConfirmation(undefined);
    setLifecycleFeedbackPluginId(undefined);
    setLifecycleError(undefined);
    setLifecycleStatus(undefined);

    try {
      const invoke = {
        install: operations.installPlugin,
        enable: operations.enablePlugin,
        disable: operations.disablePlugin,
        activate: operations.activatePlugin,
      }[operation];
      const result = await invoke({ plugin, signal: controller.signal });
      if (sequence !== lifecycleSequence) {
        return;
      }
      await refreshSystem();
      if (result.failureCode !== null || result.activated === false) {
        setLifecycleFeedbackPluginId(plugin.pluginId);
        setLifecycleError(
          result.failureDetail ??
            `Core rejected activation (${result.failureCode ?? "unknown failure"}).`,
        );
      } else {
        const restart = result.runtimeRestartRequired
          ? " Restart Core to reconcile the process-local runtime."
          : "";
        setLifecycleFeedbackPluginId(plugin.pluginId);
        setLifecycleStatus(
          `${lifecycleOperationLabel(operation, plugin)} completed for ${plugin.pluginId}.${restart}`,
        );
      }
    } catch (error) {
      if (sequence !== lifecycleSequence) {
        return;
      }
      setLifecycleFeedbackPluginId(plugin.pluginId);
      if (error instanceof ApiClientError && error.status === 409) {
        await refreshSystem();
        setLifecycleError(
          "Core has a newer plugin lifecycle identity. The projection was refreshed and the command was not retried.",
        );
      } else {
        setLifecycleError(systemErrorMessage(error));
      }
    } finally {
      window.clearTimeout(timeout);
      if (lifecycleController === controller) {
        lifecycleController = undefined;
      }
      if (sequence === lifecycleSequence) {
        setLifecycleBusyPluginId(undefined);
      }
    }
  }

  return (
    <section class="system-surface" aria-labelledby="system-surface-title">
      <header class="system-surface__hero">
        <div>
          <h2 id="system-surface-title">Branespace Settings</h2>
        </div>
        <div class="system-surface__hero-actions">
          <UiTooltip label="Refresh Core state">
            {(descriptionId) => (
              <button
                class="system-icon-action"
                type="button"
                aria-label="Refresh system settings"
                aria-describedby={descriptionId}
                disabled={systemLoading()}
                onClick={() => void refreshSystem()}
              >
                <RefreshIcon />
              </button>
            )}
          </UiTooltip>
          <Show when={props.onClose !== undefined}>
            <UiTooltip label="Close settings">
              {(descriptionId) => (
                <button
                  class="system-icon-action"
                  type="button"
                  aria-label="Close system settings"
                  aria-describedby={descriptionId}
                  onClick={() => props.onClose?.()}
                >
                  <CloseIcon />
                </button>
              )}
            </UiTooltip>
          </Show>
        </div>
      </header>

      <div class="system-tabs" role="tablist" aria-label="System sections">
        <For each={SYSTEM_SECTIONS}>
          {(item) => (
            <button
              id={`system-tab-${item.id}`}
              class="system-tab"
              classList={{ "system-tab--active": section() === item.id }}
              type="button"
              role="tab"
              aria-selected={section() === item.id}
              aria-controls={`system-panel-${item.id}`}
              tabIndex={section() === item.id ? 0 : -1}
              onClick={() => setSection(item.id)}
            >
              {item.label}
            </button>
          )}
        </For>
      </div>

      <SystemPanel id="overview" active={section() === "overview"}>
        <SystemOverviewPanel
          inventory={inventory()}
          inventoryError={inventoryError()}
          settingsCatalog={settingsCatalog()}
          profiles={profiles()}
          loading={systemLoading()}
        />
      </SystemPanel>

      <SystemPanel id="health" active={section() === "health"}>
        <SystemHealthPanel />
      </SystemPanel>

      <SystemPanel id="plugins" active={section() === "plugins"}>
        <SystemPluginsPanel
          authorityAvailable={props.pluginLifecycle !== undefined}
          registryOperations={props.pluginRegistries}
          inventory={inventory()}
          error={inventoryError()}
          loading={systemLoading()}
          busyPluginId={lifecycleBusyPluginId()}
          lifecycleError={lifecycleError()}
          lifecycleStatus={lifecycleStatus()}
          lifecycleFeedbackPluginId={lifecycleFeedbackPluginId()}
          activationConfirmation={activationConfirmation()}
          onAction={(plugin, operation) =>
            void runPluginLifecycle(plugin, operation)
          }
          onDismissLifecycleFeedback={(pluginId) => {
            if (lifecycleFeedbackPluginId() !== pluginId) return;
            setLifecycleFeedbackPluginId(undefined);
            setLifecycleError(undefined);
            setLifecycleStatus(undefined);
          }}
        />
      </SystemPanel>

      <SystemPanel id="registries" active={section() === "registries"}>
        <RegistryManager operations={props.pluginRegistries} context="system" />
      </SystemPanel>

      <SystemPanel id="connections" active={section() === "connections"}>
        <SystemConnectionsPanel
          authorityAvailable={props.connections !== undefined}
          operations={props.connections}
          catalog={settingsCatalog()}
          catalogError={settingsCatalogError()}
          catalogLoading={systemLoading()}
          refreshRevision={props.coreConfigurationRevision ?? 0}
        />
      </SystemPanel>

      <SystemPanel id="browsers" active={section() === "browsers"}>
        <SystemBrowsersPanel operations={props.browserBindings} />
      </SystemPanel>

      <SystemPanel
        id="data-authority"
        active={section() === "data-authority"}
      >
        <SystemDomainRecordAuthoritiesPanel
          authorityAvailable={props.domainRecordAuthorities !== undefined}
          operations={props.domainRecordAuthorities}
          refreshRevision={props.coreConfigurationRevision ?? 0}
          moduleName={(pluginId) =>
            inventory()?.entries.find((entry) => entry.pluginId === pluginId)
              ?.name
          }
          onOpenConnections={() => setSection("connections")}
          onOpenModuleSettings={(pluginId) => {
            setSelectedPluginId(pluginId);
            setSection("settings");
          }}
        />
      </SystemPanel>

      <SystemPanel id="permissions" active={section() === "permissions"}>
        <SystemRelevancePermissionsPanel
          active={section() === "permissions"}
          authorityAvailable={props.relevanceAuthorizations !== undefined}
          operations={props.relevanceAuthorizations}
          focus={props.relevanceAuthorizationFocus}
          moduleName={(pluginId) =>
            inventory()?.entries.find((entry) => entry.pluginId === pluginId)
              ?.name
          }
          onAuthorizationChanged={props.onRelevanceAuthorizationChanged}
        />
      </SystemPanel>

      <SystemPanel id="settings" active={section() === "settings"}>
        <SystemPluginSettingsPanel
          authorityAvailable={props.pluginSettings !== undefined}
          catalog={settingsCatalog()}
          catalogError={settingsCatalogError()}
          catalogLoading={systemLoading()}
          loading={settingsLoading()}
          saving={saving()}
          error={settingsError()}
          status={saveStatus()}
          selectedPluginId={selectedPluginId()}
          selectedDraft={selectedDraft()}
          selectedSnapshot={selectedSnapshot()}
          onSelect={setSelectedPluginId}
          onDraft={(value) => {
            const pluginId = selectedPluginId();
            if (pluginId !== undefined) {
              setDrafts((current) => ({ ...current, [pluginId]: value }));
            }
          }}
          onRefresh={() => {
            const operations = props.pluginSettings;
            if (operations !== undefined) {
              void refreshSettings(operations, false);
            }
          }}
          onSave={() => void saveSelectedSettings()}
        />
      </SystemPanel>

      <SystemPanel id="profiles" active={section() === "profiles"}>
        <SystemProfilesPanel
          profiles={profiles()}
          error={profilesError()}
          loading={systemLoading()}
          operations={props.compositionPresets}
          agenticHost={props.agenticHost}
          onRunProfilesChanged={props.onRunProfilesChanged}
        />
      </SystemPanel>
    </section>
  );
}

function RefreshIcon() {
  return (
    <svg viewBox="0 0 20 20" aria-hidden="true">
      <path d="M15.4 6.1A6.2 6.2 0 1 0 16 12" />
      <path d="M15.4 2.8v3.8h-3.8" />
    </svg>
  );
}

function CloseIcon() {
  return (
    <svg viewBox="0 0 20 20" aria-hidden="true">
      <path d="m5 5 10 10M15 5 5 15" />
    </svg>
  );
}

function SystemPanel(props: {
  id: SystemSection;
  active: boolean;
  children: JSX.Element;
}) {
  return (
    <div
      id={`system-panel-${props.id}`}
      class="system-panel"
      role="tabpanel"
      aria-labelledby={`system-tab-${props.id}`}
      hidden={!props.active}
    >
      {props.children}
    </div>
  );
}

function parseSettingsDraft(
  source: string,
): Readonly<Record<string, JsonValue>> {
  if (new TextEncoder().encode(source).byteLength > MAX_DRAFT_BYTES) {
    throw new Error("Settings draft exceeds the 64 KiB Shell editor bound.");
  }
  let parsed: unknown;
  try {
    parsed = JSON.parse(source);
  } catch {
    throw new Error("Settings draft is not valid JSON.");
  }
  if (typeof parsed !== "object" || parsed === null || Array.isArray(parsed)) {
    throw new Error("Settings draft must be one JSON object.");
  }
  return parsed as Readonly<Record<string, JsonValue>>;
}

function formatSettings(settings: Readonly<Record<string, JsonValue>>): string {
  return JSON.stringify(settings, null, 2);
}

function systemErrorMessage(error: unknown): string {
  if (error instanceof ApiClientError) {
    return error.message;
  }
  if (error instanceof Error && error.message.startsWith("Settings draft")) {
    return error.message;
  }
  return "Core returned an unavailable or invalid system projection.";
}
