import { scheduledModuleDescriptor } from "../../../modules/scheduled/descriptor";
import { Button } from "@brane-uikit";
import { createWorkspaceAlerts } from "../../notifications/workspaceAlerts";
import type { ShellCompositionWorkspaceProps, WorkspaceAuthorityState } from "./workspaceContracts";
import { createConversationDock } from "../appAgent/conversationDock";
import { For, Show, createEffect, createMemo, createSignal, onCleanup, onMount } from "solid-js";
import { createStore } from "solid-js/store";
import { Portal } from "solid-js/web";

import { agenticRuntimeOperations } from "../../../bridge/agents/agenticClient";
import { FrontendModuleCatalog } from "../../../composition/catalog";
import type {
  FrontendModuleSnapshot,
  FrontendViewSnapshot,
  ResolvedFrontendViewDescriptor,
} from "../../../composition/contracts";
import { ExtensionRegistry } from "../../../composition/extensionRegistry";
import {
  FrontendHostRegistry,
  nativeDomHost,
} from "../../../composition/hostRegistry";
import { LocalUiCommandRegistry } from "../../../composition/localUiCommandRegistry";
import { FrontendModuleRuntimeManager } from "../../../composition/moduleRuntime";
import { PresentationRegistry } from "../../../composition/presentationRegistry";
import { FrontendViewManager } from "../../../composition/viewManager";
import type { PluginViewTypeDescriptor } from "../../../contracts/plugins/pluginViews";
import {
  AGENTIC_FRONTEND_MODULE_ID,
  AGENTIC_WORKSPACE_CONTRIBUTION_ID,
  agenticModuleDescriptor,
} from "../../../modules/agentic/workspace/descriptor";
import {
  SPATIAL_FRONTEND_MODULE_ID,
  spatialModuleDescriptor,
} from "../../../modules/spatial/workspace/descriptor";
import { AgentSessionSummaryBroker } from "../sessions/agentSessionSummaryBroker";
import { SemanticNavigationTargetBroker } from "../navigation/semanticNavigationTargetBroker";
import { SpatialCandidateCorpusMonitor } from "../runtime/spatialCandidateCorpus";
import { PluginWorkspaceViewPane } from "../../pluginViews/PluginWorkspaceView";
import { createInstalledViewLifecycle } from "../../pluginViews/installedViewLifecycle";
import { UiLoadingIndicator } from "../../ui/UiPrimitives";

import { createSessionCorpusObserver } from "../runtime/sessionCorpusObserver";
import { createWorkspaceNavigation } from "../navigation/workspaceNavigation";
import { bindArchiveShortcut } from "../navigation/archiveShortcut";
import { createDurableSessionWorkspace } from "../sessions/durableSessionWorkspace";
import { sessionIdForView } from "../sessions/sessionViewIdentity";
import { setSelectedSessionUrl } from "../navigation/sessionLocation";
import { createArchivedSessionDialog } from "../presentation/archivedSessionDialog";
import { createWorkspaceViewMenu } from "../presentation/workspaceViewMenu";
import { createWorkspaceTabs } from "../presentation/workspaceTabs";
import { WorkspaceViewPane } from "../presentation/WorkspaceViewPane";

export { WorkspaceViewPane } from "../presentation/WorkspaceViewPane";

export type { WorkspaceCommand, WorkspaceCommandRequest, WorkspaceUtilityState, WorkspaceAuthorityState } from "./workspaceContracts";

interface WorkspaceToast {
  readonly id: number;
  readonly text: string;
  readonly autoDismiss: boolean;
}

const WORKSPACE_TOAST_AUTO_DISMISS_MS = 5_000;

export function ShellCompositionWorkspace(
  props: ShellCompositionWorkspaceProps,
) {
  const coreConfigurationListeners = new Set<
    (preferredPresetId?: string) => void
  >();
  const relevanceAuthorizationListeners = new Set<(reason: "index" | "authorization") => void>();
  const [promptActivity, setPromptActivity] = createStore<Record<string, string | undefined>>({});
  const agentSessionSummaries = new AgentSessionSummaryBroker();
  const semanticNavigationTargets = new SemanticNavigationTargetBroker();
  const spatialCandidateCorpus = new SpatialCandidateCorpusMonitor();
  const extensions = new ExtensionRegistry();
  const presentations = new PresentationRegistry();
  const uiCommands = new LocalUiCommandRegistry();
  const catalog = new FrontendModuleCatalog([
    { descriptor: scheduledModuleDescriptor, load: async () => {
      const { createScheduledModule } = await import("../../../modules/scheduled/module");
      return createScheduledModule({ operations: props.scheduler, runControls: props.runControls,
        onOpenConversation(id, title) {
          const existing = [...viewSnapshots().values()].find(view => sessionIdForView(view) === id);
          if (existing) navigation.activateAndFocus(existing.instance.id);
          else createBoundAgenticView(id, title);
        },
      });
    } },
    {
      descriptor: agenticModuleDescriptor,
      load: async () => {
        const { createAgenticModule } = await import(
          "../../../modules/agentic/workspace/module"
        );
        return createAgenticModule({
          runtime: agenticRuntimeOperations,
          indexingNotice: props.indexingNotice,
          commands: props.agenticHost,
          subscribeAgentSessionSummary: (sessionId, listener) =>
            agentSessionSummaries.subscribe(sessionId, listener),
          subscribeCoreConfigurationInvalidation: (listener) => {
            coreConfigurationListeners.add(listener);
            return {
              dispose: () => {
                coreConfigurationListeners.delete(listener);
              },
            };
          },
          subscribeSpatialCandidateCorpusInvalidation: (listener) =>
            spatialCandidateCorpus.subscribe(reason => listener(reason === "index_changed" ? "changed" : reason)),
          subscribeSemanticNavigationTargets: (viewId, listener) =>
            semanticNavigationTargets.subscribe(viewId, listener),
          onSessionSnapshot: (id, summary) => {
            reconcileSessionSnapshot(id, summary);
            alerts.summary(id, summary);
          },
          onPromptActivityChange: (id, label) => setPromptActivity(id, label),
          onComputerOperationApprovalAttentionChange: (id, pending) => {
            observeComputerOperationApprovalAttention(id, pending);
            alerts.approval(id, pending);
          },
          onForkResponse: forkAgenticResponse,
          onNavigateSemanticTarget: navigateToAgenticSemanticTarget,
          onOpenFunctionToolProfileDetails: props.onOpenFunctionToolProfileDetails,
          onOpenProfiles: props.onOpenProfiles,
          onOpenRoutingProfileDetails: props.onOpenRoutingProfileDetails,
          onOpenRunControls: props.onOpenRunControls,
          onReviewWindowsShell: props.onReviewWindowsShell,
          runControls: props.runControls,
        });
      },
    },
    {
      descriptor: spatialModuleDescriptor,
      load: async () => {
        const { createSpatialModule } = await import(
          "../../../modules/spatial/workspace/module"
        );
        return createSpatialModule({
          domainRecords: () => props.domainRecords,
          domainRecordAuthorities: () => props.domainRecordAuthorities,
          pluginViews: () => safeMode() ? undefined : props.pluginViews,
          semanticRecords: () => props.spatialSemanticRecords,
          feedback: () => props.feedback,
          subscribeSessionChanges: listener => spatialCandidateCorpus.subscribe(observation => {
            if (observation !== "feedback_changed" && observation !== "index_changed") listener();
          }),
          subscribeFeedbackInvalidation: listener => spatialCandidateCorpus.subscribe(observation => {
            if (observation === "feedback_changed") listener();
          }),
          catalogRevision: () => props.coreConfigurationRevision ?? 0,
          sourceName: pluginId => props.sourceName?.(pluginId),
          conversationName: sessionId => sessions.sessionSummaries().get(sessionId)?.title,
          onOpenRelevancePermissions: props.onOpenRelevancePermissions,
          onOpenOperationalStatus: props.onOpenOperationalStatus,
          onOpenPlugins: props.onOpenPlugins,
          onOpenIndexing: props.onOpenIndexing,
          subscribeRelevanceAuthorizationInvalidation: (listener) => {
            relevanceAuthorizationListeners.add(listener);
            return {
              dispose: () => {
                relevanceAuthorizationListeners.delete(listener);
              },
            };
          },
        });
      },
    },
  ]);
  const modules = new FrontendModuleRuntimeManager(
    catalog,
    extensions,
    presentations,
    uiCommands,
  );
  const hosts = new FrontendHostRegistry();
  const hostRegistration = hosts.register(
    "ai.branespace.shell",
    nativeDomHost,
  );
  const views = new FrontendViewManager(modules, hosts, extensions);
  const [viewSnapshots, setViewSnapshots] = createSignal(
    new Map<string, FrontendViewSnapshot>(),
  );
  const [moduleSnapshots, setModuleSnapshots] = createSignal(
    new Map<string, FrontendModuleSnapshot>(),
  );
  const [safeMode, setSafeMode] = createSignal(false);
  const [busy, setBusy] = createSignal(false);
  const [toast, setToast] = createSignal<WorkspaceToast>();
  const installedViews = createInstalledViewLifecycle({
    pluginViews: () => props.pluginViews,
    domainRecords: () => props.domainRecords,
    pluginName: id => props.sourceName?.(id),
    safeMode,
    onRecordsChanged: () => spatialCandidateCorpus.invalidate(),
    onAgentConversation: (id, doc) => { if (props.agenticHost?.openWorkspaceConversation) void appChat.open(id, doc); },
  });
  const pluginViewCatalog = () => installedViews.catalog().filter((view) => (view.placement ?? "workspace") === "workspace");
  const pluginViewCatalogLoading = installedViews.catalogLoading;
  const pluginViewCatalogError = installedViews.catalogError;
  const pluginViewInstances = installedViews.instances;
  const viewIds = createMemo(() => [...viewSnapshots().keys()]);
  const workspaceViewIds = createMemo(() => [
    ...viewIds(),
    ...pluginViewInstances().keys(),
  ]);
  const corpus = createSessionCorpusObserver({
    workspace: () => props.agenticHost?.sessionWorkspace,
    monitor: spatialCandidateCorpus,
    onCatalog: (summaries) =>
      sessions.publishActiveSessionSummaries(
        new Map(summaries.map((summary) => [summary.sessionId, summary])),
      ),
  });
  const navigation = createWorkspaceNavigation({
    views,
    viewSnapshots,
    pluginInstances: pluginViewInstances,
    sessionSummaries: () => sessions.sessionSummaries(),
    archivedSessions: () => sessions.archivedSessionSummaries(),
    safeMode,
    targets: semanticNavigationTargets,
    onActivate: () => props.onActivate?.(),
    createSessionView: createBoundAgenticView,
  });
  const sessions = createDurableSessionWorkspace({
    workspace: () => props.agenticHost?.sessionWorkspace,
    authorityState: currentAuthorityState,
    busy,
    safeMode,
    corpus,
    projection: {
      snapshots: viewSnapshots,
      create: createBoundAgenticView,
      setTitle: (id, title) => views.setViewTitle(id, title),
      activate: (id) => views.activateView(id),
      activateAndFocus: navigation.activateAndFocus,
      close: closeView,
      discard: discardViewDuringRestoration,
    },
    publishSummaries: (summaries) => agentSessionSummaries.publish(summaries),
    showToast,
    dismissToast,
    onRestored: () => archiveDialog.close(false),
    onDeleted: () => archiveDialog.clearDeletion(),
    clearNavigation: navigation.clearSemanticNavigationTarget,
    navigate: navigation.navigateToAgenticSemanticTarget,
  });
  const {
    sessionChanging,
    sessionSummaries,
    archivedSessionSummaries,
    reconcileSessionSnapshot,
    forkAgenticResponse,
    openAgenticView,
    restoreAgenticViews,
  } = sessions;
  const {
    activePluginViewId,
    setActivePluginViewId,
    clearSemanticNavigationTarget,
    navigateToAgenticSemanticTarget,
    observeComputerOperationApprovalAttention,
    revealTab,
    activateWorkspaceView,
    scheduleTabScrollStateUpdate,
  } = navigation;
  const appChat = createConversationDock({
    activeApp: activePluginViewId,
    document: id => {
      const instance = pluginViewInstances().get(id);
      if (instance?.state === "mounted" && currentAuthorityState() === "active" && !safeMode()) return instance.document;
    },
    openConversation: doc => props.agenticHost!.openWorkspaceConversation!(doc),
    viewFor: session => [...viewSnapshots().values()].find(v => sessionIdForView(v) === session)?.instance.id,
    createView: chat => createBoundAgenticView(chat.sessionId, chat.title, false),
    error: () => showToast("Could not open this document’s conversation. Try Open conversation again."),
  });
  const archiveDialog = createArchivedSessionDialog({
    archivedSessionSummaries,
    sessionChanging,
    archivedInventoryLoading: sessions.archivedInventoryLoading,
    refreshArchivedSessionInventory: sessions.refreshArchivedSessionInventory,
    restoreArchivedSession: sessions.restoreArchivedSession,
    deleteArchivedSessionPermanently: sessions.deleteArchivedSessionPermanently,
    onClose: () => props.onArchiveDialogClose?.(),
  });
  const alerts = createWorkspaceAlerts({
    desktop: () => props.desktopNotifications,
    open: id => {
      if (!destroyed && !safeMode() && viewSnapshots().has(id)) navigation.activateAndFocus(id);
    },
  });
  const ArchivedSessionDialog = archiveDialog.View;
  const viewMenu = createWorkspaceViewMenu({
    builtInAvailableViews: catalog.listViews(),
    openAgenticView,
    createView,
    busy,
    safeMode,
    sessionChanging,
    pluginViewCatalogLoading,
    pluginViewCatalogError,
    pluginViewCatalog,
    openPluginViewConsent,
    refreshCatalog: installedViews.refreshCatalog,
    installedAvailable: () =>
      props.pluginViews !== undefined,
  });
  const WorkspaceViewMenu = viewMenu.View;
  const WorkspaceTabs = createWorkspaceTabs({
    tabScrollState: navigation.tabScrollState,
    scrollTabs: navigation.scrollTabs,
    registerTabList: navigation.registerTabList,
    updateTabScrollState: navigation.updateTabScrollState,
    workspaceViewIds,
    viewSnapshots,
    pluginViewInstances,
    activePluginViewId,
    computerOperationApprovalAttention:
      navigation.computerOperationApprovalAttention,
    promptActivityLabel: id => promptActivity[id],
    sessionSummaries,
    sessionChanging,
    closeSessionView: sessions.closeSessionView,
    renameSessionView: sessions.renameSessionView,
    archiveSessionView: sessions.archiveSessionView,
    closePluginView,
    registerTab: navigation.registerTab,
    activateWorkspaceView,
    externalTabMount: () => props.tabMount !== undefined,
    ViewMenu: WorkspaceViewMenu,
  });
  let pluginRecordPresentationToolbar: HTMLDivElement | undefined;
  let nextToastId = 0;
  let destroyed = false;
  let previousAuthorityState = currentAuthorityState();
  let previousOpenViewRequest = props.openViewRequest ?? 0;
  let previousUtilityRequest = props.utilityRequest?.id ?? 0;
  let previousCoreConfigurationRevision = props.coreConfigurationRevision ?? 0;
  let previousRelevanceAuthorizationRevision =
    props.relevanceAuthorizationRevision ?? 0;
  let previousRelevanceIndexRevision = props.relevanceIndexRevision ?? 0;
  let observedSessionWorkspace = props.agenticHost?.sessionWorkspace;

  function currentAuthorityState(): WorkspaceAuthorityState {
    return props.authorityState ??
      (props.agenticHost === undefined ? "suspended" : "active");
  }

  function showToast(
    text: string,
    options: { persistent?: boolean } = {},
  ): void {
    nextToastId += 1;
    setToast({
      id: nextToastId,
      text,
      autoDismiss: options.persistent !== true,
    });
  }

  function dismissToast(): void {
    setToast(undefined);
  }

  function openPluginViewConsent(view: PluginViewTypeDescriptor): void {
    const opened = installedViews.openConsent(view);
    if (opened.kind === "unavailable") {
      showToast("Installed app views are not available right now.");
      return;
    }
    clearSemanticNavigationTarget();
    const id = opened.instanceId;
    props.onActivate?.();
    setActivePluginViewId(id);
    setSelectedSessionUrl(undefined);
    viewMenu.close();
    queueMicrotask(() => revealTab(id, true));
  }

  function closePluginView(instanceId: string, announce = true): void {
    const instance = pluginViewInstances().get(instanceId);
    if (instance === undefined) return;
    const orderedBeforeClose = workspaceViewIds();
    const closedIndex = orderedBeforeClose.indexOf(instanceId);
    installedViews.close(instanceId);
    navigation.removeTab(instanceId);
    if (activePluginViewId() === instanceId) {
      setActivePluginViewId(undefined);
      const remaining = orderedBeforeClose.filter(
        (candidate) => candidate !== instanceId,
      );
      const fallback = remaining[Math.min(closedIndex, remaining.length - 1)];
      if (fallback !== undefined) {
        queueMicrotask(() => activateWorkspaceView(fallback, true));
      } else {
        setSelectedSessionUrl(undefined);
      }
    }
    if (announce) showToast("Installed app view closed and its consent retired.");
  }

  function closeAllPluginViews(): void {
    for (const instanceId of installedViews.closeAll()) {
      navigation.removeTab(instanceId);
    }
    setActivePluginViewId(undefined);
  }

  function replaceViewSnapshots(snapshots: readonly FrontendViewSnapshot[]) {
    alerts.retain(new Set(snapshots.map(snapshot => snapshot.instance.id)));
    setViewSnapshots(
      new Map(snapshots.map((snapshot) => [snapshot.instance.id, snapshot])),
    );
  }

  function replaceModuleSnapshots(
    snapshots: readonly FrontendModuleSnapshot[],
  ) {
    setModuleSnapshots(
      new Map(snapshots.map((snapshot) => [snapshot.moduleId, snapshot])),
    );
  }

  const viewSubscription = views.subscribe(replaceViewSnapshots);
  const moduleSubscription = modules.subscribe(replaceModuleSnapshots);
  replaceViewSnapshots(views.snapshot());
  replaceModuleSnapshots(modules.snapshot());

  function createView(
    descriptor: ResolvedFrontendViewDescriptor,
    initialState: unknown = {},
    focusTab = true,
  ): string | undefined {
    if (destroyed || safeMode()) {
      return undefined;
    }
    dismissToast();
    try {
      const viewId = views.createView(
        descriptor.moduleId,
        descriptor.id,
        initialState,
      );
      viewMenu.close();
      if (focusTab) {
        clearSemanticNavigationTarget();
        setActivePluginViewId(undefined);
        queueMicrotask(() => revealTab(viewId, true));
      }
      return viewId;
    } catch {
      showToast("The bundled view could not be created.");
      return undefined;
    }
  }

  function createBoundAgenticView(
    sessionId: string,
    title: string,
    focusTab = true,
    draftText = "",
  ): string | undefined {
    const descriptor = catalog.findView(
      AGENTIC_FRONTEND_MODULE_ID,
      AGENTIC_WORKSPACE_CONTRIBUTION_ID,
    );
    if (descriptor === undefined) {
      showToast("The bundled Agentic workspace is unavailable.");
      return undefined;
    }
    const viewId = createView(
      descriptor,
      draftText.length === 0
        ? {
          schemaVersion: 1,
          sessionId,
        }
        : {
          schemaVersion: 1,
          sessionId,
          draftText,
        },
      focusTab,
    );
    if (viewId !== undefined) {
      views.setViewTitle(viewId, title);
    }
    return viewId;
  }

  async function toggleSpatialModule(announce = true): Promise<void> {
    if (busy() || safeMode()) {
      return;
    }
    setBusy(true);
    if (announce) {
      dismissToast();
    }
    try {
      const state = moduleSnapshots().get(SPATIAL_FRONTEND_MODULE_ID)?.state;
      if (state === "loaded") {
        await modules.disposeModule(SPATIAL_FRONTEND_MODULE_ID);
        if (announce) {
          showToast(
            "Spatial presentation was removed without reconstructing Agentic views.",
          );
        }
      } else {
        await modules.load(SPATIAL_FRONTEND_MODULE_ID);
        if (announce) {
          showToast(
            "Spatial presentation is active. Its status reports WebGPU, WebGL, or the accessible DOM fallback actually in use.",
          );
        }
      }
    } catch {
      showToast("The bundled spatial presentation could not be loaded.");
    } finally {
      setBusy(false);
    }
  }

  async function discardViewDuringRestoration(viewId: string): Promise<void> {
    try {
      const closeOperation = views.closeView(viewId);
      navigation.viewClosed(viewId);
      await closeOperation;
    } catch {
      // FrontendViewManager removes the disposable projection synchronously.
      // Continue restoration so its final active view and URL stay canonical
      // even when bounded teardown reports a late cleanup failure.
    }
  }

  async function closeView(viewId: string): Promise<boolean> {
    if (busy()) {
      return false;
    }
    try {
      const closeOperation = views.closeView(viewId);
      navigation.viewClosed(viewId);
      // FrontendViewManager removes the disposable projection and activates
      // its neighbor synchronously before bounded module cleanup begins. Keep
      // the durable-session URL aligned with that visible handoff immediately,
      // so a refresh cannot target the view that was just closed.
      const activeViewId = views.activeViewId;
      setSelectedSessionUrl(
        activeViewId === undefined
          ? undefined
          : sessionIdForView(viewSnapshots().get(activeViewId)),
      );
      await closeOperation;
      const finalActiveViewId = views.activeViewId;
      if (finalActiveViewId !== undefined) {
        queueMicrotask(() => revealTab(finalActiveViewId, true));
      }
      return true;
    } catch {
      showToast("The view closed with a bounded cleanup failure.");
      return false;
    }
  }

  async function toggleSafeMode(): Promise<void> {
    if (busy()) {
      return;
    }
    setBusy(true);
    dismissToast();
    let restoreAgentic = false;
    try {
      if (safeMode()) {
        modules.leaveSafeMode();
        setSafeMode(false);
        showToast("Feature-module loading is available again.");
        restoreAgentic = true;
      } else {
        closeAllPluginViews();
        await views.closeAll();
        await modules.enterSafeMode();
        setSafeMode(true);
        showToast(
          "Safe mode is active. Host-owned status and System controls remain available.",
        );
      }
    } catch {
      showToast("Safe-mode transition completed with a cleanup failure.");
    } finally {
      setBusy(false);
    }
    if (restoreAgentic) {
      void restoreAgenticViews();
    }
  }

  createEffect(() => {
    const revision = props.coreConfigurationRevision ?? 0;
    if (revision !== previousCoreConfigurationRevision) {
      for (const listener of [...coreConfigurationListeners]) {
        listener(props.preferredInferencePresetId);
      }
      void installedViews.refreshPresentations();
      void installedViews.refreshCatalog();
      // A blank node may not expose conversations until onboarding mounts
      // their source. Re-read the durable catalog before creating any view.
      if (![...viewSnapshots().values()].some(snapshot => sessionIdForView(snapshot) !== undefined)) {
        void restoreAgenticViews();
      }
    }
    previousCoreConfigurationRevision = revision;
  });

  createEffect(() => {
    const revision = props.relevanceAuthorizationRevision ?? 0;
    const indexRevision = props.relevanceIndexRevision ?? 0;
    const authorizationChanged = revision !== previousRelevanceAuthorizationRevision;
    if (authorizationChanged || indexRevision !== previousRelevanceIndexRevision) {
      spatialCandidateCorpus.invalidate(authorizationChanged ? "changed" : "index_changed");
      for (const listener of [...relevanceAuthorizationListeners]) listener(authorizationChanged ? "authorization" : "index");
    }
    previousRelevanceAuthorizationRevision = revision;
    previousRelevanceIndexRevision = indexRevision;
  });

  createEffect(() => {
    const closedIds = installedViews.operationsChanged();
    for (const instanceId of closedIds) {
      navigation.removeTab(instanceId);
    }
    if (closedIds.length > 0) setActivePluginViewId(undefined);
  });

  createEffect(() => {
    const workspace = props.agenticHost?.sessionWorkspace;
    if (workspace === observedSessionWorkspace) return;
    corpus.stop();
    spatialCandidateCorpus.markUnavailable();
    observedSessionWorkspace = workspace;
    if (workspace !== undefined) corpus.start(workspace);
  });

  createEffect(() => {
    const next = currentAuthorityState();
    if (next === previousAuthorityState) return;
    if (next === "locked") {
      showToast(
        "Reconnecting to local Core. Open views are preserved while commands pause.",
        { persistent: true },
      );
    } else if (next === "active") {
      // Reads interrupted by the lost connection need fresh observations.
      // Keep each view's selection; command and grant retries remain explicit.
      for (const listener of [...coreConfigurationListeners]) listener();
      showToast("Local Core connection restored. Open views are ready.");
    } else {
      installedViews.suspend();
      showToast(
        "Browser authority is unavailable. Open workspace descriptors were preserved, and privileged installed views were suspended.",
        { persistent: true },
      );
    }
    previousAuthorityState = next;
  });

  createEffect(() => {
    const request = props.openViewRequest ?? 0;
    if (request !== previousOpenViewRequest) {
      void openAgenticView();
    }
    previousOpenViewRequest = request;
  });

  createEffect(() => {
    const request = props.utilityRequest;
    if (request === undefined || request.id === previousUtilityRequest) {
      return;
    }
    previousUtilityRequest = request.id;
    if (request.command === "toggle-spatial") {
      void toggleSpatialModule();
    } else if (request.command === "toggle-safe-mode") {
      void toggleSafeMode();
    } else {
      archiveDialog.open();
    }
  });

  createEffect(() => {
    const snapshots = viewSnapshots();
    const activeViewId = views.activeViewId;
    const activeSessionId =
      activePluginViewId() !== undefined || activeViewId === undefined
        ? undefined
        : sessionIdForView(snapshots.get(activeViewId));
    props.onUtilityStateChange?.({
      ...(activeSessionId === undefined ? {} : { activeSessionId }),
      archiveDialogOpen: archiveDialog.opened(),
      archivedSessionCount: archivedSessionSummaries().length,
      busy: busy() || sessionChanging(),
      safeMode: safeMode(),
      spatialEnabled:
        moduleSnapshots().get(SPATIAL_FRONTEND_MODULE_ID)?.state === "loaded",
    });
  });

  createEffect(() => {
    const current = toast();
    if (current === undefined || !current.autoDismiss) return;
    const timeout = window.setTimeout(() => {
      setToast((active) =>
        active?.id === current.id ? undefined : active,
      );
    }, WORKSPACE_TOAST_AUTO_DISMISS_MS);
    onCleanup(() => window.clearTimeout(timeout));
  });

  createEffect(() => {
    const snapshots = viewSnapshots();
    for (const viewId of workspaceViewIds()) {
      void snapshots.get(viewId)?.instance.title;
      void pluginViewInstances().get(viewId)?.view.title;
    }
    queueMicrotask(scheduleTabScrollStateUpdate);
  });

  onMount(() => {
    onCleanup(bindArchiveShortcut({
      activeConversationView: () => activePluginViewId() === undefined &&
        sessionIdForView(viewSnapshots().get(views.activeViewId ?? "")) !== undefined
        ? views.activeViewId : undefined,
      enabled: () => !busy() && !safeMode() && !sessionChanging() && currentAuthorityState() === "active",
      archive: id => sessions.archiveSessionView(id, { confirm: false }),
    }));
    navigation.mount();
    if (pluginRecordPresentationToolbar !== undefined) {
      installedViews.mountPresentations(pluginRecordPresentationToolbar);
    }
    void restoreAgenticViews();
    if (props.spatialEnabledByDefault === true) {
      void toggleSpatialModule(false);
    }
  });

  onCleanup(() => {
    destroyed = true;
    alerts.dispose();
    coreConfigurationListeners.clear();
    relevanceAuthorizationListeners.clear();
    closeAllPluginViews();
    installedViews.dispose();
    corpus.dispose();
    navigation.dispose();
    sessions.dispose();
    viewSubscription.dispose();
    moduleSubscription.dispose();
    semanticNavigationTargets.dispose();
    agentSessionSummaries.dispose();
    spatialCandidateCorpus.dispose();
    void views
      .closeAll()
      .catch(() => undefined)
      .then(() => modules.disposeAll())
      .catch(() => undefined)
      .finally(() => hostRegistration.dispose());
  });

  return (
    <section
      class="contribution-workspace"
      data-frontend-contribution-host=""
      data-command-authority-state={currentAuthorityState()}
      aria-labelledby="workspace-title"
      ref={(element) => {
        navigation.setRoot(element);
      }}
    >
      <header class="workspace-header">
        <div class="workspace-header__copy">
          <p class="workspace-eyebrow">Bundled contribution host</p>
          <h2 id="workspace-title">Workspaces</h2>
          <p>
            Independent views run through the Shell catalog and lifecycle
            boundary. Opening a view is what loads its module.
          </p>
        </div>
        <div class="workspace-actions">
          <Show when={props.showViewMenu !== false}>
            <WorkspaceViewMenu />
          </Show>
          <Show when={props.compactControls !== true}>
            <WorkspaceUtilityActions />
          </Show>
        </div>
      </header>

      <div class="workspace-runtime" aria-live="polite">
        <span>
          Module: {moduleStateLabel(moduleSnapshots().get(AGENTIC_FRONTEND_MODULE_ID))}
        </span>
        <span>
          Spatial: {moduleStateLabel(moduleSnapshots().get(SPATIAL_FRONTEND_MODULE_ID))}
        </span>
        <span>
          {workspaceViewIds().length} open view
          {workspaceViewIds().length === 1 ? "" : "s"}
        </span>
        <span>{authorityStateLabel(currentAuthorityState())}</span>
      </div>

      <Show when={currentAuthorityState() !== "active"}>
        <div class="workspace-authority-notice" role="status" aria-live="polite">
          {currentAuthorityState() === "locked"
            ? "Reconnecting to local Core. Your open views remain in place; commands will resume when authority returns."
            : "Browser authority is unavailable. Privileged commands and installed app contexts are suspended."}
        </div>
      </Show>

      <Show when={toast()}>
        {(current) => (
          <Portal>
            <div
              class="br-notice workspace-toast" data-tone="info"
              role="status"
              aria-live="polite"
              aria-atomic="true"
            >
              <span class="workspace-toast__message">{current().text}</span>
              <Button variant="quiet"
                type="button"
                class="workspace-toast__close"
                aria-label="Dismiss notification"
                onClick={() => dismissToast()}
              >
                <span aria-hidden="true">×</span>
              </Button>
            </div>
          </Portal>
        )}
      </Show>

      <Show
        when={
          props.tabMount !== undefined ||
          workspaceViewIds().length > 0 ||
          props.agenticHost?.sessionWorkspace !== undefined
        }
      >
        <Show when={props.tabMount} fallback={<WorkspaceTabs />}>
          {(mount) => (
            <Portal mount={mount()}>
              <WorkspaceTabs />
            </Portal>
          )}
        </Show>
      </Show>

      <ArchivedSessionDialog />

      <div
        hidden
        aria-hidden="true"
        ref={(element) => {
          pluginRecordPresentationToolbar = element;
        }}
      />

      <Show
        when={workspaceViewIds().length > 0}
        fallback={
          <div class="workspace-empty" aria-busy={sessionChanging()}>
            <h3>
              {safeMode()
                ? "Feature modules paused"
                : sessionChanging()
                  ? "Restoring workspaces"
                  : currentAuthorityState() === "suspended"
                    ? "Connect to your workspace"
                    : "No workspace is open"}
            </h3>
            <Show
              when={!sessionChanging()}
              fallback={
                <UiLoadingIndicator
                  class="workspace-empty__loading"
                  label="Restoring workspaces…"
                />
              }
            >
              <p>
                {safeMode()
                  ? "Leave safe mode to load a bundled feature module."
                  : currentAuthorityState() === "suspended"
                    ? "Reconnect this browser to open your saved work. Your workspace and setup remain on this computer."
                    : currentAuthorityState() === "locked"
                      ? "Reconnecting to local Core. Open views will remain in place."
                      : "Use + View to start a conversation."}
              </p>
            </Show>
          </div>
        }
      >
        <div class="workspace-deck">
          <For each={workspaceViewIds()}>
            {(viewId) => {
              const pluginInstance = () => pluginViewInstances().get(viewId);
              const placement = () => { const chat = appChat.visible(); return chat?.viewId === viewId ? chat.placementKey : undefined; };
              return (
                <Show
                  when={pluginInstance()}
                  fallback={
                    <WorkspaceViewPane
                      viewId={viewId}
                      interactive={currentAuthorityState() === "active"}
                      snapshot={viewSnapshots().get(viewId)}
                      active={!!placement() || (activePluginViewId() === undefined && viewSnapshots().get(viewId)?.active === true)}
                      placementKey={placement()}
                      closeWindow={appChat.hide}
                      views={views}
                    />
                  }
                >
                  {(instance) => (
                    <PluginWorkspaceViewPane
                      instance={instance()}
                      active={activePluginViewId() === viewId}
                      onAuthorize={() => void installedViews.authorize(viewId)}
                      pending={installedViews.pending(instance().view)}
                      onRetry={(key) => void installedViews.retry(viewId, key)}
                      onClose={() => closePluginView(viewId)}
                      onMountTarget={target => installedViews.setMountTarget(viewId, target)}
                    />
                  )}
                </Show>
              );
            }}
          </For>
        </div>
      </Show>
    </section>
  );

  function WorkspaceUtilityActions() {
    return (
      <>
        <Button variant="secondary"
          class="workspace-action"
          type="button"
          disabled={busy() || safeMode() || sessionChanging()}
          onClick={() => void toggleSpatialModule()}
        >
          {spatialActionLabel(
            moduleSnapshots().get(SPATIAL_FRONTEND_MODULE_ID),
          )}
        </Button>
        <Button variant="secondary"
          class="workspace-action"
          type="button"
          disabled={busy()}
          onClick={() => void toggleSafeMode()}
        >
          {safeMode() ? "Leave safe mode" : "Enter safe mode"}
        </Button>
      </>
    );
  }
}

function moduleStateLabel(snapshot: FrontendModuleSnapshot | undefined): string {
  if (snapshot === undefined) {
    return "unloaded";
  }
  return snapshot.state === "failed" && snapshot.error !== undefined
    ? `${snapshot.state} · ${snapshot.error}`
    : snapshot.state;
}

function authorityStateLabel(state: WorkspaceAuthorityState): string {
  if (state === "active") return "Command authority active";
  if (state === "locked") return "Commands paused · reconnecting";
  return "Command authority suspended";
}

function spatialActionLabel(snapshot: FrontendModuleSnapshot | undefined): string {
  if (snapshot?.state === "loaded") {
    return "Disable spatial";
  }
  if (snapshot?.state === "loading" || snapshot?.state === "disposing") {
    return "Spatial changing…";
  }
  return "Enable spatial";
}
