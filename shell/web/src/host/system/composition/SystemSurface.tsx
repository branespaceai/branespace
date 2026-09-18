import type { MemoryRebuildOperations } from "../../../contracts/memory/memoryRebuild";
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

import { ApiClientError } from "../../../bridge/transport/apiClient";
import {
  ManagedRuntimeGenerationUnchangedError,
  ManagedRuntimeHoldUnavailableError,
  ManagedRuntimeReconciliationPendingError,
} from "../../../bridge/authority/stableShellAuthority";
import {
  fetchActivatedSettingsCatalog,
  fetchContractProfiles,
  fetchPluginInventory,
} from "../../../bridge/plugins/pluginSystemClient";
import type {
  ActivatedSettingsCatalog,
  ContractProfileCatalog,
  PluginInventory,
  PluginInventoryOperations,
  PluginLifecycleProjection,
} from "../../../contracts/plugins/pluginSystem";
import type {
  JsonValue,
  PluginSettingsList,
  PluginSettingsOperations,
  PluginSettingsSnapshot,
} from "../../../contracts/plugins/pluginSettings";
import type {
  ManagedRuntimeReconciler,
  PluginLifecycleMutationResult,
  PluginLifecycleOperation,
  PluginLifecycleOperations,
} from "../../../contracts/plugins/pluginLifecycle";
import type { OnboardingOperations } from "../../../contracts/onboarding/onboarding";
import type { AgenticHostOperations } from "../../../contracts/agents/agentic";
import type { PluginRegistryOperations } from "../../../contracts/plugins/pluginRegistry";
import type { ConnectionOperations } from "../../../contracts/connections/connections";
import type { RemoteToolOperations } from "../../../contracts/connections/remoteTools";
import type { FunctionToolProfileOperations } from "../../../contracts/functionTools/functionTools";
import type { FunctionToolGrantOperations } from "../../../contracts/functionTools/functionToolGrants";
import type { FunctionToolProfileDetailsRequest } from "../../../contracts/functionTools/profileNavigation";
import type { AgenticRunDefaultsSource } from "../../../contracts/agents/agenticRunDefaults";
import { parseSettingsDraft, formatSettings, systemErrorMessage } from "../settings/systemSettingsDraft";
import type { BrowserBindingOperations } from "../../../bridge/authority/browserBindingClient";
import type { DomainRecordAuthorityOperations } from "../../../contracts/records/domainRecordAuthorities";
import type {
  RelevanceAuthorizationFocus,
  RelevanceAuthorizationOperations,
} from "../../../contracts/relevance/relevanceAuthorizations";
import { RegistryManager } from "../plugins/RegistryManager";
import { SystemBrowsersPanel } from "../browsers/SystemBrowsersPanel";
import { SystemConnectionsPanel } from "../connections/SystemConnectionsPanel";
import { SystemDomainRecordAuthoritiesPanel } from "../recordAuthorities/SystemDomainRecordAuthoritiesPanel";
import { SystemHealthPanel } from "../status/SystemHealthPanel";
import { SystemOverviewPanel } from "../status/SystemOverviewPanel";
import { SystemPluginSettingsPanel } from "../settings/SystemPluginSettingsPanel";
import { SystemRelevancePermissionsPanel } from "../../permissions/SystemRelevancePermissionsPanel";
import {
  SystemPluginsPanel,
  lifecycleOperationLabel,
} from "../plugins/SystemPluginsPanel";
import { SystemProfilesPanel } from "../profiles/catalog/SystemProfilesPanel";
import { SystemSkillsPanel } from "../skills/SystemSkillsPanel";
import { UiRefreshIcon as RefreshIcon, UiTooltip } from "../../ui/UiPrimitives";
import {
  pluginRuntimeInventoryMatchesCandidate,
} from "../plugins/pluginRuntimeReconciliation";

const MANAGED_RUNTIME_GENERATION_UNCHANGED_MESSAGE =
  "No replacement runtime appeared. Branespace did not retry the command and cannot safely continue on the current runtime. Restart Branespace before continuing.";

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
  readonly profileDetails?: FunctionToolProfileDetailsRequest;
  readonly pluginId?: string;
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
const MANAGED_RUNTIME_VERIFICATION_DEADLINE_MS = 5_000;

interface SystemSurfaceProps {
  pluginLifecycle: PluginLifecycleOperations | undefined;
  reconcileManagedRuntime?: ManagedRuntimeReconciler;
  pluginSettings: PluginSettingsOperations | undefined;
  memoryRebuilds?: MemoryRebuildOperations;
  compositionPresets?: OnboardingOperations;
  agenticHost?: AgenticHostOperations;
  agenticRunDefaults?: AgenticRunDefaultsSource;
  onOpenAgenticSettings?: () => void;
  pluginRegistries?: PluginRegistryOperations;
  connections?: ConnectionOperations;
  remoteTools?: RemoteToolOperations;
  functionToolProfiles?: FunctionToolProfileOperations;
  functionToolGrants?: FunctionToolGrantOperations;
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
  const [managedRuntimeReconciliationPending, setManagedRuntimeReconciliationPending] =
    createSignal(false);
  const [managedRuntimeRetryAvailable, setManagedRuntimeRetryAvailable] =
    createSignal(false);
  const [activationConfirmation, setActivationConfirmation] =
    createSignal<string>();
  const [selectedPluginId, setSelectedPluginId] = createSignal<string>();
  const [pendingSettingsPlugin, setPendingSettingsPlugin] = createSignal<string>();
  const [drafts, setDrafts] = createSignal<Record<string, string>>({});
  let systemSequence = 0;
  let settingsSequence = 0;
  let queryController: AbortController | undefined;
  let settingsController: AbortController | undefined;
  let saveController: AbortController | undefined;
  let lifecycleController: AbortController | undefined;
  let retryManagedRuntimeVerification: (() => Promise<void>) | undefined;
  let siblingHoldRecoveryPending = false;
  let lifecycleSequence = 0;
  let previousSectionRequest = 0;
  let previousCoreConfigurationRevision =
    props.coreConfigurationRevision ?? 0;
  let previousPluginLifecycle = props.pluginLifecycle;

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
      if (request.section === "settings") setPendingSettingsPlugin(request.pluginId);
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
    const operations = props.pluginLifecycle;
    const becameAvailable =
      operations !== undefined && previousPluginLifecycle === undefined;
    previousPluginLifecycle = operations;
    if (operations === undefined && !managedRuntimeReconciliationPending()) {
      lifecycleSequence += 1;
      lifecycleController?.abort();
      lifecycleController = undefined;
      setLifecycleBusyPluginId(undefined);
      setActivationConfirmation(undefined);
      return;
    }
    if (becameAvailable) {
      const managedRuntimeWasPending = managedRuntimeReconciliationPending();
      setManagedRuntimeReconciliationPending(false);
      retryManagedRuntimeVerification = undefined;
      setManagedRuntimeRetryAvailable(false);
      if (managedRuntimeWasPending || siblingHoldRecoveryPending) {
        siblingHoldRecoveryPending = false;
        setLifecycleFeedbackPluginId(undefined);
        setLifecycleError(undefined);
        setLifecycleStatus(undefined);
      }
      void refreshSystem();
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
    if (schemas.some((schema) => schema.pluginId === pendingSettingsPlugin())) {
      setSelectedPluginId(pendingSettingsPlugin());
      setPendingSettingsPlugin(undefined);
    }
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

  async function refreshSystem(): Promise<PluginInventory | undefined> {
    if (managedRuntimeReconciliationPending()) return undefined;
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
    return nextInventory;
  }

  function enterManagedRuntimeReconciliation(): void {
    setManagedRuntimeReconciliationPending(true);
    systemSequence += 1;
    queryController?.abort();
    queryController = undefined;
    setSystemLoading(false);
    props.onInventoryStateChange?.({
      inventory: inventory(),
      error: inventoryError(),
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
    siblingHoldRecoveryPending = false;
    retryManagedRuntimeVerification = undefined;
    setManagedRuntimeRetryAvailable(false);
    let keepManagedHold = false;
    let verify: (
      reader: PluginInventoryOperations,
      runtimeGenerationId: string,
      result: PluginLifecycleMutationResult | undefined,
    ) => Promise<boolean> = async () => false;

    try {
      const invoke = {
        install: operations.installPlugin,
        enable: operations.enablePlugin,
        disable: operations.disablePlugin,
        activate: operations.activatePlugin,
      }[operation];
      const reconcile = props.reconcileManagedRuntime;
      const shouldCoordinate = reconcile !== undefined;
      verify = async (
        reader: PluginInventoryOperations,
        runtimeGenerationId: string,
        result: PluginLifecycleMutationResult | undefined,
      ) => {
        const verificationController = new AbortController();
        const verificationTimeout = window.setTimeout(
          () => verificationController.abort(),
          MANAGED_RUNTIME_VERIFICATION_DEADLINE_MS,
        );
        let refreshed: PluginInventory;
        try {
          refreshed = await reader.inspectPluginInventory({
            signal: verificationController.signal,
          });
        } finally {
          verificationController.abort();
          window.clearTimeout(verificationTimeout);
        }
        const verified = pluginRuntimeInventoryMatchesCandidate(
          refreshed,
          runtimeGenerationId,
          plugin,
          operation,
          result,
        );
        return verified;
      };
      let result: PluginLifecycleMutationResult | undefined;
      let responseLost = false;
      let runtimeResolution: "verified" | "full_restart_recovered" = "verified";
      let recoveryNoticeMessage: string | undefined;
      if (shouldCoordinate && reconcile !== undefined) {
        enterManagedRuntimeReconciliation();
        setLifecycleFeedbackPluginId(plugin.pluginId);
        setLifecycleStatus(
          `Applying ${lifecycleOperationLabel(operation, plugin).toLowerCase()} for ${plugin.pluginId}…`,
        );
        const outcome = await reconcile({
          kind: "mutation",
          operation,
          options: { plugin, signal: controller.signal },
          verify,
        });
        setManagedRuntimeReconciliationPending(false);
        result = outcome.result;
        responseLost = outcome.responseLost;
        runtimeResolution = outcome.resolution;
        recoveryNoticeMessage = outcome.recoveryNotice?.message;
      } else {
        result = await invoke({ plugin, signal: controller.signal });
      }
      window.clearTimeout(timeout);
      if (sequence !== lifecycleSequence) {
        return;
      }
      if (runtimeResolution === "full_restart_recovered") {
        if (recoveryNoticeMessage === undefined) {
          throw new Error("Full restart recovery notice is unavailable.");
        }
        setLifecycleFeedbackPluginId(plugin.pluginId);
        setLifecycleStatus(recoveryNoticeMessage);
        await refreshSystem();
      } else if (responseLost) {
        setLifecycleFeedbackPluginId(plugin.pluginId);
        setLifecycleStatus(
          "Branespace reconnected and verified the requested runtime state.",
        );
        await refreshSystem();
      } else if (result === undefined) {
        throw new Error("Plugin lifecycle result is unavailable.");
      } else if (result.failureCode !== null || result.activated === false) {
        await refreshSystem();
        setLifecycleFeedbackPluginId(plugin.pluginId);
        setLifecycleError(
          result.failureDetail ??
            `Branespace rejected activation (${result.failureCode ?? "unknown failure"}).`,
        );
      } else if (result.runtimeReconciliation === "managed_reconnect") {
        setLifecycleFeedbackPluginId(plugin.pluginId);
        setLifecycleStatus(
          `${lifecycleOperationLabel(operation, plugin)} completed for ${plugin.pluginId}. Branespace reconnected with the verified runtime.`,
        );
        await refreshSystem();
      } else {
        await refreshSystem();
        const restart =
          result.runtimeReconciliation === "manual_development_restart"
            ? " Restart the Branespace development server to apply the runtime change."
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
      setLifecycleStatus(undefined);
      if (error instanceof ManagedRuntimeGenerationUnchangedError) {
        keepManagedHold = true;
        setLifecycleError(MANAGED_RUNTIME_GENERATION_UNCHANGED_MESSAGE);
      } else if (error instanceof ManagedRuntimeHoldUnavailableError) {
        keepManagedHold = true;
        siblingHoldRecoveryPending = true;
        retryManagedRuntimeVerification = undefined;
        setManagedRuntimeRetryAvailable(false);
        setLifecycleError(
          "Another Branespace page is already finishing a plugin update, or secure local storage is unavailable. No plugin command was sent. Wait a moment, then reload this page.",
        );
      } else if (error instanceof ManagedRuntimeReconciliationPendingError) {
        keepManagedHold = true;
        const reconcile = props.reconcileManagedRuntime;
        if (reconcile !== undefined) {
          retryManagedRuntimeVerification = async () => {
            setLifecycleBusyPluginId(plugin.pluginId);
            setLifecycleError(undefined);
            setLifecycleStatus(
              `Verifying the replacement runtime for ${plugin.pluginId}…`,
            );
            try {
              const outcome = await reconcile({
                kind: "verification",
                verify,
              });
              retryManagedRuntimeVerification = undefined;
              setManagedRuntimeRetryAvailable(false);
              setManagedRuntimeReconciliationPending(false);
              if (outcome.resolution === "full_restart_recovered") {
                setLifecycleStatus(outcome.recoveryNotice.message);
              } else if (outcome.responseLost) {
                setLifecycleStatus(
                  "Branespace reconnected and verified the requested runtime state.",
                );
              } else {
                setLifecycleStatus(
                  `${lifecycleOperationLabel(operation, plugin)} completed for ${plugin.pluginId}. Branespace reconnected with the verified runtime.`,
                );
              }
              await refreshSystem();
            } catch (retryError) {
              setLifecycleStatus(undefined);
              if (retryError instanceof ManagedRuntimeGenerationUnchangedError) {
                retryManagedRuntimeVerification = undefined;
                setManagedRuntimeRetryAvailable(false);
                setLifecycleError(MANAGED_RUNTIME_GENERATION_UNCHANGED_MESSAGE);
              } else {
                setLifecycleError(
                  retryError instanceof ManagedRuntimeReconciliationPendingError
                    ? "The replacement plugin runtime is not ready yet. The workspace remains locked; retry verification."
                    : systemErrorMessage(retryError),
                );
              }
            } finally {
              setLifecycleBusyPluginId(undefined);
            }
          };
          setManagedRuntimeRetryAvailable(true);
        }
        setLifecycleError(
          "The replacement plugin runtime is not ready yet. The workspace remains locked; retry verification.",
        );
      } else if (error instanceof ApiClientError && error.status === 409) {
        setManagedRuntimeReconciliationPending(false);
        await refreshSystem();
        setLifecycleError(
          "Branespace has a newer plugin lifecycle identity. The projection was refreshed and the command was not retried.",
        );
      } else {
        setLifecycleError(systemErrorMessage(error));
      }
    } finally {
      window.clearTimeout(timeout);
      if (lifecycleController === controller) {
        lifecycleController = undefined;
      }
      if (!keepManagedHold) setManagedRuntimeReconciliationPending(false);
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
          <UiTooltip label="Refresh Branespace state">
            {(descriptionId) => (
              <button
                class="system-icon-action"
                type="button"
                aria-label="Refresh system settings"
                aria-describedby={descriptionId}
                disabled={systemLoading() || managedRuntimeReconciliationPending()}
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
        <Show when={props.pluginLifecycle?.skills}>{(operations) =>
          <SystemSkillsPanel operations={operations()} inventory={inventory()} onChanged={() => { void refreshSystem(); }} />
        }</Show>
        <SystemPluginsPanel
          detailsRequest={section() === "plugins" && props.sectionRequest?.pluginId
            ? { id: props.sectionRequest.id, pluginId: props.sectionRequest.pluginId } : undefined}
          authorityAvailable={props.pluginLifecycle !== undefined}
          registryOperations={props.pluginRegistries}
          inventory={inventory()}
          error={inventoryError()}
          loading={systemLoading()}
          busyPluginId={lifecycleBusyPluginId()}
          lifecycleError={lifecycleError()}
          lifecycleStatus={lifecycleStatus()}
          runtimeVerificationRetryAvailable={managedRuntimeRetryAvailable()}
          lifecycleFeedbackPluginId={lifecycleFeedbackPluginId()}
          activationConfirmation={activationConfirmation()}
          onAction={(plugin, operation) =>
            void runPluginLifecycle(plugin, operation)
          }
          onRetryRuntimeVerification={() => {
            void retryManagedRuntimeVerification?.();
          }}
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
          remoteTools={props.remoteTools}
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
          agenticRunDefaults={props.agenticRunDefaults}
          onOpenAgenticSettings={props.onOpenAgenticSettings}
          profileDetailsRequest={section() === "profiles" && props.sectionRequest?.profileDetails
            ? { id: props.sectionRequest.id, target: props.sectionRequest.profileDetails } : undefined}
          onProfileDetailsClose={props.onClose}
          memoryRebuilds={props.memoryRebuilds}
          pluginSettings={props.pluginSettings}
          settingsCatalog={settingsCatalog()}
          profiles={profiles()}
          error={profilesError()}
          loading={systemLoading()}
          operations={props.compositionPresets}
          functionTools={{ profiles: props.functionToolProfiles, remoteTools: props.remoteTools, connections: props.connections, grants: props.functionToolGrants }}
          agenticHost={props.agenticHost}
          onRunProfilesChanged={props.onRunProfilesChanged}
        />
      </SystemPanel>
    </section>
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
