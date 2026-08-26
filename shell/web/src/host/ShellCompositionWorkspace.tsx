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
import {
  AGENTIC_FRONTEND_MODULE_ID,
  AGENTIC_WORKSPACE_CONTRIBUTION_ID,
  agenticModuleDescriptor,
} from "../modules/agentic/descriptor";
import {
  SPATIAL_FRONTEND_MODULE_ID,
  spatialModuleDescriptor,
} from "../modules/spatial/descriptor";
import { AgentSessionSummaryBroker } from "./agentSessionSummaryBroker";
import { SemanticNavigationTargetBroker } from "./semanticNavigationTargetBroker";
import { SpatialCandidateCorpusMonitor } from "./spatialCandidateCorpus";

export type WorkspaceCommand = "toggle-spatial" | "toggle-safe-mode";

export interface WorkspaceCommandRequest {
  readonly id: number;
  readonly command: WorkspaceCommand;
}

export interface WorkspaceUtilityState {
  readonly busy: boolean;
  readonly safeMode: boolean;
  readonly spatialEnabled: boolean;
}

interface ShellCompositionWorkspaceProps {
  agenticHost: AgenticHostOperations | undefined;
  compactControls?: boolean;
  coreConfigurationRevision?: number;
  preferredInferencePresetId?: string;
  onActivate?: () => void;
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

const WORKSPACE_TOAST_AUTO_DISMISS_MS = 5_000;
const SESSION_MUTATION_DEADLINE_MS = 3_000;
const SESSION_RECONCILIATION_DEADLINE_MS = 3_000;
const SEMANTIC_NAVIGATION_DEADLINE_MS = 8_500;
const SEMANTIC_NAVIGATION_HIGHLIGHT_MS = 3_000;
const SPATIAL_CANDIDATE_CORPUS_WAIT_MS = 15_000;
const SPATIAL_CANDIDATE_CORPUS_REQUEST_DEADLINE_MS = 18_000;
const SPATIAL_CANDIDATE_CORPUS_RETRY_MS = 1_000;
const SPATIAL_CANDIDATE_CORPUS_LIMIT = 100;

export function ShellCompositionWorkspace(
  props: ShellCompositionWorkspaceProps,
) {
  const coreConfigurationListeners = new Set<
    (preferredPresetId?: string) => void
  >();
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
          onForkResponse: forkAgenticResponse,
          onNavigateSemanticTarget: navigateToAgenticSemanticTarget,
        });
      },
    },
    {
      descriptor: spatialModuleDescriptor,
      load: async () => {
        const { createSpatialModule } = await import("../modules/spatial/module");
        return createSpatialModule();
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
  const [toast, setToast] = createSignal<WorkspaceToast>();
  const viewIds = createMemo(() => [...viewSnapshots().keys()]);
  const availableViews = catalog.listViews();
  const singleAvailableView =
    availableViews.length === 1 ? availableViews[0] : undefined;
  const tabElements = new Map<string, HTMLButtonElement>();
  let viewMenu: HTMLDetailsElement | undefined;
  let nextToastId = 0;
  let destroyed = false;
  let restorationController: AbortController | undefined;
  let previousAgenticHost = props.agenticHost;
  let previousOpenViewRequest = props.openViewRequest ?? 0;
  let previousUtilityRequest = props.utilityRequest?.id ?? 0;
  let previousCoreConfigurationRevision = props.coreConfigurationRevision ?? 0;
  let workspaceRoot: HTMLElement | undefined;
  let semanticNavigationController: AbortController | undefined;
  let semanticNavigationHighlight: HTMLElement | undefined;
  let semanticNavigationHighlightTimeout: number | undefined;
  let spatialCandidateCorpusMonitorTimer: number | undefined;
  let spatialCandidateCorpusMonitorController: AbortController | undefined;
  let spatialCandidateCorpusRevision: number | undefined;
  let spatialCandidateCorpusNeedsCatalogFence = true;
  let observedSessionWorkspace = props.agenticHost?.sessionWorkspace;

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
        // immediately and recovery requires a successful catalog fence before
        // any replacement projection may become current.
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
        queueMicrotask(() => tabElements.get(viewId)?.focus());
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
  ): Promise<boolean> {
    if (
      destroyed ||
      safeMode() ||
      !CANONICAL_SESSION_ID.test(target.sessionId) ||
      !CANONICAL_SESSION_ID.test(target.messageBraneId) ||
      !CANONICAL_SESSION_ID.test(target.turnId)
    ) {
      return false;
    }
    const existing = [...viewSnapshots().values()].find(
      (snapshot) => sessionIdForView(snapshot) === target.sessionId,
    );
    let viewId: string;
    if (existing !== undefined) {
      viewId = existing.instance.id;
      activateAndFocus(viewId);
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
      setSelectedSessionUrl(target.sessionId);
    }
    semanticNavigationTargets.publish(viewId, target);
    return focusSemanticMessageAfterRender(viewId, target);
  }

  function focusSemanticMessageAfterRender(
    viewId: string,
    target: SpatialSemanticNavigationTarget,
  ): Promise<boolean> {
    clearSemanticNavigationTarget();
    const root = workspaceRoot;
    if (root === undefined) return Promise.resolve(false);
    const controller = new AbortController();
    semanticNavigationController = controller;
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
        }
        resolve(found);
      };
      const focusTarget = (): boolean => {
        if (settled || controller.signal.aborted) return false;
        const pane = Array.from(
          root.querySelectorAll<HTMLElement>(".workspace-pane"),
        ).find((candidate) => candidate.id === `workspace-panel-${viewId}`);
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
      observer.observe(root, { childList: true, subtree: true });
      deadline = window.setTimeout(
        () => finish(false),
        SEMANTIC_NAVIGATION_DEADLINE_MS,
      );
    });
  }

  function clearSemanticNavigationTarget(): void {
    semanticNavigationController?.abort();
    semanticNavigationController = undefined;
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
    if (workspace === undefined || destroyed || busy() || safeMode() || sessionChanging()) {
      if (workspace === undefined && !destroyed) {
        showToast(
          "This page is read-only. Reopen Branespace from the fresh launch link printed by the local node.",
        );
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
          "This page is read-only. Reopen Branespace from the fresh launch link printed by the local node.",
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
      const requestedSessionId = requestedSessionIdFromUrl();
      const restorableRequestedSessionId =
        requestedSessionId !== undefined &&
        !archivedSessionIds.has(requestedSessionId)
          ? requestedSessionId
          : undefined;
      const viewBySession = new Map<string, string>();
      for (const session of [...sessions].reverse()) {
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
        setSelectedSessionUrl(preferredSessionId);
      }
      dismissToast();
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

  async function closeView(viewId: string): Promise<boolean> {
    if (busy()) {
      return false;
    }
    try {
      const closeOperation = views.closeView(viewId);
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
        queueMicrotask(() => tabElements.get(finalActiveViewId)?.focus());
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

  async function restoreArchivedSession(summary: AgentSessionSummary): Promise<void> {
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
    views.activateView(viewId);
    setSelectedSessionUrl(summary.sessionId);
    return true;
  }

  function activateAndFocus(viewId: string): void {
    props.onActivate?.();
    views.activateView(viewId);
    const sessionId = sessionIdForView(viewSnapshots().get(viewId));
    if (sessionId !== undefined) setSelectedSessionUrl(sessionId);
    tabElements.get(viewId)?.focus();
  }

  function handleTabKey(event: KeyboardEvent, viewId: string): void {
    const ordered = viewIds();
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
      activateAndFocus(target);
    }
  }

  function positionTabMenu(
    event: Event & { currentTarget: HTMLDetailsElement },
  ): void {
    const details = event.currentTarget;
    if (!details.open) return;
    const summary = details.querySelector<HTMLElement>(
      ":scope > .workspace-tab-menu__summary",
    );
    const items = details.querySelector<HTMLElement>(
      ":scope > .workspace-tab-menu__items",
    );
    if (summary === null || items === null) return;
    const rect = summary.getBoundingClientRect();
    const menuWidth = Math.min(230, window.innerWidth - 16);
    const left = Math.min(
      Math.max(8, rect.left),
      Math.max(8, window.innerWidth - menuWidth - 8),
    );
    items.style.setProperty("--workspace-tab-menu-top", `${rect.bottom + 6}px`);
    items.style.setProperty("--workspace-tab-menu-left", `${left}px`);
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

  async function retireAuthorityViews(): Promise<void> {
    if (destroyed) {
      return;
    }
    setBusy(true);
    try {
      await views.closeAll();
      await modules.disposeModule(AGENTIC_FRONTEND_MODULE_ID);
      showToast(
        "Command authority ended, so command-capable feature views were closed. A newly opened Agentic view is read-only.",
      );
    } catch {
      showToast("Command authority ended; feature cleanup reported a failure.");
    } finally {
      setBusy(false);
    }
  }

  createEffect(() => {
    const revision = props.coreConfigurationRevision ?? 0;
    if (revision !== previousCoreConfigurationRevision) {
      for (const listener of [...coreConfigurationListeners]) {
        listener(props.preferredInferencePresetId);
      }
    }
    previousCoreConfigurationRevision = revision;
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
    const currentAgenticHost = props.agenticHost;
    if (
      previousAgenticHost !== undefined &&
      currentAgenticHost === undefined
    ) {
      void retireAuthorityViews();
    } else if (
      previousAgenticHost === undefined &&
      currentAgenticHost !== undefined &&
      viewIds().length === 0
    ) {
      void restoreAgenticViews();
    }
    previousAgenticHost = currentAgenticHost;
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
    } else {
      void toggleSafeMode();
    }
  });

  createEffect(() => {
    props.onUtilityStateChange?.({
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

  onMount(() => {
    void restoreAgenticViews();
    if (props.spatialEnabledByDefault === true) {
      void toggleSpatialModule(false);
    }
  });

  onCleanup(() => {
    destroyed = true;
    coreConfigurationListeners.clear();
    stopSpatialCandidateCorpusMonitor();
    clearSemanticNavigationTarget();
    restorationController?.abort();
    viewSubscription.dispose();
    moduleSubscription.dispose();
    semanticNavigationTargets.dispose();
    agentSessionSummaries.dispose();
    spatialCandidateCorpus.dispose();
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
        <span>{viewIds().length} open view{viewIds().length === 1 ? "" : "s"}</span>
        <span>{props.agenticHost === undefined ? "Read-only" : "Command authority active"}</span>
      </div>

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
          viewIds().length > 0 ||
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

      <Show
        when={viewIds().length > 0}
        fallback={
          <div class="workspace-empty">
            <h3>{safeMode() ? "Feature modules paused" : "No workspace is open"}</h3>
            <p>
              {safeMode()
                ? "Leave safe mode to load a bundled feature module."
                : sessionChanging()
                  ? "Restoring workspaces…"
                  : props.agenticHost === undefined
                    ? "Open Branespace from a fresh launch link to create a view."
                    : "Use + View to start a conversation."}
            </p>
          </div>
        }
      >
        <div class="workspace-deck">
          <For each={viewIds()}>
            {(viewId) => (
              <WorkspaceViewPane
                viewId={viewId}
                snapshot={viewSnapshots().get(viewId)}
                views={views}
              />
            )}
          </For>
        </div>
      </Show>
    </section>
  );

  function WorkspaceTabs() {
    return (
      <div class="workspace-tabs">
        <div class="workspace-tab-list" role="tablist" aria-label="Open workspaces">
          <For each={viewIds()}>
            {(viewId) => {
              const snapshot = () => viewSnapshots().get(viewId);
              const tabId = `workspace-tab-${viewId}`;
              const panelId = `workspace-panel-${viewId}`;
              return (
                <div class="workspace-tab-wrap" role="presentation">
                  <details
                    class="workspace-tab-menu"
                    onToggle={positionTabMenu}
                  >
                    <summary
                      class="workspace-tab-menu__summary"
                      aria-label={`Session options for ${snapshot()?.instance.title ?? "workspace"}`}
                    >
                      <span aria-hidden="true">•••</span>
                    </summary>
                    <div class="workspace-tab-menu__items">
                      <button
                        type="button"
                        aria-label={`Close ${snapshot()?.instance.title ?? "workspace"} view without archiving`}
                        disabled={sessionChanging()}
                        onClick={() => void closeSessionView(viewId)}
                      >
                        Close
                      </button>
                      <button
                        type="button"
                        disabled={sessionChanging()}
                        onClick={() => void renameSessionView(viewId)}
                      >
                        Rename
                      </button>
                      <button
                        type="button"
                        aria-label={`Archive ${snapshot()?.instance.title ?? "workspace"} and preserve its history`}
                        disabled={sessionChanging()}
                        onClick={() => void archiveSessionView(viewId)}
                      >
                        Archive
                      </button>
                      <details class="workspace-tab-info">
                        <summary>Info</summary>
                        <SessionInfo snapshot={snapshot()} />
                      </details>
                    </div>
                  </details>
                  <button
                    ref={(element) => tabElements.set(viewId, element)}
                    id={tabId}
                    class="workspace-tab"
                    classList={{
                      "workspace-tab--active": snapshot()?.active === true,
                    }}
                    type="button"
                    role="tab"
                    aria-selected={snapshot()?.active === true}
                    aria-controls={panelId}
                    tabIndex={snapshot()?.active === true ? 0 : -1}
                    onClick={() => activateAndFocus(viewId)}
                    onKeyDown={(event) => handleTabKey(event, viewId)}
                  >
                    <span class="workspace-tab__label">
                      {snapshot()?.instance.title ?? "Workspace"}
                    </span>
                  </button>
                </div>
              );
            }}
          </For>
        </div>
        <Show
          when={
            props.agenticHost?.sessionWorkspace !== undefined &&
            (props.showViewMenu !== false || props.tabMount !== undefined)
          }
        >
          <ArchivedSessionMenu />
        </Show>
        <Show when={props.tabMount !== undefined}>
          <WorkspaceViewMenu toolbar />
        </Show>
      </div>
    );
  }

  function ArchivedSessionMenu() {
    const archivedCount = () => archivedSessionSummaries().length;

    return (
      <details
        class="workspace-view-menu workspace-view-menu--toolbar workspace-archived-sessions"
        onToggle={(event) => {
          if (event.currentTarget.open) {
            void refreshArchivedSessionInventory();
          }
        }}
      >
        <summary
          class="workspace-action"
          aria-label={`Archived sessions, ${archivedCount()}`}
        >
          Archived {archivedCount()}
        </summary>
        <div
          class="workspace-view-menu__items"
          aria-busy={archivedInventoryLoading()}
        >
          <Show
            when={!archivedInventoryLoading()}
            fallback={<span role="status">Refreshing archived sessions…</span>}
          >
            <Show
              when={archivedCount() > 0}
              fallback={<span>No archived sessions.</span>}
            >
              <For each={archivedSessionSummaries()}>
                {(summary) => {
                  const identity = () =>
                    archivedSessionIdentity(
                      summary.sessionId,
                      archivedSessionSummaries(),
                    );
                  return (
                    <button
                      type="button"
                      aria-label={`Restore archived session ${summary.title}, ID ${identity()}`}
                      disabled={sessionChanging()}
                      onClick={(event) => {
                        const details =
                          event.currentTarget.closest<HTMLDetailsElement>(
                            "details",
                          );
                        const toggle =
                          details?.querySelector<HTMLElement>(":scope > summary");
                        details?.removeAttribute("open");
                        toggle?.focus();
                        void restoreArchivedSession(summary);
                      }}
                    >
                      <strong>{summary.title}</strong>
                      <span>
                        {summary.turnCount} durable turn
                        {summary.turnCount === 1 ? "" : "s"} · ID {identity()} ·
                        Restore
                      </span>
                    </button>
                  );
                }}
              </For>
            </Show>
          </Show>
        </div>
      </details>
    );
  }

  function WorkspaceViewMenu(menuProps: { toolbar?: boolean }) {
    const openDescriptor = (descriptor: ResolvedFrontendViewDescriptor) => {
      if (descriptor.moduleId === AGENTIC_FRONTEND_MODULE_ID) {
        void openAgenticView();
      } else {
        createView(descriptor);
      }
    };

    return (
      <Show
        when={singleAvailableView}
        fallback={
          <details
            class="workspace-view-menu"
            classList={{
              "workspace-view-menu--toolbar": menuProps.toolbar === true,
            }}
            ref={(element) => {
              viewMenu = element;
            }}
          >
            <summary
              class="workspace-action workspace-action--primary"
              aria-label="Open a view"
            >
              <span aria-hidden="true">+</span> View
            </summary>
            <div class="workspace-view-menu__items" role="menu">
              <For each={availableViews}>
                {(descriptor) => (
                  <button
                    type="button"
                    role="menuitem"
                    disabled={busy() || safeMode() || sessionChanging()}
                    onClick={() => openDescriptor(descriptor)}
                  >
                    <strong>{descriptor.title}</strong>
                    <span>{descriptor.description}</span>
                  </button>
                )}
              </For>
            </div>
          </details>
        }
      >
        {(descriptor) => (
          <button
            class="workspace-action workspace-action--primary"
            classList={{
              "workspace-view-menu--toolbar": menuProps.toolbar === true,
            }}
            type="button"
            disabled={busy() || safeMode() || sessionChanging()}
            aria-label={`Open ${descriptor().title}`}
            onClick={() => openDescriptor(descriptor())}
          >
            <span aria-hidden="true">+</span> View
          </button>
        )}
      </Show>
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
      hidden={props.snapshot?.active !== true}
    >
      <Show when={props.snapshot?.state !== "mounted"}>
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

function setSelectedSessionUrl(sessionId: string | undefined): void {
  const url = new URL(window.location.href);
  if (sessionId === undefined) {
    url.searchParams.delete("session");
  } else {
    url.searchParams.set("session", sessionId);
  }
  window.history.replaceState(
    window.history.state,
    document.title,
    `${url.pathname}${url.search}${url.hash}`,
  );
}

function responseForkDraft(responseText: string): string {
  const prefix = "Continue from this response:\n\n";
  const maximumResponseCharacters = 65_536 - prefix.length;
  const normalized = responseText.trim();
  return prefix + normalized.slice(0, maximumResponseCharacters);
}
