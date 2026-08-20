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
  CompositionPresetList,
  OnboardingOperations,
} from "../contracts/onboarding";
import type { PluginLifecycleProjection } from "../contracts/pluginSystem";

type SystemSection = "overview" | "plugins" | "settings" | "profiles";

const SYSTEM_SECTIONS: readonly {
  id: SystemSection;
  label: string;
}[] = [
  { id: "overview", label: "Overview" },
  { id: "plugins", label: "Plugins" },
  { id: "settings", label: "Settings" },
  { id: "profiles", label: "Profiles" },
];
const QUERY_DEADLINE_MS = 8_000;
const MAX_DRAFT_BYTES = 65_536;

interface SystemSurfaceProps {
  pluginLifecycle: PluginLifecycleOperations | undefined;
  pluginSettings: PluginSettingsOperations | undefined;
  compositionPresets?: OnboardingOperations;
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
  const [compositionPresets, setCompositionPresets] =
    createSignal<CompositionPresetList>();
  const [compositionPresetError, setCompositionPresetError] = createSignal<string>();
  const [compositionPresetBusy, setCompositionPresetBusy] = createSignal<string>();
  const [presetDeleteConfirmation, setPresetDeleteConfirmation] = createSignal<string>();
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
    const operations = props.compositionPresets;
    if (operations === undefined) {
      setCompositionPresets(undefined);
      return;
    }
    void refreshCompositionPresets(operations);
  });

  async function refreshCompositionPresets(operations = props.compositionPresets) {
    if (operations === undefined) return;
    setCompositionPresetError(undefined);
    try {
      setCompositionPresets(await operations.listCompositionPresets());
    } catch (caught) {
      setCompositionPresetError(systemErrorMessage(caught));
    }
  }

  async function setDefaultPreset(presetId: string, revision: string) {
    const operations = props.compositionPresets;
    if (operations === undefined || compositionPresetBusy() !== undefined) return;
    setCompositionPresetBusy(presetId);
    setCompositionPresetError(undefined);
    try {
      await operations.setDefaultCompositionPreset({ presetId, expectedRevision: revision });
      await refreshCompositionPresets(operations);
    } catch (caught) {
      setCompositionPresetError(systemErrorMessage(caught));
    } finally {
      setCompositionPresetBusy(undefined);
    }
  }

  async function deletePreset(presetId: string, revision: string) {
    const operations = props.compositionPresets;
    if (operations === undefined || compositionPresetBusy() !== undefined) return;
    if (presetDeleteConfirmation() !== presetId) {
      setPresetDeleteConfirmation(presetId);
      return;
    }
    setPresetDeleteConfirmation(undefined);
    setCompositionPresetBusy(presetId);
    setCompositionPresetError(undefined);
    try {
      await operations.deleteCompositionPreset({ presetId, expectedRevision: revision });
      await refreshCompositionPresets(operations);
    } catch (caught) {
      setCompositionPresetError(systemErrorMessage(caught));
    } finally {
      setCompositionPresetBusy(undefined);
    }
  }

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
    if (inventoryResult.status === "fulfilled") {
      setInventory(inventoryResult.value);
    } else {
      setInventory(undefined);
      setInventoryError(systemErrorMessage(inventoryResult.reason));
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
        setLifecycleError(
          result.failureDetail ??
            `Core rejected activation (${result.failureCode ?? "unknown failure"}).`,
        );
      } else {
        const restart = result.runtimeRestartRequired
          ? " Restart Core to reconcile the process-local runtime."
          : "";
        setLifecycleStatus(
          `${lifecycleOperationLabel(operation)} completed for ${plugin.pluginId}.${restart}`,
        );
      }
    } catch (error) {
      if (sequence !== lifecycleSequence) {
        return;
      }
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
          <p class="system-surface__eyebrow">Trusted shell · always available</p>
          <h2 id="system-surface-title">System</h2>
          <p>
            Core remains the source of truth for plugin lifecycle, contracts,
            settings revisions, and execution profiles.
          </p>
        </div>
        <button
          class="system-action"
          type="button"
          disabled={systemLoading()}
          onClick={() => void refreshSystem()}
        >
          {systemLoading() ? "Refreshing…" : "Refresh Core"}
        </button>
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
        <OverviewPanel
          inventory={inventory()}
          inventoryError={inventoryError()}
          settingsCatalog={settingsCatalog()}
          profiles={profiles()}
        />
      </SystemPanel>

      <SystemPanel id="plugins" active={section() === "plugins"}>
        <PluginsPanel
          authorityAvailable={props.pluginLifecycle !== undefined}
          inventory={inventory()}
          error={inventoryError()}
          loading={systemLoading()}
          busyPluginId={lifecycleBusyPluginId()}
          lifecycleError={lifecycleError()}
          lifecycleStatus={lifecycleStatus()}
          activationConfirmation={activationConfirmation()}
          onAction={(plugin, operation) =>
            void runPluginLifecycle(plugin, operation)
          }
        />
      </SystemPanel>

      <SystemPanel id="settings" active={section() === "settings"}>
        <SettingsPanel
          authorityAvailable={props.pluginSettings !== undefined}
          catalog={settingsCatalog()}
          catalogError={settingsCatalogError()}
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
        <ProfilesPanel
          profiles={profiles()}
          error={profilesError()}
          presets={compositionPresets()}
          presetError={compositionPresetError()}
          authorityAvailable={props.compositionPresets !== undefined}
          busyPresetId={compositionPresetBusy()}
          deleteConfirmation={presetDeleteConfirmation()}
          onRefresh={() => void refreshCompositionPresets()}
          onSetDefault={(presetId, revision) => void setDefaultPreset(presetId, revision)}
          onDelete={(presetId, revision) => void deletePreset(presetId, revision)}
        />
      </SystemPanel>
    </section>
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

function OverviewPanel(props: {
  inventory: PluginInventory | undefined;
  inventoryError: string | undefined;
  settingsCatalog: ActivatedSettingsCatalog | undefined;
  profiles: ContractProfileCatalog | undefined;
}) {
  return (
    <>
      <div class="system-metrics">
        <Metric
          label="Discovered"
          value={props.inventory?.sourceDiscoveredCount ?? "—"}
        />
        <Metric
          label="Installed"
          value={
            props.inventory?.entries.filter((entry) => entry.installed).length ??
            "—"
          }
        />
        <Metric
          label="Activated"
          value={
            props.inventory?.entries.filter((entry) => entry.activated).length ??
            "—"
          }
        />
        <Metric
          label="Runtime loaded"
          value={
            props.inventory?.entries.filter((entry) => entry.runtimeLoaded)
              .length ?? "—"
          }
        />
        <Metric
          label="Settings schemas"
          value={props.settingsCatalog?.settingsSchemaCount ?? "—"}
        />
        <Metric
          label="Contract profiles"
          value={props.profiles?.profiles.length ?? "—"}
        />
      </div>
      <Show when={props.inventoryError}>
        {(message) => <SystemError message={message()} />}
      </Show>
      <Show when={props.inventory?.lifecycleError}>
        {(message) => (
          <SystemError message={`Lifecycle projection: ${message()}`} />
        )}
      </Show>
      <Show when={props.inventory?.activationError}>
        {(message) => (
          <SystemError message={`Activation projection: ${message()}`} />
        )}
      </Show>
      <div class="system-note">
        Browser state is a disposable projection. Refreshing this page reads
        lifecycle and settings state back from Core.
      </div>
    </>
  );
}

function PluginsPanel(props: {
  authorityAvailable: boolean;
  inventory: PluginInventory | undefined;
  error: string | undefined;
  loading: boolean;
  busyPluginId: string | undefined;
  lifecycleError: string | undefined;
  lifecycleStatus: string | undefined;
  activationConfirmation: string | undefined;
  onAction(
    plugin: PluginLifecycleProjection,
    operation: PluginLifecycleOperation,
  ): void;
}) {
  return (
    <>
      <div class="system-section-heading">
        <div>
          <h3>Backend plugin lifecycle</h3>
          <p>
            Every lifecycle phase is shown separately. Source presence is not
            installation, activation, or runtime load.
          </p>
        </div>
      </div>
      <div class="system-note system-note--attention">
        Activation stages the exact discovered release but cannot load it into
        this already-running Core process. Restart Core after a changed enable,
        disable, or activation command to reconcile runtime state.
      </div>
      <Show when={!props.authorityAvailable}>
        <SystemError message="Command authority is unavailable. Plugin lifecycle controls remain disabled until the Shell is launched from Core." />
      </Show>
      <Show when={props.lifecycleError}>
        {(message) => <SystemError message={message()} />}
      </Show>
      <Show when={props.lifecycleStatus}>
        {(message) => (
          <p class="system-success" role="status">
            {message()}
          </p>
        )}
      </Show>
      <Show when={props.error}>
        {(message) => <SystemError message={message()} />}
      </Show>
      <Show when={props.inventory?.lifecycleError}>
        {(message) => (
          <SystemError message={`Lifecycle projection: ${message()}`} />
        )}
      </Show>
      <Show when={props.inventory?.activationError}>
        {(message) => (
          <SystemError message={`Activation projection: ${message()}`} />
        )}
      </Show>
      <Show
        when={
          props.inventory !== undefined &&
          (props.inventory.sourceErrorCount > 0 ||
            props.inventory.sourceConflictCount > 0)
        }
      >
        <div class="system-note system-note--attention">
          Core reports {props.inventory?.sourceErrorCount ?? 0} source errors
          and {props.inventory?.sourceConflictCount ?? 0} source conflicts.
          Paths remain in Core diagnostics and are not copied into this view.
        </div>
      </Show>
      <Show when={props.inventory?.runtimeStarted === false}>
        <div class="system-note system-note--attention">
          The process-local plugin runtime has not started.
        </div>
      </Show>
      <Show when={props.loading && props.inventory === undefined}>
        <p class="system-empty">Reading Core plugin projections…</p>
      </Show>
      <Show
        when={(props.inventory?.entries.length ?? 0) > 0}
        fallback={
          <Show when={!props.loading && props.error === undefined}>
            <p class="system-empty">No plugin projections are available.</p>
          </Show>
        }
      >
        <div class="plugin-grid">
          <For each={props.inventory?.entries ?? []}>
            {(plugin) => (
              <article class="plugin-card">
                <header>
                  <div>
                    <h4>{plugin.name}</h4>
                    <code>{plugin.pluginId}</code>
                  </div>
                  <span class="plugin-version">v{plugin.version}</span>
                </header>
                <div class="plugin-phases" aria-label="Lifecycle phases">
                  <Phase label="Source" value={plugin.sourceDiscovered} />
                  <Phase label="Installed" value={plugin.installed} />
                  <Phase label="Enabled" value={plugin.enabled} />
                  <Phase label="Activated" value={plugin.activated} />
                  <Phase label="Runtime" value={plugin.runtimeLoaded} />
                </div>
                <dl class="plugin-details">
                  <div>
                    <dt>Lifecycle</dt>
                    <dd>{plugin.lifecycleState ?? "not recorded"}</dd>
                  </div>
                  <div>
                    <dt>Preflight</dt>
                    <dd>{plugin.preflightState ?? "not applicable"}</dd>
                  </div>
                  <div>
                    <dt>Runtime result</dt>
                    <dd>
                      {plugin.runtimeState ?? "not loaded"}
                      {plugin.runtimeDetail === null
                        ? ""
                        : ` · ${plugin.runtimeDetail}`}
                    </dd>
                  </div>
                </dl>
                <Show when={plugin.preflightBlockers.length > 0}>
                  <ul class="plugin-blockers">
                    <For each={plugin.preflightBlockers}>
                      {(blocker) => (
                        <li>
                          <strong>{blocker.code}</strong>
                          <span>{blocker.detail}</span>
                        </li>
                      )}
                    </For>
                  </ul>
                </Show>
                <Show when={pluginLifecycleActions(plugin).length > 0}>
                  <div class="plugin-actions">
                    <For each={pluginLifecycleActions(plugin)}>
                      {(operation) => (
                        <button
                          class="system-action system-action--quiet"
                          type="button"
                          disabled={
                            !props.authorityAvailable ||
                            props.loading ||
                            props.busyPluginId !== undefined ||
                            !pluginLifecycleOperationAvailable(plugin, operation)
                          }
                          title={
                            operation === "activate" &&
                            plugin.preflightState !== "eligible"
                              ? "Resolve Core preflight blockers before activation."
                              : undefined
                          }
                          onClick={() => props.onAction(plugin, operation)}
                        >
                          {props.busyPluginId === plugin.pluginId
                            ? "Working…"
                            : operation === "activate" &&
                                props.activationConfirmation === plugin.pluginId
                              ? "Confirm activation"
                              : lifecycleOperationLabel(operation)}
                        </button>
                      )}
                    </For>
                  </div>
                  <Show
                    when={props.activationConfirmation === plugin.pluginId}
                  >
                    <p class="plugin-confirmation" role="status">
                      Activation may stage artifacts and run plugin migrations.
                      Select Confirm activation to proceed; disconnecting is not
                      rollback.
                    </p>
                  </Show>
                </Show>
              </article>
            )}
          </For>
        </div>
      </Show>
    </>
  );
}

function pluginLifecycleActions(
  plugin: PluginLifecycleProjection,
): readonly PluginLifecycleOperation[] {
  if (plugin.sourceDiscovered && plugin.installed === false) {
    return ["install"];
  }
  if (plugin.installed !== true) {
    return [];
  }
  if (plugin.enabled === false) {
    return ["enable"];
  }
  if (plugin.enabled === true) {
    return plugin.activated ? ["disable"] : ["activate", "disable"];
  }
  return [];
}

function pluginLifecycleOperationAvailable(
  plugin: PluginLifecycleProjection,
  operation: PluginLifecycleOperation,
): boolean {
  if (operation === "activate") {
    return plugin.preflightState === "eligible";
  }
  return true;
}

function lifecycleOperationLabel(operation: PluginLifecycleOperation): string {
  return operation[0]?.toUpperCase() + operation.slice(1);
}

interface SettingsPanelProps {
  authorityAvailable: boolean;
  catalog: ActivatedSettingsCatalog | undefined;
  catalogError: string | undefined;
  loading: boolean;
  saving: boolean;
  error: string | undefined;
  status: string | undefined;
  selectedPluginId: string | undefined;
  selectedDraft: string;
  selectedSnapshot: PluginSettingsSnapshot | undefined;
  onSelect(pluginId: string): void;
  onDraft(value: string): void;
  onRefresh(): void;
  onSave(): void;
}

function SettingsPanel(props: SettingsPanelProps) {
  return (
    <>
      <div class="system-section-heading">
        <div>
          <h3>Plugin settings</h3>
          <p>
            Edit the complete JSON document against its current Core revision.
            A conflict refreshes Core state but never retries your write.
          </p>
        </div>
        <button
          class="system-action system-action--quiet"
          type="button"
          disabled={!props.authorityAvailable || props.loading || props.saving}
          onClick={props.onRefresh}
        >
          Refresh settings
        </button>
      </div>
      <div class="system-note">
        Secrets are references, not settings values. Raw credentials do not
        belong in this editor.
      </div>
      <Show when={props.catalogError}>
        {(message) => <SystemError message={message()} />}
      </Show>
      <Show when={props.catalog?.lifecycleError}>
        {(message) => (
          <SystemError message={`Lifecycle projection: ${message()}`} />
        )}
      </Show>
      <Show when={props.catalog?.activationError}>
        {(message) => (
          <SystemError message={`Activation projection: ${message()}`} />
        )}
      </Show>
      <Show when={!props.authorityAvailable}>
        <SystemError message="Command authority is unavailable. Settings remain read-only until the Shell is launched from Core." />
      </Show>
      <Show
        when={(props.catalog?.schemas.length ?? 0) > 0}
        fallback={
          <p class="system-empty">
            No activated plugin currently declares a settings schema.
          </p>
        }
      >
        <div class="settings-editor">
          <label>
            <span>Activated plugin</span>
            <select
              value={props.selectedPluginId}
              disabled={props.saving}
              onInput={(event) => props.onSelect(event.currentTarget.value)}
            >
              <For each={props.catalog?.schemas ?? []}>
                {(schema) => (
                  <option value={schema.pluginId}>{schema.pluginId}</option>
                )}
              </For>
            </select>
          </label>
          <div class="settings-revision">
            <span>Current revision</span>
            <code>{props.selectedSnapshot?.revision ?? "new document"}</code>
          </div>
          <label>
            <span>Complete settings document</span>
            <textarea
              rows={14}
              spellcheck={false}
              value={props.selectedDraft}
              disabled={!props.authorityAvailable || props.saving}
              onInput={(event) => props.onDraft(event.currentTarget.value)}
            />
          </label>
          <div class="settings-schema-summary">
            <strong>Activated schema</strong>
            <code>{schemaSummary(props.catalog, props.selectedPluginId)}</code>
          </div>
          <Show when={props.error}>
            {(message) => <SystemError message={message()} />}
          </Show>
          <Show when={props.status}>
            {(message) => (
              <p class="system-success" role="status">
                {message()}
              </p>
            )}
          </Show>
          <div class="settings-actions">
            <button
              class="system-action"
              type="button"
              disabled={
                !props.authorityAvailable ||
                props.loading ||
                props.saving ||
                props.selectedPluginId === undefined
              }
              onClick={props.onSave}
            >
              {props.saving ? "Saving…" : "Save current revision"}
            </button>
          </div>
        </div>
      </Show>
    </>
  );
}

function ProfilesPanel(props: {
  profiles: ContractProfileCatalog | undefined;
  error: string | undefined;
  presets: CompositionPresetList | undefined;
  presetError: string | undefined;
  authorityAvailable: boolean;
  busyPresetId: string | undefined;
  deleteConfirmation: string | undefined;
  onRefresh(): void;
  onSetDefault(presetId: string, revision: string): void;
  onDelete(presetId: string, revision: string): void;
}) {
  return (
    <>
      <div class="system-section-heading">
        <div>
          <h3>Agentic composition presets</h3>
          <p>
            Durable model-only provider and model bindings. Onboarding creates
            the initial preset; Core owns revisions and the explicit default.
          </p>
        </div>
      </div>
      <Show when={!props.authorityAvailable}><SystemError message="Trusted command authority is required to manage composition presets." /></Show>
      <Show when={props.presetError}>{(message) => <SystemError message={message()} />}</Show>
      <div class="settings-actions"><button class="system-action system-action--quiet" type="button" onClick={props.onRefresh}>Refresh presets</button></div>
      <Show when={(props.presets?.presets.length ?? 0) > 0} fallback={<p class="system-empty">No Agentic composition presets. Use First-run setup to create one.</p>}>
        <div class="profile-list">
          <For each={props.presets?.presets ?? []}>{(preset) => (
            <article class="profile-card">
              <header><h4>{preset.displayName}</h4><span>{props.presets?.defaultPresetId === preset.presetId ? "Default" : preset.availability}</span></header>
              <dl>
                <div><dt>Agent provider</dt><dd>{preset.agentProviderId}</dd></div>
                <div><dt>Model provider</dt><dd>{preset.modelProviderId}</dd></div>
                <div><dt>Model</dt><dd>{preset.modelId}</dd></div>
                <div><dt>Revision</dt><dd>{preset.revision}</dd></div>
              </dl>
              <Show when={preset.availabilityReason}><p class="system-note system-note--attention">{preset.availabilityReason}</p></Show>
              <div class="plugin-actions">
                <button class="system-action system-action--quiet" type="button" disabled={!props.authorityAvailable || props.busyPresetId !== undefined || props.presets?.defaultPresetId === preset.presetId} onClick={() => props.onSetDefault(preset.presetId, preset.revision)}>Set default</button>
                <button class="system-action system-action--quiet" type="button" disabled={!props.authorityAvailable || props.busyPresetId !== undefined} onClick={() => props.onDelete(preset.presetId, preset.revision)}>{props.deleteConfirmation === preset.presetId ? "Confirm delete" : "Delete"}</button>
              </div>
            </article>
          )}</For>
        </div>
      </Show>
      <div class="system-section-heading"><div><h3>Capability contract profiles</h3><p>Read-only semantic identities declared by capability contracts.</p></div></div>
      <Show when={props.error}>
        {(message) => <SystemError message={message()} />}
      </Show>
      <Show when={props.profiles?.structurallyValid === false}>
        <SystemError message="Core reports that the capability-contract catalog is structurally invalid." />
      </Show>
      <Show when={props.profiles?.allReferencesResolved === false}>
        <SystemError message="Core reports unresolved capability-contract references." />
      </Show>
      <Show
        when={(props.profiles?.profiles.length ?? 0) > 0}
        fallback={
          <Show when={props.error === undefined}>
            <p class="system-empty">No capability contract profiles found.</p>
          </Show>
        }
      >
        <div class="profile-list">
          <For each={props.profiles?.profiles ?? []}>
            {(profile) => (
              <article class="profile-card">
                <header>
                  <h4>{profile.profileId}</h4>
                  <span>{profile.mediaType}</span>
                </header>
                <dl>
                  <div>
                    <dt>Capability</dt>
                    <dd>{profile.capabilityName}</dd>
                  </div>
                  <div>
                    <dt>Contract</dt>
                    <dd>{profile.contractId}</dd>
                  </div>
                  <div>
                    <dt>Steward</dt>
                    <dd>{profile.stewardPluginId}</dd>
                  </div>
                  <div>
                    <dt>Request / response</dt>
                    <dd>
                      {profile.requestSchemaId} → {profile.responseSchemaId}
                    </dd>
                  </div>
                </dl>
              </article>
            )}
          </For>
        </div>
      </Show>
    </>
  );
}

function Metric(props: { label: string; value: number | string }) {
  return (
    <div class="system-metric">
      <strong>{props.value}</strong>
      <span>{props.label}</span>
    </div>
  );
}

function Phase(props: { label: string; value: boolean | null }) {
  const state = () =>
    props.value === null ? "unknown" : props.value ? "yes" : "no";
  return (
    <div class={`plugin-phase plugin-phase--${state()}`}>
      <span class="plugin-phase__dot" aria-hidden="true" />
      <span>{props.label}</span>
      <strong>{state()}</strong>
    </div>
  );
}

function SystemError(props: { message: string }) {
  return (
    <p class="system-error" role="alert">
      {props.message}
    </p>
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

function schemaSummary(
  catalog: ActivatedSettingsCatalog | undefined,
  pluginId: string | undefined,
): string {
  const schema = catalog?.schemas.find((item) => item.pluginId === pluginId)?.schema;
  if (typeof schema !== "object" || schema === null || Array.isArray(schema)) {
    return "closed activated schema";
  }
  const properties = (schema as Readonly<Record<string, JsonValue>>).properties;
  if (
    typeof properties !== "object" ||
    properties === null ||
    Array.isArray(properties)
  ) {
    return "JSON object";
  }
  const keys = Object.keys(properties);
  return keys.length === 0 ? "JSON object · no declared keys" : keys.join(", ");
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
