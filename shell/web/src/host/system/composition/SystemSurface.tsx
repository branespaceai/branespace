import type { CoreStorageOperations } from "../../../contracts/onboarding/coreStorage";
import type { ManagedContextOperations } from "../../../contracts/onboarding/managedContexts";
import { SystemManagedHostsPanel } from "../managed/SystemManagedHostsPanel";
import type { RoutingProfileOperations } from "../../../contracts/routing/routingProfiles";
import type { RoutingProfileDetailsRequest } from "../../../contracts/routing/profileNavigation";
import { SYSTEM_SECTIONS, SystemPanel, SystemPluginTabs, type SystemSection } from "./SystemTabs";
export type { SystemSection } from "./SystemTabs";
import type { NativeStatsOperations } from "../../../contracts/statistics/tokenUsage";
import type { AgentDebuggerOperations } from "../../../contracts/agents/agentDebugger";
import { Button, Tabs } from "@brane-uikit";
import type { MemoryCollectionNavigationTarget, MemoryRebuildOperations } from "../../../contracts/memory/memoryRebuild";
import type { OperationalFailureOperations } from "../../../bridge/operational/types";
import {
  For,
  Show,
  createEffect,
  createSignal,
  onCleanup,
  onMount,
} from "solid-js";
import { Portal } from "solid-js/web";

import { ApiClientError } from "../../../bridge/transport/apiClient";
import {
  ManagedRuntimeGenerationUnchangedError,
  ManagedRuntimeHoldUnavailableError,
  ManagedRuntimeReconciliationPendingError,
} from "../../../bridge/governance/authority/stableShellAuthority";
import {
  fetchActivatedSettingsCatalog,
  fetchContractProfiles,
  fetchPluginInventory,
} from "../../../bridge/plugins/pluginSystemClient";
import type {
  ActivatedSettingsCatalog,
  ContractProfileCatalog,
  PluginInventory,
  PluginLifecycleProjection,
  PluginPreviewOperations,
} from "../../../contracts/plugins/pluginSystem";
import type {
  PluginSettingsOperations,
} from "../../../contracts/plugins/pluginSettings";
import type {
  ManagedRuntimeReconciler,
  ManagedRuntimeReconciliationRequest,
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
import type { RunControlsOperations, RunRequestControlsSource } from "../../../contracts/agents/runRequestControls";
import { systemErrorMessage } from "../settings/systemSettingsDraft";
import { startRequestDeadline } from "../../../bridge/transport/apiClient";
import type { BrowserBindingOperations } from "../../../bridge/governance/authority/browserBindingClient";
import type { DomainRecordAuthorityOperations } from "../../../contracts/records/domainRecordAuthorities";
import type {
  RelevanceAuthorizationFocus,
  RelevanceAuthorizationOperations,
} from "../../../contracts/relevance/relevanceAuthorizations";
import { RegistryManager } from "../plugins/registries/RegistryManager";
import { SystemBrowsersPanel } from "../browsers/SystemBrowsersPanel";
import { SystemConnectionsPanel, type ConnectionToolsSetupRequest, type ConnectionReviewRequest } from "../connections/SystemConnectionsPanel";
import { SystemDomainRecordAuthoritiesPanel } from "../recordAuthorities/SystemDomainRecordAuthoritiesPanel";
import { SystemHealthPanel } from "../status/SystemHealthPanel";
import { SystemOverviewPanel } from "../status/SystemOverviewPanel";
import { SystemRelevancePermissionsPanel, type RelevanceRouteNavigationRequest } from "../../permissions/SystemRelevancePermissionsPanel";
import {
  SystemPluginsPanel,
  lifecycleOperationLabel,
} from "../plugins/manager/SystemPluginsPanel";
import { SystemProfilesPanel, type SetupProfileRequest } from "../profiles/catalog/SystemProfilesPanel";
import { SystemSkillsPanel } from "../skills/SystemSkillsPanel";
import { UiCloseIcon as CloseIcon, UiRefreshIcon as RefreshIcon, UiTooltip } from "../../ui/UiPrimitives";
import {
  pluginRuntimeInventoryMatchesCandidate,
} from "../plugins/manager/pluginRuntimeReconciliation";
import { type PluginLifecycleNotice, activationLoadFailed, pluginActivationRepair } from "../plugins/manager/pluginLifecyclePresentation";
import { PluginUpdateBatchDialog } from "../plugins/manager/PluginUpdateCheckPanel";
import { DatabasePreparation, preparationFailureMessage } from "../plugins/manager/DatabasePreparation";
import type { RecordPreparationMonitor } from "../../../contracts/plugins/recordPreparation";
import { createPluginUpdateBatch, localPluginUpdates } from "./pluginUpdateBatch";

const MANAGED_RUNTIME_GENERATION_UNCHANGED_MESSAGE =
  "No replacement runtime appeared. Branespace did not retry the command and cannot safely continue on the current runtime. Restart Branespace before continuing.";

export interface SystemSectionRequest {
  readonly id: number;
  readonly section: SystemSection;
  readonly profileDetails?: FunctionToolProfileDetailsRequest;
  readonly routingDetails?: RoutingProfileDetailsRequest;
  readonly pluginId?: string;
  readonly profileCategory?: "run" | "contracts" | "memory";
  readonly memoryCollectionTarget?: MemoryCollectionNavigationTarget;
  readonly permissionCategory?: "query" | "maintenance";
  readonly setupProfileRequest?: SetupProfileRequest;
  readonly routeRequest?: RelevanceRouteNavigationRequest;
  readonly connectionReviewRequest?: ConnectionReviewRequest;
}

export interface SystemInventoryState {
  readonly inventory: PluginInventory | undefined;
  readonly error: string | undefined;
  readonly loading: boolean;
}

const MUTATION_DEADLINE_MS = 8_000;
const CATALOG_DEADLINE_MS = 20_000;
const MANAGED_RUNTIME_VERIFICATION_DEADLINE_MS = 5_000;

interface SystemSurfaceProps {
  managedContexts?: ManagedContextOperations;
  onWorkspaceSelectorMount?: (element: HTMLElement | undefined) => void;
  coreStorage?: CoreStorageOperations;
  nativeStats?: NativeStatsOperations;
  agentDebugger?: AgentDebuggerOperations;
  visible?: boolean;
  embedded?: boolean;
  headerActionsMount?: HTMLElement;
  pluginLifecycle: PluginLifecycleOperations | undefined;
  commandsReconnecting?: boolean;
  reconcileManagedRuntime?: ManagedRuntimeReconciler;
  pluginSettings: PluginSettingsOperations | undefined;
  memoryRebuilds?: MemoryRebuildOperations;
  operationalFailures?: OperationalFailureOperations;
  compositionPresets?: OnboardingOperations;
  agenticHost?: AgenticHostOperations;
  runControls?: RunRequestControlsSource;
  runControlOperations?: RunControlsOperations;
  onOpenRunControls?: () => void;
  onOpenOperationalStatus?: () => void;
  onOpenModuleSettings?: (pluginId: string) => void;
  operationalIssueCount?: number;
  operationalStatusUnavailable?: boolean;
  pluginRegistries?: PluginRegistryOperations;
  pluginPreviews?: PluginPreviewOperations;
  connections?: ConnectionOperations;
  remoteTools?: RemoteToolOperations;
  functionToolProfiles?: FunctionToolProfileOperations;
  routingProfiles?: RoutingProfileOperations;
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
  onPluginChangesSettled?: (pluginIds: readonly string[]) => void;
  onPluginChangeVerified?: (pluginId: string) => void;
  pendingUpdateSetup?: boolean;
  onResumeUpdateSetup?: () => void;
  onCheckAllSetup?: () => void;
  onReviewPluginUpdateSetup?: (pluginId: string) => void;
}

export function SystemSurface(props: SystemSurfaceProps) {
  const [section, setSection] = createSignal<SystemSection>("overview");
  const [connectionSetupRequest, setConnectionSetupRequest] = createSignal<ConnectionToolsSetupRequest>();
  const activeConnectionSetup = () => section() === "connections" ? connectionSetupRequest() : undefined;
  const [connectionProfileRequest, setConnectionProfileRequest] = createSignal<SetupProfileRequest>();
  let connectionSetupRequestId = 0;
  const [consumedProfileDetailsRequest, setConsumedProfileDetailsRequest] = createSignal<number>();
  const [inventory, setInventory] = createSignal<PluginInventory>();
  const [inventoryError, setInventoryError] = createSignal<string>();
  const [settingsCatalog, setSettingsCatalog] =
    createSignal<ActivatedSettingsCatalog>();
  const [settingsCatalogError, setSettingsCatalogError] = createSignal<string>();
  const [profiles, setProfiles] = createSignal<ContractProfileCatalog>();
  const [profilesError, setProfilesError] = createSignal<string>();
  const [systemLoading, setSystemLoading] = createSignal(false);
  const [systemRefreshKey, setSystemRefreshKey] = createSignal(0);
  const [lifecycleBusyPluginId, setLifecycleBusyPluginId] =
    createSignal<string>();
  const [lifecycleError, setLifecycleError] = createSignal<string>();
  const [lifecycleStatus, setLifecycleStatus] = createSignal<PluginLifecycleNotice>();
  const [preparationMonitor, setPreparationMonitor] = createSignal<RecordPreparationMonitor>();
  const [lifecycleFeedbackPluginId, setLifecycleFeedbackPluginId] =
    createSignal<string>();
  const [managedRuntimeReconciliationPending, setManagedRuntimeReconciliationPending] =
    createSignal(false);
  const [managedRuntimeRetryAvailable, setManagedRuntimeRetryAvailable] =
    createSignal(false);
  const [activationConfirmation, setActivationConfirmation] =
    createSignal<string>();
  const [pluginDetailsRequest, setPluginDetailsRequest] = createSignal<{ id: number; pluginId: string }>();
  const [pluginBrowseRequest, setPluginBrowseRequest] = createSignal(0);
  const [pluginListVisible, setPluginListVisible] = createSignal(true);
  const requestPluginList = () => setPluginBrowseRequest(id => id + 1);
  const [profileCategoryRequest, setProfileCategoryRequest] = createSignal<{ id?: number; category: "run" | "contracts" | "memory" }>();
  const [memoryCollectionRequest, setMemoryCollectionRequest] = createSignal<{ id: number; target: MemoryCollectionNavigationTarget }>();
  const [skillsRequest, setSkillsRequest] = createSignal<number>();
  let systemSequence = 0;
  let queryController: AbortController | undefined;
  let lifecycleController: AbortController | undefined;
  let retryManagedRuntimeVerification: (() => Promise<void>) | undefined;
  let siblingHoldRecoveryPending = false;
  let lifecycleSequence = 0;
  let previousSectionRequest = 0;
  let pluginDetailsRequestId = 0;
  let skillsRequestId = 0;
  let previousCoreConfigurationRevision =
    props.coreConfigurationRevision ?? 0;
  let previousPluginLifecycle = props.pluginLifecycle;
  let previouslyVisible = props.visible !== false;
  const updateBatch = createPluginUpdateBatch({
    readInventory: async () => {
      const controller = new AbortController();
      const clearDeadline = startRequestDeadline(controller, CATALOG_DEADLINE_MS);
      try { return await fetchPluginInventory({ signal: controller.signal }); }
      catch { return undefined; }
      finally { clearDeadline(); }
    },
    execute: (plugin, operation) => runPluginLifecycle(plugin, operation, true),
    onSettled: (pluginIds) => props.onPluginChangesSettled?.(pluginIds),
    onVerified: (pluginId) => props.onPluginChangeVerified?.(pluginId),
    canSettle: () => !managedRuntimeReconciliationPending() && props.pluginLifecycle !== undefined,
  });

  onMount(() => {
    void refreshSystem();
  });
  onCleanup(() => {
    systemSequence += 1;
    queryController?.abort();
    lifecycleSequence += 1;
    lifecycleController?.abort();
  });

  createEffect(() => {
    const request = props.sectionRequest;
    if (request !== undefined && request.id !== previousSectionRequest) {
      previousSectionRequest = request.id;
      setConnectionSetupRequest(undefined);
      setConnectionProfileRequest(undefined);
      setSection(request.section);
      if (request.section === "plugins" && !request.pluginId) requestPluginList();
      setPluginDetailsRequest(request.section === "plugins" && request.pluginId
        ? { id: ++pluginDetailsRequestId, pluginId: request.pluginId } : undefined);
      if (request.profileCategory) setProfileCategoryRequest({ id: request.id, category: request.profileCategory });
      setMemoryCollectionRequest(request.section === "profiles" && request.memoryCollectionTarget
        ? { id: request.id, target: request.memoryCollectionTarget } : undefined);
    }
  });

  /** Opens another tab from inside one and moves focus to that tab, as Health's links do. */
  function openSection(next: SystemSection): void {
    setSection(next);
    document.getElementById(`system-tab-${next}`)?.focus();
  }
  function openPlugin(pluginId?: string) {
    openSection("plugins");
    if (!pluginId) requestPluginList();
    if (pluginId) setPluginDetailsRequest({ id: ++pluginDetailsRequestId, pluginId });
  }

  createEffect(() => {
    const visible = props.visible !== false;
    const reopened = visible && !previouslyVisible;
    previouslyVisible = visible;
    if (reopened) void refreshSystem();
  });

  createEffect(() => {
    const revision = props.coreConfigurationRevision ?? 0;
    if (revision === previousCoreConfigurationRevision) return;
    previousCoreConfigurationRevision = revision;
    void refreshSystem();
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

  const registryInventory = () => props.visible !== false && section() === "registries" && props.pluginLifecycle && !props.commandsReconnecting &&
    !managedRuntimeReconciliationPending() && !systemLoading() && !inventoryError() && !lifecycleBusyPluginId() && !updateBatch.running() ? inventory() : undefined;

  function registryInstalled(pluginId: string): void {
    if (activationConfirmation() === pluginId) setActivationConfirmation(undefined);
    void refreshSystem();
  }

  async function refreshSystem(): Promise<PluginInventory | undefined> {
    setSystemRefreshKey((value) => value + 1);
    if (managedRuntimeReconciliationPending()) return undefined;
    const sequence = systemSequence + 1;
    systemSequence = sequence;
    queryController?.abort();
    const controller = new AbortController();
    queryController = controller;
    const clearDeadline = startRequestDeadline(controller, CATALOG_DEADLINE_MS);
    setSystemLoading(true);
    setInventoryError(undefined);
    setSettingsCatalogError(undefined);
    setProfilesError(undefined);
    props.onInventoryStateChange?.({
      inventory: inventory(),
      error: undefined,
      loading: true,
    });
    // The menu needs inventory badges while Settings is closed. The settings
    // schemas and contract catalog belong to the dialog's fresh opening read.
    const includeSettings = props.visible !== false;
    const [inventoryResult, settingsCatalogResult, profilesResult] =
      await Promise.allSettled([
        fetchPluginInventory({ signal: controller.signal }),
        includeSettings ? fetchActivatedSettingsCatalog({ signal: controller.signal }) : settingsCatalog(),
        includeSettings ? fetchContractProfiles({ signal: controller.signal }) : profiles(),
      ]);
    clearDeadline();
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

  async function runPluginLifecycle(
    plugin: PluginLifecycleProjection,
    operation: PluginLifecycleOperation,
    reviewedBatch = false,
  ): Promise<PluginInventory | undefined> {
    const operations = props.pluginLifecycle;
    if (operations === undefined || managedRuntimeReconciliationPending() || lifecycleBusyPluginId() !== undefined || (!reviewedBatch && updateBatch.running())) {
      return;
    }
    if (
      operation === "activate" &&
      !reviewedBatch &&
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
      MUTATION_DEADLINE_MS,
    );
    setLifecycleBusyPluginId(plugin.pluginId);
    setPreparationMonitor(undefined);
    setActivationConfirmation(undefined);
    setLifecycleFeedbackPluginId(undefined);
    setLifecycleError(undefined);
    setLifecycleStatus(undefined);
    siblingHoldRecoveryPending = false;
    retryManagedRuntimeVerification = undefined;
    setManagedRuntimeRetryAvailable(false);
    let keepManagedHold = false;
    let preparationAccepted = false;
    let loadFailed = false;
    const pendingRuntimeMessage = () => preparationAccepted
      ? `Core accepted database preparation for ${plugin.name}. Its activation is awaiting verification. Check again when Core reconnects.`
      : loadFailed
      ? "Core recorded activation but could not load this plugin. The workspace remains locked. You can retry verification or restart Branespace and review the plugin."
      : "Branespace could not verify the plugin change. The workspace remains locked. You can retry verification without repeating the command. If this continues, quit and reopen Branespace to review the plugin.";
    let sourceChangedDuringVerification = false;
    const completionMessage = operation === "uninstall" ? `${plugin.name} was uninstalled.`
      : `${lifecycleOperationLabel(operation, plugin)} completed for ${plugin.pluginId}.`;
    const sourceChangedMessage = "The plugin source changed during this update. Restart Branespace, then review this plugin's current release before making another change.";
    let verifiedInventory: PluginInventory | undefined;
    let verify: ManagedRuntimeReconciliationRequest["verify"] = async () => false;

    try {
      const invoke = {
        install: operations.installPlugin,
        enable: operations.enablePlugin,
        disable: operations.disablePlugin,
        uninstall: operations.uninstallPlugin,
        activate: operations.activatePlugin,
      }[operation];
      const reconcile = props.reconcileManagedRuntime;
      const shouldCoordinate = reconcile !== undefined;
      verify = async (reader, runtimeGenerationId, result) => {
        sourceChangedDuringVerification = false;
        loadFailed = false;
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
        const currentPlugin = refreshed.entries.find((entry) => entry.pluginId === plugin.pluginId);
        loadFailed = activationLoadFailed(refreshed, runtimeGenerationId, currentPlugin, result);
        sourceChangedDuringVerification = refreshed.runtimeStarted && refreshed.runtimeGenerationId === runtimeGenerationId
          && refreshed.sourceErrorCount === 0 && refreshed.sourceConflictCount === 0
          && currentPlugin?.sourceDiscovered === true && plugin.sourceDiscovered
          && currentPlugin.sourceVersion !== null && currentPlugin.sourceManifestDigest !== null
          && (currentPlugin.sourceVersion !== plugin.sourceVersion || currentPlugin.sourceManifestDigest !== plugin.sourceManifestDigest);
        const verified = pluginRuntimeInventoryMatchesCandidate(
          refreshed,
          runtimeGenerationId,
          plugin,
          operation,
          result,
        );
        if (verified) verifiedInventory = refreshed;
        return verified;
      };
      let result: PluginLifecycleMutationResult | undefined;
      let responseLost = false;
      let runtimeResolution: "verified" | "full_restart_recovered" = "verified";
      let recoveryNoticeMessage: string | undefined;
      if (shouldCoordinate && reconcile !== undefined) {
        enterManagedRuntimeReconciliation();
        setLifecycleFeedbackPluginId(plugin.pluginId);
        const action = {
          install: "Installing", enable: "Enabling", disable: "Disabling", uninstall: "Uninstalling",
          activate: plugin.activated ? "Reloading" : "Activating",
        }[operation];
        setLifecycleStatus({ kind: "progress", message: `${action} ${plugin.name}…` });
        const outcome = await reconcile({
          kind: "mutation",
          operation,
          options: { plugin, signal: controller.signal },
          onPreparationStop: reviewedBatch ? updateBatch.stopPreparation : undefined,
          onPreparationAccepted: (monitor) => {
            if (sequence !== lifecycleSequence) return;
            preparationAccepted = true;
            setPreparationMonitor(monitor);
            setLifecycleStatus({ kind: "progress", message: `Preparing the database for ${plugin.name}. Waiting for Core to reconnect…` });
            if (reviewedBatch) updateBatch.preparing(plugin.pluginId);
          },
          verify,
        });
        setManagedRuntimeReconciliationPending(false);
        if (outcome.resolution === "preparation_interrupted") {
          setLifecycleStatus({ kind: "info", message: outcome.phase === "failed" ? preparationFailureMessage(outcome.reason, true)
            : "Preparation was stopped. The release is installed and enabled. Choose Activate to resume." });
          if (reviewedBatch) updateBatch.preparationInterrupted(plugin.pluginId, outcome.phase, outcome.reason === "approval_changed");
          await refreshSystem();
          return;
        }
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
        setLifecycleStatus({ kind: "info", message: recoveryNoticeMessage });
        await refreshSystem();
      } else if (responseLost) {
        setLifecycleFeedbackPluginId(plugin.pluginId);
        setLifecycleStatus({ kind: "success", message: "Branespace reconnected and verified the requested runtime state." });
        await refreshSystem();
      } else if (result === undefined) {
        throw new Error("Plugin lifecycle result is unavailable.");
      } else if (result.preparationAccepted && !shouldCoordinate) {
        enterManagedRuntimeReconciliation();
        keepManagedHold = true;
        setLifecycleFeedbackPluginId(plugin.pluginId);
        setLifecycleError(
          "Database preparation was accepted, but activation has not been verified. Restart Branespace and review this plugin before making another change.",
        );
        return;
      } else if (result.failureCode !== null || result.activated === false) {
        setLifecycleStatus(undefined);
        await refreshSystem();
        setLifecycleFeedbackPluginId(plugin.pluginId);
        const repair = result.failureCode === "activation_runtime_artifact_drift"
          ? pluginActivationRepair(result.failureCode) : undefined;
        setLifecycleError(
          repair ? `${repair.title}. ${repair.nextStep}` : result.failureDetail ??
            `Branespace rejected activation (${result.failureCode ?? "unknown failure"}).`,
        );
        return;
      } else if (result.runtimeReconciliation === "managed_reconnect") {
        setLifecycleFeedbackPluginId(plugin.pluginId);
        setLifecycleStatus({ kind: "success", message: `${completionMessage} Branespace reconnected with the verified runtime.` });
        await refreshSystem();
      } else {
        await refreshSystem();
        const restart =
          result.runtimeReconciliation === "manual_development_restart"
            ? " Restart Branespace to apply this plugin change."
            : "";
        setLifecycleFeedbackPluginId(plugin.pluginId);
        setLifecycleStatus({ kind: "success", message: `${completionMessage}${restart}` });
      }
      if (runtimeResolution === "full_restart_recovered" || result?.runtimeReconciliation === "manual_development_restart") return;
      const current = verifiedInventory ?? inventory();
      if (current && pluginRuntimeInventoryMatchesCandidate(current, current.runtimeGenerationId, plugin, operation, result)) {
        if (!reviewedBatch && operation !== "disable" && operation !== "uninstall") {
          props.onPluginChangeVerified?.(plugin.pluginId);
          if (operation === "activate") props.onPluginChangesSettled?.([plugin.pluginId]);
        }
        return current;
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
        if (reconcile !== undefined && !sourceChangedDuringVerification) {
          retryManagedRuntimeVerification = async () => {
            loadFailed = false;
            setLifecycleBusyPluginId(plugin.pluginId);
            setLifecycleError(undefined);
            setLifecycleStatus({ kind: "progress", message: `Verifying ${plugin.name}…` });
            try {
              const outcome = await reconcile({
                kind: "verification",
                verify,
              });
              if (outcome.resolution === "preparation_interrupted") {
                keepManagedHold = false;
                setManagedRuntimeReconciliationPending(false);
                setManagedRuntimeRetryAvailable(false);
                retryManagedRuntimeVerification = undefined;
                setPreparationMonitor(undefined);
                setLifecycleStatus({ kind: "info", message: outcome.phase === "failed" ? preparationFailureMessage(outcome.reason, true)
                  : "Preparation was stopped. Choose Activate to resume." });
                if (reviewedBatch) updateBatch.preparationInterrupted(plugin.pluginId, outcome.phase, outcome.reason === "approval_changed");
                await refreshSystem();
                return;
              }
              if (reviewedBatch && outcome.resolution === "verified" && verifiedInventory) {
                updateBatch.recordVerified(plugin.pluginId, verifiedInventory);
              }
              retryManagedRuntimeVerification = undefined;
              setManagedRuntimeRetryAvailable(false);
              setManagedRuntimeReconciliationPending(false);
              if (reviewedBatch) updateBatch.settle();
              if (outcome.resolution === "full_restart_recovered") {
                setLifecycleStatus({ kind: "info", message: outcome.recoveryNotice.message });
              } else if (outcome.responseLost) {
                setLifecycleStatus({ kind: "success", message: "Branespace reconnected and verified the requested runtime state." });
              } else {
                setLifecycleStatus({ kind: "success", message: `${completionMessage} Branespace reconnected with the verified runtime.` });
              }
              await refreshSystem();
              if (outcome.resolution === "verified" && verifiedInventory && !reviewedBatch && operation !== "disable" && operation !== "uninstall") {
                props.onPluginChangeVerified?.(plugin.pluginId);
                if (operation === "activate") props.onPluginChangesSettled?.([plugin.pluginId]);
              }
            } catch (retryError) {
              setLifecycleStatus(undefined);
              if (retryError instanceof ManagedRuntimeGenerationUnchangedError) {
                retryManagedRuntimeVerification = undefined;
                setManagedRuntimeRetryAvailable(false);
                setLifecycleError(MANAGED_RUNTIME_GENERATION_UNCHANGED_MESSAGE);
              } else if (sourceChangedDuringVerification) {
                retryManagedRuntimeVerification = undefined;
                setManagedRuntimeRetryAvailable(false);
                setLifecycleError(sourceChangedMessage);
              } else {
                setLifecycleError(
                  retryError instanceof ManagedRuntimeReconciliationPendingError
                    ? pendingRuntimeMessage()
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
          sourceChangedDuringVerification ? sourceChangedMessage : pendingRuntimeMessage(),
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
        if (!keepManagedHold) setPreparationMonitor(undefined);
        setLifecycleBusyPluginId(undefined);
      }
    }
  }

  const refreshControl = () => (
    <UiTooltip label="Refresh settings and plugin status from Branespace">
      {(descriptionId) => (
        <Button variant="quiet"
          class="br-icon-button system-icon-action"
          type="button"
          aria-label="Refresh system settings"
          aria-describedby={descriptionId}
          disabled={systemLoading() || managedRuntimeReconciliationPending() || updateBatch.running()}
          onClick={() => {
            if (section() === "plugins" && pluginListVisible()) requestPluginList();
            void refreshSystem();
          }}
        >
          <RefreshIcon />
        </Button>
      )}
    </UiTooltip>
  );

  const moduleName = (pluginId: string) =>
    inventory()?.entries.find(entry => entry.pluginId === pluginId)?.name;
  const batchFeedbackCurrent = () => updateBatch.state()?.interruptedPluginId !== undefined
    && updateBatch.state()?.interruptedPluginId === lifecycleFeedbackPluginId();

  return (
    <Tabs as="section" class="br-tabs system-surface" value={section()}
      onChange={(value) => {
        setSection(value as SystemSection);
        if (value === "plugins") requestPluginList();
      }}
      aria-label={props.embedded ? "Settings sections" : undefined} aria-labelledby={props.embedded ? undefined : "system-surface-title"}>
      <Show when={!props.embedded}>
      <header class="system-surface__hero">
        <div>
          <h2 id="system-surface-title">Branespace Settings</h2>
        </div>
        <div class="system-surface__hero-actions">
          {refreshControl()}
          <Show when={props.onClose !== undefined}>
            <UiTooltip label="Close settings">
              {(descriptionId) => (
                <Button variant="quiet"
                  class="br-icon-button system-icon-action"
                  type="button"
                  aria-label="Close system settings"
                  aria-describedby={descriptionId}
                  onClick={() => props.onClose?.()}
                >
                  <CloseIcon />
                </Button>
              )}
            </UiTooltip>
          </Show>
        </div>
      </header>
      </Show>
      <Show when={props.embedded && props.headerActionsMount} keyed>
        {(mount) => <Portal mount={mount}>{refreshControl()}</Portal>}
      </Show>

      <Tabs.List class="br-tab-list system-tabs" aria-label="System sections">
        <For each={SYSTEM_SECTIONS}>
          {(item) => (
            <Tabs.Trigger value={item.id}
              id={`system-tab-${item.id}`}
              class="br-tab system-tab"
              aria-controls={`system-panel-${item.id}`}
            >
              {item.label}
            </Tabs.Trigger>
          )}
        </For>
        <Tabs.Indicator class="br-tab-indicator" />
      </Tabs.List>

      <SystemPanel id="overview" active={props.visible !== false && section() === "overview"}>
        <SystemOverviewPanel
          nativeStats={props.nativeStats}
          refreshKey={systemRefreshKey()}
          active={props.visible !== false && section() === "overview"}
          inventory={inventory()}
          inventoryError={inventoryError()}
          settingsCatalog={settingsCatalog()}
          profiles={profiles()}
          loading={systemLoading()}
        />
      </SystemPanel>

      <SystemPanel id="health" active={props.visible !== false && section() === "health"}>
        <SystemHealthPanel active={props.visible !== false && section() === "health"}
          refreshKey={systemRefreshKey()} onOpenOperationalStatus={props.onOpenOperationalStatus}
          operationalIssueCount={props.operationalIssueCount}
          operationalStatusUnavailable={props.operationalStatusUnavailable}
          inventory={inventory()} inventoryLoading={systemLoading()}
          onRefresh={() => void refreshSystem()}
          onOpenPlugins={openPlugin} />
      </SystemPanel>

      <SystemPanel id="plugins" active={props.visible !== false && section() === "plugins"}>
        <Show when={!updateBatch.state() && preparationMonitor()}>{(monitor) => <DatabasePreparation monitor={monitor()} />}</Show>
        <SystemPluginTabs detailsRequestId={pluginDetailsRequest()?.id} skillsRequestId={skillsRequest()}
          browseRequest={pluginBrowseRequest()} onListVisible={setPluginListVisible} onBrowse={requestPluginList}
          skillsAvailable={props.pluginLifecycle?.skills !== undefined}
          skills={<Show when={props.pluginLifecycle?.skills}>{(operations) =>
            <SystemSkillsPanel operations={operations()} inventory={inventory()} onChanged={() => { void refreshSystem(); }} />
          }</Show>}>
          <SystemPluginsPanel
            detailsRequest={props.visible !== false && section() === "plugins" ? pluginDetailsRequest() : undefined}
            authorityAvailable={props.pluginLifecycle !== undefined}
            runtimeReconciliationPending={managedRuntimeReconciliationPending() || props.commandsReconnecting}
            registryOperations={props.pluginRegistries}
            active={props.visible !== false && section() === "plugins" && pluginListVisible()}
            browseRequest={pluginBrowseRequest()} onRegistryInstalled={registryInstalled}
            onManageRegistries={() => openSection("registries")}
            previewOperations={props.pluginPreviews}
            settingsCatalog={settingsCatalog()}
            contractProfiles={profiles()}
            skillOperations={props.pluginLifecycle?.skills}
            onOpenModuleSettings={props.onOpenModuleSettings}
            onOpenConnections={() => openSection("connections")}
            onOpenContracts={() => { setProfileCategoryRequest({ category: "contracts" }); openSection("profiles"); }}
            onOpenSkills={() => setSkillsRequest(++skillsRequestId)}
            inventory={inventory()}
            error={inventoryError()}
            loading={systemLoading()}
            busyPluginId={lifecycleBusyPluginId()}
            updateBatchRunning={updateBatch.running()}
            localUpdateCount={inventoryError() ? 0 : localPluginUpdates(inventory()).length}
            onUpdateAll={() => updateBatch.review(inventory())}
            pendingUpdateSetup={props.pendingUpdateSetup}
            onResumeUpdateSetup={props.onResumeUpdateSetup}
            onCheckAllSetup={props.onCheckAllSetup}
            onReviewPluginUpdateSetup={props.onReviewPluginUpdateSetup}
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
              if (lifecycleFeedbackPluginId() !== pluginId || lifecycleBusyPluginId() === pluginId
                || managedRuntimeReconciliationPending()) return;
              setLifecycleFeedbackPluginId(undefined);
              setLifecycleError(undefined);
              setLifecycleStatus(undefined);
            }}
          />
        </SystemPluginTabs>
      </SystemPanel>

      <SystemPanel id="registries" active={props.visible !== false && section() === "registries"}>
        <RegistryManager operations={props.pluginRegistries} context="system"
          inventory={registryInventory()}
          onInstalled={registryInstalled} onReady={plugin => openPlugin(plugin.pluginId)} />
      </SystemPanel>

      <SystemPanel id="connections" active={props.visible !== false && section() === "connections"}>
        <SystemConnectionsPanel
          authorityAvailable={props.connections !== undefined}
          operations={props.connections}
          remoteTools={props.remoteTools}
          catalog={settingsCatalog()}
          catalogError={settingsCatalogError()}
          catalogLoading={systemLoading()}
          refreshRevision={props.coreConfigurationRevision ?? 0}
          setupRequest={activeConnectionSetup()}
          reviewRequest={props.visible !== false && section() === "connections" ? props.sectionRequest?.connectionReviewRequest : undefined}
          onReviewClose={props.onClose}
          profileOperations={props.functionToolProfiles}
          onOpenProfiles={destination => {
            setConnectionProfileRequest(destination && {
              id: crypto.randomUUID(), profileId: destination.profile.presetId,
              expectedRevision: destination.profile.revision, family: destination.profile.family,
              mode: "edit", toolConnection: destination.target,
            });
            setProfileCategoryRequest({ category: "run" });
            openSection("profiles");
          }}
          onOpenPlugins={() => openPlugin()}
        />
      </SystemPanel>

      <SystemPanel id="managed-hosts" active={props.visible !== false && section() === "managed-hosts"}>
        <SystemManagedHostsPanel operations={props.managedContexts} storage={props.coreStorage} onOpenRegistries={() => setSection("registries")}
          onWorkspaceSelectorMount={props.onWorkspaceSelectorMount}
          active={props.visible !== false && section() === "managed-hosts"} refreshKey={systemRefreshKey()} />
      </SystemPanel>

      <SystemPanel id="browsers" active={props.visible !== false && section() === "browsers"}>
        <SystemBrowsersPanel operations={props.browserBindings} />
      </SystemPanel>

      <SystemPanel
        id="data-authority"
        active={props.visible !== false && section() === "data-authority"}
      >
        <SystemDomainRecordAuthoritiesPanel
          authorityAvailable={props.domainRecordAuthorities !== undefined}
          operations={props.domainRecordAuthorities}
          refreshRevision={props.coreConfigurationRevision ?? 0}
          moduleName={moduleName}
          onOpenConnections={() => setSection("connections")}
          onOpenModuleSettings={(pluginId) => props.onOpenModuleSettings?.(pluginId)}
        />
      </SystemPanel>

      <SystemPanel id="permissions" active={props.visible !== false && section() === "permissions"}>
        <SystemRelevancePermissionsPanel
          active={section() === "permissions"}
          authorityAvailable={props.relevanceAuthorizations !== undefined}
          operations={props.relevanceAuthorizations}
          focus={props.relevanceAuthorizationFocus}
          routeRequest={props.visible !== false && section() === "permissions" ? props.sectionRequest?.routeRequest : undefined}
          onRouteClose={props.onClose}
          categoryRequest={props.sectionRequest?.section === "permissions" && props.sectionRequest.permissionCategory
            ? { id: props.sectionRequest.id, category: props.sectionRequest.permissionCategory } : undefined}
          moduleName={moduleName}
          onAuthorizationChanged={props.onRelevanceAuthorizationChanged}
          onOpenModuleSettings={props.onOpenModuleSettings}
          onOpenDataAuthority={() => setSection("data-authority")}
          onOpenPlugins={() => setSection("plugins")}
        />
      </SystemPanel>

      <SystemPanel id="profiles" active={props.visible !== false && section() === "profiles"}>
        <SystemProfilesPanel
          pluginInventory={inventoryError() ? undefined : inventory()}
          onOpenPlugin={openPlugin}
          setupProfileRequest={props.visible !== false && section() === "profiles" ? connectionProfileRequest() ?? props.sectionRequest?.setupProfileRequest : undefined}
          onSetupProfileClose={() => {
            const target = connectionProfileRequest()?.toolConnection;
            setConnectionProfileRequest(undefined);
            if (target) {
              setConnectionSetupRequest({ id: ++connectionSetupRequestId, ...target });
              openSection("connections");
            } else props.onClose?.();
          }}
          refreshRevision={props.coreConfigurationRevision}
          runControls={props.runControls}
          runControlOperations={props.runControlOperations}
          categoryRequest={profileCategoryRequest()}
          memoryCollectionRequest={memoryCollectionRequest()}
          onOpenRunControls={props.onOpenRunControls}
          onOpenConnectionTools={target => {
            setConnectionProfileRequest(undefined);
            setConsumedProfileDetailsRequest(props.sectionRequest?.id);
            setConnectionSetupRequest({ id: ++connectionSetupRequestId, ...target });
            setSection("connections");
          }}
          profileDetailsRequest={props.visible !== false && section() === "profiles" && props.sectionRequest?.id !== consumedProfileDetailsRequest() && props.sectionRequest?.profileDetails
            ? { id: props.sectionRequest.id, target: props.sectionRequest.profileDetails } : undefined}
          onProfileDetailsClose={props.onClose}
          routingProfiles={props.routingProfiles}
          onOpenModuleSettings={props.onOpenModuleSettings}
          routingDetailsRequest={props.visible !== false && section() === "profiles" && props.sectionRequest?.id !== consumedProfileDetailsRequest() && props.sectionRequest?.routingDetails
            ? { id: String(props.sectionRequest.id), target: props.sectionRequest.routingDetails } : undefined}
          memoryRebuilds={props.memoryRebuilds}
          operationalFailures={props.operationalFailures}
          pluginSettings={props.pluginSettings}
          settingsCatalog={settingsCatalog()}
          profiles={profiles()}
          error={profilesError()}
          loading={systemLoading()}
          operations={props.compositionPresets}
          functionTools={{ profiles: props.functionToolProfiles, remoteTools: props.remoteTools, connections: props.connections, grants: props.functionToolGrants }}
          agentDebugger={props.agentDebugger}
          agenticHost={props.agenticHost}
          onRunProfilesChanged={props.onRunProfilesChanged}
        />
      </SystemPanel>
      <Show when={updateBatch.state()}>{(batch) => <PluginUpdateBatchDialog
        state={batch()} onConfirm={() => void updateBatch.start()} onClose={updateBatch.close}
        preparation={preparationMonitor()}
        lifecycleError={batchFeedbackCurrent() ? lifecycleError() : undefined}
        lifecycleStatus={batchFeedbackCurrent() && lifecycleBusyPluginId() !== undefined ? lifecycleStatus()?.message : undefined}
        verificationAvailable={batchFeedbackCurrent() && managedRuntimeRetryAvailable()}
        verificationBusy={lifecycleBusyPluginId() !== undefined}
        onVerify={() => { void retryManagedRuntimeVerification?.(); }}
        onInspect={(pluginId) => {
          updateBatch.closeForInspection();
          setSection("plugins");
          setPluginDetailsRequest({ id: ++pluginDetailsRequestId, pluginId });
        }}
      />}</Show>
    </Tabs>
  );
}
