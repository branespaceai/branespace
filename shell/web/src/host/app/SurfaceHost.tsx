import type { CoreStorageOperations } from "../../contracts/onboarding/coreStorage";
import { WindowsPowerShellSetup } from "../onboarding/computer/WindowsPowerShellSetup";
import type { WindowsShellProfile } from "../../contracts/onboarding/onboarding";
import type { ManagedContextOperations } from "../../contracts/onboarding/managedContexts";
import type { ManagedQueueOperations } from "../../contracts/onboarding/managedQueue";
import type { ManagedConversationOperations } from "../../contracts/onboarding/managedConversations";
import { WorkspaceContextHost } from "../workspace/managed/WorkspaceContextHost";
import type { SchedulerOperations } from "../../contracts/agents/scheduling";
import type { RoutingProfileOperations } from "../../contracts/routing/routingProfiles";
import type { OpenRoutingProfileDetails } from "../../contracts/routing/profileNavigation";
import type { RelevanceIndexOperations } from "../../contracts/relevance/reindex";
import { createIndexingController, type IndexingController } from "../indexing/controller";
import { IndexingDialog } from "../indexing/IndexingDialog";
import type { NativeStatsOperations } from "../../contracts/statistics/tokenUsage";
import type { AgentDebuggerOperations } from "../../contracts/agents/agentDebugger";
import { BraneMark, Button, DialogWindow } from "@brane-uikit";
import { SystemMenu } from "./SystemMenu";
import { AboutDialog } from "./AboutDialog";
import { RestartDialog } from "./RestartDialog";
import { applyShellAppearance, savedShellAppearance, saveShellAppearance, resolvedSkin, type ShellAppearance } from "../appearance/appearance";
import type { MemoryCollectionNavigationTarget, MemoryRebuildOperations } from "../../contracts/memory/memoryRebuild";
import type { FeedbackOperations } from "../../contracts/feedback/feedback";
import {
  Show,
  createEffect,
  createMemo,
  createSignal,
  on,
  onCleanup,
  onMount,
  type JSX,
} from "solid-js";

import type { AgenticHostOperations } from "../../contracts/agents/agentic";
import { agenticRuntimeOperations } from "../../bridge/agents/agenticClient";
import type { CapabilityModelOptionsOperations } from "../ui/CapabilityModelSelector";
import type { BrowserBindingOperations } from "../../bridge/governance/authority/browserBindingClient";
import type { TrustedCommandOperations } from "../../bridge/governance/authority/trustedShellSession";
import type { DomainRecordOperations } from "../../contracts/records/domainRecords";
import type { SpatialSemanticRecordOperations } from "../../contracts/relevance/spatial";
import type { BundledSystemModuleRegistration } from "../../composition/systemModules";
import type { PluginSettingsOperations } from "../../contracts/plugins/pluginSettings";
import type { UpdateSetupItem, UpdateSetupOperations } from "../../contracts/plugins/updateSetup";
import { createUpdateSetupController } from "../system/updateSetup/controller";
import { FinishUpdateSetup } from "../system/updateSetup/FinishUpdateSetup";
import { needsToolSelectionReview } from "../system/updateSetup/profileRenewal";
import type {
  ManagedRuntimeReconciler,
  PluginLifecycleOperations,
} from "../../contracts/plugins/pluginLifecycle";
import type { PluginRegistryOperations } from "../../contracts/plugins/pluginRegistry";
import type { PluginPreviewOperations } from "../../contracts/plugins/pluginSystem";
import type { PluginViewOperations } from "../../contracts/plugins/pluginViews";
import type { ChannelSetupOperations } from "../../contracts/channels/channelSetup";
import type { ConnectionOperations } from "../../contracts/connections/connections";
import { fetchActivatedSettingsCatalog } from "../../bridge/plugins/pluginSystemClient";
import type { RemoteToolOperations } from "../../contracts/connections/remoteTools";
import type { FunctionToolProfileOperations } from "../../contracts/functionTools/functionTools";
import type { FunctionToolGrantOperations } from "../../contracts/functionTools/functionToolGrants";
import type { OpenFunctionToolProfileDetails } from "../../contracts/functionTools/profileNavigation";
import type { RunControlsOperations, RunRequestControlsSource } from "../../contracts/agents/runRequestControls";
import { RunControlsDialog } from "../runControls/RunControlsDialog";
import type { SystemModuleOpenRequest } from "../../composition/systemModules";
import type { DomainRecordAuthorityOperations } from "../../contracts/records/domainRecordAuthorities";
import type { RelevanceAuthorizationOperations } from "../../contracts/relevance/relevanceAuthorizations";
import type {
  OnboardingOperations,
} from "../../contracts/onboarding/onboarding";
import {
  ShellCompositionWorkspace,
  type WorkspaceCommand,
  type WorkspaceCommandRequest,
  type WorkspaceUtilityState,
} from "../workspace/composition/ShellCompositionWorkspace";
import { OnboardingWizard } from "../onboarding/wizard/OnboardingWizard";
import {
  SystemSurface,
  type SystemInventoryState,
  type SystemSection,
  type SystemSectionRequest,
} from "../system/composition/SystemSurface";
import { SystemModuleHost } from "../system/composition/SystemModuleHost";
import { DeclaredModuleHost, type DeclaredModuleOpenRequest } from "../system/modules/DeclaredModuleHost";
import type { DefaultConnectionCredentialOperations } from "../../contracts/connections/defaultConnectionCredential";
import { hasLocalPluginReleaseDifference } from "../system/plugins/manager/pluginReleasePresentation";
import { OperationalStatus } from "../operational/OperationalStatus";
import type { OperationalFailureOperations } from "../../bridge/operational/types";
import type { NotificationOperations } from "../../contracts/operational/notifications";
import { NotificationCenter } from "../notifications/NotificationCenter";
import { createDesktopNotifications } from "../notifications/desktop";
import type { NotificationUnreadState } from "../notifications/controller";

type ModuleSettingsSource = "operational-status" | "settings" | "update-setup";

interface SurfaceHostProps {
  restartRuntime?: (signal?: AbortSignal) => Promise<void>;
  relevanceIndexes?: RelevanceIndexOperations;
  managedContexts?: ManagedContextOperations;
  managedConversations?: ManagedConversationOperations;
  managedQueue?: ManagedQueueOperations;
  coreStorage?: CoreStorageOperations;
  nativeStats?: NativeStatsOperations;
  agentDebugger?: AgentDebuggerOperations;
  defaultConnectionCredentials?: DefaultConnectionCredentialOperations;
  pluginSettings: PluginSettingsOperations | undefined;
  updateSetup?: UpdateSetupOperations;
  updateSetupPreferenceScope?: string;
  memoryRebuilds?: MemoryRebuildOperations;
  pluginLifecycle: PluginLifecycleOperations | undefined;
  reconcileManagedRuntime?: ManagedRuntimeReconciler;
  agenticHost: AgenticHostOperations | undefined;
  domainRecords?: DomainRecordOperations | undefined;
  spatialSemanticRecords?: SpatialSemanticRecordOperations | undefined;
  feedback?: FeedbackOperations | undefined;
  operationalFailures?: OperationalFailureOperations;
  notifications?: NotificationOperations;
  onboarding: (OnboardingOperations & PluginLifecycleOperations) | undefined;
  pluginRegistries: PluginRegistryOperations | undefined;
  pluginPreviews?: PluginPreviewOperations;
  pluginViews?: PluginViewOperations | undefined;
  channels?: ChannelSetupOperations;
  connections?: ConnectionOperations | undefined;
  remoteTools?: RemoteToolOperations | undefined;
  functionToolProfiles?: FunctionToolProfileOperations | undefined;
  routingProfiles?: RoutingProfileOperations;
  scheduler?: SchedulerOperations;
  functionToolGrants?: FunctionToolGrantOperations | undefined;
  browserBindings?: Partial<BrowserBindingOperations> | undefined;
  domainRecordAuthorities?: DomainRecordAuthorityOperations | undefined;
  relevanceAuthorizations?: RelevanceAuthorizationOperations | undefined;
  recoveryRegion?: JSX.Element;
  interruptedPluginId?: string;
  workspaceCommands?: TrustedCommandOperations | undefined;
  workspaceAuthorityState?: "active" | "locked" | "suspended";
  systemModules?: readonly BundledSystemModuleRegistration[];
  runControls?: RunRequestControlsSource;
  runControlOperations?: RunControlsOperations;
}

const SHELL_POPUP_MENU_SELECTOR = [
  ".plugin-info-popover",
  ".entity-card-menu",
].join(", ");

export function ProductSurfaceHost(props: SurfaceHostProps) {
  const moduleModelOptions = createMemo<CapabilityModelOptionsOperations | undefined>(() => {
    const view = props.agenticHost?.bindAgenticView({ moduleId: "ai.branespace.shell.system", viewId: "module-settings" });
    return view ? {
      listProviders: agenticRuntimeOperations.listProviders,
      listModelOptions: (providerId, options) => view.listModelOptions(providerId, options),
      listProviderAccountModels: (providerId, options) => view.listProviderAccountModels(providerId, options),
      listEmbeddingModelOptions: (providerId, options) => view.listEmbeddingModelOptions(providerId, options),
    } : undefined;
  });
  const [systemOpen, setSystemOpen] = createSignal(false);
  const [systemDialogReady, setSystemDialogReady] = createSignal(false);
  const systemVisible = () => systemOpen() && systemDialogReady();
  const [systemHeaderActionsMount, setSystemHeaderActionsMount] = createSignal<HTMLElement>();
  const [systemMenuOpen, setSystemMenuOpen] = createSignal(false);
  const [aboutOpen, setAboutOpen] = createSignal(false);
  const [restartOpen, setRestartOpen] = createSignal(false);
  const [notificationsOpen, setNotificationsOpen] = createSignal(false);
  const desktopNotifications = createDesktopNotifications();
  const [notificationUnread, setNotificationUnread] = createSignal<NotificationUnreadState>({ count: undefined, unavailable: true });
  const [runControlsOpen, setRunControlsOpen] = createSignal(false);
  const [shellReview, setShellReview] = createSignal<WindowsShellProfile>();
  const [shellSaving, setShellSaving] = createSignal(false);
  const [workspaceTabsMount, setWorkspaceTabsMount] =
    createSignal<HTMLElement>();
  const [workspaceSelectorMount, setWorkspaceSelectorMount] = createSignal<HTMLElement>();
  const [managedWorkspaceSelected, setManagedWorkspaceSelected] = createSignal(false);
  const [workspaceRequest, setWorkspaceRequest] =
    createSignal<WorkspaceCommandRequest>();
  const [workspaceState, setWorkspaceState] =
    createSignal<WorkspaceUtilityState>({
      archiveDialogOpen: false,
      archivedSessionCount: 0,
      busy: false,
      safeMode: false,
      spatialEnabled: false,
    });
  const [systemSectionRequest, setSystemSectionRequest] =
    createSignal<SystemSectionRequest>();
  const [declaredModuleRequest, setDeclaredModuleRequest] =
    createSignal<DeclaredModuleOpenRequest & { source: ModuleSettingsSource }>();
  const [moduleRequest] = createSignal<SystemModuleOpenRequest>();
  const [moduleNavigationUnavailable, setModuleNavigationUnavailable] = createSignal(false);
  const [onboardingRequest, setOnboardingRequest] = createSignal<number>();
  const [coreConfigurationRevision, setCoreConfigurationRevision] = createSignal(0);
  const [relevanceAuthorizationRevision, setRelevanceAuthorizationRevision] =
    createSignal(0);
  const [preferredInferencePresetId, setPreferredInferencePresetId] =
    createSignal<string>();
  const [moduleInventoryState, setModuleInventoryState] =
    createSignal<SystemInventoryState>({
      inventory: undefined,
      error: undefined,
      loading: true,
    });
  let completeSetupStep: (() => void) | undefined;
  const indexing: IndexingController = createIndexingController({
    relevance: () => props.relevanceIndexes,
    memory: () => props.memoryRebuilds,
    settings: () => props.pluginSettings,
    profiles: () => props.onboarding,
    providers: async signal => {
      const catalog = await agenticRuntimeOperations.listProviders({ signal });
      return [...(catalog.memoryRevectorizeProviders ?? []), ...(catalog.embeddingProviders ?? [])];
    },
    enabled: () => props.relevanceIndexes !== undefined && props.workspaceAuthorityState !== "suspended" &&
      props.workspaceAuthorityState !== "locked" && !workspaceState().safeMode,
    reviewedWithUpdate: entry => updateSetup.coversIndexReview(entry),
  });
  const updateSetup = createUpdateSetupController({
    indexes: indexing,
    preferenceScope: () => props.updateSetupPreferenceScope,
    operations: () => props.updateSetup,
    connectionServices: () => props.connections && ({ connections: props.connections, catalog: fetchActivatedSettingsCatalog }),
    renewalServices: () => props.functionToolProfiles && ({ profiles: props.functionToolProfiles, remote: props.remoteTools, native: props.onboarding, listModelOptions: moduleModelOptions()?.listModelOptions }),
    settingsServices: () => props.pluginSettings && ({ settings: props.pluginSettings, release(pluginId) {
      const inventory = moduleInventoryState().inventory;
      const item = inventory?.entries.find(row => row.pluginId === pluginId && row.activated && row.installed && row.enabled);
      if (item?.lifecycleVersion && item.lifecycleVersion === item.sourceVersion && item.sourceManifestDigest) {
        return { version: item.lifecycleVersion, digest: item.sourceManifestDigest };
      }
    } }),
    controls: () => props.runControls,
    enabled: () => props.workspaceAuthorityState !== "locked" && props.workspaceAuthorityState !== "suspended" && !workspaceState().safeMode,
    focus: () => relevanceAuthorizationFocus(),
    onOpen: openUpdateSetupStep,
    onProfilesChanged: () => publishCoreConfigurationChange(),
  });
  createEffect(() => {
    props.updateSetup; props.workspaceAuthorityState;
    // Review handles belong to one live authority. Return and inspect afresh
    // after replacement rather than keeping a child bound to the old client.
    if (completeSetupStep) {
      setSystemOpen(false); setSystemSectionRequest(undefined); finishSetupStep();
    }
  });
  createEffect(() => { if (updateSetup.opened()) indexing.close(); });
  const canReviewWindowsShell = createMemo(() => !!props.onboarding?.windowsPowerShell &&
    !managedWorkspaceSelected() && !workspaceState().safeMode &&
    props.workspaceAuthorityState !== "locked" && props.workspaceAuthorityState !== "suspended");
  createEffect(on([() => props.onboarding?.windowsPowerShell, canReviewWindowsShell],
    () => setShellReview(undefined), { defer: true }));
  const indexingName = (id: string) => moduleInventoryState().inventory?.entries.find(item => item.pluginId === id)?.name ?? id;
  const localReleaseDifferenceCount = createMemo(
    () =>
      moduleInventoryState().inventory?.entries.filter(
        hasLocalPluginReleaseDifference,
      ).length ?? 0,
  );
  const relevanceAuthorizationFocus = createMemo(() => {
    const sessionId = workspaceState().activeSessionId;
    return sessionId === undefined ? undefined : { sessionId };
  });
  const [appearance, setAppearance] = createSignal(savedShellAppearance());
  const [systemPrefersDark, setSystemPrefersDark] = createSignal(true);
  let workspaceRequestId = 0;
  let systemSectionRequestId = 0;
  let onboardingRequestId = 0;
  let shellRoot: HTMLDivElement | undefined;
  let systemSummary: HTMLElement | undefined;
  let menuDialogRequested: "about" | "operational" | "notifications" | "restart" | undefined;
  let profileDetailsOrigin: HTMLElement | undefined;
  let completeProfileDetails: ((outcome: "closed" | "cancelled") => void) | undefined;
  let completeRoutingRepair: ((outcome: "closed" | "cancelled") => void) | undefined;
  createEffect(() => {
    if (!updateSetup.opened() && completeRoutingRepair) {
      completeRoutingRepair("closed");
      completeRoutingRepair = undefined;
    }
  });
  onCleanup(() => completeRoutingRepair?.("cancelled"));
  let disposed = false;
  let moduleSettingsOrigin: HTMLElement | undefined;
  let declaredModuleSettingsOrigin: HTMLElement | undefined;
  let moduleRequestId = 0;
  let removePopupMenuListeners: () => void = () => {};
  let removeSystemThemeListener: () => void = () => {};

  const publishCoreConfigurationChange = (
    nextPreferredInferencePresetId?: string,
    scope: "chat" | "standard" = "standard",
  ) => {
    setPreferredInferencePresetId(nextPreferredInferencePresetId);
    setCoreConfigurationRevision((revision) => revision + 1);
    if (scope === "standard") void indexing.refresh();
  };

  onMount(() => {
    if (props.interruptedPluginId) openPluginDetails(props.interruptedPluginId);
    const url = new URL(window.location.href);
    if (url.searchParams.get("settings") === "profiles") {
      openSystemSection("profiles", undefined, "run");
      url.searchParams.delete("settings");
      window.history.replaceState(window.history.state, "", url);
    }
    if (shellRoot !== undefined) {
      removePopupMenuListeners = installPopupMenuBehavior(shellRoot);
    }
    if (typeof window.matchMedia !== "function") return;
    const preference = window.matchMedia("(prefers-color-scheme: dark)");
    const update = () => setSystemPrefersDark(preference.matches);
    update();
    preference.addEventListener?.("change", update);
    removeSystemThemeListener = () =>
      preference.removeEventListener?.("change", update);
  });
  onCleanup(() => {
    disposed = true;
    finishSetupStep();
    finishProfileDetails("cancelled");
    removePopupMenuListeners();
    removeSystemThemeListener();
  });

  createEffect(() => applyShellAppearance(appearance(), systemPrefersDark()));

  createEffect(() => {
    if (!systemOpen()) setSystemDialogReady(false);
  });

  function requestWorkspaceCommand(command: WorkspaceCommand): void {
    workspaceRequestId += 1;
    setWorkspaceRequest({ id: workspaceRequestId, command });
    closeSystemMenu();
  }

  function openSystemSection(
    section: SystemSection,
    permissionCategory?: "query" | "maintenance",
    profileCategory?: SystemSectionRequest["profileCategory"],
    memoryCollectionTarget?: MemoryCollectionNavigationTarget,
  ): void {
    finishProfileDetails("cancelled");
    profileDetailsOrigin = undefined;
    systemSectionRequestId += 1;
    setSystemSectionRequest({
      id: systemSectionRequestId,
      section,
      permissionCategory,
      profileCategory,
      memoryCollectionTarget,
    });
    setSystemOpen(true);
    closeSystemMenu();
  }

  const openFunctionToolProfileDetails: OpenFunctionToolProfileDetails = (target) => {
    if (disposed || props.workspaceAuthorityState === "locked" ||
        props.workspaceAuthorityState === "suspended") return Promise.resolve("cancelled");
    finishProfileDetails("cancelled");
    const authority = props.workspaceCommands ?? props.agenticHost;
    const profiles = props.functionToolProfiles;
    const grants = props.functionToolGrants;
    const authorityState = props.workspaceAuthorityState;
    const completion = new Promise<"closed" | "cancelled">((resolve) => {
      completeProfileDetails = (outcome) => resolve(
        !disposed && authority === (props.workspaceCommands ?? props.agenticHost) &&
        profiles === props.functionToolProfiles && grants === props.functionToolGrants &&
        authorityState === props.workspaceAuthorityState ? outcome : "cancelled",
      );
    });
    profileDetailsOrigin =
      document.activeElement instanceof HTMLElement ? document.activeElement : undefined;
    setSystemSectionRequest({
      id: ++systemSectionRequestId,
      section: "profiles",
      profileDetails: { ...target },
    });
    setSystemOpen(true);
    closeSystemMenu();
    return completion;
  };

  const openRoutingProfileDetails: OpenRoutingProfileDetails = target => {
    if (disposed || props.workspaceAuthorityState === "locked" || props.workspaceAuthorityState === "suspended") return Promise.resolve("cancelled");
    finishProfileDetails("cancelled");
    const authority = props.workspaceCommands ?? props.agenticHost;
    const operations = props.routingProfiles;
    const authorityState = props.workspaceAuthorityState;
    if (target.repairPluginIds?.length && props.updateSetup?.permissions) {
      completeRoutingRepair?.("cancelled");
      openUpdateSetup(target.repairPluginIds);
      if (!updateSetup.opened()) return Promise.resolve("cancelled");
      return new Promise(resolve => {
        completeRoutingRepair = outcome => resolve(!disposed && authority === (props.workspaceCommands ?? props.agenticHost) &&
          operations === props.routingProfiles && authorityState === props.workspaceAuthorityState ? outcome : "cancelled");
      });
    }
    const completion = new Promise<"closed" | "cancelled">(resolve => {
      completeProfileDetails = outcome => resolve(!disposed && authority === (props.workspaceCommands ?? props.agenticHost) && operations === props.routingProfiles && authorityState === props.workspaceAuthorityState ? outcome : "cancelled");
    });
    profileDetailsOrigin = document.activeElement instanceof HTMLElement ? document.activeElement : undefined;
    setSystemSectionRequest({ id: ++systemSectionRequestId, section: "profiles", routingDetails: { ...target } });
    setSystemOpen(true); closeSystemMenu();
    return completion;
  };

  function finishProfileDetails(outcome: "closed" | "cancelled"): void {
    const complete = completeProfileDetails;
    completeProfileDetails = undefined;
    complete?.(outcome);
  }

  function openPluginDetails(pluginId: string): void {
    finishProfileDetails("cancelled");
    const origin = document.activeElement;
    profileDetailsOrigin = origin instanceof HTMLElement && origin !== document.body ? origin : undefined;
    setModuleNavigationUnavailable(false);
    setSystemSectionRequest({ id: ++systemSectionRequestId, section: "plugins", pluginId });
    setSystemOpen(true);
    closeSystemMenu();
  }

  function openDeclaredModuleSettings(pluginId: string, source: ModuleSettingsSource): void {
    declaredModuleSettingsOrigin = source === "settings" && document.activeElement instanceof HTMLElement
      ? document.activeElement : undefined;
    // Settings owns profile drafts and navigation completion; a child dialog must retain both.
    if (source !== "settings") closeSystemSettings(false, false);
    closeSystemMenu();
    setModuleNavigationUnavailable(false);
    setDeclaredModuleRequest({ id: ++moduleRequestId, pluginId, source });
  }

  function moduleSettingsUnavailable(pluginId: string): void {
    if (declaredModuleRequest()?.source === "operational-status") {
      openPluginDetails(pluginId);
      return;
    }
    setModuleNavigationUnavailable(true);
    returnFromDeclaredModuleSettings();
  }

  function returnFromDeclaredModuleSettings(): void {
    const origin = declaredModuleSettingsOrigin;
    declaredModuleSettingsOrigin = undefined;
    if (systemOpen()) {
      queueMicrotask(() => {
        if (!disposed && systemOpen() && origin?.isConnected) origin.focus();
      });
    } else if (completeSetupStep) finishSetupStep();
    else systemSummary?.focus();
  }

  function finishSetupStep(): void {
    const complete = completeSetupStep;
    completeSetupStep = undefined;
    complete?.();
  }

  function openUpdateSetup(pluginIds?: readonly string[]): void {
    closeSystemSettings(false); closeSystemMenu();
    updateSetup.open(pluginIds);
  }

  function checkAllSetup(): void {
    closeSystemSettings(false); closeSystemMenu();
    updateSetup.openAll();
  }

  function reviewPluginUpdateSetup(pluginId: string): void {
    closeSystemSettings(false); closeSystemMenu();
    updateSetup.chooseUpdate([pluginId]);
  }

  function openUpdateSetupStep(item: UpdateSetupItem): Promise<void> {
    closeSystemSettings(false);
    const target = item.target;
    return new Promise<void>((resolve, reject) => {
      completeSetupStep = resolve;
      if (target.kind === "plugin_settings" && target.pluginId) {
        openDeclaredModuleSettings(target.pluginId, "update-setup");
      } else if (target.kind === "connection" && target.connectionId && target.connectionTypeId) {
        setSystemSectionRequest({ id: ++systemSectionRequestId, section: "connections", connectionReviewRequest: {
          id: systemSectionRequestId, connectionId: target.connectionId, connectionTypeId: target.connectionTypeId,
        } });
        setSystemOpen(true);
      } else if (target.profileId && target.profileRevision && (
        target.family === "agent.run.composition_preset.model_only.v1" ||
        target.family === "agent.run.composition_preset.sequential_trusted_host.v5" ||
        target.family === "agent.run.composition_preset.sequential_function_tools_trusted_host.v1" ||
        target.family === "profile.routing.preset.v1")) {
        setSystemSectionRequest({ id: ++systemSectionRequestId, section: "profiles", setupProfileRequest: {
          id: String(systemSectionRequestId), profileId: target.profileId, expectedRevision: target.profileRevision,
          family: target.family, mode: item.state === "profile_review" ? "edit" : "permissions",
          initialStep: item.state === "profile_review" && needsToolSelectionReview(item) ? "tools" : undefined,
        } });
        setSystemOpen(true);
      } else if (target.sourcePluginId) {
        setSystemSectionRequest({ id: ++systemSectionRequestId, section: "permissions", routeRequest: {
          id: String(systemSectionRequestId), sourcePluginId: target.sourcePluginId,
          category: item.ownerKind === "semantic_indexing" ? "maintenance" : "query",
          focus: target.focusSessionId ? { sessionId: target.focusSessionId, turnId: target.focusTurnId ?? undefined } : undefined,
        } });
        setSystemOpen(true);
      } else {
        completeSetupStep = undefined;
        reject(new Error("The setup owner has no current review target."));
      }
    });
  }

  function openRunControls(): void {
    moduleSettingsOrigin = systemOpen()
      ? profileDetailsOrigin ?? systemSummary
      : document.activeElement instanceof HTMLElement ? document.activeElement : undefined;
    closeSystemSettings(false, false);
    setRunControlsOpen(true);
  }

  function openOnboardingWizard(): void {
    finishProfileDetails("cancelled");
    profileDetailsOrigin = undefined;
    setSystemSectionRequest(undefined);
    onboardingRequestId += 1;
    setOnboardingRequest(onboardingRequestId);
    setSystemOpen(false);
    closeSystemMenu();
  }

  function closeSystemSettings(restoreFocus = true, completeSetup = true): void {
    if (!systemOpen()) return;
    declaredModuleSettingsOrigin = undefined;
    setSystemOpen(false);
    const origin = profileDetailsOrigin;
    profileDetailsOrigin = undefined;
    setSystemSectionRequest(undefined);
    finishProfileDetails("closed");
    if (completeSetup) finishSetupStep();
    if (restoreFocus) window.setTimeout(() => {
      if (!disposed && !systemOpen()) (origin?.isConnected ? origin : systemSummary)?.focus();
    }, 0);
  }

  function selectAppearance(next: ShellAppearance): void {
    setAppearance(next);
    saveShellAppearance(next);
  }

  function closeSystemMenu(): void { setSystemMenuOpen(false); }

  function changeSystemMenuOpen(open: boolean): void {
    if (open) {
      for (const menu of shellRoot?.querySelectorAll<HTMLDetailsElement>(SHELL_POPUP_MENU_SELECTOR) ?? []) {
        closePopupMenu(menu);
      }
    }
    setSystemMenuOpen(open);
  }

  return (
    <div
      class="product-shell"
      data-shell-surface-host=""
      data-skin={resolvedSkin(appearance().skin, systemPrefersDark())}
      data-theme-preference={appearance().skin}
      ref={(element) => {
        shellRoot = element;
      }}
    >
      <OperationalStatus
        operations={props.operationalFailures}
        onOpenProfiles={() => openSystemSection("profiles", undefined, "run")}
        onOpenMemoryCollection={(target) => openSystemSection("profiles", undefined, "memory", target)}
        onOpenPlugin={(pluginId, target) => {
          if (target === "settings") openDeclaredModuleSettings(pluginId, "operational-status");
          else openPluginDetails(pluginId);
        }}
      >
      {(operationalStatus) => <>
      {props.recoveryRegion}
      <Show when={moduleNavigationUnavailable()}>
        <div class="status-message" role="alert">
          Module settings are unavailable. Check the module's status in System → Modules.
          <Button variant="secondary"
            type="button"
            class="system-action"
            onClick={() => setModuleNavigationUnavailable(false)}
          >
            Dismiss
          </Button>
        </div>
      </Show>
      <header class="product-toolbar br-frosted">
        <div class="product-brand" role="img" aria-label="Branespace">
          <BraneMark class="product-brand__mark" />
        </div>

        <nav
          class="product-toolbar-tabs"
          classList={{
            "product-toolbar-tabs--muted": systemOpen(),
          }}
          aria-label="Open workspaces"
          ref={setWorkspaceTabsMount}
        />

        <div class="product-toolbar__actions">
          <DeclaredModuleHost
            menuOpen={systemMenuOpen()}
            indexing={indexing}
            moduleRequest={declaredModuleRequest()}
            onModuleRequestUnavailable={moduleSettingsUnavailable}
            inventory={moduleInventoryState().inventory}
            inventoryError={moduleInventoryState().error}
            inventoryLoading={moduleInventoryState().loading}
            safeMode={workspaceState().safeMode}
            settings={props.pluginSettings}
            modelOptions={moduleModelOptions()}
            credentials={props.defaultConnectionCredentials}
            pluginViews={props.pluginViews}
            channels={props.channels}
            domainRecords={props.domainRecords}
            onOpenConnections={() => openSystemSection("connections")}
            onRequestCloseMenu={closeSystemMenu}
            onRequestRestoreFocus={returnFromDeclaredModuleSettings}
            renderMenu={(declaredItems, declaredEmpty) => <SystemModuleHost
              moduleRequest={moduleRequest()}
              onModuleRequestUnavailable={() => {
                moduleSettingsOrigin = undefined;
                setModuleNavigationUnavailable(true);
              }}
              registrations={props.systemModules ?? []}
              inventory={moduleInventoryState().inventory}
              inventoryError={moduleInventoryState().error}
              inventoryLoading={moduleInventoryState().loading}
              safeMode={workspaceState().safeMode}
              onRequestCloseMenu={closeSystemMenu}
              onRequestRestoreFocus={() => {
                const origin = moduleSettingsOrigin;
                moduleSettingsOrigin = undefined;
                (origin?.isConnected ? origin : systemSummary)?.focus();
              }}
              renderMenu={(bundledItems, bundledEmpty) => <SystemMenu
                open={systemMenuOpen()} onOpenChange={changeSystemMenuOpen}
                triggerRef={element => { systemSummary = element; }}
                settingsOpen={systemOpen()} workspace={workspaceState()}
                personalWorkspaceAvailable={!managedWorkspaceSelected()}
                releaseDifferenceCount={localReleaseDifferenceCount()}
                operationalStatus={operationalStatus}
                notificationUnread={notificationUnread()}
                appearance={appearance()} onAppearanceChange={selectAppearance}
                onWorkspaceCommand={requestWorkspaceCommand} onOpenSection={openSystemSection}
                onOpenOnboarding={openOnboardingWizard}
                onOpenAbout={() => {
                  menuDialogRequested = "about";
                  closeSystemMenu();
                }}
                onOpenRestart={() => {
                  menuDialogRequested = "restart";
                  closeSystemMenu();
                }}
                onOpenOperationalStatus={() => {
                  menuDialogRequested = "operational";
                  closeSystemMenu();
                }}
                onOpenNotifications={() => {
                  menuDialogRequested = "notifications";
                  closeSystemMenu();
                }}
                onCloseAutoFocus={() => {
                  const requested = menuDialogRequested;
                  if (requested === undefined) return;
                  menuDialogRequested = undefined;
                  // Let Kobalte restore the trigger before the dialog takes focus.
                  queueMicrotask(() => {
                    if (disposed) return;
                    if (requested === "about") setAboutOpen(true);
                    else if (requested === "restart") setRestartOpen(true);
                    else if (requested === "notifications") setNotificationsOpen(true);
                    else operationalStatus.open();
                  });
                }}
                modules={() => <>{bundledItems()}{declaredItems()}
                  <Show when={bundledEmpty() && declaredEmpty()}>
                    <p class="system-menu__module-status">No installed module managers.</p>
                  </Show>
                </>}
              />}
            />}
          />
        </div>
      </header>
      <IndexingDialog controller={indexing} name={indexingName}
        onPermissions={() => { indexing.close(); openSystemSection("permissions", "maintenance"); }}
        onOperationalStatus={() => { indexing.close(); operationalStatus.open(); }} />
      <NotificationCenter open={notificationsOpen()} operations={props.notifications}
        desktop={desktopNotifications}
        onUnreadStateChange={setNotificationUnread}
        onClose={() => setNotificationsOpen(false)}
        onOpenIndexes={() => { setNotificationsOpen(false); queueMicrotask(() => { if (!disposed) indexing.open(); }); }}
        onOpenOperationalStatus={() => { setNotificationsOpen(false); queueMicrotask(() => { if (!disposed) operationalStatus.open(); }); }} />

      <Show when={aboutOpen()}>
        <AboutDialog onClose={() => setAboutOpen(false)} />
      </Show>
      <Show when={restartOpen()}>
        <RestartDialog restart={props.restartRuntime} onClose={() => setRestartOpen(false)} />
      </Show>

      <div class="product-stage">
        <section
          id="product-workspace-surface"
          class="product-view product-view--workspace"
          aria-label="Agentic workspace"
        >
          <WorkspaceContextHost contexts={props.managedContexts} conversations={props.managedConversations} queue={props.managedQueue}
            selectorMount={workspaceSelectorMount()} tabMount={workspaceTabsMount()}
            onContextChange={managed => { setManagedWorkspaceSelected(managed); if (managed) setWorkspaceState({ archiveDialogOpen: false, archivedSessionCount: 0, busy: false, safeMode: false, spatialEnabled: false }); }}
            personal={() => <ShellCompositionWorkspace
            scheduler={props.scheduler}
            desktopNotifications={desktopNotifications}
            agenticHost={props.workspaceCommands ?? props.agenticHost}
            authorityState={props.workspaceAuthorityState}
            domainRecords={props.workspaceCommands ?? props.domainRecords}
            domainRecordAuthorities={props.domainRecordAuthorities}
            pluginViews={props.workspaceCommands ?? props.pluginViews}
            spatialSemanticRecords={
              props.workspaceCommands ?? props.spatialSemanticRecords
            }
            feedback={props.workspaceCommands ?? props.feedback}
            compactControls
            onActivate={() => undefined}
            onArchiveDialogClose={() =>
              window.setTimeout(() => systemSummary?.focus(), 0)
            }
            onOpenOperationalStatus={() => operationalStatus.open()}
            onOpenPlugins={() => openSystemSection("plugins")}
            indexingNotice={indexing.notice}
            sourceName={id => moduleInventoryState().inventory?.entries.find(item => item.pluginId === id)?.name}
            onOpenIndexing={() => indexing.openRelevance()}
            onOpenRelevancePermissions={(category = "query") =>
              openSystemSection("permissions", category)
            }
            onOpenFunctionToolProfileDetails={openFunctionToolProfileDetails}
            onOpenProfiles={origin => {
              openSystemSection("profiles", undefined, "run");
              profileDetailsOrigin = origin;
            }}
            onOpenRoutingProfileDetails={openRoutingProfileDetails}
            onReviewWindowsShell={profile => {
              if (canReviewWindowsShell()) setShellReview(profile);
            }}
            onOpenRunControls={openRunControls}
            runControls={props.runControls}
            onUtilityStateChange={setWorkspaceState}
            showViewMenu={false}
            spatialEnabledByDefault
            tabMount={workspaceTabsMount()}
            utilityRequest={workspaceRequest()}
            coreConfigurationRevision={coreConfigurationRevision()}
            relevanceAuthorizationRevision={relevanceAuthorizationRevision()}
            relevanceIndexRevision={indexing.relevanceRevision()}
            preferredInferencePresetId={preferredInferencePresetId()}
          />} />
        </section>

        <OnboardingWizard
          managedContexts={props.managedContexts}
          operations={props.onboarding}
          agenticHost={props.agenticHost}
          registryOperations={props.pluginRegistries}
          relevanceAuthorizations={props.relevanceAuthorizations}
          relevanceFocus={relevanceAuthorizationFocus()}
          moduleName={indexingName}
          onAuthorizationChanged={scope => {
            publishCoreConfigurationChange(undefined, scope);
            if (scope === "standard") setRelevanceAuthorizationRevision(revision => revision + 1);
          }}
          openRequest={onboardingRequest()}
          onOpenPluginRepair={openPluginDetails}
          onConfigured={result => {
            publishCoreConfigurationChange(result.inferencePresetId, result.state === "profile_configured" ? "chat" : "standard");
          }}
        />
      </div>

      <Show when={props.onboarding?.windowsPowerShell && shellReview()} keyed>{profile =>
        <DialogWindow title="Review Windows PowerShell" size="small" closeLabel="Close PowerShell review"
          closeDisabled={shellSaving()} dismissOnOutside={false} onClose={() => { if (!shellSaving()) setShellReview(undefined); }}>
          <WindowsPowerShellSetup operations={props.onboarding!.windowsPowerShell!} profile={profile}
            onSaving={setShellSaving} onSaved={() => publishCoreConfigurationChange()} />
        </DialogWindow>
      }</Show>
      <Show when={runControlsOpen()}>
        <RunControlsDialog operations={props.runControlOperations}
          onClose={() => { setRunControlsOpen(false); if (completeSetupStep) finishSetupStep(); else moduleSettingsOrigin?.focus(); }}
          onOpenCapabilityContracts={() => {
            setRunControlsOpen(false);
            openSystemSection("profiles", undefined, "contracts");
          }} />
      </Show>
      <DialogWindow class="system-modal" open={systemOpen()} title="Branespace Settings"
        closeLabel="Close system settings" size="wide" fill keepContentMounted
        onClose={closeSystemSettings} restoreFocus={false}
        onOpenAutoFocus={() => setSystemDialogReady(true)}
        headerActions={<div ref={(element) => {
          setSystemHeaderActionsMount(element);
          onCleanup(() => setSystemHeaderActionsMount(undefined));
        }} />}>
        <SystemSurface embedded
          visible={systemVisible()}
          headerActionsMount={systemHeaderActionsMount()}
          agenticHost={props.agenticHost}
          runControls={props.runControls}
          runControlOperations={props.runControlOperations}
          onOpenRunControls={openRunControls}
          onOpenModuleSettings={pluginId => openDeclaredModuleSettings(pluginId, "settings")}
          operationalIssueCount={operationalStatus.issueCount}
          operationalStatusUnavailable={operationalStatus.unavailable}
          onOpenOperationalStatus={() => {
            closeSystemSettings(false);
            queueMicrotask(() => {
              if (disposed) return;
              systemSummary?.focus();
              operationalStatus.open();
            });
          }}
          compositionPresets={props.onboarding}
          coreConfigurationRevision={coreConfigurationRevision()}
          onClose={closeSystemSettings}
          pluginLifecycle={props.pluginLifecycle}
          commandsReconnecting={props.workspaceAuthorityState === "locked"}
          onPluginChangesSettled={updateSetup.open}
          onPluginChangeVerified={(pluginId) => updateSetup.rememberUpdate([pluginId])}
          pendingUpdateSetup={updateSetup.hasPendingUpdate()}
          onResumeUpdateSetup={() => openUpdateSetup()}
          onCheckAllSetup={checkAllSetup}
          onReviewPluginUpdateSetup={reviewPluginUpdateSetup}
          reconcileManagedRuntime={props.reconcileManagedRuntime}
          managedContexts={props.managedContexts}
          coreStorage={props.coreStorage}
          nativeStats={props.nativeStats}
          onWorkspaceSelectorMount={setWorkspaceSelectorMount}
          pluginSettings={props.pluginSettings}
          memoryRebuilds={props.memoryRebuilds}
          operationalFailures={props.operationalFailures}
          pluginRegistries={props.pluginRegistries}
          pluginPreviews={props.pluginPreviews}
          connections={props.connections}
          remoteTools={props.remoteTools}
          functionToolProfiles={props.functionToolProfiles}
          routingProfiles={props.routingProfiles}
          agentDebugger={props.agentDebugger}
          functionToolGrants={props.functionToolGrants}
          browserBindings={props.browserBindings}
          domainRecordAuthorities={props.domainRecordAuthorities}
          relevanceAuthorizations={props.relevanceAuthorizations}
          relevanceAuthorizationFocus={relevanceAuthorizationFocus()}
          sectionRequest={systemSectionRequest()}
          onInventoryStateChange={setModuleInventoryState}
          onRunProfilesChanged={() => {
            publishCoreConfigurationChange();
            operationalStatus.refresh?.();
          }}
          onRelevanceAuthorizationChanged={() => {
            setRelevanceAuthorizationRevision((revision) => revision + 1);
            void indexing.refresh();
          }}
        />
      </DialogWindow>
      <FinishUpdateSetup controller={updateSetup} />
      </>}
      </OperationalStatus>
    </div>
  );
}

function installPopupMenuBehavior(root: HTMLElement): () => void {
  let latestMenu: HTMLDetailsElement | undefined;
  const closeOthers = (active?: HTMLDetailsElement): void => {
    for (const menu of root.querySelectorAll<HTMLDetailsElement>(
      `:is(${SHELL_POPUP_MENU_SELECTOR})[open]`,
    )) {
      if (menu !== active) closePopupMenu(menu);
    }
  };
  const handleClick = (event: MouseEvent): void => {
    const active = popupMenuForTarget(root, event.target);
    latestMenu = active;
    closeOthers(active);
    if (active !== undefined && isPopupMenuAction(active, event.target)) {
      closePopupMenu(active);
      latestMenu = undefined;
    }
  };
  const handleKeyDown = (event: KeyboardEvent): void => {
    if (event.key !== "Escape") return;
    const openMenus = Array.from(
      root.querySelectorAll<HTMLDetailsElement>(
        `:is(${SHELL_POPUP_MENU_SELECTOR})[open]`,
      ),
    );
    if (openMenus.length === 0) return;
    const targetMenu = popupMenuForTarget(root, event.target);
    const focusMenu =
      targetMenu?.open === true
        ? targetMenu
        : latestMenu?.open === true
          ? latestMenu
          : openMenus.at(-1);
    closeOthers();
    latestMenu = undefined;
    event.preventDefault();
    popupMenuSummary(focusMenu)?.focus();
  };
  const handleToggle = (event: Event): void => {
    const menu = event.target;
    if (
      menu instanceof HTMLDetailsElement &&
      menu.open &&
      menu.matches(SHELL_POPUP_MENU_SELECTOR) &&
      root.contains(menu)
    ) {
      latestMenu = menu;
      closeOthers(menu);
    }
  };

  document.addEventListener("click", handleClick);
  document.addEventListener("keydown", handleKeyDown);
  document.addEventListener("toggle", handleToggle, true);
  return () => {
    document.removeEventListener("click", handleClick);
    document.removeEventListener("keydown", handleKeyDown);
    document.removeEventListener("toggle", handleToggle, true);
  };
}

function popupMenuForTarget(
  root: HTMLElement,
  target: EventTarget | null,
): HTMLDetailsElement | undefined {
  if (!(target instanceof Element)) return undefined;
  const menu = target.closest(SHELL_POPUP_MENU_SELECTOR);
  return menu instanceof HTMLDetailsElement && root.contains(menu)
    ? menu
    : undefined;
}

function isPopupMenuAction(
  menu: HTMLDetailsElement,
  target: EventTarget | null,
): boolean {
  if (!(target instanceof Element)) return false;
  const action = target.closest("button");
  return (
    action instanceof HTMLButtonElement &&
    !action.disabled &&
    menu.contains(action)
  );
}

function closePopupMenu(menu: HTMLDetailsElement): void {
  for (const submenu of menu.querySelectorAll<HTMLDetailsElement>(
    "details[open]",
  )) {
    submenu.removeAttribute("open");
  }
  menu.removeAttribute("open");
}

function popupMenuSummary(
  menu: HTMLDetailsElement | undefined,
): HTMLElement | undefined {
  const summary = menu?.querySelector(":scope > summary");
  return summary instanceof HTMLElement ? summary : undefined;
}
