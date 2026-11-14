import { batch, createSignal, type Accessor } from "solid-js";
import { requestSessionAction } from "../presentation/sessionActionDialog";
import type { FrontendViewSnapshot } from "../../../composition/contracts";
import { withDeadline } from "../../../composition/lifecycle";
import type {
  AgenticHostOperations,
  AgentSessionSummary,
} from "../../../contracts/agents/agentic";
import type { SpatialSemanticNavigationTarget } from "../../../contracts/relevance/spatial";
import type { createSessionCorpusObserver } from "../runtime/sessionCorpusObserver";
import {
  CANONICAL_SESSION_ID,
  mapWithSession,
  sessionIdForView,
  sessionSummaryForView,
} from "./sessionViewIdentity";
import {
  requestedSemanticNavigationTargetFromUrl,
  requestedSessionIdFromUrl,
  setSelectedSessionUrl,
} from "../navigation/sessionLocation";

interface SessionViewProjection {
  readonly snapshots: Accessor<ReadonlyMap<string, FrontendViewSnapshot>>;
  readonly create: (
    sessionId: string,
    title: string,
    focus?: boolean,
    draft?: string,
  ) => string | undefined;
  readonly setTitle: (viewId: string, title: string) => void;
  readonly activate: (viewId: string) => void;
  readonly activateAndFocus: (viewId: string) => void;
  readonly close: (viewId: string) => Promise<boolean>;
  readonly discard: (viewId: string) => Promise<void>;
}

interface DurableSessionWorkspaceOptions {
  readonly workspace: () => AgenticHostOperations["sessionWorkspace"] | undefined;
  readonly authorityState: () => "active" | "locked" | "suspended";
  readonly busy: Accessor<boolean>;
  readonly safeMode: Accessor<boolean>;
  readonly projection: SessionViewProjection;
  readonly corpus: Pick<
    ReturnType<typeof createSessionCorpusObserver>,
    "stop" | "start" | "markUnavailable" | "invalidate" | "restoreBaseline"
  >;
  readonly publishSummaries: (summaries: readonly AgentSessionSummary[]) => void;
  readonly showToast: (
    text: string,
    options?: { persistent?: boolean },
  ) => void;
  readonly dismissToast: () => void;
  readonly onRestored: () => void;
  readonly onDeleted: () => void;
  readonly clearNavigation: () => void;
  readonly navigate: (
    target: SpatialSemanticNavigationTarget,
    historyMode: "preserve",
  ) => Promise<boolean>;
}

const SESSION_MUTATION_DEADLINE_MS = 3_000;
const SESSION_RECONCILIATION_DEADLINE_MS = 3_000;

/** Serializes durable commands and reconciles their disposable session projections. */
export function createDurableSessionWorkspace(
  options: DurableSessionWorkspaceOptions,
) {
  const [sessionChanging, setSessionChanging] = createSignal(false);
  const [sessionSummaries, setSessionSummaries] = createSignal(
    new Map<string, AgentSessionSummary>(),
  );
  const [archivedSessionSummaries, setArchivedSessionSummaries] = createSignal<
    readonly AgentSessionSummary[]
  >([]);
  const [archivedInventoryLoading, setArchivedInventoryLoading] =
    createSignal(false);
  let destroyed = false;
  let actionDialogController: AbortController | undefined;
  let restorationController: AbortController | undefined;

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
    options.publishSummaries([...summaries.values()]);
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
    const workspace = options.workspace();
    if (workspace === undefined || destroyed) return false;
    try {
      const catalog = await runBoundedSessionOperation(
        "Agent session creation reconciliation",
        SESSION_RECONCILIATION_DEADLINE_MS,
        (signal) => workspace.listAgentSessions({
          limit: 100,
          signal,
        }),
      );
      if (destroyed) return false;
      setSessionSummaries(
        new Map(catalog.sessions.map((session) => [session.sessionId, session])),
      );
      const represented = new Set(
        [...options.projection.snapshots().values()]
          .map((snapshot) => sessionIdForView(snapshot))
          .filter((sessionId): sessionId is string => sessionId !== undefined),
      );
      const created = catalog.sessions.filter(
        (session) =>
          !previousSessionIds.has(session.sessionId) &&
          !represented.has(session.sessionId),
      );
      for (const session of [...created].reverse()) {
        options.projection.create(session.sessionId, session.title, false);
      }
      const newest = created[0];
      if (newest === undefined) return false;
      const newestView = [...options.projection.snapshots().values()].find(
        (snapshot) => sessionIdForView(snapshot) === newest.sessionId,
      );
      if (newestView !== undefined) {
        options.projection.activateAndFocus(newestView.instance.id);
      }
      setSelectedSessionUrl(newest.sessionId);
      options.showToast("New view created after reconciling with Core.");
      return true;
    } catch {
      return false;
    }
  }

  async function reconcileArchivedSessionView(
    viewId: string,
    sessionId: string,
  ): Promise<boolean> {
    const workspace = options.workspace();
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
      await options.projection.close(viewId);
      options.showToast("Session archived after reconciling with Core.");
      return true;
    } catch {
      return false;
    }
  }

  async function reconcileRestoredSession(
    sessionId: string,
  ): Promise<AgentSessionSummary | undefined> {
    const workspace = options.workspace();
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
    const workspace = options.workspace();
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
        options.showToast("Archived sessions could not be refreshed from Core.");
      }
    } finally {
      setArchivedInventoryLoading(false);
    }
  }

  function reconcileSessionSnapshot(
    viewId: string,
    summary: AgentSessionSummary,
  ): void {
    if (destroyed) return;
    if (summary.archived) {
      applyArchivedSession(summary);
      void options.projection.close(viewId);
      return;
    }
    forgetArchivedSession(summary.sessionId);
    setSessionSummaries((current) => mapWithSession(current, summary));
    options.projection.setTitle(viewId, summary.title);
  }

  async function forkAgenticResponse(request: {
    readonly sourceViewId: string;
    readonly sourceSessionId: string;
    readonly sourceTurnId: string;
    readonly responseText: string;
  }): Promise<void> {
    const workspace = options.workspace();
    const sourceView = options.projection.snapshots().get(request.sourceViewId);
    if (
      workspace === undefined ||
      destroyed ||
      options.busy() ||
      options.safeMode() ||
      sessionChanging() ||
      sessionIdForView(sourceView) !== request.sourceSessionId ||
      !CANONICAL_SESSION_ID.test(request.sourceTurnId) ||
      request.responseText.trim().length === 0
    ) {
      throw new TypeError("A new durable conversation cannot be created right now.");
    }
    setSessionChanging(true);
    options.showToast("Starting a new conversation…", { persistent: true });
    const controller = new AbortController();
    try {
      const created = await workspace.createAgentSession({
        signal: controller.signal,
      });
      if (destroyed) return;
      setSessionSummaries((current) => mapWithSession(current, created.session));
      const draftText = responseForkDraft(request.responseText);
      const viewId = options.projection.create(
        created.session.sessionId,
        created.session.title,
        true,
        draftText,
      );
      if (viewId === undefined) {
        throw new TypeError("The new conversation view could not be opened.");
      }
      setSelectedSessionUrl(created.session.sessionId);
      options.showToast("New conversation opened with the response ready in your draft.");
    } catch (error) {
      if (!destroyed) {
        options.showToast(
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
    const workspace = options.workspace();
    if (
      workspace === undefined ||
      options.authorityState() !== "active" ||
      destroyed ||
      options.busy() ||
      options.safeMode() ||
      sessionChanging()
    ) {
      if (workspace === undefined && !destroyed) {
        options.showToast(
          "This browser is not connected. Reconnect to Branespace to open your saved work.",
        );
      } else if (!destroyed && options.authorityState() === "locked") {
        options.showToast("Reconnecting to local Core. Open views are preserved while commands pause.");
      }
      return;
    }
    setSessionChanging(true);
    options.showToast("Creating a view…", { persistent: true });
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
      const viewId = options.projection.create(
        created.session.sessionId,
        created.session.title,
        focusTab,
      );
      if (viewId !== undefined) {
        setSelectedSessionUrl(created.session.sessionId);
        options.showToast("New view created.");
      }
    } catch {
      if (
        !destroyed &&
        !(await reconcileCreatedSessionViews(previousSessionIds))
      ) {
        options.showToast(
          "The session creation response was uncertain. Reload the Shell to reconcile from Core before trying again.",
        );
      }
    } finally {
      setSessionChanging(false);
    }
  }

  async function restoreAgenticViews(): Promise<void> {
    const workspace = options.workspace();
    if (
      workspace === undefined ||
      destroyed ||
      options.safeMode() ||
      sessionChanging()
    ) {
      if (workspace === undefined && !destroyed) {
        options.showToast(
          "This browser is not connected. Reconnect to Branespace to open your saved work.",
        );
      }
      return;
    }
    restorationController?.abort();
    options.corpus.stop();
    options.corpus.markUnavailable();
    const controller = new AbortController();
    restorationController = controller;
    setSessionChanging(true);
    options.showToast("Restoring workspaces…", { persistent: true });
    try {
      const catalog = await workspace.listAgentSessions({
        limit: 100,
        includeArchived: true,
        signal: controller.signal,
      });
      if (destroyed || controller.signal.aborted) return;
      if (catalog.corpusRevision !== undefined) {
        options.corpus.restoreBaseline(catalog.corpusRevision);
      }
      // Hosts without a joined watermark can still restore tabs. Their corpus
      // observer keeps relevance stale until its ordinary revision/catalog fence.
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
      options.publishSummaries(sessions);
      const requestedSemanticTarget = requestedSemanticNavigationTargetFromUrl();
      const requestedSessionId = requestedSemanticTarget?.sessionId ?? requestedSessionIdFromUrl();
      const restorableRequestedSessionId =
        requestedSessionId !== undefined &&
          !archivedSessionIds.has(requestedSessionId)
          ? requestedSessionId
          : undefined;
      const viewBySession = new Map<string, string>();
      for (const snapshot of options.projection.snapshots().values()) {
        const sessionId = sessionIdForView(snapshot);
        if (sessionId === undefined) continue;
        if (archivedSessionIds.has(sessionId)) {
          await options.projection.discard(snapshot.instance.id);
          continue;
        }
        if (!viewBySession.has(sessionId)) {
          viewBySession.set(sessionId, snapshot.instance.id);
        }
      }
      if (destroyed || controller.signal.aborted) return;
      const preferredSessionId = restorableRequestedSessionId ?? sessions[0]?.sessionId;
      let preferredViewId: string | undefined;
      // Publish the final selection together with restored tabs: creating a
      // summary must not briefly activate and mount each hidden workspace.
      batch(() => {
        for (const session of [...sessions].reverse()) {
          const existingViewId = viewBySession.get(session.sessionId);
          if (existingViewId !== undefined) {
            options.projection.setTitle(existingViewId, session.title);
            continue;
          }
          const viewId = options.projection.create(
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
          const viewId = options.projection.create(
            restorableRequestedSessionId,
            "Restoring session…",
            false,
          );
          if (viewId !== undefined) {
            viewBySession.set(restorableRequestedSessionId, viewId);
          }
        }
        preferredViewId =
          preferredSessionId === undefined
            ? undefined
            : viewBySession.get(preferredSessionId);
        if (preferredViewId !== undefined) {
          options.projection.activate(preferredViewId);
          setSelectedSessionUrl(
            preferredSessionId,
            requestedSemanticTarget?.sessionId === preferredSessionId
              ? requestedSemanticTarget
              : undefined,
          );
        }
      });
      options.dismissToast();
      if (
        preferredViewId !== undefined &&
        requestedSemanticTarget?.sessionId === preferredSessionId
      ) {
        queueMicrotask(() => {
          if (!destroyed && !controller.signal.aborted) {
            void options.navigate(
              requestedSemanticTarget,
              "preserve",
            );
          }
        });
      }
    } catch {
      if (!destroyed && !controller.signal.aborted) {
        options.showToast(
          "Durable sessions could not be restored from Core. No session was created or retried automatically.",
        );
      }
    } finally {
      if (restorationController === controller) {
        restorationController = undefined;
      }
      setSessionChanging(false);
      if (!destroyed && options.workspace() === workspace) {
        options.corpus.start(workspace);
      }
    }
  }

  async function closeSessionView(viewId: string): Promise<void> {
    if (sessionChanging()) return;
    if (await options.projection.close(viewId)) {
      options.showToast("View closed. The durable session remains available.");
    }
  }

  async function renameSessionView(viewId: string): Promise<void> {
    const summary = sessionSummaryForView(options.projection.snapshots().get(viewId), sessionSummaries());
    const workspace = options.workspace();
    if (destroyed || summary === undefined || workspace === undefined || sessionChanging()) {
      return;
    }
    actionDialogController?.abort();
    actionDialogController = new AbortController();
    const requested = await requestSessionAction({ action: "rename", title: summary.title,
      signal: actionDialogController.signal });
    if (destroyed || options.workspace() !== workspace || options.authorityState() !== "active" || sessionChanging() ||
      requested === undefined || requested.length === 0 || requested === summary.title) {
      return;
    }
    setSessionChanging(true);
    options.showToast("Saving the new name…", { persistent: true });
    try {
      const result = await workspace.renameAgentSession({
        sessionId: summary.sessionId,
        title: requested,
      });
      if (destroyed) return;
      setSessionSummaries((current) => mapWithSession(current, result.session));
      options.projection.setTitle(viewId, result.session.title);
      options.corpus.invalidate();
      options.showToast("Renamed.");
    } catch {
      if (!destroyed) {
        options.showToast(
          "The rename response was uncertain. Reload the Shell to reconcile the durable name from Core.",
        );
      }
    } finally {
      setSessionChanging(false);
    }
  }

  async function archiveSessionView(viewId: string, { confirm = true } = {}): Promise<void> {
    const summary = sessionSummaryForView(options.projection.snapshots().get(viewId), sessionSummaries());
    const workspace = options.workspace();
    if (destroyed || summary === undefined || workspace === undefined || sessionChanging() ||
        options.busy() || options.safeMode() || options.authorityState() !== "active") {
      return;
    }
    if (confirm) {
      actionDialogController?.abort();
      actionDialogController = new AbortController();
      const accepted = await requestSessionAction({ action: "archive", title: summary.title,
        signal: actionDialogController.signal });
      if (accepted === undefined) return;
    }
    if (destroyed || options.workspace() !== workspace || options.authorityState() !== "active" ||
        sessionChanging() || options.busy() || options.safeMode()) {
      return;
    }
    setSessionChanging(true);
    options.showToast("Archiving the session…", { persistent: true });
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
      options.corpus.invalidate();
      applyArchivedSession(result.session);
      await options.projection.close(viewId);
      options.showToast("Session archived.");
    } catch {
      if (
        !destroyed &&
        !(await reconcileArchivedSessionView(viewId, summary.sessionId))
      ) {
        options.showToast(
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
    const workspace = options.workspace();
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
    options.showToast("Restoring the session…", { persistent: true });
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
      options.corpus.invalidate();
      options.onRestored();
      options.showToast(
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
        options.corpus.invalidate();
        options.onRestored();
        options.showToast(
          openRestoredSessionView(reconciled)
            ? "Session restored after reconciling with Core."
            : "Session was restored in Core, but its view could not be opened.",
        );
      } else if (!destroyed) {
        options.showToast(
          "The restore response was uncertain. Refresh Archived sessions to reconcile from Core before trying again.",
        );
      }
    } finally {
      setSessionChanging(false);
    }
  }

  async function deleteArchivedSessionPermanently(
    summary: AgentSessionSummary,
  ): Promise<void> {
    const workspace = options.workspace();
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
    options.showToast("Deleting the conversation…", { persistent: true });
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
      options.onDeleted();
      setArchivedSessionSummaries((current) =>
        current.filter((item) => item.sessionId !== summary.sessionId),
      );
      options.corpus.invalidate();
      options.showToast(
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
          options.onDeleted();
          options.corpus.invalidate();
          options.showToast(
            "Conversation deletion completed, but Core's response was uncertain.",
          );
        } else {
          options.showToast(
            "Conversation was not deleted. Review its state before trying again.",
          );
        }
      }
    } finally {
      setSessionChanging(false);
    }
  }

  function openRestoredSessionView(summary: AgentSessionSummary): boolean {
    const existing = [...options.projection.snapshots().values()].find(
      (snapshot) => sessionIdForView(snapshot) === summary.sessionId,
    );
    if (existing !== undefined) {
      options.projection.activateAndFocus(existing.instance.id);
      return true;
    }
    const viewId = options.projection.create(
      summary.sessionId,
      summary.title,
      true,
    );
    if (viewId === undefined) return false;
    options.clearNavigation();
    options.projection.activate(viewId);
    setSelectedSessionUrl(summary.sessionId);
    return true;
  }

  return {
    sessionChanging,
    sessionSummaries,
    archivedSessionSummaries,
    archivedInventoryLoading,
    publishActiveSessionSummaries,
    reconcileSessionSnapshot,
    forkAgenticResponse,
    openAgenticView,
    restoreAgenticViews,
    closeSessionView,
    renameSessionView,
    archiveSessionView,
    refreshArchivedSessionInventory,
    restoreArchivedSession,
    deleteArchivedSessionPermanently,
    dispose(): void {
      destroyed = true;
      actionDialogController?.abort();
      restorationController?.abort();
    },
  };
}

function responseForkDraft(responseText: string): string {
  const prefix = "Continue from this response:\n\n";
  const maximumResponseCharacters = 65_536 - prefix.length;
  const normalized = responseText.trim();
  return prefix + normalized.slice(0, maximumResponseCharacters);
}
