import type { FeedbackOperations } from "../contracts/feedback";
import type { OpenFunctionToolProfileDetails } from "../contracts/profileNavigation";
import type { AgenticRunDefaultsSource } from "../contracts/agenticRunDefaults";
import {
  For,
  Show,
  createEffect,
  createMemo,
  createSignal,
  onCleanup,
  onMount,
} from "solid-js";
import { Portal } from "solid-js/web";

import { agenticRuntimeOperations } from "../bridge/agenticClient";
import { samePluginViewCoordinate } from "../bridge/pluginViewClient";
import { FrontendModuleCatalog } from "../composition/catalog";
import type {
  FrontendModuleSnapshot,
  FrontendViewSnapshot,
  ResolvedFrontendViewDescriptor,
} from "../composition/contracts";
import { ExtensionRegistry } from "../composition/extensionRegistry";
import {
  FrontendHostRegistry,
  nativeDomHost,
} from "../composition/hostRegistry";
import { LocalUiCommandRegistry } from "../composition/localUiCommandRegistry";
import { FrontendModuleRuntimeManager } from "../composition/moduleRuntime";
import { withDeadline } from "../composition/lifecycle";
import { PresentationRegistry } from "../composition/presentationRegistry";
import { FrontendViewManager } from "../composition/viewManager";
import type {
  AgenticHostOperations,
  AgentSessionSummary,
} from "../contracts/agentic";
import type { SpatialSemanticNavigationTarget } from "../contracts/spatial";
import type {
  SpatialSemanticRecordOperations,
} from "../contracts/spatial";
import type { DomainRecordOperations } from "../contracts/domainRecords";
import type {
  PluginViewOperations,
  PluginViewTypeDescriptor,
} from "../contracts/pluginViews";
import {
  AGENTIC_FRONTEND_MODULE_ID,
  AGENTIC_WORKSPACE_CONTRIBUTION_ID,
  agenticModuleDescriptor,
} from "../modules/agentic/descriptor";
import {
  SPATIAL_FRONTEND_MODULE_ID,
  spatialModuleDescriptor,
} from "../modules/spatial/descriptor";
import { DomainRecordPresentationHost } from
  "../modules/spatial/domainRecordPresentationHost";
import { AgentSessionSummaryBroker } from "./agentSessionSummaryBroker";
import { SemanticNavigationTargetBroker } from "./semanticNavigationTargetBroker";
import { SpatialCandidateCorpusMonitor } from "./spatialCandidateCorpus";
import {
  PluginViewInfo,
  PluginWorkspaceViewPane,
  type PluginWorkspaceViewInstance,
} from "./PluginWorkspaceView";
import {
  SandboxedPluginViewController,
  type SandboxedPluginPresentationGateway,
} from "./sandboxedPluginView";
import { UiLoadingIndicator, UiPopoverMenu } from "./UiPrimitives";

export type WorkspaceCommand =
  | "toggle-spatial"
  | "toggle-safe-mode"
  | "open-archive";

export interface WorkspaceCommandRequest {
  readonly id: number;
  readonly command: WorkspaceCommand;
}

export interface WorkspaceUtilityState {
  readonly activeSessionId?: string;
  readonly archiveDialogOpen: boolean;
  readonly archivedSessionCount: number;
  readonly busy: boolean;
  readonly safeMode: boolean;
  readonly spatialEnabled: boolean;
}

export type WorkspaceAuthorityState = "active" | "locked" | "suspended";

interface ShellCompositionWorkspaceProps {
  agenticHost: AgenticHostOperations | undefined;
  authorityState?: WorkspaceAuthorityState;
  domainRecords?: DomainRecordOperations | undefined;
  pluginViews?: PluginViewOperations | undefined;
  spatialSemanticRecords?: SpatialSemanticRecordOperations | undefined;
  feedback?: FeedbackOperations | undefined;
  compactControls?: boolean;
  coreConfigurationRevision?: number;
  relevanceAuthorizationRevision?: number;
  preferredInferencePresetId?: string;
  onActivate?: () => void;
  onArchiveDialogClose?: () => void;
  onOpenRelevancePermissions?: () => void;
  onOpenFunctionToolProfileDetails?: OpenFunctionToolProfileDetails;
  onOpenAgenticSettings?: () => void;
  agenticRunDefaults?: AgenticRunDefaultsSource;
  onUtilityStateChange?: (state: WorkspaceUtilityState) => void;
  openViewRequest?: number;
  showViewMenu?: boolean;
  spatialEnabledByDefault?: boolean;
  tabMount?: HTMLElement;
  utilityRequest?: WorkspaceCommandRequest;
}

interface WorkspaceToast {
  readonly id: number;
  readonly text: string;
  readonly autoDismiss: boolean;
}

interface WorkspaceTabScrollState {
  readonly overflowing: boolean;
  readonly canScrollBackward: boolean;
  readonly canScrollForward: boolean;
}

const WORKSPACE_TOAST_AUTO_DISMISS_MS = 5_000;
const SESSION_MUTATION_DEADLINE_MS = 3_000;
const SESSION_RECONCILIATION_DEADLINE_MS = 3_000;
const SEMANTIC_NAVIGATION_DEADLINE_MS = 35_000;
const SEMANTIC_NAVIGATION_HIGHLIGHT_MS = 3_000;
const SPATIAL_CANDIDATE_CORPUS_WAIT_MS = 15_000;
const SPATIAL_CANDIDATE_CORPUS_REQUEST_DEADLINE_MS = 18_000;
const SPATIAL_CANDIDATE_CORPUS_RETRY_MS = 1_000;
const COMPUTER_OPERATION_ATTENTION_LABEL = "Approval";
const PLUGIN_VIEW_CATALOG_RETRY_LABEL = "Retry";
const SPATIAL_CANDIDATE_CORPUS_LIMIT = 100;
const PLUGIN_VIEW_CATALOG_REFRESH_MS = 5_000;
const SEMANTIC_TARGET_TURN_QUERY_PARAMETER = "turn";
const SEMANTIC_TARGET_MESSAGE_QUERY_PARAMETER = "message";

type SemanticNavigationHistoryMode = "preserve" | "push";

export function ShellCompositionWorkspace(
  props: ShellCompositionWorkspaceProps,
) {
  const coreConfigurationListeners = new Set<
    (preferredPresetId?: string) => void
  >();
  const relevanceAuthorizationListeners = new Set<() => void>();
  const agentSessionSummaries = new AgentSessionSummaryBroker();
  const semanticNavigationTargets = new SemanticNavigationTargetBroker();
  const spatialCandidateCorpus = new SpatialCandidateCorpusMonitor();
  const extensions = new ExtensionRegistry();
  const presentations = new PresentationRegistry();
  const uiCommands = new LocalUiCommandRegistry();
  const catalog = new FrontendModuleCatalog([
    {
      descriptor: agenticModuleDescriptor,
      load: async () => {
        const { createAgenticModule } = await import(
          "../modules/agentic/module"
        );
        return createAgenticModule({
          runtime: agenticRuntimeOperations,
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
            spatialCandidateCorpus.subscribe(listener),
          subscribeSemanticNavigationTargets: (viewId, listener) =>
            semanticNavigationTargets.subscribe(viewId, listener),
          onSessionSnapshot: reconcileSessionSnapshot,
          onComputerOperationApprovalAttentionChange:
            observeComputerOperationApprovalAttention,
          onForkResponse: forkAgenticResponse,
          onNavigateSemanticTarget: navigateToAgenticSemanticTarget,
          onOpenFunctionToolProfileDetails: props.onOpenFunctionToolProfileDetails,
          onOpenAgenticSettings: props.onOpenAgenticSettings,
          runDefaults: props.agenticRunDefaults,
        });
      },
    },
    {
      descriptor: spatialModuleDescriptor,
      load: async () => {
        const { createSpatialModule } = await import("../modules/spatial/module");
        return createSpatialModule({
          domainRecords: () => props.domainRecords,
          semanticRecords: () => props.spatialSemanticRecords,
          feedback: () => props.feedback,
          onFeedbackChanged: () => spatialCandidateCorpus.invalidate(),
          catalogRevision: () => props.coreConfigurationRevision ?? 0,
          onOpenRelevancePermissions: props.onOpenRelevancePermissions,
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
  const [sessionChanging, setSessionChanging] = createSignal(false);
  const [sessionSummaries, setSessionSummaries] = createSignal(
    new Map<string, AgentSessionSummary>(),
  );
  const [archivedSessionSummaries, setArchivedSessionSummaries] = createSignal<
    readonly AgentSessionSummary[]
  >([]);
  const [archivedInventoryLoading, setArchivedInventoryLoading] =
    createSignal(false);
  const [archiveDialogOpen, setArchiveDialogOpen] = createSignal(false);
  const [permanentDeletionCandidate, setPermanentDeletionCandidate] =
    createSignal<AgentSessionSummary>();
  const [toast, setToast] = createSignal<WorkspaceToast>();
  const [computerOperationApprovalAttention, setComputerOperationApprovalAttention] =
    createSignal<ReadonlySet<string>>(new Set());
  const [tabScrollState, setTabScrollState] =
    createSignal<WorkspaceTabScrollState>({
      overflowing: false,
      canScrollBackward: false,
      canScrollForward: false,
    });
  const [pluginViewCatalog, setPluginViewCatalog] = createSignal<
    readonly PluginViewTypeDescriptor[]
  >([]);
  const [pluginViewCatalogLoading, setPluginViewCatalogLoading] =
    createSignal(false);
  const [pluginViewCatalogError, setPluginViewCatalogError] =
    createSignal<string>();
  const [pluginViewInstances, setPluginViewInstances] = createSignal(
    new Map<string, PluginWorkspaceViewInstance>(),
  );
  const [activePluginViewId, setActivePluginViewId] = createSignal<string>();
  const viewIds = createMemo(() => [...viewSnapshots().keys()]);
  const workspaceViewIds = createMemo(() => [
    ...viewIds(),
    ...pluginViewInstances().keys(),
  ]);
  const builtInAvailableViews = catalog.listViews();
  const tabElements = new Map<string, HTMLButtonElement>();
  const pluginViewControllers = new Map<string, SandboxedPluginViewController>();
  const pluginViewMountTargets = new Map<string, HTMLDivElement>();
  let viewMenu: HTMLDetailsElement | undefined;
  let pluginViewCatalogController: AbortController | undefined;
  let pluginViewCatalogTimer: number | undefined;
  let pluginRecordPresentationHost: DomainRecordPresentationHost | undefined;
  let pluginRecordPresentationToolbar: HTMLDivElement | undefined;
  let archiveDialog: HTMLDialogElement | undefined;
  let archiveDialogCloseButton: HTMLButtonElement | undefined;
  let permanentDeletionConfirmButton: HTMLButtonElement | undefined;
  let restoreArchiveTriggerOnClose = true;
  let nextToastId = 0;
  let destroyed = false;
  let restorationController: AbortController | undefined;
  let previousAuthorityState = currentAuthorityState();
  let previousPluginViews = props.pluginViews;
  let previousOpenViewRequest = props.openViewRequest ?? 0;
  let previousUtilityRequest = props.utilityRequest?.id ?? 0;
  let previousCoreConfigurationRevision = props.coreConfigurationRevision ?? 0;
  let previousRelevanceAuthorizationRevision =
    props.relevanceAuthorizationRevision ?? 0;
  let workspaceRoot: HTMLElement | undefined;
  let semanticNavigationController: AbortController | undefined;
  let semanticNavigationSequence = 0;
  let semanticNavigationViewId: string | undefined;
  let semanticNavigationHighlight: HTMLElement | undefined;
  let semanticNavigationHighlightTimeout: number | undefined;
  let spatialCandidateCorpusMonitorTimer: number | undefined;
  let spatialCandidateCorpusMonitorController: AbortController | undefined;
  let spatialCandidateCorpusRevision: number | undefined;
  let spatialCandidateCorpusNeedsCatalogFence = true;
  let observedSessionWorkspace = props.agenticHost?.sessionWorkspace;
  let tabList: HTMLDivElement | undefined;
  let tabListResizeObserver: ResizeObserver | undefined;
  let tabScrollAnimationFrame: number | undefined;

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

  const pluginPresentations: SandboxedPluginPresentationGateway = {
    async presentCreate(reference, signal) {
      return pluginRecordPresentationHost?.presentCreate(
        reference,
        undefined,
        signal,
      ) ?? "unavailable";
    },
    async presentUpdate(reference, recordId, signal) {
      return pluginRecordPresentationHost?.presentUpdate(
        reference,
        recordId,
        undefined,
        signal,
      ) ?? "unavailable";
    },
    async presentDelete(reference, recordId, signal) {
      return pluginRecordPresentationHost?.presentDelete(
        reference,
        recordId,
        undefined,
        signal,
      ) ?? "unavailable";
    },
  };

  function stopPluginViewCatalogRefresh(): void {
    pluginViewCatalogController?.abort();
    pluginViewCatalogController = undefined;
    if (pluginViewCatalogTimer !== undefined) {
      window.clearTimeout(pluginViewCatalogTimer);
      pluginViewCatalogTimer = undefined;
    }
  }

  function schedulePluginViewCatalogRefresh(): void {
    if (
      destroyed ||
      safeMode() ||
      props.pluginViews === undefined ||
      pluginViewInstances().size === 0 ||
      pluginViewCatalogTimer !== undefined
    ) {
      return;
    }
    pluginViewCatalogTimer = window.setTimeout(() => {
      pluginViewCatalogTimer = undefined;
      void refreshPluginViewCatalog();
    }, PLUGIN_VIEW_CATALOG_REFRESH_MS);
  }

  async function refreshPluginViewCatalog(): Promise<void> {
    const operations = props.pluginViews;
    if (destroyed || safeMode() || operations === undefined) {
      setPluginViewCatalog([]);
      setPluginViewCatalogError(undefined);
      return;
    }
    pluginViewCatalogController?.abort();
    const controller = new AbortController();
    pluginViewCatalogController = controller;
    setPluginViewCatalogLoading(true);
    setPluginViewCatalogError(undefined);
    try {
      const response = await operations.listPluginViewTypes({
        signal: controller.signal,
      });
      if (
        destroyed ||
        controller.signal.aborted ||
        pluginViewCatalogController !== controller ||
        props.pluginViews !== operations
      ) {
        return;
      }
      setPluginViewCatalog(response.viewTypes);
      reconcilePluginViewCatalog(response.viewTypes);
    } catch {
      if (!controller.signal.aborted && !destroyed) {
        setPluginViewCatalog([]);
        setPluginViewCatalogError(
          "Installed app views could not be read from Core.",
        );
      }
    } finally {
      if (pluginViewCatalogController === controller) {
        pluginViewCatalogController = undefined;
        setPluginViewCatalogLoading(false);
      }
      schedulePluginViewCatalogRefresh();
    }
  }

  function reconcilePluginViewCatalog(
    currentViews: readonly PluginViewTypeDescriptor[],
  ): void {
    for (const instance of pluginViewInstances().values()) {
      const current = currentViews.find(
        (candidate) =>
          candidate.declaringPluginId === instance.view.declaringPluginId &&
          candidate.viewTypeId === instance.view.viewTypeId,
      );
      if (
        current === undefined ||
        !samePluginViewCoordinate(current, instance.view)
      ) {
        failPluginView(
          instance.id,
          "This installed view release is no longer current. Close it and choose the current release from + View.",
        );
      }
    }
  }

  function openPluginViewConsent(view: PluginViewTypeDescriptor): void {
    if (
      destroyed ||
      safeMode() ||
      props.pluginViews === undefined ||
      props.domainRecords === undefined
    ) {
      showToast("Installed app views are not available right now.");
      return;
    }
    clearSemanticNavigationTarget();
    const id = `installed-view-${crypto.randomUUID()}`;
    setPluginViewInstances((current) => {
      const next = new Map(current);
      next.set(id, { id, view, state: "consent" });
      return next;
    });
    props.onActivate?.();
    setActivePluginViewId(id);
    setSelectedSessionUrl(undefined);
    viewMenu?.removeAttribute("open");
    queueMicrotask(() => revealTab(id, true));
    schedulePluginViewCatalogRefresh();
  }

  async function authorizePluginView(instanceId: string): Promise<void> {
    const instance = pluginViewInstances().get(instanceId);
    const pluginViews = props.pluginViews;
    const domainRecords = props.domainRecords;
    const mountTarget = pluginViewMountTargets.get(instanceId);
    if (
      destroyed ||
      safeMode() ||
      instance?.state !== "consent" ||
      pluginViews === undefined ||
      domainRecords === undefined ||
      mountTarget === undefined ||
      pluginRecordPresentationHost === undefined
    ) {
      failPluginView(
        instanceId,
        "The exact installed view could not be authorized in the current Shell.",
      );
      return;
    }
    updatePluginViewInstance(instanceId, { state: "loading", error: undefined });
    const controller = new SandboxedPluginViewController({
      view: instance.view,
      pluginViews,
      domainRecords,
      presentations: pluginPresentations,
      onTerminated: (message) => failPluginView(instanceId, message),
    });
    pluginViewControllers.set(instanceId, controller);
    try {
      await controller.mount(mountTarget);
      if (
        destroyed ||
        pluginViewControllers.get(instanceId) !== controller
      ) {
        controller.dispose();
        return;
      }
      updatePluginViewInstance(instanceId, {
        state: "mounted",
        error: undefined,
      });
    } catch (error) {
      if (pluginViewControllers.get(instanceId) === controller) {
        failPluginView(
          instanceId,
          error instanceof Error
            ? error.message
            : "The installed view could not be opened.",
        );
      }
    }
  }

  function updatePluginViewInstance(
    instanceId: string,
    update: Pick<PluginWorkspaceViewInstance, "state" | "error">,
  ): void {
    setPluginViewInstances((current) => {
      const instance = current.get(instanceId);
      if (instance === undefined) return current;
      const next = new Map(current);
      next.set(instanceId, { ...instance, ...update });
      return next;
    });
  }

  function failPluginView(instanceId: string, message: string): void {
    const instance = pluginViewInstances().get(instanceId);
    if (instance === undefined) return;
    const controller = pluginViewControllers.get(instanceId);
    pluginViewControllers.delete(instanceId);
    controller?.dispose();
    updatePluginViewInstance(instanceId, { state: "failed", error: message });
  }

  function closePluginView(instanceId: string, announce = true): void {
    const instance = pluginViewInstances().get(instanceId);
    if (instance === undefined) return;
    const orderedBeforeClose = workspaceViewIds();
    const closedIndex = orderedBeforeClose.indexOf(instanceId);
    pluginViewControllers.get(instanceId)?.dispose();
    pluginViewControllers.delete(instanceId);
    pluginViewMountTargets.delete(instanceId);
    tabElements.delete(instanceId);
    setPluginViewInstances((current) => {
      const next = new Map(current);
      next.delete(instanceId);
      return next;
    });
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
    schedulePluginViewCatalogRefresh();
  }

  function closeAllPluginViews(): void {
    stopPluginViewCatalogRefresh();
    for (const controller of pluginViewControllers.values()) {
      controller.dispose();
    }
    pluginViewControllers.clear();
    pluginViewMountTargets.clear();
    for (const instanceId of pluginViewInstances().keys()) {
      tabElements.delete(instanceId);
    }
    setPluginViewInstances(new Map());
    setActivePluginViewId(undefined);
  }

  function observeComputerOperationApprovalAttention(
    viewId: string,
    pending: boolean,
  ): void {
    if (destroyed) return;
    let changed = false;
    setComputerOperationApprovalAttention((current) => {
      if (current.has(viewId) === pending) return current;
      changed = true;
      const next = new Set(current);
      if (pending) next.add(viewId);
      else next.delete(viewId);
      return next;
    });
    if (changed && pending) {
      queueMicrotask(() => {
        if (computerOperationApprovalAttention().has(viewId)) {
          revealTab(viewId, false);
        }
      });
    }
  }

  function stopSpatialCandidateCorpusMonitor(): void {
    if (spatialCandidateCorpusMonitorTimer !== undefined) {
      window.clearTimeout(spatialCandidateCorpusMonitorTimer);
      spatialCandidateCorpusMonitorTimer = undefined;
    }
    spatialCandidateCorpusMonitorController?.abort();
    spatialCandidateCorpusMonitorController = undefined;
    spatialCandidateCorpusRevision = undefined;
    spatialCandidateCorpusNeedsCatalogFence = true;
  }

  function scheduleSpatialCandidateCorpusObservation(
    workspace: NonNullable<AgenticHostOperations["sessionWorkspace"]>,
    delayMilliseconds: number,
  ): void {
    if (
      destroyed ||
      props.agenticHost?.sessionWorkspace !== workspace ||
      spatialCandidateCorpusMonitorTimer !== undefined
    ) {
      return;
    }
    spatialCandidateCorpusMonitorTimer = window.setTimeout(() => {
      spatialCandidateCorpusMonitorTimer = undefined;
      void observeSpatialCandidateCorpus(workspace);
    }, delayMilliseconds);
  }

  function startSpatialCandidateCorpusMonitor(
    workspace: NonNullable<AgenticHostOperations["sessionWorkspace"]>,
  ): void {
    scheduleSpatialCandidateCorpusObservation(workspace, 0);
  }

  async function observeSpatialCandidateCorpus(
    workspace: NonNullable<AgenticHostOperations["sessionWorkspace"]>,
  ): Promise<void> {
    if (
      destroyed ||
      props.agenticHost?.sessionWorkspace !== workspace ||
      spatialCandidateCorpusMonitorController !== undefined
    ) {
      return;
    }
    const controller = new AbortController();
    spatialCandidateCorpusMonitorController = controller;
    let retryDelay = 0;
    try {
      const afterRevision = spatialCandidateCorpusRevision ?? 0;
      const observation = await withDeadline(
        workspace.waitForAgentSessionCorpusRevision({
          afterRevision,
          waitMilliseconds:
            spatialCandidateCorpusRevision === undefined ||
            spatialCandidateCorpusNeedsCatalogFence
              ? 0
              : SPATIAL_CANDIDATE_CORPUS_WAIT_MS,
          signal: controller.signal,
        }),
        SPATIAL_CANDIDATE_CORPUS_REQUEST_DEADLINE_MS,
        "Spatial candidate corpus observation",
      );
      if (
        destroyed ||
        controller.signal.aborted ||
        props.agenticHost?.sessionWorkspace !== workspace
      ) {
        return;
      }
      const advanced = observation.revision > afterRevision;
      if (
        spatialCandidateCorpusRevision === undefined ||
        spatialCandidateCorpusNeedsCatalogFence ||
        advanced
      ) {
        const catalog = await withDeadline(
          workspace.listAgentSessions({
            limit: SPATIAL_CANDIDATE_CORPUS_LIMIT,
            signal: controller.signal,
          }),
          SESSION_RECONCILIATION_DEADLINE_MS,
          "Spatial candidate catalog fence",
        );
        if (
          destroyed ||
          controller.signal.aborted ||
          props.agenticHost?.sessionWorkspace !== workspace
        ) {
          return;
        }
        setSessionSummaries(
          new Map(
            catalog.sessions.map((session) => [session.sessionId, session]),
          ),
        );
        agentSessionSummaries.publish(catalog.sessions);
        spatialCandidateCorpusRevision = observation.revision;
        spatialCandidateCorpusNeedsCatalogFence = false;
      }
      spatialCandidateCorpus.observeRevision(observation.revision);
    } catch {
      if (!controller.signal.aborted && !destroyed) {
        // A failed authenticated observation proves neither continued currency
        // nor a specific change. Retained semantic projections become stale
        // immediately; a successful catalog fence is required before any
        // replacement projection may become current.
        spatialCandidateCorpus.markUnavailable();
        spatialCandidateCorpusNeedsCatalogFence = true;
        retryDelay = SPATIAL_CANDIDATE_CORPUS_RETRY_MS;
      }
    } finally {
      controller.abort();
      if (spatialCandidateCorpusMonitorController === controller) {
        spatialCandidateCorpusMonitorController = undefined;
      }
      scheduleSpatialCandidateCorpusObservation(workspace, retryDelay);
    }
  }

  async function runBoundedSessionOperation<T>(
    label: string,
    deadlineMs: number,
    operation: (signal: AbortSignal) => Promise<T>,
  ): Promise<T> {
    const controller = new AbortController();
    try {
      return await withDeadline(
        operation(controller.signal),
        deadlineMs,
        label,
      );
    } finally {
      controller.abort();
    }
  }

  function publishActiveSessionSummaries(
    summaries: ReadonlyMap<string, AgentSessionSummary>,
  ): void {
    setSessionSummaries(new Map(summaries));
    agentSessionSummaries.publish([...summaries.values()]);
  }

  function rememberArchivedSession(summary: AgentSessionSummary): void {
    setArchivedSessionSummaries((current) => [
      summary,
      ...current.filter((candidate) => candidate.sessionId !== summary.sessionId),
    ]);
  }

  function forgetArchivedSession(sessionId: string): void {
    setArchivedSessionSummaries((current) =>
      current.filter((candidate) => candidate.sessionId !== sessionId),
    );
  }

  function applyArchivedSession(summary: AgentSessionSummary): void {
    const active = new Map(sessionSummaries());
    active.delete(summary.sessionId);
    publishActiveSessionSummaries(active);
    rememberArchivedSession(summary);
  }

  function applyRestoredSession(summary: AgentSessionSummary): void {
    const active = new Map(sessionSummaries());
    active.set(summary.sessionId, summary);
    publishActiveSessionSummaries(active);
    forgetArchivedSession(summary.sessionId);
  }

  async function reconcileCreatedSessionViews(
    previousSessionIds: ReadonlySet<string>,
  ): Promise<boolean> {
    const workspace = props.agenticHost?.sessionWorkspace;
    if (workspace === undefined || destroyed) return false;
    try {
      const catalog = await runBoundedSessionOperation(
        "Agent session creation reconciliation",
        SESSION_RECONCILIATION_DEADLINE_MS,
        (signal) => workspace.listAgentSessions({ limit: 100, signal }),
      );
      if (destroyed) return false;
      setSessionSummaries(
        new Map(catalog.sessions.map((session) => [session.sessionId, session])),
      );
      const represented = new Set(
        [...viewSnapshots().values()]
          .map((snapshot) => sessionIdForView(snapshot))
          .filter((sessionId): sessionId is string => sessionId !== undefined),
      );
      const created = catalog.sessions.filter(
        (session) =>
          !previousSessionIds.has(session.sessionId) &&
          !represented.has(session.sessionId),
      );
      for (const session of [...created].reverse()) {
        createBoundAgenticView(session.sessionId, session.title, false);
      }
      const newest = created[0];
      if (newest === undefined) return false;
      const newestView = [...viewSnapshots().values()].find(
        (snapshot) => sessionIdForView(snapshot) === newest.sessionId,
      );
      if (newestView !== undefined) {
        activateAndFocus(newestView.instance.id);
      }
      setSelectedSessionUrl(newest.sessionId);
      showToast("New view created after reconciling with Core.");
      return true;
    } catch {
      return false;
    }
  }

  async function reconcileArchivedSessionView(
    viewId: string,
    sessionId: string,
  ): Promise<boolean> {
    const workspace = props.agenticHost?.sessionWorkspace;
    if (workspace === undefined || destroyed) return false;
    try {
      const catalog = await runBoundedSessionOperation(
        "Agent session archive reconciliation",
        SESSION_RECONCILIATION_DEADLINE_MS,
        (signal) =>
          workspace.listAgentSessions({
            limit: 100,
            includeArchived: true,
            signal,
          }),
      );
      if (destroyed) return false;
      const archived = catalog.sessions.find(
        (session) => session.sessionId === sessionId,
      );
      // Absence from a bounded catalog is not proof that Core archived the
      // session. Only reconcile the disposable browser projection when Core
      // returns the exact durable session in its archived state.
      if (archived?.archived !== true) {
        return false;
      }
      applyArchivedSession(archived);
      await closeView(viewId);
      showToast("Session archived after reconciling with Core.");
      return true;
    } catch {
      return false;
    }
  }

  async function reconcileRestoredSession(
    sessionId: string,
  ): Promise<AgentSessionSummary | undefined> {
    const workspace = props.agenticHost?.sessionWorkspace;
    if (workspace === undefined || destroyed) return undefined;
    try {
      const catalog = await runBoundedSessionOperation(
        "Agent session restore reconciliation",
        SESSION_RECONCILIATION_DEADLINE_MS,
        (signal) =>
          workspace.listAgentSessions({
            limit: 100,
            includeArchived: true,
            signal,
          }),
      );
      if (destroyed) return undefined;
      const restored = catalog.sessions.find(
        (session) => session.sessionId === sessionId,
      );
      // A missing entry or an archived entry proves neither restore success nor
      // failure. Only the exact non-archived Core projection may be reopened.
      return restored?.archived === false ? restored : undefined;
    } catch {
      return undefined;
    }
  }

  async function refreshArchivedSessionInventory(): Promise<void> {
    const workspace = props.agenticHost?.sessionWorkspace;
    if (
      workspace === undefined ||
      destroyed ||
      sessionChanging() ||
      archivedInventoryLoading()
    ) {
      return;
    }
    setArchivedInventoryLoading(true);
    try {
      const catalog = await runBoundedSessionOperation(
        "Archived agent session inventory",
        SESSION_RECONCILIATION_DEADLINE_MS,
        (signal) =>
          workspace.listAgentSessions({
            limit: 100,
            includeArchived: true,
            signal,
          }),
      );
      if (destroyed) return;
      setArchivedSessionSummaries(
        catalog.sessions.filter((session) => session.archived),
      );
    } catch {
      if (!destroyed) {
        showToast("Archived sessions could not be refreshed from Core.");
      }
    } finally {
      setArchivedInventoryLoading(false);
    }
  }

  function finishArchiveDialogClose(): void {
    setArchiveDialogOpen(false);
    setPermanentDeletionCandidate(undefined);
    const restoreFocus = restoreArchiveTriggerOnClose;
    restoreArchiveTriggerOnClose = true;
    if (restoreFocus) {
      queueMicrotask(() => {
        props.onArchiveDialogClose?.();
      });
    }
  }

  function closeArchiveDialog(restoreFocus = true): void {
    restoreArchiveTriggerOnClose = restoreFocus;
    const dialog = archiveDialog;
    if (dialog?.open && typeof dialog.close === "function") {
      dialog.close();
      return;
    }
    dialog?.removeAttribute("open");
    finishArchiveDialogClose();
  }

  function openArchiveDialog(): void {
    restoreArchiveTriggerOnClose = true;
    setArchiveDialogOpen(true);
    const dialog = archiveDialog;
    if (dialog !== undefined && !dialog.open) {
      if (typeof dialog.showModal === "function") {
        dialog.showModal();
      } else {
        dialog.setAttribute("open", "");
      }
    }
    queueMicrotask(() => archiveDialogCloseButton?.focus());
    void refreshArchivedSessionInventory();
  }

  function replaceViewSnapshots(snapshots: readonly FrontendViewSnapshot[]) {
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

  function reconcileSessionSnapshot(
    viewId: string,
    summary: AgentSessionSummary,
  ): void {
    if (destroyed) return;
    if (summary.archived) {
      applyArchivedSession(summary);
      void closeView(viewId);
      return;
    }
    forgetArchivedSession(summary.sessionId);
    setSessionSummaries((current) => mapWithSession(current, summary));
    views.setViewTitle(viewId, summary.title);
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
      viewMenu?.removeAttribute("open");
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
        ? { schemaVersion: 1, sessionId }
        : { schemaVersion: 1, sessionId, draftText },
      focusTab,
    );
    if (viewId !== undefined) {
      views.setViewTitle(viewId, title);
    }
    return viewId;
  }

  async function navigateToAgenticSemanticTarget(
    target: SpatialSemanticNavigationTarget,
    historyMode: SemanticNavigationHistoryMode = "push",
  ): Promise<boolean> {
    if (
      destroyed ||
      safeMode() ||
      !CANONICAL_SESSION_ID.test(target.sessionId) ||
      !CANONICAL_SESSION_ID.test(target.messageBraneId) ||
      !CANONICAL_SESSION_ID.test(target.turnId) ||
      archivedSessionSummaries().some(
        (summary) => summary.sessionId === target.sessionId,
      )
    ) {
      return false;
    }
    clearSemanticNavigationTarget();
    const existing = [...viewSnapshots().values()].find(
      (snapshot) => sessionIdForView(snapshot) === target.sessionId,
    );
    let viewId: string;
    if (existing !== undefined) {
      viewId = existing.instance.id;
      activateAndFocus(viewId, false);
    } else {
      const summary = sessionSummaries().get(target.sessionId);
      const createdViewId = createBoundAgenticView(
        target.sessionId,
        summary?.title ?? "Related conversation",
        true,
      );
      if (createdViewId === undefined) {
        return false;
      }
      viewId = createdViewId;
      views.activateView(viewId);
      props.onActivate?.();
      setActivePluginViewId(undefined);
      revealTab(viewId, true);
    }
    const navigationSequence = semanticNavigationSequence;
    if (historyMode === "push") {
      setSelectedSessionUrl(target.sessionId, target, "push");
    }
    semanticNavigationTargets.publish(viewId, target);
    const focused = await focusSemanticMessageAfterRender(viewId, target);
    if (
      !focused &&
      !destroyed &&
      navigationSequence === semanticNavigationSequence &&
      sameSemanticNavigationTarget(
        requestedSemanticNavigationTargetFromUrl(),
        target,
      )
    ) {
      // The active conversation changed, but Core could not prove the exact
      // message target. Keep the session URL truthful without retaining a
      // broken message deep link.
      setSelectedSessionUrl(target.sessionId);
    }
    return focused;
  }

  function navigateToRequestedBrowserLocation(): void {
    if (destroyed || safeMode()) return;
    clearSemanticNavigationTarget();
    const target = requestedSemanticNavigationTargetFromUrl();
    const sessionId = target?.sessionId ?? requestedSessionIdFromUrl();
    if (sessionId === undefined) return;
    if (
      archivedSessionSummaries().some(
        (summary) => summary.sessionId === sessionId,
      )
    ) {
      setVisibleWorkspaceSessionUrl();
      return;
    }
    if (target !== undefined) {
      void navigateToAgenticSemanticTarget(target, "preserve");
      return;
    }
    const existing = [...viewSnapshots().values()].find(
      (snapshot) => sessionIdForView(snapshot) === sessionId,
    );
    if (existing !== undefined) {
      activateAndFocus(existing.instance.id);
      return;
    }
    const summary = sessionSummaries().get(sessionId);
    const viewId = createBoundAgenticView(
      sessionId,
      summary?.title ?? "Restoring session…",
      true,
    );
    if (viewId !== undefined) {
      views.activateView(viewId);
      setSelectedSessionUrl(sessionId);
    }
  }

  function setVisibleWorkspaceSessionUrl(): void {
    const activeViewId = views.activeViewId;
    setSelectedSessionUrl(
      activePluginViewId() !== undefined || activeViewId === undefined
        ? undefined
        : sessionIdForView(viewSnapshots().get(activeViewId)),
    );
  }

  function focusSemanticMessageAfterRender(
    viewId: string,
    target: SpatialSemanticNavigationTarget,
  ): Promise<boolean> {
    const root = workspaceRoot;
    if (root === undefined) return Promise.resolve(false);
    const controller = new AbortController();
    semanticNavigationController = controller;
    semanticNavigationViewId = viewId;
    return new Promise<boolean>((resolve) => {
      let settled = false;
      let observer: MutationObserver | undefined;
      let deadline: number | undefined;
      const finish = (found: boolean): void => {
        if (settled) return;
        settled = true;
        observer?.disconnect();
        if (deadline !== undefined) window.clearTimeout(deadline);
        if (semanticNavigationController === controller) {
          semanticNavigationController = undefined;
          semanticNavigationViewId = undefined;
        }
        resolve(found);
      };
      const focusTarget = (): boolean => {
        if (settled || controller.signal.aborted) return false;
        const pane = Array.from(
          root.querySelectorAll<HTMLElement>(".workspace-pane"),
        ).find((candidate) => candidate.id === `workspace-panel-${viewId}`);
        if (pane === undefined || pane.hidden) return false;
        const profile = pane?.querySelector<HTMLFormElement>(".agentic-form");
        const reader = pane?.querySelector<HTMLElement>(".agentic-reader");
        if (
          profile?.getAttribute("aria-busy") === "true" ||
          reader?.getAttribute("aria-busy") === "true"
        ) {
          return false;
        }
        const message = Array.from(
          pane?.querySelectorAll<HTMLElement>("[data-spatial-id]") ?? [],
        ).find(
          (candidate) =>
            candidate.dataset.spatialId === target.messageBraneId &&
            candidate.dataset.spatialTurnId === target.turnId,
        );
        if (message === undefined) return false;
        semanticNavigationHighlight = message;
        message.classList.add("agentic-session-message--semantic-target");
        message.scrollIntoView?.({
          block: "center",
          behavior: prefersReducedMotion() ? "auto" : "smooth",
        });
        message.focus({ preventScroll: true });
        semanticNavigationHighlightTimeout = window.setTimeout(() => {
          if (semanticNavigationHighlight === message) {
            message.classList.remove("agentic-session-message--semantic-target");
            semanticNavigationHighlight = undefined;
          }
          semanticNavigationHighlightTimeout = undefined;
        }, SEMANTIC_NAVIGATION_HIGHLIGHT_MS);
        finish(true);
        return true;
      };
      controller.signal.addEventListener("abort", () => finish(false), {
        once: true,
      });
      if (focusTarget()) return;
      observer = new MutationObserver(() => {
        focusTarget();
      });
      observer.observe(root, {
        attributes: true,
        attributeFilter: ["aria-busy"],
        childList: true,
        subtree: true,
      });
      deadline = window.setTimeout(
        () => finish(false),
        SEMANTIC_NAVIGATION_DEADLINE_MS,
      );
    });
  }

  function clearSemanticNavigationTarget(): void {
    semanticNavigationSequence += 1;
    semanticNavigationController?.abort();
    semanticNavigationController = undefined;
    semanticNavigationViewId = undefined;
    semanticNavigationHighlight?.classList.remove(
      "agentic-session-message--semantic-target",
    );
    semanticNavigationHighlight = undefined;
    if (semanticNavigationHighlightTimeout !== undefined) {
      window.clearTimeout(semanticNavigationHighlightTimeout);
      semanticNavigationHighlightTimeout = undefined;
    }
  }

  async function forkAgenticResponse(request: {
    readonly sourceViewId: string;
    readonly sourceSessionId: string;
    readonly sourceTurnId: string;
    readonly responseText: string;
  }): Promise<void> {
    const workspace = props.agenticHost?.sessionWorkspace;
    const sourceView = viewSnapshots().get(request.sourceViewId);
    if (
      workspace === undefined ||
      destroyed ||
      busy() ||
      safeMode() ||
      sessionChanging() ||
      sessionIdForView(sourceView) !== request.sourceSessionId ||
      !CANONICAL_SESSION_ID.test(request.sourceTurnId) ||
      request.responseText.trim().length === 0
    ) {
      throw new TypeError("A new durable conversation cannot be created right now.");
    }
    setSessionChanging(true);
    showToast("Starting a new conversation…", { persistent: true });
    const controller = new AbortController();
    try {
      const created = await workspace.createAgentSession({
        signal: controller.signal,
      });
      if (destroyed) return;
      setSessionSummaries((current) => mapWithSession(current, created.session));
      const draftText = responseForkDraft(request.responseText);
      const viewId = createBoundAgenticView(
        created.session.sessionId,
        created.session.title,
        true,
        draftText,
      );
      if (viewId === undefined) {
        throw new TypeError("The new conversation view could not be opened.");
      }
      setSelectedSessionUrl(created.session.sessionId);
      showToast("New conversation opened with the response ready in your draft.");
    } catch (error) {
      if (!destroyed) {
        showToast(
          "The new-session response was uncertain. Reload the Shell to reconcile from Core before trying again.",
        );
      }
      throw error;
    } finally {
      controller.abort();
      setSessionChanging(false);
    }
  }

  async function openAgenticView(focusTab = true): Promise<void> {
    const workspace = props.agenticHost?.sessionWorkspace;
    if (
      workspace === undefined ||
      currentAuthorityState() !== "active" ||
      destroyed ||
      busy() ||
      safeMode() ||
      sessionChanging()
    ) {
      if (workspace === undefined && !destroyed) {
        showToast(
          "This browser is not connected. Reconnect to Branespace to open your saved work.",
        );
      } else if (!destroyed && currentAuthorityState() === "locked") {
        showToast("Reconnecting to local Core. Open views are preserved while commands pause.");
      }
      return;
    }
    setSessionChanging(true);
    showToast("Creating a view…", { persistent: true });
    const previousSessionIds = new Set(sessionSummaries().keys());
    try {
      const created = await runBoundedSessionOperation(
        "Agent session creation",
        SESSION_MUTATION_DEADLINE_MS,
        (signal) => workspace.createAgentSession({ signal }),
      );
      if (destroyed) return;
      setSessionSummaries((current) =>
        mapWithSession(current, created.session),
      );
      const viewId = createBoundAgenticView(
        created.session.sessionId,
        created.session.title,
        focusTab,
      );
      if (viewId !== undefined) {
        setSelectedSessionUrl(created.session.sessionId);
        showToast("New view created.");
      }
    } catch {
      if (
        !destroyed &&
        !(await reconcileCreatedSessionViews(previousSessionIds))
      ) {
        showToast(
          "The session creation response was uncertain. Reload the Shell to reconcile from Core before trying again.",
        );
      }
    } finally {
      setSessionChanging(false);
    }
  }

  async function restoreAgenticViews(): Promise<void> {
    const workspace = props.agenticHost?.sessionWorkspace;
    if (
      workspace === undefined ||
      destroyed ||
      safeMode() ||
      sessionChanging()
    ) {
      if (workspace === undefined && !destroyed) {
        showToast(
          "This browser is not connected. Reconnect to Branespace to open your saved work.",
        );
      }
      return;
    }
    restorationController?.abort();
    stopSpatialCandidateCorpusMonitor();
    spatialCandidateCorpus.markUnavailable();
    const controller = new AbortController();
    restorationController = controller;
    setSessionChanging(true);
    showToast("Restoring workspaces…", { persistent: true });
    try {
      let baselineRevision: number | undefined;
      try {
        baselineRevision = (
          await workspace.waitForAgentSessionCorpusRevision({
            afterRevision: 0,
            waitMilliseconds: 0,
            signal: controller.signal,
          })
        ).revision;
      } catch {
        if (destroyed || controller.signal.aborted) return;
        // The catalog remains useful for restoration, but semantic projections
        // stay degraded until the revision observation and catalog fence both
        // recover successfully.
        spatialCandidateCorpus.markUnavailable();
      }
      const catalog = await workspace.listAgentSessions({
        limit: 100,
        includeArchived: true,
        signal: controller.signal,
      });
      if (destroyed || controller.signal.aborted) return;
      if (baselineRevision !== undefined) {
        spatialCandidateCorpusRevision = baselineRevision;
        spatialCandidateCorpusNeedsCatalogFence = false;
        spatialCandidateCorpus.observeRevision(baselineRevision);
      }
      setArchivedSessionSummaries(
        catalog.sessions.filter((session) => session.archived),
      );
      const archivedSessionIds = new Set(
        catalog.sessions
          .filter((session) => session.archived)
          .map((session) => session.sessionId),
      );
      let sessions = catalog.sessions.filter((session) => !session.archived);
      if (sessions.length === 0) {
        const created = await workspace.createAgentSession({
          signal: controller.signal,
        });
        sessions = [created.session];
      }
      if (destroyed || controller.signal.aborted) return;
      setSessionSummaries(
        new Map(sessions.map((session) => [session.sessionId, session])),
      );
      agentSessionSummaries.publish(sessions);
      const requestedSemanticTarget =
        requestedSemanticNavigationTargetFromUrl();
      const requestedSessionId =
        requestedSemanticTarget?.sessionId ?? requestedSessionIdFromUrl();
      const restorableRequestedSessionId =
        requestedSessionId !== undefined &&
        !archivedSessionIds.has(requestedSessionId)
          ? requestedSessionId
          : undefined;
      const viewBySession = new Map<string, string>();
      for (const snapshot of viewSnapshots().values()) {
        const sessionId = sessionIdForView(snapshot);
        if (sessionId === undefined) continue;
        if (archivedSessionIds.has(sessionId)) {
          await discardViewDuringRestoration(snapshot.instance.id);
          continue;
        }
        if (!viewBySession.has(sessionId)) {
          viewBySession.set(sessionId, snapshot.instance.id);
        }
      }
      if (destroyed || controller.signal.aborted) return;
      for (const session of [...sessions].reverse()) {
        const existingViewId = viewBySession.get(session.sessionId);
        if (existingViewId !== undefined) {
          views.setViewTitle(existingViewId, session.title);
          continue;
        }
        const viewId = createBoundAgenticView(
          session.sessionId,
          session.title,
          false,
        );
        if (viewId !== undefined) viewBySession.set(session.sessionId, viewId);
      }
      if (
        restorableRequestedSessionId !== undefined &&
        !viewBySession.has(restorableRequestedSessionId)
      ) {
        const viewId = createBoundAgenticView(
          restorableRequestedSessionId,
          "Restoring session…",
          false,
        );
        if (viewId !== undefined) {
          viewBySession.set(restorableRequestedSessionId, viewId);
        }
      }
      const preferredSessionId =
        restorableRequestedSessionId ?? sessions[0]?.sessionId;
      const preferredViewId =
        preferredSessionId === undefined
          ? undefined
          : viewBySession.get(preferredSessionId);
      if (preferredViewId !== undefined) {
        views.activateView(preferredViewId);
        setSelectedSessionUrl(
          preferredSessionId,
          requestedSemanticTarget?.sessionId === preferredSessionId
            ? requestedSemanticTarget
            : undefined,
        );
      }
      dismissToast();
      if (
        preferredViewId !== undefined &&
        requestedSemanticTarget?.sessionId === preferredSessionId
      ) {
        queueMicrotask(() => {
          if (!destroyed && !controller.signal.aborted) {
            void navigateToAgenticSemanticTarget(
              requestedSemanticTarget,
              "preserve",
            );
          }
        });
      }
    } catch {
      if (!destroyed && !controller.signal.aborted) {
        showToast(
          "Durable sessions could not be restored from Core. No session was created or retried automatically.",
        );
      }
    } finally {
      if (restorationController === controller) {
        restorationController = undefined;
      }
      setSessionChanging(false);
      if (!destroyed && props.agenticHost?.sessionWorkspace === workspace) {
        startSpatialCandidateCorpusMonitor(workspace);
      }
    }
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
      if (semanticNavigationViewId === viewId) {
        clearSemanticNavigationTarget();
      }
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
      if (semanticNavigationViewId === viewId) {
        clearSemanticNavigationTarget();
      }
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

  async function closeSessionView(viewId: string): Promise<void> {
    if (sessionChanging()) return;
    if (await closeView(viewId)) {
      showToast("View closed. The durable session remains available.");
    }
  }

  async function renameSessionView(viewId: string): Promise<void> {
    const summary = sessionSummaryForView(viewSnapshots().get(viewId), sessionSummaries());
    const workspace = props.agenticHost?.sessionWorkspace;
    if (summary === undefined || workspace === undefined || sessionChanging()) {
      return;
    }
    const requested = window.prompt("Rename this session", summary.title)?.trim();
    if (requested === undefined || requested.length === 0 || requested === summary.title) {
      return;
    }
    setSessionChanging(true);
    showToast("Saving the new name…", { persistent: true });
    try {
      const result = await workspace.renameAgentSession({
        sessionId: summary.sessionId,
        title: requested,
      });
      if (destroyed) return;
      setSessionSummaries((current) => mapWithSession(current, result.session));
      views.setViewTitle(viewId, result.session.title);
      spatialCandidateCorpus.invalidate();
      showToast("Renamed.");
    } catch {
      if (!destroyed) {
        showToast(
          "The rename response was uncertain. Reload the Shell to reconcile the durable name from Core.",
        );
      }
    } finally {
      setSessionChanging(false);
    }
  }

  async function archiveSessionView(viewId: string): Promise<void> {
    const summary = sessionSummaryForView(viewSnapshots().get(viewId), sessionSummaries());
    const workspace = props.agenticHost?.sessionWorkspace;
    if (summary === undefined || workspace === undefined || sessionChanging()) {
      return;
    }
    if (
      !window.confirm(
        `Archive “${summary.title}”? Its conversation history is preserved and can be restored from Archived sessions.`,
      )
    ) {
      return;
    }
    setSessionChanging(true);
    showToast("Archiving the session…", { persistent: true });
    try {
      const result = await runBoundedSessionOperation(
        "Agent session archive",
        SESSION_MUTATION_DEADLINE_MS,
        (signal) =>
          workspace.archiveAgentSession({
            sessionId: summary.sessionId,
            signal,
          }),
      );
      if (destroyed) return;
      if (
        result.session.sessionId !== summary.sessionId ||
        result.session.archived !== true
      ) {
        throw new TypeError("Agent session archive response is stale.");
      }
      spatialCandidateCorpus.invalidate();
      applyArchivedSession(result.session);
      await closeView(viewId);
      showToast("Session archived.");
    } catch {
      if (
        !destroyed &&
        !(await reconcileArchivedSessionView(viewId, summary.sessionId))
      ) {
        showToast(
          "The archive response was uncertain. Reload the Shell to reconcile from Core.",
        );
      }
    } finally {
      setSessionChanging(false);
    }
  }

  async function restoreArchivedSession(
    summary: AgentSessionSummary,
  ): Promise<void> {
    const workspace = props.agenticHost?.sessionWorkspace;
    if (
      workspace === undefined ||
      destroyed ||
      sessionChanging() ||
      archivedInventoryLoading() ||
      !summary.archived
    ) {
      return;
    }
    setSessionChanging(true);
    showToast("Restoring the session…", { persistent: true });
    try {
      const result = await runBoundedSessionOperation(
        "Agent session restore",
        SESSION_MUTATION_DEADLINE_MS,
        (signal) =>
          workspace.restoreAgentSession({
            sessionId: summary.sessionId,
            signal,
          }),
      );
      if (destroyed) return;
      if (
        result.session.sessionId !== summary.sessionId ||
        result.session.archived !== false
      ) {
        throw new TypeError("Agent session restore response is stale.");
      }
      applyRestoredSession(result.session);
      spatialCandidateCorpus.invalidate();
      closeArchiveDialog(false);
      showToast(
        openRestoredSessionView(result.session)
          ? "Session restored."
          : "Session restored, but its view could not be opened.",
      );
    } catch {
      const reconciled = destroyed
        ? undefined
        : await reconcileRestoredSession(summary.sessionId);
      if (reconciled !== undefined && !destroyed) {
        applyRestoredSession(reconciled);
        spatialCandidateCorpus.invalidate();
        closeArchiveDialog(false);
        showToast(
          openRestoredSessionView(reconciled)
            ? "Session restored after reconciling with Core."
            : "Session was restored in Core, but its view could not be opened.",
        );
      } else if (!destroyed) {
        showToast(
          "The restore response was uncertain. Refresh Archived sessions to reconcile from Core before trying again.",
        );
      }
    } finally {
      setSessionChanging(false);
    }
  }

  function requestPermanentDeletion(summary: AgentSessionSummary): void {
    if (sessionChanging() || archivedInventoryLoading()) return;
    setPermanentDeletionCandidate(summary);
    queueMicrotask(() => permanentDeletionConfirmButton?.focus());
  }

  async function deleteArchivedSessionPermanently(
    summary: AgentSessionSummary,
  ): Promise<void> {
    const workspace = props.agenticHost?.sessionWorkspace;
    if (
      workspace === undefined ||
      destroyed ||
      sessionChanging() ||
      archivedInventoryLoading() ||
      !summary.archived
    ) {
      return;
    }
    setSessionChanging(true);
    showToast("Deleting the conversation…", { persistent: true });
    try {
      const result = await runBoundedSessionOperation(
        "Permanent Agent session deletion",
        SESSION_MUTATION_DEADLINE_MS,
        (signal) =>
          workspace.deleteAgentSessionPermanently({
            sessionId: summary.sessionId,
            signal,
          }),
      );
      if (destroyed) return;
      if (result.sessionId !== summary.sessionId || result.deleted !== true) {
        throw new TypeError("Agent session deletion response is stale.");
      }
      setPermanentDeletionCandidate(undefined);
      setArchivedSessionSummaries((current) =>
        current.filter((item) => item.sessionId !== summary.sessionId),
      );
      spatialCandidateCorpus.invalidate();
      showToast(
        result.contentCleanupPending
          ? "Conversation deleted. Core will retry pending local content cleanup."
          : "Conversation permanently deleted from this Branespace home.",
      );
    } catch {
      if (!destroyed) {
        await refreshArchivedSessionInventory();
        const stillArchived = archivedSessionSummaries().some(
          (item) => item.sessionId === summary.sessionId,
        );
        if (!stillArchived) {
          setPermanentDeletionCandidate(undefined);
          spatialCandidateCorpus.invalidate();
          showToast(
            "Conversation deletion completed, but Core's response was uncertain.",
          );
        } else {
          showToast(
            "Conversation was not deleted. Review its state before trying again.",
          );
        }
      }
    } finally {
      setSessionChanging(false);
    }
  }

  function openRestoredSessionView(summary: AgentSessionSummary): boolean {
    const existing = [...viewSnapshots().values()].find(
      (snapshot) => sessionIdForView(snapshot) === summary.sessionId,
    );
    if (existing !== undefined) {
      activateAndFocus(existing.instance.id);
      return true;
    }
    const viewId = createBoundAgenticView(
      summary.sessionId,
      summary.title,
      true,
    );
    if (viewId === undefined) return false;
    clearSemanticNavigationTarget();
    views.activateView(viewId);
    setSelectedSessionUrl(summary.sessionId);
    return true;
  }

  function activateAndFocus(viewId: string, updateUrl = true): void {
    if (updateUrl) clearSemanticNavigationTarget();
    props.onActivate?.();
    setActivePluginViewId(undefined);
    views.activateView(viewId);
    const sessionId = sessionIdForView(viewSnapshots().get(viewId));
    if (updateUrl && sessionId !== undefined) setSelectedSessionUrl(sessionId);
    revealTab(viewId, true);
  }

  function activateWorkspaceView(viewId: string, focus: boolean): void {
    const pluginInstance = pluginViewInstances().get(viewId);
    if (pluginInstance === undefined) {
      activateAndFocus(viewId);
      return;
    }
    clearSemanticNavigationTarget();
    props.onActivate?.();
    setActivePluginViewId(viewId);
    setSelectedSessionUrl(undefined);
    revealTab(viewId, focus);
  }

  function revealTab(viewId: string, focus: boolean): void {
    const tab = tabElements.get(viewId);
    if (tab === undefined) return;
    if (focus) tab.focus({ preventScroll: true });
    const list = tabList;
    if (list !== undefined) {
      const listBounds = list.getBoundingClientRect();
      const tabBounds = tab.getBoundingClientRect();
      const left =
        tabBounds.left < listBounds.left
          ? tabBounds.left - listBounds.left
          : tabBounds.right > listBounds.right
            ? tabBounds.right - listBounds.right
            : 0;
      if (left !== 0) {
        if (typeof list.scrollBy === "function") {
          list.scrollBy({
            left,
            behavior: prefersReducedMotion() ? "auto" : "smooth",
          });
        } else {
          list.scrollLeft += left;
        }
      }
    }
    scheduleTabScrollStateUpdate();
  }

  function handleTabKey(event: KeyboardEvent, viewId: string): void {
    const ordered = workspaceViewIds();
    const index = ordered.indexOf(viewId);
    if (index < 0 || ordered.length === 0) {
      return;
    }
    let target: string | undefined;
    if (event.key === "ArrowRight") {
      target = ordered[(index + 1) % ordered.length];
    } else if (event.key === "ArrowLeft") {
      target = ordered[(index - 1 + ordered.length) % ordered.length];
    } else if (event.key === "Home") {
      target = ordered[0];
    } else if (event.key === "End") {
      target = ordered.at(-1);
    }
    if (target !== undefined) {
      event.preventDefault();
      activateWorkspaceView(target, true);
    }
  }

  function registerTabList(element: HTMLDivElement): void {
    tabListResizeObserver?.disconnect();
    tabList = element;
    if (typeof ResizeObserver !== "undefined") {
      tabListResizeObserver = new ResizeObserver(scheduleTabScrollStateUpdate);
      tabListResizeObserver.observe(element);
    }
    scheduleTabScrollStateUpdate();
  }

  function scheduleTabScrollStateUpdate(): void {
    if (destroyed) return;
    if (typeof window.requestAnimationFrame !== "function") {
      updateTabScrollState();
      return;
    }
    if (tabScrollAnimationFrame !== undefined) {
      window.cancelAnimationFrame(tabScrollAnimationFrame);
    }
    tabScrollAnimationFrame = window.requestAnimationFrame(() => {
      tabScrollAnimationFrame = undefined;
      updateTabScrollState();
    });
  }

  function updateTabScrollState(): void {
    const list = tabList;
    if (list === undefined) return;
    const maximumScroll = Math.max(0, list.scrollWidth - list.clientWidth);
    const threshold = 1;
    const next: WorkspaceTabScrollState = {
      overflowing: maximumScroll > threshold,
      canScrollBackward: list.scrollLeft > threshold,
      canScrollForward: list.scrollLeft < maximumScroll - threshold,
    };
    setTabScrollState((current) =>
      current.overflowing === next.overflowing &&
      current.canScrollBackward === next.canScrollBackward &&
      current.canScrollForward === next.canScrollForward
        ? current
        : next,
    );
  }

  function scrollTabs(direction: -1 | 1): void {
    const list = tabList;
    if (list === undefined) return;
    const distance = Math.max(160, Math.round(list.clientWidth * 0.72));
    const left = direction * distance;
    if (typeof list.scrollBy === "function") {
      list.scrollBy({
        left,
        behavior: prefersReducedMotion() ? "auto" : "smooth",
      });
    } else {
      list.scrollLeft += left;
    }
    scheduleTabScrollStateUpdate();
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

  function suspendPrivilegedPluginViews(): void {
    stopPluginViewCatalogRefresh();
    for (const controller of pluginViewControllers.values()) {
      controller.dispose();
    }
    pluginViewControllers.clear();
    setPluginViewInstances((current) => {
      const next = new Map(current);
      for (const [instanceId, instance] of current) {
        next.set(instanceId, {
          ...instance,
          state: "consent",
          error: undefined,
        });
      }
      return next;
    });
  }

  createEffect(() => {
    const revision = props.coreConfigurationRevision ?? 0;
    if (revision !== previousCoreConfigurationRevision) {
      for (const listener of [...coreConfigurationListeners]) {
        listener(props.preferredInferencePresetId);
      }
      void pluginRecordPresentationHost?.refreshCatalog();
      void refreshPluginViewCatalog();
    }
    previousCoreConfigurationRevision = revision;
  });

  createEffect(() => {
    const revision = props.relevanceAuthorizationRevision ?? 0;
    if (revision !== previousRelevanceAuthorizationRevision) {
      for (const listener of [...relevanceAuthorizationListeners]) listener();
    }
    previousRelevanceAuthorizationRevision = revision;
  });

  createEffect(() => {
    const operations = props.pluginViews;
    if (operations === previousPluginViews) return;
    stopPluginViewCatalogRefresh();
    setPluginViewCatalog([]);
    setPluginViewCatalogError(undefined);
    if (previousPluginViews !== undefined) {
      closeAllPluginViews();
    }
    previousPluginViews = operations;
  });

  createEffect(() => {
    const workspace = props.agenticHost?.sessionWorkspace;
    if (workspace === observedSessionWorkspace) return;
    stopSpatialCandidateCorpusMonitor();
    spatialCandidateCorpus.markUnavailable();
    observedSessionWorkspace = workspace;
    if (workspace !== undefined) startSpatialCandidateCorpusMonitor(workspace);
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
      showToast("Local Core connection restored. Open views are ready.");
    } else {
      suspendPrivilegedPluginViews();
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
      openArchiveDialog();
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
      archiveDialogOpen: archiveDialogOpen(),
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
    window.addEventListener("resize", scheduleTabScrollStateUpdate);
    window.addEventListener("popstate", navigateToRequestedBrowserLocation);
    if (pluginRecordPresentationToolbar !== undefined) {
      pluginRecordPresentationHost = new DomainRecordPresentationHost({
        toolbar: pluginRecordPresentationToolbar,
        overlayOwner: document.body,
        operations: () => props.domainRecords,
        onRecordsChanged: () => {
          spatialCandidateCorpus.invalidate();
          void pluginRecordPresentationHost?.refreshCatalog();
        },
      });
    }
    void restoreAgenticViews();
    if (props.spatialEnabledByDefault === true) {
      void toggleSpatialModule(false);
    }
  });

  onCleanup(() => {
    destroyed = true;
    coreConfigurationListeners.clear();
    relevanceAuthorizationListeners.clear();
    closeAllPluginViews();
    pluginRecordPresentationHost?.dispose();
    pluginRecordPresentationHost = undefined;
    stopSpatialCandidateCorpusMonitor();
    clearSemanticNavigationTarget();
    restorationController?.abort();
    viewSubscription.dispose();
    moduleSubscription.dispose();
    semanticNavigationTargets.dispose();
    agentSessionSummaries.dispose();
    spatialCandidateCorpus.dispose();
    window.removeEventListener("resize", scheduleTabScrollStateUpdate);
    window.removeEventListener("popstate", navigateToRequestedBrowserLocation);
    tabListResizeObserver?.disconnect();
    tabListResizeObserver = undefined;
    tabList = undefined;
    if (tabScrollAnimationFrame !== undefined) {
      window.cancelAnimationFrame(tabScrollAnimationFrame);
      tabScrollAnimationFrame = undefined;
    }
    tabElements.clear();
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
        workspaceRoot = element;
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
              class="workspace-toast"
              role="status"
              aria-live="polite"
              aria-atomic="true"
            >
              <span class="workspace-toast__message">{current().text}</span>
              <button
                type="button"
                class="workspace-toast__close"
                aria-label="Dismiss notification"
                onClick={() => dismissToast()}
              >
                <span aria-hidden="true">×</span>
              </button>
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
              return (
                <Show
                  when={pluginInstance()}
                  fallback={
                    <WorkspaceViewPane
                      viewId={viewId}
                      snapshot={viewSnapshots().get(viewId)}
                      active={
                        activePluginViewId() === undefined &&
                        viewSnapshots().get(viewId)?.active === true
                      }
                      views={views}
                    />
                  }
                >
                  {(instance) => (
                    <PluginWorkspaceViewPane
                      instance={instance()}
                      active={activePluginViewId() === viewId}
                      onAuthorize={() => void authorizePluginView(viewId)}
                      onClose={() => closePluginView(viewId)}
                      onMountTarget={(target) => {
                        if (target === undefined) {
                          pluginViewMountTargets.delete(viewId);
                        } else {
                          pluginViewMountTargets.set(viewId, target);
                        }
                      }}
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

  function WorkspaceTabs() {
    return (
      <div class="workspace-tabs">
        <Show when={tabScrollState().overflowing}>
          <button
            class="workspace-tab-scroll workspace-tab-scroll--backward"
            type="button"
            aria-label="Scroll workspace tabs left"
            disabled={!tabScrollState().canScrollBackward}
            onClick={() => scrollTabs(-1)}
          >
            <svg viewBox="0 0 20 20" aria-hidden="true">
              <path d="m12.5 4.5-5 5.5 5 5.5" />
            </svg>
          </button>
        </Show>
        <div
          class="workspace-tab-list"
          role="tablist"
          aria-label="Open workspaces"
          aria-orientation="horizontal"
          ref={registerTabList}
          onScroll={updateTabScrollState}
        >
          <For each={workspaceViewIds()}>
            {(viewId) => {
              const snapshot = () => viewSnapshots().get(viewId);
              const pluginInstance = () => pluginViewInstances().get(viewId);
              const title = () =>
                pluginInstance()?.view.title ??
                snapshot()?.instance.title ??
                "Workspace";
              const active = () =>
                pluginInstance() === undefined
                  ? activePluginViewId() === undefined &&
                    snapshot()?.active === true
                  : activePluginViewId() === viewId;
              const approvalPending = () =>
                pluginInstance() === undefined &&
                computerOperationApprovalAttention().has(viewId);
              const agenticActivityLabel = () =>
                pluginInstance() === undefined
                  ? activeSessionStateLabel(
                      sessionSummaryForView(snapshot(), sessionSummaries()),
                    )
                  : undefined;
              const pluginStateLabel = () => {
                const state = pluginInstance()?.state;
                if (state === "consent") return "Authorize";
                if (state === "loading") return "Opening";
                if (state === "failed") return "Closed";
                return undefined;
              };
              const tabId = `workspace-tab-${viewId}`;
              const panelId = `workspace-panel-${viewId}`;
              return (
                <div class="workspace-tab-wrap" role="presentation">
                  <UiPopoverMenu
                    class="workspace-tab-menu"
                    panelClass="workspace-tab-menu__items"
                    label={`${pluginInstance() === undefined ? "Session" : "View"} options for ${title()}`}
                    tooltip={
                      pluginInstance() === undefined
                        ? "Session options"
                        : "Installed view options"
                    }
                  >
                    {() => (
                      <Show
                        when={pluginInstance()}
                        fallback={
                          <>
                            <button
                              type="button"
                              role="menuitem"
                              aria-label={`Close ${title()} view without archiving`}
                              disabled={sessionChanging()}
                              onClick={() => void closeSessionView(viewId)}
                            >
                              Close
                            </button>
                            <button
                              type="button"
                              role="menuitem"
                              disabled={sessionChanging()}
                              onClick={() => void renameSessionView(viewId)}
                            >
                              Rename
                            </button>
                            <button
                              type="button"
                              role="menuitem"
                              aria-label={`Archive ${title()} and preserve its history`}
                              disabled={sessionChanging()}
                              onClick={() => void archiveSessionView(viewId)}
                            >
                              Archive
                            </button>
                            <details class="workspace-tab-info">
                              <summary role="menuitem">Info</summary>
                              <SessionInfo snapshot={snapshot()} />
                            </details>
                          </>
                        }
                      >
                        {(instance) => (
                          <>
                            <button
                              type="button"
                              role="menuitem"
                              onClick={() => closePluginView(viewId)}
                            >
                              Close view
                            </button>
                            <details class="workspace-tab-info">
                              <summary role="menuitem">Exact release info</summary>
                              <PluginViewInfo view={instance().view} />
                            </details>
                          </>
                        )}
                      </Show>
                    )}
                  </UiPopoverMenu>
                  <button
                    ref={(element) => tabElements.set(viewId, element)}
                    id={tabId}
                    class="workspace-tab"
                    classList={{
                      "workspace-tab--active": active(),
                      "workspace-tab--attention": approvalPending(),
                    }}
                    type="button"
                    role="tab"
                    aria-selected={active()}
                    aria-controls={panelId}
                    aria-label={`${title()}${
                      agenticActivityLabel() === undefined
                        ? ""
                        : `, ${agenticActivityLabel()}`
                    }${
                      approvalPending()
                        ? `, ${COMPUTER_OPERATION_ATTENTION_LABEL.toLowerCase()} needed`
                        : ""
                    }${pluginStateLabel() === undefined ? "" : `, ${pluginStateLabel()}`}`}
                    tabIndex={active() ? 0 : -1}
                    onClick={() => activateWorkspaceView(viewId, true)}
                    onKeyDown={(event) => handleTabKey(event, viewId)}
                  >
                    <Show when={agenticActivityLabel() !== undefined}>
                      <span
                        class="ui-loading-indicator ui-loading-indicator--circular workspace-tab__activity"
                        aria-hidden="true"
                      >
                        <span class="ui-loading-indicator__graphic">
                          <span class="ui-loading-indicator__bar" />
                        </span>
                      </span>
                    </Show>
                    <span class="workspace-tab__label">
                      {title()}
                    </span>
                    <Show when={approvalPending()}>
                      <span class="workspace-tab__attention" aria-hidden="true">
                        {COMPUTER_OPERATION_ATTENTION_LABEL}
                      </span>
                    </Show>
                    <Show when={pluginStateLabel()}>
                      {(label) => (
                        <span class="workspace-tab__state" aria-hidden="true">
                          {label()}
                        </span>
                      )}
                    </Show>
                  </button>
                </div>
              );
            }}
          </For>
        </div>
        <Show when={tabScrollState().overflowing}>
          <button
            class="workspace-tab-scroll workspace-tab-scroll--forward"
            type="button"
            aria-label="Scroll workspace tabs right"
            disabled={!tabScrollState().canScrollForward}
            onClick={() => scrollTabs(1)}
          >
            <svg viewBox="0 0 20 20" aria-hidden="true">
              <path d="m7.5 4.5 5 5.5-5 5.5" />
            </svg>
          </button>
        </Show>
        <Show when={props.tabMount !== undefined}>
          <WorkspaceViewMenu toolbar />
        </Show>
      </div>
    );
  }

  function ArchivedSessionDialog() {
    const archivedCount = () => archivedSessionSummaries().length;

    return (
      <dialog
        id="workspace-archive-dialog"
        class="workspace-archive-dialog"
        aria-modal="true"
        aria-labelledby="workspace-archive-title"
        aria-describedby="workspace-archive-description"
        ref={(element) => {
          archiveDialog = element;
        }}
        onCancel={(event) => {
          event.preventDefault();
          closeArchiveDialog();
        }}
        onClose={() => finishArchiveDialogClose()}
        onClick={(event) => {
          if (event.target === event.currentTarget) closeArchiveDialog();
        }}
        onKeyDown={(event) => {
          if (event.key !== "Escape") return;
          event.preventDefault();
          closeArchiveDialog();
        }}
      >
        <section class="workspace-archive-dialog__surface">
          <header class="workspace-archive-dialog__header">
            <div>
              <p class="workspace-eyebrow">Session archive</p>
              <h2 id="workspace-archive-title">Archived conversations</h2>
              <p id="workspace-archive-description">
                Restore a conversation to make it active again, or permanently
                delete it from this Branespace home.
              </p>
            </div>
            <button
              ref={(element) => {
                archiveDialogCloseButton = element;
              }}
              class="workspace-archive-dialog__close"
              type="button"
              aria-label="Close archived conversations"
              onClick={() => closeArchiveDialog()}
            >
              <span aria-hidden="true">×</span>
              <span>Close</span>
            </button>
          </header>
          <div
            class="workspace-archive-dialog__body"
            aria-busy={archivedInventoryLoading()}
          >
            <Show
              when={!archivedInventoryLoading()}
              fallback={
                <UiLoadingIndicator
                  class="workspace-archive-dialog__status"
                  label="Refreshing archived conversations…"
                  variant="linear"
                />
              }
            >
              <Show
                when={archivedCount() > 0}
                fallback={
                  <p class="workspace-archive-dialog__status">
                    No archived conversations.
                  </p>
                }
              >
                <div class="workspace-archive-dialog__list">
                  <For each={archivedSessionSummaries()}>
                    {(summary) => {
                      const identity = () =>
                        archivedSessionIdentity(
                          summary.sessionId,
                          archivedSessionSummaries(),
                        );
                      return (
                        <article class="workspace-archive-dialog__item">
                          <div class="workspace-archive-dialog__item-copy">
                            <h3>{summary.title}</h3>
                            <p>
                              {summary.turnCount} durable turn
                              {summary.turnCount === 1 ? "" : "s"} · ID{" "}
                              {identity()}
                            </p>
                          </div>
                          <div class="workspace-archive-dialog__item-actions">
                            <button
                              class="ui-action ui-action--primary"
                              type="button"
                              aria-label={`Restore and open archived session ${summary.title}, ID ${identity()}`}
                              disabled={sessionChanging()}
                              onClick={() =>
                                void restoreArchivedSession(summary)
                              }
                            >
                              Restore and open
                            </button>
                            <button
                              class="ui-action ui-action--danger workspace-archive-dialog__delete"
                              type="button"
                              aria-label={`Delete archived session permanently ${summary.title}, ID ${identity()}`}
                              disabled={sessionChanging()}
                              onClick={() => requestPermanentDeletion(summary)}
                            >
                              Delete permanently
                            </button>
                          </div>
                          <Show
                            when={
                              permanentDeletionCandidate()?.sessionId ===
                              summary.sessionId
                            }
                          >
                            <section
                              class="workspace-archive-dialog__confirmation"
                              role="alertdialog"
                              aria-labelledby={`delete-archived-title-${summary.sessionId}`}
                              aria-describedby={`delete-archived-description-${summary.sessionId}`}
                            >
                              <h4 id={`delete-archived-title-${summary.sessionId}`}>
                                Delete “{summary.title}” permanently?
                              </h4>
                              <p id={`delete-archived-description-${summary.sessionId}`}>
                                This removes the conversation, its turn and message
                                graph, and unshared local message text from this
                                Branespace home. It cannot be undone. Durable
                                lifecycle records, independent run facts, shared
                                objects, attachments, backups, and external-provider
                                copies are not erased.
                              </p>
                              <div class="workspace-archive-dialog__confirmation-actions">
                                <button
                                  class="ui-action"
                                  type="button"
                                  disabled={sessionChanging()}
                                  onClick={() =>
                                    setPermanentDeletionCandidate(undefined)
                                  }
                                >
                                  Cancel
                                </button>
                                <button
                                  ref={(element) => {
                                    permanentDeletionConfirmButton = element;
                                  }}
                                  class="ui-action ui-action--danger workspace-archive-dialog__delete-confirm"
                                  type="button"
                                  disabled={sessionChanging()}
                                  onClick={() =>
                                    void deleteArchivedSessionPermanently(summary)
                                  }
                                >
                                  Delete permanently
                                </button>
                              </div>
                            </section>
                          </Show>
                        </article>
                      );
                    }}
                  </For>
                </div>
              </Show>
            </Show>
          </div>
          <footer class="workspace-archive-dialog__footer">
            Closing this window leaves every remaining archived conversation
            unchanged.
          </footer>
        </section>
      </dialog>
    );
  }

  function WorkspaceViewMenu(menuProps: { toolbar?: boolean }) {
    const openDescriptor = (descriptor: ResolvedFrontendViewDescriptor) => {
      viewMenu?.removeAttribute("open");
      if (descriptor.moduleId === AGENTIC_FRONTEND_MODULE_ID) {
        void openAgenticView();
      } else {
        createView(descriptor);
      }
    };

    return (
      <details
        class="workspace-view-menu"
        classList={{
          "workspace-view-menu--toolbar": menuProps.toolbar === true,
        }}
        ref={(element) => {
          viewMenu = element;
        }}
        onToggle={(event) => {
          if (event.currentTarget.open) void refreshPluginViewCatalog();
        }}
      >
        <summary
          class="workspace-action workspace-action--primary"
          aria-label="Choose a view type"
        >
          <span aria-hidden="true">+</span> View
        </summary>
        <div class="workspace-view-menu__items" role="menu">
          <p class="workspace-view-menu__label">Built in</p>
          <For each={builtInAvailableViews}>
            {(descriptor) => (
              <button
                type="button"
                role="menuitem"
                disabled={busy() || safeMode() || sessionChanging()}
                onClick={() => openDescriptor(descriptor)}
              >
                <strong>
                  {descriptor.moduleId === AGENTIC_FRONTEND_MODULE_ID
                    ? "Conversation"
                    : descriptor.title}
                </strong>
                <span>{descriptor.description}</span>
              </button>
            )}
          </For>
          <Show
            when={
              pluginViewCatalogLoading() ||
              pluginViewCatalogError() !== undefined ||
              pluginViewCatalog().length > 0
            }
          >
            <div class="workspace-view-menu__divider" role="separator" />
            <p class="workspace-view-menu__label">Installed modules</p>
          </Show>
          <Show when={pluginViewCatalogLoading()}>
            <UiLoadingIndicator
              class="workspace-view-menu__status"
              label="Checking installed app views…"
            />
          </Show>
          <Show when={pluginViewCatalogError()}>
            {(message) => (
              <div class="workspace-view-menu__error" role="alert">
                <span>{message()}</span>
                <button
                  type="button"
                  onClick={() => void refreshPluginViewCatalog()}
                >
                  {PLUGIN_VIEW_CATALOG_RETRY_LABEL}
                </button>
              </div>
            )}
          </Show>
          <For each={pluginViewCatalog()}>
            {(view) => (
              <button
                type="button"
                role="menuitem"
                disabled={
                  busy() ||
                  safeMode() ||
                  props.pluginViews === undefined ||
                  props.domainRecords === undefined
                }
                onClick={() => openPluginViewConsent(view)}
              >
                <strong>{view.title}</strong>
                <span>{view.description}</span>
                <small>
                  {view.pluginName} · {view.pluginVersion}
                </small>
              </button>
            )}
          </For>
        </div>
      </details>
    );
  }

  function SessionInfo(props: { snapshot: FrontendViewSnapshot | undefined }) {
    const summary = () => sessionSummaryForView(props.snapshot, sessionSummaries());
    return (
      <dl>
        <dt>Core session</dt>
        <dd>{sessionIdForView(props.snapshot) ?? "Unavailable"}</dd>
        <dt>Status</dt>
        <dd>{humanSessionState(summary())}</dd>
        <dt>Updated</dt>
        <dd>{summary()?.updatedAt ?? "Restoring from Core…"}</dd>
      </dl>
    );
  }

  function WorkspaceUtilityActions() {
    return (
      <>
                  <button
          class="workspace-action"
          type="button"
                    disabled={busy() || safeMode() || sessionChanging()}
          onClick={() => void toggleSpatialModule()}
        >
          {spatialActionLabel(
            moduleSnapshots().get(SPATIAL_FRONTEND_MODULE_ID),
          )}
        </button>
        <button
          class="workspace-action"
          type="button"
          disabled={busy()}
          onClick={() => void toggleSafeMode()}
        >
          {safeMode() ? "Leave safe mode" : "Enter safe mode"}
        </button>
      </>
    );
  }
}

interface WorkspaceViewPaneProps {
  readonly viewId: string;
  readonly snapshot: FrontendViewSnapshot | undefined;
  readonly active?: boolean;
  readonly views: FrontendViewManager;
}

export function WorkspaceViewPane(props: WorkspaceViewPaneProps) {
  let mountTarget: HTMLDivElement | undefined;

  onMount(() => {
    if (mountTarget !== undefined) {
      props.views.attachView(props.viewId, mountTarget);
    }
  });

  onCleanup(() => {
    if (mountTarget !== undefined) {
      void props.views
        .detachView(props.viewId, mountTarget)
        .catch(() => undefined);
    }
  });

  return (
    <section
      id={`workspace-panel-${props.viewId}`}
      class="workspace-pane"
      role="tabpanel"
      aria-labelledby={`workspace-tab-${props.viewId}`}
      hidden={(props.active ?? props.snapshot?.active) !== true}
      aria-busy={viewStateIsLoading(props.snapshot)}
    >
      <Show when={props.snapshot?.state !== "mounted"}>
        <Show
          when={!viewStateIsLoading(props.snapshot)}
          fallback={
            <UiLoadingIndicator
              class="workspace-pane__status"
              label={viewStateLabel(props.snapshot)}
              variant="linear"
            />
          }
        >
          <div
            class="workspace-pane__status"
            classList={{
              "workspace-pane__status--error": props.snapshot?.state === "failed",
            }}
            role={props.snapshot?.state === "failed" ? "alert" : "status"}
          >
            {viewStateLabel(props.snapshot)}
          </div>
        </Show>
      </Show>
      <div
        class="workspace-pane__mount"
        ref={(element) => {
          mountTarget = element;
        }}
      />
    </section>
  );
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

function viewStateLabel(snapshot: FrontendViewSnapshot | undefined): string {
  if (snapshot === undefined || snapshot.state === "created") {
    return "Preparing workspace…";
  }
  if (snapshot.state === "loading") {
    return "Loading bundled workspace…";
  }
  if (snapshot.state === "failed") {
    return snapshot.error ?? "Bundled workspace unavailable.";
  }
  if (snapshot.state === "closing") {
    return "Closing workspace…";
  }
  return "";
}

function viewStateIsLoading(
  snapshot: FrontendViewSnapshot | undefined,
): boolean {
  return (
    snapshot === undefined ||
    snapshot.state === "created" ||
    snapshot.state === "loading"
  );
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

interface AgenticViewState {
  readonly schemaVersion: 1;
  readonly sessionId: string;
  readonly draftText?: string;
}

const CANONICAL_SESSION_ID =
  /^[0-9a-f]{8}-[0-9a-f]{4}-[1-5][0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/;

function prefersReducedMotion(): boolean {
  return window.matchMedia?.("(prefers-reduced-motion: reduce)").matches === true;
}

function sessionIdForView(
  snapshot: FrontendViewSnapshot | undefined,
): string | undefined {
  if (snapshot?.instance.moduleId !== AGENTIC_FRONTEND_MODULE_ID) return undefined;
  const state = snapshot.instance.state;
  if (typeof state !== "object" || state === null || Array.isArray(state)) {
    return undefined;
  }
  const value = state as Partial<AgenticViewState>;
  return value.schemaVersion === 1 &&
    typeof value.sessionId === "string" &&
    CANONICAL_SESSION_ID.test(value.sessionId)
    ? value.sessionId
    : undefined;
}

function sessionSummaryForView(
  snapshot: FrontendViewSnapshot | undefined,
  summaries: ReadonlyMap<string, AgentSessionSummary>,
): AgentSessionSummary | undefined {
  const sessionId = sessionIdForView(snapshot);
  return sessionId === undefined ? undefined : summaries.get(sessionId);
}

function mapWithSession(
  current: ReadonlyMap<string, AgentSessionSummary>,
  session: AgentSessionSummary,
): Map<string, AgentSessionSummary> {
  const next = new Map(current);
  next.set(session.sessionId, session);
  return next;
}

function humanSessionState(summary: AgentSessionSummary | undefined): string {
  if (summary === undefined) return "Restoring";
  if (summary.activeTurnState === "queued") return "Queued in Core";
  if (summary.activeTurnState === "running") return "Working in Core";
  if (summary.activeTurnState === "cancellation_requested") {
    return "Stopping when safe";
  }
  return `${summary.turnCount} durable ${summary.turnCount === 1 ? "turn" : "turns"}`;
}

function activeSessionStateLabel(
  summary: AgentSessionSummary | undefined,
): string | undefined {
  return summary?.activeTurnState === null ||
    summary?.activeTurnState === undefined
    ? undefined
    : humanSessionState(summary);
}

function archivedSessionIdentity(
  sessionId: string,
  sessions: readonly AgentSessionSummary[],
): string {
  const compact = sessionId.replaceAll("-", "");
  let suffixLength = Math.min(8, compact.length);
  while (
    suffixLength < compact.length &&
    sessions.some(
      (candidate) =>
        candidate.sessionId !== sessionId &&
        candidate.sessionId
          .replaceAll("-", "")
          .endsWith(compact.slice(-suffixLength)),
    )
  ) {
    suffixLength = Math.min(compact.length, suffixLength + 4);
  }
  const suffix = compact.slice(-suffixLength);
  return suffixLength === compact.length ? suffix : `…${suffix}`;
}

function requestedSessionIdFromUrl(): string | undefined {
  const value = new URL(window.location.href).searchParams.get("session");
  return value !== null && CANONICAL_SESSION_ID.test(value) ? value : undefined;
}

function requestedSemanticNavigationTargetFromUrl():
  | SpatialSemanticNavigationTarget
  | undefined {
  const url = new URL(window.location.href);
  const sessionId = url.searchParams.get("session");
  const turnId = url.searchParams.get(SEMANTIC_TARGET_TURN_QUERY_PARAMETER);
  const messageBraneId = url.searchParams.get(
    SEMANTIC_TARGET_MESSAGE_QUERY_PARAMETER,
  );
  return sessionId !== null &&
    turnId !== null &&
    messageBraneId !== null &&
    CANONICAL_SESSION_ID.test(sessionId) &&
    CANONICAL_SESSION_ID.test(turnId) &&
    CANONICAL_SESSION_ID.test(messageBraneId)
    ? { sessionId, turnId, messageBraneId }
    : undefined;
}

function sameSemanticNavigationTarget(
  left: SpatialSemanticNavigationTarget | undefined,
  right: SpatialSemanticNavigationTarget,
): boolean {
  return (
    left !== undefined &&
    left.sessionId === right.sessionId &&
    left.turnId === right.turnId &&
    left.messageBraneId === right.messageBraneId
  );
}

function setSelectedSessionUrl(
  sessionId: string | undefined,
  target?: SpatialSemanticNavigationTarget,
  historyMode: "replace" | "push" = "replace",
): void {
  const url = new URL(window.location.href);
  if (sessionId === undefined) {
    url.searchParams.delete("session");
  } else {
    url.searchParams.set("session", sessionId);
  }
  if (target !== undefined && target.sessionId === sessionId) {
    url.searchParams.set(SEMANTIC_TARGET_TURN_QUERY_PARAMETER, target.turnId);
    url.searchParams.set(
      SEMANTIC_TARGET_MESSAGE_QUERY_PARAMETER,
      target.messageBraneId,
    );
  } else {
    url.searchParams.delete(SEMANTIC_TARGET_TURN_QUERY_PARAMETER);
    url.searchParams.delete(SEMANTIC_TARGET_MESSAGE_QUERY_PARAMETER);
  }
  const nextLocation = `${url.pathname}${url.search}${url.hash}`;
  const currentLocation =
    `${window.location.pathname}${window.location.search}${window.location.hash}`;
  if (nextLocation === currentLocation) return;
  window.history[historyMode === "push" ? "pushState" : "replaceState"](
    window.history.state,
    document.title,
    nextLocation,
  );
}

function responseForkDraft(responseText: string): string {
  const prefix = "Continue from this response:\n\n";
  const maximumResponseCharacters = 65_536 - prefix.length;
  const normalized = responseText.trim();
  return prefix + normalized.slice(0, maximumResponseCharacters);
}
