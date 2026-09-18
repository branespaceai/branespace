import { Show, createSignal } from "solid-js";
import { render } from "solid-js/web";
import { afterEach, beforeEach, describe, expect, test, vi } from "vitest";

import { FrontendModuleCatalog } from "../../../composition/catalog";
import type {
  FrontendContributionModule,
  FrontendViewSnapshot,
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
import type {
  AgenticHostOperations,
  AgenticViewOperations,
  AgentSessionCatalog,
  AgentSessionSummary,
  AgentSessionTurn,
  AgentSessionWorkspaceOperations,
  AgentSessionView,
} from "../../../contracts/agents/agentic";
import type { DomainRecordOperations } from "../../../contracts/records/domainRecords";
import type {
  PluginViewOperations,
  PluginViewTypeDescriptor,
} from "../../../contracts/plugins/pluginViews";
import type { SpatialSemanticNeighborhood } from "../../../contracts/relevance/spatial";
import {
  ShellCompositionWorkspace,
  WorkspaceViewPane,
} from "./ShellCompositionWorkspace";

const AGENT_PROVIDER = "ai.branespace.agent.default";
const MODEL_PROVIDER = "ai.branespace.model.default";
const SEMANTIC_NAVIGATION_TEST_DEADLINE_MS = 35_000;
const activeDisposers: Array<() => void> = [];
let bindAgenticView: ReturnType<typeof vi.fn<AgenticHostOperations["bindAgenticView"]>>;
let sessionWorkspace: AgentSessionWorkspaceOperations;

describe("Shell contribution workspace", () => {
  beforeEach(() => {
    document.body.replaceChildren();
    window.history.replaceState({}, "", "/");
    vi.stubGlobal("confirm", vi.fn(() => true));
    vi.stubGlobal(
      "fetch",
      vi.fn<typeof fetch>(async () => jsonResponse(runtimeProjection())),
    );
    bindAgenticView = vi.fn(() => agenticViewOperations());
    let createdCount = 0;
    sessionWorkspace = {
      waitForAgentSessionCorpusRevision: vi.fn(
        async ({ afterRevision, waitMilliseconds, signal }) => {
          if (waitMilliseconds === 0) {
            return { revision: 1, changed: afterRevision < 1 };
          }
          await waitUntilAborted(signal);
          throw new DOMException("Aborted", "AbortError");
        },
      ),
      listAgentSessions: vi.fn(async () => ({
        sessions: [spatialAgentSession().summary],
      })),
      createAgentSession: vi.fn(async () => {
        createdCount += 1;
        return {
          session: {
            ...spatialAgentSession().summary,
            sessionId: `9aaaaaaa-0000-4000-8000-${String(createdCount).padStart(12, "0")}`,
            title: `New session ${createdCount}`,
          },
          duplicate: false,
        };
      }),
      renameAgentSession: vi.fn(async ({ sessionId, title }) => ({
        session: { ...spatialAgentSession().summary, sessionId, title },
        duplicate: false,
      })),
      archiveAgentSession: vi.fn(async ({ sessionId }) => ({
        session: {
          ...spatialAgentSession().summary,
          sessionId,
          archived: true,
        },
        duplicate: false,
      })),
      restoreAgentSession: vi.fn(async ({ sessionId }) => ({
        session: { ...spatialAgentSession().summary, sessionId },
        duplicate: false,
      })),
      deleteAgentSessionPermanently: vi.fn<
        AgentSessionWorkspaceOperations["deleteAgentSessionPermanently"]
      >(async ({ sessionId }) => ({
          sessionId,
          deleted: true,
          duplicate: false,
          contentCleanupPending: false,
        })),
    };
  });

  afterEach(() => {
    for (const dispose of activeDisposers.splice(0)) {
      dispose();
    }
    vi.unstubAllGlobals();
    document.body.replaceChildren();
  });

  test("shows shared progress while restoring durable workspaces", async () => {
    const catalog = deferred<AgentSessionCatalog>();
    sessionWorkspace.listAgentSessions = vi.fn(() => catalog.promise);

    const { host } = renderWorkspace(agenticHost());
    const loading = await waitForElement<HTMLElement>(
      host,
      ".workspace-empty .ui-loading-indicator",
    );

    expect(host.querySelector(".workspace-empty")?.getAttribute("aria-busy")).toBe(
      "true",
    );
    expect(loading.getAttribute("role")).toBe("status");
    expect(loading.classList.contains("ui-loading-indicator--circular")).toBe(
      true,
    );
    expect(loading.textContent).toContain("Restoring workspaces…");

    catalog.resolve({ sessions: [spatialAgentSession().summary] });
    await waitFor(() => host.querySelectorAll(".agentic-workspace").length === 1);
    expect(host.querySelector(".workspace-empty")).toBeNull();
  });

  test("shows shared progress while a workspace module loads", () => {
    const snapshot: FrontendViewSnapshot = {
      instance: {
        id: "loading-workspace-view",
        moduleId: "ai.test.loading",
        contributionId: "workspace",
        hostId: nativeDomHost.id,
        title: "Loading workspace",
        state: {},
        createdAt: 1,
      },
      state: "loading",
      active: true,
    };
    const views = {
      attachView: vi.fn(),
      detachView: vi.fn(async () => undefined),
    } as unknown as FrontendViewManager;
    const host = document.createElement("div");
    document.body.append(host);
    const disposeSolid = render(
      () => (
        <WorkspaceViewPane
          viewId={snapshot.instance.id}
          snapshot={snapshot}
          views={views}
        />
      ),
      host,
    );
    activeDisposers.push(() => {
      disposeSolid();
      host.remove();
    });

    const pane = host.querySelector(".workspace-pane");
    const loading = pane?.querySelector<HTMLElement>(".ui-loading-indicator");
    expect(pane?.getAttribute("aria-busy")).toBe("true");
    expect(loading?.getAttribute("role")).toBe("status");
    expect(loading?.classList.contains("ui-loading-indicator--linear")).toBe(
      true,
    );
    expect(loading?.textContent).toContain("Loading bundled workspace…");
  });

  test("always opens the view-type picker and reads no installed code before exact-release consent", async () => {
    const host = document.createElement("div");
    document.body.append(host);
    const view = installedViewDescriptor();
    const pluginViews = {
      listPluginViewTypes: vi.fn<PluginViewOperations["listPluginViewTypes"]>(
        async () => ({ schemaVersion: 1, viewTypes: [view] }),
      ),
      readPluginViewAsset: vi.fn<PluginViewOperations["readPluginViewAsset"]>(),
    } satisfies PluginViewOperations;
    const domainRecords = emptyDomainRecordOperations();
    const disposeSolid = render(
      () => (
        <ShellCompositionWorkspace
          agenticHost={agenticHost()}
          domainRecords={domainRecords}
          pluginViews={pluginViews}
        />
      ),
      host,
    );
    activeDisposers.push(() => {
      disposeSolid();
      host.remove();
    });

    await waitFor(() => host.querySelectorAll(".agentic-workspace").length === 1);
    const picker = host.querySelector<HTMLDetailsElement>(".workspace-view-menu");
    expect(picker).not.toBeNull();
    expect(picker?.open).toBe(false);
    viewMenuSummary(host)?.click();
    await waitFor(() => pluginViews.listPluginViewTypes.mock.calls.length === 1);
    await waitFor(() =>
      Array.from(host.querySelectorAll<HTMLButtonElement>('[role="menuitem"]'))
        .some((button) => button.querySelector("strong")?.textContent === view.title),
    );
    const exactChoice = Array.from(
      host.querySelectorAll<HTMLButtonElement>('[role="menuitem"]'),
    ).find((button) => button.querySelector("strong")?.textContent === view.title);
    expect(exactChoice).not.toBeUndefined();
    exactChoice?.click();

    const consent = await waitForElement<HTMLElement>(host, ".plugin-view-consent");
    expect(consent.textContent).toContain(view.declaringPluginId);
    expect(consent.textContent).toContain(view.manifestDigest);
    expect(consent.textContent).toContain(view.runtimeArtifactRevision);
    expect(consent.textContent).toContain(view.assets[0]?.contentDigest);
    expect(consent.textContent).toContain(view.recordAccess[0]?.recordTypeId);
    expect(pluginViews.readPluginViewAsset).not.toHaveBeenCalled();
    expect(host.querySelectorAll("[role='tab']")).toHaveLength(2);
    expect(host.querySelector(".workspace-plugin-pane")?.hasAttribute("hidden")).toBe(
      false,
    );
    expect(
      host
        .querySelector(".agentic-workspace")
        ?.closest(".workspace-pane")
        ?.hasAttribute("hidden"),
    ).toBe(true);

    const options = host.querySelector<HTMLButtonElement>(
      'button[aria-label^="View options for "]',
    );
    expect(options).not.toBeNull();
    options?.click();
    const optionsLabel = options?.getAttribute("aria-label");
    const panel = Array.from(
      document.body.querySelectorAll<HTMLElement>(
        ".workspace-tab-menu__items[role='menu']",
      ),
    ).find((candidate) => candidate.getAttribute("aria-label") === optionsLabel);
    const close = Array.from(
      panel?.querySelectorAll<HTMLButtonElement>("button") ?? [],
    ).find((button) => button.textContent?.trim() === "Close view");
    expect(close).not.toBeUndefined();
    close?.click();
    await waitFor(() => host.querySelectorAll("[role='tab']").length === 1);
    expect(sessionWorkspace.archiveAgentSession).not.toHaveBeenCalled();
    expect(pluginViews.readPluginViewAsset).not.toHaveBeenCalled();
  });

  test("mounts lazy independent Agentic views with keyboard tabs and close handoff", async () => {
    const { host } = renderWorkspace(agenticHost());

    await waitFor(() => host.querySelectorAll(".agentic-workspace").length === 1);
    expect(host.textContent).toContain("Module: loaded");
    expect(host.textContent).toContain("Spatial: unloaded");
    expect(host.querySelectorAll(".spatial-enhancement")).toHaveLength(0);

    queryButton(host, "Enable spatial")?.click();
    await waitFor(() => host.querySelectorAll(".spatial-enhancement").length === 1);
    expect(host.textContent).toContain("Spatial: loaded");
    await waitFor(() =>
      host.querySelector(".spatial-enhancement [data-renderer-state]")
        ?.getAttribute("data-renderer-state") === "reader-only",
    );
    expect(host.querySelector(".workspace-view-menu")?.hasAttribute("open")).toBe(
      false,
    );
    chooseViewType(host, "Conversation");

    await waitFor(() => host.querySelectorAll(".agentic-workspace").length === 2);
    await waitFor(() => host.querySelectorAll(".spatial-enhancement").length === 2);
    expect(bindAgenticView).toHaveBeenCalledTimes(2);
    const attributions = bindAgenticView.mock.calls.map(([value]) => value);
    expect(new Set(attributions.map((value) => value.viewId)).size).toBe(2);
    expect(attributions.every((value) => value.moduleId.endsWith(".agentic"))).toBe(
      true,
    );

    const tabs = Array.from(
      host.querySelectorAll<HTMLButtonElement>("[role='tab']"),
    );
    expect(tabs).toHaveLength(2);
    expect(tabs[1]?.getAttribute("aria-selected")).toBe("true");
    tabs[1]?.dispatchEvent(
      new KeyboardEvent("keydown", { key: "ArrowLeft", bubbles: true }),
    );
    expect(tabs[0]?.getAttribute("aria-selected")).toBe("true");

    const firstSessionMenu = openSessionOptions(host);
    expect(firstSessionMenu.panel.querySelector(".workspace-tab-info")?.textContent)
      .toContain("1 durable turn");
    const closeButtons = Array.from(
      firstSessionMenu.panel.querySelectorAll<HTMLButtonElement>("button"),
    ).filter(
      (button) => button.textContent?.trim() === "Close",
    );
    expect(closeButtons[0]?.getAttribute("aria-label")).toContain(
      "without archiving",
    );
    closeButtons[0]?.focus();
    expect(document.activeElement).toBe(closeButtons[0]);
    closeButtons[0]?.click();
    await waitFor(() => host.querySelectorAll("[role='tab']").length === 1);
    expect(sessionWorkspace.archiveAgentSession).not.toHaveBeenCalled();
    expect(sessionWorkspace.restoreAgentSession).not.toHaveBeenCalled();
    expect(window.confirm).not.toHaveBeenCalled();
    expect(host.querySelectorAll(".agentic-workspace")).toHaveLength(1);
    expect(host.querySelectorAll("[role='tab']")).toHaveLength(1);
    expect(host.querySelector("[role='tab']")?.getAttribute("aria-selected")).toBe(
      "true",
    );
    expect(new URL(window.location.href).searchParams.get("session")).toBe(
      "9aaaaaaa-0000-4000-8000-000000000001",
    );
    await waitFor(() =>
      document.body
        .querySelector(".workspace-toast")
        ?.textContent?.includes(
          "View closed. The durable session remains available.",
        ),
    );
    expect(document.activeElement).toBe(host.querySelector("[role='tab']"));
    const closedToast = document.body.querySelector(".workspace-toast");
    expect(closedToast?.getAttribute("role")).toBe("status");
    const dismissToast = document.body.querySelector<HTMLButtonElement>(
      ".workspace-toast__close[aria-label='Dismiss notification']",
    );
    expect(dismissToast).not.toBeNull();
    dismissToast?.click();
    expect(document.body.querySelector(".workspace-toast")).toBeNull();

    queryButton(host, "Disable spatial")?.click();
    await waitFor(() => host.querySelectorAll(".spatial-enhancement").length === 0);
    expect(host.querySelectorAll(".agentic-workspace")).toHaveLength(1);
    expect(host.textContent).toContain("Spatial: unloaded");
  });

  test("marks only the tab whose durable conversation is still working", async () => {
    const base = spatialAgentSession();
    const runningTurn: AgentSessionTurn = {
      ...base.turns[0]!,
      state: "running",
      revision: 4,
      outputMessageId: null,
      outputTextBlocks: [],
      reasonCode: "dispatch_started",
      reason: "Core started durable turn execution.",
      terminalAt: null,
    };
    const runningSession: AgentSessionView = {
      ...base,
      summary: {
        ...base.summary,
        latestTurnState: "running",
        activeTurnId: runningTurn.turnId,
        activeTurnState: "running",
        revision: 2,
      },
      turns: [runningTurn],
    };
    const settledSession: AgentSessionView = {
      ...base,
      summary: {
        ...base.summary,
        revision: 3,
      },
      turns: [
        {
          ...base.turns[0]!,
          revision: 5,
        },
      ],
    };
    const completedSession = secondaryAgentSession();
    const runningRefresh = deferred<AgentSessionView>();
    sessionWorkspace.listAgentSessions = vi.fn(async () => ({
      sessions: [runningSession.summary, completedSession.summary],
    }));
    const operations = agenticViewOperationsForSessions([
      runningSession,
      completedSession,
    ]);
    operations.getAgentSession = vi.fn(({ sessionId }) =>
      sessionId === runningSession.summary.sessionId
        ? runningRefresh.promise
        : Promise.resolve(completedSession),
    );
    bindAgenticView.mockImplementation(() => operations);

    const { host } = renderWorkspace(agenticHost());

    await waitFor(() => host.querySelectorAll("[role='tab']").length === 2);
    const tabs = Array.from(
      host.querySelectorAll<HTMLButtonElement>("[role='tab']"),
    );
    const runningTab = tabs.find((tab) =>
      tab.textContent?.includes(runningSession.summary.title),
    );
    const completedTab = tabs.find((tab) =>
      tab.textContent?.includes(completedSession.summary.title),
    );
    if (runningTab === undefined || completedTab === undefined) {
      throw new Error("Expected both durable conversation tabs.");
    }

    const activity = await waitForElement<HTMLElement>(
      runningTab,
      ".workspace-tab__activity",
    );
    expect(activity.classList.contains("ui-loading-indicator--circular")).toBe(
      true,
    );
    expect(activity.getAttribute("aria-hidden")).toBe("true");
    expect(runningTab.getAttribute("aria-label")).toContain("Working in Core");
    expect(completedTab.querySelector(".workspace-tab__activity")).toBeNull();
    expect(completedTab.getAttribute("aria-label")).not.toContain(
      "Working in Core",
    );

    runningRefresh.resolve(settledSession);
    await waitFor(
      () => runningTab.querySelector(".workspace-tab__activity") === null,
    );
    expect(runningTab.getAttribute("aria-label")).not.toContain(
      "Working in Core",
    );
  });

  test("archives durable history explicitly and restores the exact session", async () => {
    const active = spatialAgentSession().summary;
    let catalog: AgentSessionSummary[] = [active];
    sessionWorkspace.listAgentSessions = vi.fn(async ({ includeArchived } = {}) => ({
      sessions: includeArchived
        ? catalog
        : catalog.filter((summary) => !summary.archived),
    }));
    sessionWorkspace.archiveAgentSession = vi.fn(async ({ sessionId }) => {
      const archived = {
        ...active,
        sessionId,
        archived: true,
        revision: active.revision + 1,
      };
      catalog = [archived];
      return { session: archived, duplicate: false };
    });
    sessionWorkspace.restoreAgentSession = vi.fn(async ({ sessionId }) => {
      const restored = {
        ...active,
        sessionId,
        archived: false,
        revision: active.revision + 2,
      };
      catalog = [restored];
      return { session: restored, duplicate: false };
    });

    const { host, requestUtility } = renderWorkspace(agenticHost());
    await waitFor(() => host.querySelectorAll("[role='tab']").length === 1);
    const archive = Array.from(
      openSessionOptions(host).panel.querySelectorAll<HTMLButtonElement>("button"),
    ).find((button) => button.textContent?.trim() === "Archive");

    expect(archive?.getAttribute("aria-label")).toContain("preserve its history");
    expect(host.textContent).not.toContain("Delete");
    archive?.click();

    await waitFor(() =>
      document.body
        .querySelector(".workspace-toast")
        ?.textContent?.includes("Session archived."),
    );
    expect(window.confirm).toHaveBeenCalledWith(
      expect.stringContaining(
        "conversation history is preserved and can be restored",
      ),
    );
    expect(host.querySelectorAll("[role='tab']")).toHaveLength(0);
    expect(host.querySelector(".workspace-archived-sessions")).toBeNull();
    expect(sessionWorkspace.archiveAgentSession).toHaveBeenCalledTimes(1);
    expect(sessionWorkspace.archiveAgentSession).toHaveBeenCalledWith({
      sessionId: active.sessionId,
      signal: expect.any(AbortSignal),
    });

    requestUtility("open-archive");
    const archiveDialog = await waitForElement<HTMLDialogElement>(
      host,
      ".workspace-archive-dialog[open]",
    );
    await waitFor(
      () =>
        vi.mocked(sessionWorkspace.listAgentSessions).mock.calls.length >= 2 &&
        archiveDialog.querySelector<HTMLButtonElement>(
          "button[aria-label^='Restore and open archived session']",
        )?.disabled === false,
    );
    const restore = archiveDialog.querySelector<HTMLButtonElement>(
      "button[aria-label^='Restore and open archived session Spatial durable session, ID ']",
    );
    expect(
      archiveDialog.querySelectorAll(
        "button[aria-label^='Restore and open archived session']",
      ),
    ).toHaveLength(1);
    expect(restore?.type).toBe("button");
    expect(restore?.textContent?.trim()).toBe("Restore and open");
    expect(host.querySelectorAll(".agentic-workspace")).toHaveLength(0);
    expect(host.querySelectorAll("[role='tab']")).toHaveLength(0);
    expect(bindAgenticView).toHaveBeenCalledTimes(1);
    expect(new URL(window.location.href).searchParams.has("session")).toBe(false);
    restore?.focus();
    expect(document.activeElement).toBe(restore);
    restore?.click();

    await waitFor(() => host.querySelectorAll("[role='tab']").length === 1);
    await waitFor(() =>
      document.body
        .querySelector(".workspace-toast")
        ?.textContent?.includes("Session restored."),
    );
    expect(sessionWorkspace.restoreAgentSession).toHaveBeenCalledTimes(1);
    expect(sessionWorkspace.restoreAgentSession).toHaveBeenCalledWith({
      sessionId: active.sessionId,
      signal: expect.any(AbortSignal),
    });
    expect(host.querySelector("[role='tab']")?.textContent).toContain(
      active.title,
    );
    expect(document.activeElement).toBe(host.querySelector("[role='tab']"));
    expect(new URL(window.location.href).searchParams.get("session")).toBe(
      active.sessionId,
    );

    const closeRestoredView = Array.from(
      openSessionOptions(host).panel.querySelectorAll<HTMLButtonElement>("button"),
    ).find((button) => button.textContent?.trim() === "Close");
    closeRestoredView?.click();
    await waitFor(() => host.querySelectorAll("[role='tab']").length === 0);
    expect(sessionWorkspace.restoreAgentSession).toHaveBeenCalledTimes(1);
    expect(sessionWorkspace.archiveAgentSession).toHaveBeenCalledTimes(1);
    await waitFor(() =>
      document.body
        .querySelector(".workspace-toast")
        ?.textContent?.includes(
          "View closed. The durable session remains available.",
        ),
    );
  });

  test("opens archived sessions in a dedicated non-mutating restore window", async () => {
    const active = spatialAgentSession().summary;
    const archived: AgentSessionSummary = {
      ...secondaryAgentSession().summary,
      archived: true,
      revision: 2,
    };
    const archivedInventory = deferred<AgentSessionCatalog>();
    let catalogRequestCount = 0;
    sessionWorkspace.listAgentSessions = vi.fn(async () => {
      catalogRequestCount += 1;
      return catalogRequestCount === 1
        ? { sessions: [active] }
        : archivedInventory.promise;
    });
    sessionWorkspace.createAgentSession = vi.fn();

    const onArchiveDialogClose = vi.fn();
    const { host, requestUtility } = renderWorkspace(agenticHost(), {
      onArchiveDialogClose,
    });
    await waitFor(() => host.querySelectorAll("[role='tab']").length === 1);

    expect(host.querySelector(".workspace-archived-sessions")).toBeNull();
    requestUtility("open-archive");

    const dialog = await waitForElement<HTMLDialogElement>(
      host,
      ".workspace-archive-dialog[open]",
    );
    expect(dialog.getAttribute("aria-modal")).toBe("true");
    expect(dialog.textContent).toContain("Archived conversations");
    expect(dialog.textContent).toContain(
      "permanently delete it from this Branespace home",
    );
    const loading = await waitForElement<HTMLElement>(
      dialog,
      ".workspace-archive-dialog__status.ui-loading-indicator",
    );
    expect(
      dialog
        .querySelector(".workspace-archive-dialog__body")
        ?.getAttribute("aria-busy"),
    ).toBe("true");
    expect(loading.getAttribute("role")).toBe("status");
    expect(loading.classList.contains("ui-loading-indicator--linear")).toBe(
      true,
    );
    expect(loading.textContent).toContain(
      "Refreshing archived conversations…",
    );

    archivedInventory.resolve({ sessions: [active, archived] });
    await waitFor(() => dialog.textContent?.includes(archived.title));
    expect(dialog.textContent).toContain(archived.title);
    expect(dialog.querySelector(".ui-loading-indicator")).toBeNull();
    expect(queryButton(dialog, "Restore and open")).toBeDefined();
    expect(sessionWorkspace.restoreAgentSession).not.toHaveBeenCalled();

    dialog
      .querySelector<HTMLButtonElement>(
        "button[aria-label='Close archived conversations']",
      )
      ?.click();
    await waitFor(() => dialog.open === false);
    expect(onArchiveDialogClose).toHaveBeenCalledTimes(1);
    expect(sessionWorkspace.restoreAgentSession).not.toHaveBeenCalled();
    expect(sessionWorkspace.archiveAgentSession).not.toHaveBeenCalled();
  });

  test("permanently deletes only after explicit archive-window confirmation", async () => {
    const active = spatialAgentSession().summary;
    const archived: AgentSessionSummary = {
      ...secondaryAgentSession().summary,
      archived: true,
      revision: 2,
    };
    let catalog: AgentSessionSummary[] = [active, archived];
    sessionWorkspace.listAgentSessions = vi.fn(async () => ({
      sessions: catalog,
    }));
    sessionWorkspace.deleteAgentSessionPermanently = vi.fn<
      AgentSessionWorkspaceOperations["deleteAgentSessionPermanently"]
    >(
      async ({ sessionId }) => {
        catalog = catalog.filter((summary) => summary.sessionId !== sessionId);
        return {
          sessionId,
          deleted: true,
          duplicate: false,
          contentCleanupPending: false,
        };
      },
    );

    const { host, requestUtility } = renderWorkspace(agenticHost());
    await waitFor(() => host.querySelectorAll("[role='tab']").length === 1);
    requestUtility("open-archive");
    const dialog = await waitForElement<HTMLDialogElement>(
      host,
      ".workspace-archive-dialog[open]",
    );
    const requestDelete = await waitForElement<HTMLButtonElement>(
      dialog,
      "button[aria-label^='Delete archived session permanently']",
    );
    expect(
      queryButton(dialog, "Restore and open")?.classList.contains(
        "ui-action--primary",
      ),
    ).toBe(true);
    expect(requestDelete.classList.contains("ui-action--danger")).toBe(true);
    requestDelete.click();

    const confirmation = await waitForElement<HTMLElement>(
      dialog,
      ".workspace-archive-dialog__confirmation[role='alertdialog']",
    );
    expect(confirmation.textContent).toContain(
      `Delete “${archived.title}” permanently?`,
    );
    expect(confirmation.textContent).toContain("It cannot be undone.");
    expect(confirmation.textContent).toContain(
      "backups, and external-provider copies are not erased",
    );
    expect(sessionWorkspace.deleteAgentSessionPermanently).not.toHaveBeenCalled();

    queryButton(confirmation, "Cancel")?.click();
    expect(dialog.querySelector("[role='alertdialog']")).toBeNull();
    expect(sessionWorkspace.deleteAgentSessionPermanently).not.toHaveBeenCalled();

    requestDelete.click();
    const confirmed = await waitForElement<HTMLElement>(
      dialog,
      ".workspace-archive-dialog__confirmation[role='alertdialog']",
    );
    const confirmDelete = queryButton(confirmed, "Delete permanently");
    expect(confirmDelete?.classList.contains("ui-action--danger")).toBe(true);
    confirmDelete?.click();

    await waitFor(
      () =>
        vi.mocked(sessionWorkspace.deleteAgentSessionPermanently).mock.calls
          .length === 1,
    );
    expect(sessionWorkspace.deleteAgentSessionPermanently).toHaveBeenCalledWith({
      sessionId: archived.sessionId,
      signal: expect.any(AbortSignal),
    });
    await waitFor(() => !dialog.textContent?.includes(archived.title));
    expect(sessionWorkspace.restoreAgentSession).not.toHaveBeenCalled();
    expect(sessionWorkspace.archiveAgentSession).not.toHaveBeenCalled();
    expect(document.body.querySelector(".workspace-toast")?.textContent).toContain(
      "permanently deleted from this Branespace home",
    );
  });

  test("distinguishes duplicate archived titles and restores the selected exact identity", async () => {
    const active = spatialAgentSession();
    const duplicateTitle = "Repeated investigation";
    const firstArchived: AgentSessionSummary = {
      ...secondaryAgentSession().summary,
      title: duplicateTitle,
      archived: true,
      revision: 3,
    };
    const secondArchived: AgentSessionSummary = {
      ...firstArchived,
      sessionId: "9bbbbbbb-1111-4111-8111-000000000005",
      revision: 4,
    };
    sessionWorkspace.listAgentSessions = vi.fn(async () => ({
      sessions: [active.summary, firstArchived, secondArchived],
    }));
    sessionWorkspace.createAgentSession = vi.fn();
    sessionWorkspace.restoreAgentSession = vi.fn(async () => {
      throw new Error("Restore outcome is uncertain.");
    });

    const { host, requestUtility } = renderWorkspace(agenticHost());
    await waitFor(() => host.querySelectorAll("[role='tab']").length === 1);
    requestUtility("open-archive");
    const archiveDialog = await waitForElement<HTMLDialogElement>(
      host,
      ".workspace-archive-dialog[open]",
    );
    await waitFor(
      () =>
        archiveDialog.querySelectorAll<HTMLButtonElement>(
          `button[aria-label^='Restore and open archived session ${duplicateTitle}, ID ']`,
        ).length === 2,
    );
    const restoreButtons = Array.from(
      archiveDialog.querySelectorAll<HTMLButtonElement>(
        `button[aria-label^='Restore and open archived session ${duplicateTitle}, ID ']`,
      ),
    );

    expect(restoreButtons).toHaveLength(2);
    expect(
      new Set(restoreButtons.map((button) => button.getAttribute("aria-label")))
        .size,
    ).toBe(2);
    expect(
      archiveDialog.querySelectorAll(".workspace-archive-dialog__item"),
    ).toHaveLength(2);
    restoreButtons[1]?.click();

    await waitFor(
      () => vi.mocked(sessionWorkspace.restoreAgentSession).mock.calls.length === 1,
    );
    expect(sessionWorkspace.restoreAgentSession).toHaveBeenCalledWith({
      sessionId: secondArchived.sessionId,
      signal: expect.any(AbortSignal),
    });
    expect(sessionWorkspace.archiveAgentSession).not.toHaveBeenCalled();
  });

  test("does not retry a stale restore response without exact Core confirmation", async () => {
    const active = secondaryAgentSession();
    const archivedSummary: AgentSessionSummary = {
      ...spatialAgentSession().summary,
      archived: true,
      revision: 2,
    };
    sessionWorkspace.listAgentSessions = vi.fn(async () => ({
      sessions: [active.summary, archivedSummary],
    }));
    sessionWorkspace.createAgentSession = vi.fn();
    sessionWorkspace.restoreAgentSession = vi.fn(async () => ({
      session: archivedSummary,
      duplicate: false,
    }));
    bindAgenticView.mockImplementation(() =>
      agenticViewOperationsForSessions([active, spatialAgentSession()]),
    );

    const { host, requestUtility } = renderWorkspace(agenticHost());
    await waitFor(() => host.querySelectorAll("[role='tab']").length === 1);
    requestUtility("open-archive");
    const archiveDialog = await waitForElement<HTMLDialogElement>(
      host,
      ".workspace-archive-dialog[open]",
    );
    await waitFor(
      () =>
        archiveDialog.querySelector<HTMLButtonElement>(
          "button[aria-label^='Restore and open archived session']",
        )?.disabled === false,
    );
    const restore = archiveDialog.querySelector<HTMLButtonElement>(
      "button[aria-label^='Restore and open archived session Spatial durable session, ID ']",
    );
    restore?.focus();
    restore?.click();

    await waitFor(() =>
      document.body
        .querySelector(".workspace-toast")
        ?.textContent?.includes("restore response was uncertain"),
    );
    expect(sessionWorkspace.restoreAgentSession).toHaveBeenCalledTimes(1);
    expect(
      vi.mocked(sessionWorkspace.listAgentSessions).mock.calls.length,
    ).toBeGreaterThanOrEqual(2);
    expect(sessionWorkspace.listAgentSessions).toHaveBeenLastCalledWith({
      limit: 100,
      includeArchived: true,
      signal: expect.any(AbortSignal),
    });
    expect(sessionWorkspace.archiveAgentSession).not.toHaveBeenCalled();
    expect(host.querySelectorAll("[role='tab']")).toHaveLength(1);
    expect(host.querySelector("[role='tab']")?.textContent).toContain(
      active.summary.title,
    );
    expect(archiveDialog.open).toBe(true);
    expect(document.activeElement).toBe(
      archiveDialog.querySelector(
        "button[aria-label^='Restore and open archived session Spatial durable session, ID ']",
      ),
    );
    expect(new URL(window.location.href).searchParams.get("session")).toBe(
      active.summary.sessionId,
    );
  });

  test("does not restore a known archived deep link as a transient view", async () => {
    const active = spatialAgentSession();
    const archivedSummary: AgentSessionSummary = {
      ...secondaryAgentSession().summary,
      archived: true,
      revision: 2,
    };
    sessionWorkspace.listAgentSessions = vi.fn(async () => ({
      sessions: [active.summary, archivedSummary],
    }));
    sessionWorkspace.createAgentSession = vi.fn();
    window.history.replaceState(
      {},
      "",
      `/?session=${encodeURIComponent(archivedSummary.sessionId)}`,
    );

    const { host } = renderWorkspace(agenticHost());
    await waitFor(() => host.querySelectorAll("[role='tab']").length === 1);

    expect(bindAgenticView).toHaveBeenCalledTimes(1);
    expect(sessionWorkspace.createAgentSession).not.toHaveBeenCalled();
    expect(host.querySelector("[role='tab']")?.textContent).toContain(
      active.summary.title,
    );
    expect(host.textContent).not.toContain("Restoring session…");
    expect(new URL(window.location.href).searchParams.get("session")).toBe(
      active.summary.sessionId,
    );
  });

  test("starts a Core-owned conversation from an assistant response and opens an editable draft", async () => {
    const { host } = renderWorkspace(agenticHost());

    const fork = await waitForElement<HTMLButtonElement>(
      host,
      'button[aria-label="Start a new conversation from this response"]',
    );
    fork.click();

    await waitFor(
      () => vi.mocked(sessionWorkspace.createAgentSession).mock.calls.length === 1,
    );
    await waitFor(() => host.querySelectorAll("[role='tab']").length === 2);
    const activeComposer = await waitForElement<HTMLTextAreaElement>(
      host,
      "[role='tabpanel']:not([hidden]) textarea",
    );
    expect(activeComposer.value).toBe(
      "Continue from this response:\n\nDurable spatial lifecycle evidence.",
    );
    expect(new URL(window.location.href).searchParams.get("session")).toBe(
      "9aaaaaaa-0000-4000-8000-000000000001",
    );
    await waitFor(() =>
      document.body
        .querySelector(".workspace-toast")
        ?.textContent?.includes("response ready in your draft"),
    );
  });

  test.each(["root bookmark", "conversation link"])("restores a %s after a full Shell remount without duplicating or cancelling sessions", async (entry) => {
    const firstSession = spatialAgentSession();
    const secondSession = secondaryAgentSession();
    sessionWorkspace.listAgentSessions = vi.fn(async () => ({
      sessions: [firstSession.summary, secondSession.summary],
    }));
    sessionWorkspace.createAgentSession = vi.fn();
    const operations = agenticViewOperationsForSessions([
      firstSession,
      secondSession,
    ]);
    bindAgenticView.mockImplementation(() => operations);
    window.history.replaceState(
      {},
      "",
      entry === "root bookmark" ? "/" : `/?session=${encodeURIComponent(secondSession.summary.sessionId)}`,
    );

    const firstProjection = renderWorkspace(agenticHost());
    await waitFor(
      () => firstProjection.host.querySelectorAll("[role='tab']").length === 2,
    );
    expect(
      firstProjection.host.querySelector("[role='tab'][aria-selected='true']")
        ?.textContent,
    ).toContain(entry === "root bookmark" ? firstSession.summary.title : secondSession.summary.title);
    expect(sessionWorkspace.createAgentSession).not.toHaveBeenCalled();

    firstProjection.dispose();
    const reopenedProjection = renderWorkspace(agenticHost());
    await waitFor(
      () => reopenedProjection.host.querySelectorAll("[role='tab']").length === 2,
    );

    expect(sessionWorkspace.listAgentSessions).toHaveBeenCalledTimes(2);
    expect(sessionWorkspace.createAgentSession).not.toHaveBeenCalled();
    expect(sessionWorkspace.archiveAgentSession).not.toHaveBeenCalled();
    expect(operations.cancelAgentSessionTurn).not.toHaveBeenCalled();
    expect(reopenedProjection.host.textContent).toContain(firstSession.summary.title);
    expect(reopenedProjection.host.textContent).toContain(secondSession.summary.title);
    const restoredText = entry === "root bookmark" ? "Durable spatial lifecycle evidence." : "Durable secondary lifecycle evidence.";
    await waitFor(() => reopenedProjection.host.textContent?.includes(restoredText) === true);
    expect(reopenedProjection.host.textContent).toContain(
      restoredText,
    );
  });

  test("restores a shareable exact-message URL only after profile and conversation loading settle", async () => {
    const session = secondaryAgentSession();
    const turn = session.turns[0]!;
    const profileGate = deferred<void>();
    const conversationGate = deferred<void>();
    sessionWorkspace.listAgentSessions = vi.fn(async () => ({
      sessions: [session.summary],
    }));
    sessionWorkspace.createAgentSession = vi.fn();
    const operations = agenticViewOperationsForSessions([session]);
    operations.listSequentialCompositionPresets = vi
      .fn<
        NonNullable<
          AgenticViewOperations["listSequentialCompositionPresets"]
        >
      >()
      .mockResolvedValue({
        defaultPresetId: "preset_cccccccccccccccccccccccccccccccc",
        presets: [
          {
            family: "agent.run.composition_preset.sequential_trusted_host.v1",
            executionProfile: "agent.run.sequential.trusted_host.v1",
            presetId: "preset_cccccccccccccccccccccccccccccccc",
            displayName: "Standard local agent",
            agentProviderId: AGENT_PROVIDER,
            agentProviderPluginId: "ai.branespace.agent",
            modelProviderId: MODEL_PROVIDER,
            modelProviderPluginId: "ai.branespace.model",
            modelId: "local-model:latest",
            memoryMode: "disabled",
            memoryPluginId: null,
            memoryRecallProviderId: null,
            memoryObserveProviderId: null,
            memoryScopeId: null,
            computerResourceReference:
              "aaaaaaaa-0000-4000-8000-00000000000a",
            imageGenerationProviderId: null,
            imageGenerationProviderPluginId: null,
            imageGenerationModelId: null,
            webSearchProviderId: null,
            webSearchProviderPluginId: null,
            webSearchModelId: null,
            revision: "rev_cccccccccccccccccccccccccccccccc",
            availability: "available",
            availabilityReason: null,
          },
        ],
      });
    operations.listModelOnlyCompositionPresets = vi
      .fn<AgenticViewOperations["listModelOnlyCompositionPresets"]>()
      .mockImplementation(async () => {
        await profileGate.promise;
        return {
          defaultPresetId: "preset_aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
          presets: [
            {
              presetId: "preset_aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
              displayName: "Local model",
              agentProviderId: AGENT_PROVIDER,
              agentProviderPluginId: "ai.branespace.agent",
              modelProviderId: MODEL_PROVIDER,
              modelProviderPluginId: "ai.branespace.model",
              modelId: "local-model:latest",
              revision: "rev_bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb",
              availability: "available",
              availabilityReason: null,
            },
          ],
        };
      });
    operations.getAgentSession = vi.fn(async ({ sessionId }) => {
      if (sessionId !== session.summary.sessionId) {
        throw new Error("Unknown durable test session.");
      }
      await conversationGate.promise;
      return session;
    });
    operations.getAgentSessionTurn = vi.fn(async ({ sessionId, turnId }) => {
      if (
        sessionId !== session.summary.sessionId ||
        turnId !== turn.turnId
      ) {
        throw new Error("Unknown durable test turn.");
      }
      return turn;
    });
    bindAgenticView.mockImplementation(() => operations);
    window.history.replaceState(
      {},
      "",
      `/?session=${session.summary.sessionId}&turn=${turn.turnId}&message=${turn.outputMessageId!}`,
    );

    const { host } = renderWorkspace(agenticHost());
    await waitFor(() => host.querySelector(".agentic-workspace") !== null);
    await waitFor(
      () => vi.mocked(operations.getAgentSession!).mock.calls.length > 0,
    );
    expect(operations.listModelOnlyCompositionPresets).toHaveBeenCalledOnce();
    expect(
      host.querySelector(".agentic-session-message--semantic-target"),
    ).toBeNull();

    conversationGate.resolve(undefined);
    const message = await waitForElement<HTMLElement>(
      host,
      `[data-spatial-id="${turn.outputMessageId}"]`,
    );
    const scrollIntoView = vi.fn();
    Object.defineProperty(message, "scrollIntoView", {
      configurable: true,
      value: scrollIntoView,
    });
    expect(document.activeElement).not.toBe(message);
    expect(message.classList).not.toContain(
      "agentic-session-message--semantic-target",
    );

    profileGate.resolve(undefined);
    await waitFor(() => document.activeElement === message);
    expect(scrollIntoView).toHaveBeenCalledOnce();
    expect(scrollIntoView).toHaveBeenCalledWith({
      block: "center",
      behavior: "smooth",
    });
    expect(message.classList).toContain(
      "agentic-session-message--semantic-target",
    );
    expect(new URL(window.location.href).searchParams.get("session")).toBe(
      session.summary.sessionId,
    );
    expect(new URL(window.location.href).searchParams.get("turn")).toBe(
      turn.turnId,
    );
    expect(new URL(window.location.href).searchParams.get("message")).toBe(
      turn.outputMessageId,
    );
    expect(operations.getAgentSessionTurn).toHaveBeenCalledWith({
      sessionId: session.summary.sessionId,
      turnId: turn.turnId,
      signal: expect.any(AbortSignal),
    });
  });

  test("reconciles a popstate view created while the catalog is restoring without duplicate tabs", async () => {
    const first = spatialAgentSession();
    const requested = secondaryAgentSession();
    const catalogGate = deferred<void>();
    sessionWorkspace.listAgentSessions = vi.fn(async () => {
      await catalogGate.promise;
      return { sessions: [first.summary, requested.summary] };
    });
    sessionWorkspace.createAgentSession = vi.fn();
    const operations = agenticViewOperationsForSessions([first, requested]);
    bindAgenticView.mockImplementation(() => operations);

    const { host } = renderWorkspace(agenticHost());
    await waitFor(
      () => vi.mocked(sessionWorkspace.listAgentSessions).mock.calls.length > 0,
    );
    window.history.pushState(
      {},
      "",
      `/?session=${requested.summary.sessionId}`,
    );
    window.dispatchEvent(new PopStateEvent("popstate", { state: {} }));
    await waitFor(() => host.querySelectorAll("[role='tab']").length === 1);

    catalogGate.resolve(undefined);
    await waitFor(() => host.querySelectorAll("[role='tab']").length === 2);
    await waitFor(
      () => host.querySelectorAll(".agentic-workspace").length === 2,
    );
    const tabLabels = Array.from(
      host.querySelectorAll<HTMLElement>("[role='tab']"),
      (tab) => tab.textContent ?? "",
    );
    expect(
      tabLabels.filter((label) => label.includes(first.summary.title)),
    ).toHaveLength(1);
    expect(
      tabLabels.filter((label) => label.includes(requested.summary.title)),
    ).toHaveLength(1);
    expect(bindAgenticView).toHaveBeenCalledTimes(2);
    expect(sessionWorkspace.createAgentSession).not.toHaveBeenCalled();
    expect(new URL(window.location.href).searchParams.get("session")).toBe(
      requested.summary.sessionId,
    );
    expect(
      host.querySelector("[role='tab'][aria-selected='true']")?.textContent,
    ).toContain(requested.summary.title);
  });

  test("removes a popstate view once restoration proves its session is archived", async () => {
    const active = spatialAgentSession();
    const archivedBase = secondaryAgentSession();
    const archived: AgentSessionView = {
      ...archivedBase,
      summary: { ...archivedBase.summary, archived: true },
    };
    const catalogGate = deferred<void>();
    const archivedReadGate = deferred<void>();
    sessionWorkspace.listAgentSessions = vi.fn(async () => {
      await catalogGate.promise;
      return { sessions: [active.summary, archived.summary] };
    });
    sessionWorkspace.createAgentSession = vi.fn();
    const operations = agenticViewOperationsForSessions([active, archived]);
    const getAgentSession = operations.getAgentSession!;
    operations.getAgentSession = vi.fn(async (request) => {
      if (request.sessionId === archived.summary.sessionId) {
        await archivedReadGate.promise;
      }
      return getAgentSession(request);
    });
    bindAgenticView.mockImplementation(() => operations);

    const { host } = renderWorkspace(agenticHost());
    await waitFor(
      () => vi.mocked(sessionWorkspace.listAgentSessions).mock.calls.length > 0,
    );
    window.history.pushState(
      {},
      "",
      `/?session=${archived.summary.sessionId}`,
    );
    window.dispatchEvent(new PopStateEvent("popstate", { state: {} }));
    await waitFor(() => host.querySelectorAll("[role='tab']").length === 1);

    const transientArchivedTab = host.querySelector<HTMLButtonElement>(
      "[role='tab']",
    );
    expect(transientArchivedTab).not.toBeNull();
    transientArchivedTab!.focus();
    expect(document.activeElement).toBe(transientArchivedTab);
    const replaceState = vi.spyOn(window.history, "replaceState");
    replaceState.mockClear();

    catalogGate.resolve(undefined);
    try {
      await waitFor(() =>
        Array.from(host.querySelectorAll<HTMLElement>("[role='tab']")).some(
          (tab) => tab.textContent?.includes(active.summary.title),
        ),
      );
      expect(host.querySelectorAll("[role='tab']")).toHaveLength(1);
      expect(
        Array.from(host.querySelectorAll<HTMLElement>("[role='tab']")).some(
          (tab) => tab.textContent?.includes(archived.summary.title),
        ),
      ).toBe(false);
      expect(new URL(window.location.href).searchParams.get("session")).toBe(
        active.summary.sessionId,
      );
      expect(transientArchivedTab!.isConnected).toBe(false);
      expect(document.activeElement).not.toBe(transientArchivedTab);
      expect(replaceState).toHaveBeenCalledTimes(1);
      expect(replaceState.mock.calls[0]?.[2]).toBe(
        `/?session=${active.summary.sessionId}`,
      );
      expect(sessionWorkspace.createAgentSession).not.toHaveBeenCalled();
    } finally {
      archivedReadGate.resolve(undefined);
      replaceState.mockRestore();
    }
  });

  test("keeps an exact URL when the same pending target is replayed", async () => {
    const session = secondaryAgentSession();
    const turn = session.turns[0]!;
    const conversationGate = deferred<void>();
    sessionWorkspace.listAgentSessions = vi.fn(async () => ({
      sessions: [session.summary],
    }));
    sessionWorkspace.createAgentSession = vi.fn();
    const operations = agenticViewOperationsForSessions([session]);
    operations.getAgentSession = vi.fn(async ({ sessionId }) => {
      if (sessionId !== session.summary.sessionId) {
        throw new Error("Unknown durable test session.");
      }
      await conversationGate.promise;
      return session;
    });
    operations.getAgentSessionTurn = vi.fn(async ({ sessionId, turnId }) => {
      if (
        sessionId !== session.summary.sessionId ||
        turnId !== turn.turnId
      ) {
        throw new Error("Unknown durable test turn.");
      }
      return turn;
    });
    bindAgenticView.mockImplementation(() => operations);
    const exactUrl =
      `/?session=${session.summary.sessionId}&turn=${turn.turnId}` +
      `&message=${turn.outputMessageId!}`;
    window.history.replaceState({}, "", exactUrl);

    const { host } = renderWorkspace(agenticHost());
    await waitFor(
      () => vi.mocked(operations.getAgentSessionTurn!).mock.calls.length > 0,
    );
    window.dispatchEvent(new PopStateEvent("popstate", { state: {} }));
    await waitFor(
      () => vi.mocked(operations.getAgentSessionTurn!).mock.calls.length > 1,
    );

    conversationGate.resolve(undefined);
    const message = await waitForElement<HTMLElement>(
      host,
      `[data-spatial-id="${turn.outputMessageId}"]`,
    );
    await waitFor(() => document.activeElement === message);
    expect(new URL(window.location.href).searchParams.get("turn")).toBe(
      turn.turnId,
    );
    expect(new URL(window.location.href).searchParams.get("message")).toBe(
      turn.outputMessageId,
    );
  });

  test("does not let a delayed exact-message target steal focus from an installed view", async () => {
    const session = secondaryAgentSession();
    const turn = session.turns[0]!;
    const conversationGate = deferred<void>();
    sessionWorkspace.listAgentSessions = vi.fn(async () => ({
      sessions: [session.summary],
    }));
    sessionWorkspace.createAgentSession = vi.fn();
    const operations = agenticViewOperationsForSessions([session]);
    operations.getAgentSession = vi.fn(async ({ sessionId }) => {
      if (sessionId !== session.summary.sessionId) {
        throw new Error("Unknown durable test session.");
      }
      await conversationGate.promise;
      return session;
    });
    operations.getAgentSessionTurn = vi.fn(async ({ sessionId, turnId }) => {
      if (
        sessionId !== session.summary.sessionId ||
        turnId !== turn.turnId
      ) {
        throw new Error("Unknown durable test turn.");
      }
      return turn;
    });
    bindAgenticView.mockImplementation(() => operations);
    const installedView = installedViewDescriptor();
    const pluginViews = {
      listPluginViewTypes: vi.fn<PluginViewOperations["listPluginViewTypes"]>(
        async () => ({ schemaVersion: 1, viewTypes: [installedView] }),
      ),
      readPluginViewAsset: vi.fn<PluginViewOperations["readPluginViewAsset"]>(),
    } satisfies PluginViewOperations;
    window.history.replaceState(
      {},
      "",
      `/?session=${session.summary.sessionId}&turn=${turn.turnId}` +
        `&message=${turn.outputMessageId!}`,
    );

    const { host } = renderWorkspace(agenticHost(), {
      domainRecords: emptyDomainRecordOperations(),
      pluginViews,
    });
    await waitFor(() =>
      vi.mocked(operations.getAgentSessionTurn!).mock.calls.length > 0,
    );
    viewMenuSummary(host)?.click();
    await waitFor(() => pluginViews.listPluginViewTypes.mock.calls.length > 0);
    await waitFor(() =>
      Array.from(host.querySelectorAll<HTMLButtonElement>('[role="menuitem"]'))
        .some((button) =>
          button.querySelector("strong")?.textContent === installedView.title
        ),
    );
    const installedChoice = Array.from(
      host.querySelectorAll<HTMLButtonElement>('[role="menuitem"]'),
    ).find((button) =>
      button.querySelector("strong")?.textContent === installedView.title
    );
    if (installedChoice === undefined) {
      throw new Error("Installed view choice was not rendered.");
    }
    installedChoice.click();
    const consent = await waitForElement<HTMLElement>(
      host,
      ".plugin-view-consent",
    );
    expect(consent.closest<HTMLElement>(".workspace-plugin-pane")?.hidden).toBe(
      false,
    );

    conversationGate.resolve(undefined);
    const message = await waitForElement<HTMLElement>(
      host,
      `[data-spatial-id="${turn.outputMessageId}"]`,
    );
    await flushMicrotasks();
    expect(message.closest<HTMLElement>(".workspace-pane")?.hidden).toBe(true);
    expect(document.activeElement).not.toBe(message);
    expect(message.classList).not.toContain(
      "agentic-session-message--semantic-target",
    );
    expect(new URL(window.location.href).searchParams.get("session")).toBeNull();
    expect(new URL(window.location.href).searchParams.get("turn")).toBeNull();
    expect(new URL(window.location.href).searchParams.get("message")).toBeNull();
  });

  test("cancels a delayed exact-message target when its view closes", async () => {
    const first = spatialAgentSession();
    const targetSession = secondaryAgentSession();
    const targetTurn = targetSession.turns[0]!;
    const profileGate = deferred<void>();
    const conversationGate = deferred<void>();
    const trackedObservers: Array<{
      readonly disconnect: ReturnType<typeof vi.fn>;
      readonly observations: MutationObserverInit[];
    }> = [];
    vi.stubGlobal(
      "MutationObserver",
      class {
        readonly disconnect = vi.fn();
        readonly observations: MutationObserverInit[] = [];

        constructor(_callback: MutationCallback) {
          trackedObservers.push(this);
        }

        observe(_target: Node, options: MutationObserverInit = {}): void {
          this.observations.push(options);
        }

        takeRecords(): MutationRecord[] {
          return [];
        }
      },
    );
    sessionWorkspace.listAgentSessions = vi.fn(async () => ({
      sessions: [first.summary, targetSession.summary],
    }));
    sessionWorkspace.createAgentSession = vi.fn();
    const operations = agenticViewOperationsForSessions([first, targetSession]);
    const listModelOnlyCompositionPresets =
      operations.listModelOnlyCompositionPresets;
    operations.listModelOnlyCompositionPresets = vi.fn(async (options) => {
      await profileGate.promise;
      return listModelOnlyCompositionPresets(options);
    });
    const getAgentSession = operations.getAgentSession!;
    operations.getAgentSession = vi.fn(async (request) => {
      if (request.sessionId === targetSession.summary.sessionId) {
        await conversationGate.promise;
      }
      return getAgentSession(request);
    });
    operations.getAgentSessionTurn = vi.fn(async ({ sessionId, turnId }) => {
      if (
        sessionId !== targetSession.summary.sessionId ||
        turnId !== targetTurn.turnId
      ) {
        throw new Error("Unknown durable test turn.");
      }
      return targetTurn;
    });
    bindAgenticView.mockImplementation(() => operations);
    window.history.replaceState(
      {},
      "",
      `/?session=${targetSession.summary.sessionId}&turn=${targetTurn.turnId}` +
        `&message=${targetTurn.outputMessageId!}`,
    );

    const { host } = renderWorkspace(agenticHost());
    await waitFor(() =>
      vi.mocked(operations.getAgentSessionTurn!).mock.calls.length > 0,
    );
    const semanticObserver = await vi.waitFor(() => {
      const observer = trackedObservers.find((candidate) =>
        candidate.observations.some((options) =>
          options.attributeFilter?.includes("aria-busy") === true
        )
      );
      if (observer === undefined) {
        throw new Error("Semantic navigation observer is pending.");
      }
      return observer;
    });
    expect(semanticObserver.disconnect).not.toHaveBeenCalled();

    const targetMenuIndex = Array.from(
      host.querySelectorAll<HTMLButtonElement>(
        'button[aria-label^="Session options for "]',
      ),
    ).findIndex((button) =>
      button.getAttribute("aria-label")?.includes(targetSession.summary.title)
    );
    if (targetMenuIndex < 0) throw new Error("Target session menu is missing.");
    const close = Array.from(
      openSessionOptions(host, targetMenuIndex).panel.querySelectorAll<
        HTMLButtonElement
      >("button"),
    ).find((button) => button.textContent?.trim() === "Close");
    if (close === undefined) {
      throw new Error("Target view close action is missing.");
    }
    close.click();

    await waitFor(() => host.querySelectorAll("[role='tab']").length === 1);
    expect(semanticObserver.disconnect).toHaveBeenCalledOnce();
    expect(new URL(window.location.href).searchParams.get("session")).toBe(
      first.summary.sessionId,
    );
    expect(new URL(window.location.href).searchParams.get("turn")).toBeNull();
    expect(new URL(window.location.href).searchParams.get("message")).toBeNull();

    conversationGate.resolve(undefined);
    profileGate.resolve(undefined);
    await flushMicrotasks();
    await flushMicrotasks();
    expect(
      host.querySelector(`[data-spatial-id="${targetTurn.outputMessageId}"]`),
    ).toBeNull();
    expect(
      host.querySelector(".agentic-session-message--semantic-target"),
    ).toBeNull();
    expect(new URL(window.location.href).searchParams.get("session")).toBe(
      first.summary.sessionId,
    );
    expect(new URL(window.location.href).searchParams.get("turn")).toBeNull();
    expect(new URL(window.location.href).searchParams.get("message")).toBeNull();
  });

  test("replays exact-message browser history navigation and returns to a plain session URL", async () => {
    const first = spatialAgentSession();
    const second = secondaryAgentSession();
    const targetTurn = second.turns[0]!;
    sessionWorkspace.listAgentSessions = vi.fn(async () => ({
      sessions: [first.summary, second.summary],
    }));
    sessionWorkspace.createAgentSession = vi.fn();
    const operations = agenticViewOperationsForSessions([first, second]);
    operations.getAgentSessionTurn = vi.fn(async ({ sessionId, turnId }) => {
      if (
        sessionId !== second.summary.sessionId ||
        turnId !== targetTurn.turnId
      ) {
        throw new Error("Unknown durable test turn.");
      }
      return targetTurn;
    });
    bindAgenticView.mockImplementation(() => operations);
    window.history.replaceState({}, "", `/?session=${first.summary.sessionId}`);
    const pushState = vi.spyOn(window.history, "pushState");

    const { host } = renderWorkspace(agenticHost());
    await waitFor(() => host.querySelectorAll("[role='tab']").length === 2);
    window.history.pushState(
      {},
      "",
      `/?session=${second.summary.sessionId}&turn=${targetTurn.turnId}&message=${targetTurn.outputMessageId!}`,
    );
    window.dispatchEvent(new PopStateEvent("popstate", { state: {} }));
    expect(pushState).toHaveBeenCalledTimes(1);

    const targetMessage = await waitForElement<HTMLElement>(
      host,
      `[data-spatial-id="${targetTurn.outputMessageId}"]`,
    );
    await waitFor(() => document.activeElement === targetMessage);
    expect(
      host
        .querySelector(`[role="tabpanel"]:not([hidden])`)
        ?.contains(targetMessage),
    ).toBe(true);

    window.history.pushState({}, "", `/?session=${first.summary.sessionId}`);
    window.dispatchEvent(new PopStateEvent("popstate", { state: {} }));
    expect(pushState).toHaveBeenCalledTimes(2);
    await waitFor(() =>
      host
        .querySelector(`[role="tabpanel"]:not([hidden])`)
        ?.textContent?.includes("Durable spatial lifecycle evidence."),
    );
    expect(new URL(window.location.href).searchParams.get("turn")).toBeNull();
    expect(new URL(window.location.href).searchParams.get("message")).toBeNull();
    const activeTab = host.querySelector<HTMLElement>(
      `[role="tab"][aria-selected="true"]`,
    );
    expect(activeTab?.textContent).toContain(first.summary.title);
    expect(document.activeElement).toBe(activeTab);
  });

  test.each([
    ["plain", false],
    ["exact-message", true],
  ])(
    "keeps the visible session canonical when browser history requests an archived %s target",
    async (_kind, exactMessage) => {
      const visible = spatialAgentSession();
      const archivedBase = secondaryAgentSession();
      const archived: AgentSessionView = {
        ...archivedBase,
        summary: { ...archivedBase.summary, archived: true },
      };
      const archivedTurn = archived.turns[0]!;
      sessionWorkspace.listAgentSessions = vi.fn(async () => ({
        sessions: [visible.summary, archived.summary],
      }));
      sessionWorkspace.createAgentSession = vi.fn();
      const operations = agenticViewOperationsForSessions([visible, archived]);
      operations.getAgentSessionTurn = vi.fn();
      bindAgenticView.mockImplementation(() => operations);
      window.history.replaceState(
        {},
        "",
        `/?session=${visible.summary.sessionId}`,
      );

      const { host } = renderWorkspace(agenticHost());
      await waitFor(() => host.querySelectorAll("[role='tab']").length === 1);
      const archivedLocation = exactMessage
        ? `/?session=${archived.summary.sessionId}&turn=${archivedTurn.turnId}` +
          `&message=${archivedTurn.outputMessageId!}`
        : `/?session=${archived.summary.sessionId}`;
      window.history.pushState({}, "", archivedLocation);
      window.dispatchEvent(new PopStateEvent("popstate", { state: {} }));
      await flushMicrotasks();

      expect(host.querySelectorAll("[role='tab']")).toHaveLength(1);
      expect(
        host.querySelector("[role='tab'][aria-selected='true']")?.textContent,
      ).toContain(visible.summary.title);
      expect(new URL(window.location.href).searchParams.get("session")).toBe(
        visible.summary.sessionId,
      );
      expect(new URL(window.location.href).searchParams.get("turn")).toBeNull();
      expect(new URL(window.location.href).searchParams.get("message")).toBeNull();
      expect(
        vi.mocked(operations.getAgentSession!).mock.calls.some(
          ([request]) => request.sessionId === archived.summary.sessionId,
        ),
      ).toBe(false);
      expect(operations.getAgentSessionTurn).not.toHaveBeenCalled();
    },
  );

  test.each([
    ["partial", (turnId: string) => `&turn=${turnId}`],
    [
      "malformed",
      (turnId: string) => `&turn=${turnId}&message=not-a-canonical-message-id`,
    ],
  ])(
    "drops %s exact-message parameters without attempting semantic navigation",
    async (_kind, targetParameters) => {
      const session = secondaryAgentSession();
      const turn = session.turns[0]!;
      sessionWorkspace.listAgentSessions = vi.fn(async () => ({
        sessions: [session.summary],
      }));
      sessionWorkspace.createAgentSession = vi.fn();
      const operations = agenticViewOperationsForSessions([session]);
      operations.getAgentSessionTurn = vi.fn();
      bindAgenticView.mockImplementation(() => operations);
      window.history.replaceState(
        {},
        "",
        `/?session=${session.summary.sessionId}${targetParameters(turn.turnId)}`,
      );

      const { host } = renderWorkspace(agenticHost());
      await waitFor(
        () => host.querySelectorAll(".agentic-session-message").length > 0,
      );

      expect(new URL(window.location.href).searchParams.get("session")).toBe(
        session.summary.sessionId,
      );
      expect(new URL(window.location.href).searchParams.get("turn")).toBeNull();
      expect(new URL(window.location.href).searchParams.get("message")).toBeNull();
      expect(operations.getAgentSessionTurn).not.toHaveBeenCalled();
      expect(
        host.querySelector(".agentic-session-message--semantic-target"),
      ).toBeNull();
    },
  );

  test("refreshes only the selected idle session whose catalog-fenced revision advances", async () => {
    const selected = spatialAgentSession();
    const other = secondaryAgentSession();
    let selectedProjection = selected;
    let catalog = [selected.summary, other.summary] as AgentSessionSummary[];
    const pendingCorpusWaits: Array<
      (observation: { revision: number; changed: boolean }) => void
    > = [];
    sessionWorkspace.waitForAgentSessionCorpusRevision = vi.fn(
      async ({ afterRevision, waitMilliseconds, signal }) => {
        if (waitMilliseconds === 0) {
          return { revision: 1, changed: afterRevision < 1 };
        }
        return await new Promise<{ revision: number; changed: boolean }>(
          (resolve, reject) => {
            const abort = () =>
              reject(new DOMException("Aborted", "AbortError"));
            signal?.addEventListener("abort", abort, { once: true });
            pendingCorpusWaits.push((observation) => {
              signal?.removeEventListener("abort", abort);
              resolve(observation);
            });
          },
        );
      },
    );
    sessionWorkspace.listAgentSessions = vi.fn(async () => ({ sessions: catalog }));
    const operations = agenticViewOperationsForSessions([selected, other]);
    operations.getAgentSession = vi.fn(async ({ sessionId }) => {
      if (sessionId === selected.summary.sessionId) return selectedProjection;
      if (sessionId === other.summary.sessionId) return other;
      throw new Error("Unknown durable test session.");
    });
    bindAgenticView.mockImplementation(() => operations);
    window.history.replaceState(
      {},
      "",
      `/?session=${encodeURIComponent(selected.summary.sessionId)}`,
    );

    renderWorkspace(agenticHost());
    const selectedReadCount = () =>
      vi
        .mocked(operations.getAgentSession!)
        .mock.calls.filter(
          ([request]) => request.sessionId === selected.summary.sessionId,
        ).length;
    await waitFor(() => selectedReadCount() === 1);
    await waitFor(() => pendingCorpusWaits.length === 1);

    catalog = [
      selected.summary,
      { ...other.summary, revision: other.summary.revision + 1 },
    ];
    pendingCorpusWaits.shift()?.({ revision: 2, changed: true });
    await waitFor(() => pendingCorpusWaits.length === 1);
    expect(selectedReadCount()).toBe(1);

    selectedProjection = {
      ...selected,
      summary: {
        ...selected.summary,
        title: "Selected session advanced",
        revision: selected.summary.revision + 1,
      },
    };
    catalog = [selectedProjection.summary, catalog[1]!];
    pendingCorpusWaits.shift()?.({ revision: 3, changed: true });
    await waitFor(() => selectedReadCount() === 2);
    await new Promise((resolve) => window.setTimeout(resolve, 0));
    expect(selectedReadCount()).toBe(2);
  });

  test("releases the actual workspace pane before an HMR-style remount", async () => {
    let controllerNumber = 0;
    let firstDisposalStarted = false;
    let resolveFirstDisposal: (() => void) | undefined;
    const firstDisposal = new Promise<void>((resolve) => {
      resolveFirstDisposal = resolve;
    });
    const module: FrontendContributionModule = {
      apiVersion: 1,
      activate() {
        return {
          createView() {
            controllerNumber += 1;
            const exactControllerNumber = controllerNumber;
            return {
              kind: "dom",
              mount(container) {
                container.textContent = `controller ${exactControllerNumber}`;
              },
              async dispose() {
                if (exactControllerNumber === 1) {
                  firstDisposalStarted = true;
                  await firstDisposal;
                }
              },
            };
          },
          dispose() {},
        };
      },
    };
    const catalog = new FrontendModuleCatalog([
      {
        descriptor: {
          id: "ai.test.hmr",
          title: "HMR test module",
          version: "1.0.0",
          apiVersion: 1,
          trust: "bundled-trusted",
          backendPluginDependencies: [],
          views: [
            {
              id: "workspace",
              title: "Workspace",
              description: "An HMR lifecycle test workspace.",
              hostId: nativeDomHost.id,
            },
          ],
        },
        load: async () => module,
      },
    ]);
    const extensions = new ExtensionRegistry();
    const modules = new FrontendModuleRuntimeManager(
      catalog,
      extensions,
      new PresentationRegistry(),
      new LocalUiCommandRegistry(),
    );
    const hosts = new FrontendHostRegistry();
    const hostRegistration = hosts.register("ai.branespace.shell", nativeDomHost);
    const views = new FrontendViewManager(modules, hosts, extensions);
    const viewId = views.createView("ai.test.hmr", "workspace");
    const [generation, setGeneration] = createSignal<object | undefined>({});
    const host = document.createElement("div");
    document.body.append(host);
    const disposeSolid = render(
      () => (
        <Show when={generation()} keyed>
          <WorkspaceViewPane
            viewId={viewId}
            snapshot={views.snapshot()[0]}
            views={views}
          />
        </Show>
      ),
      host,
    );

    try {
      await waitFor(() => views.snapshot()[0]?.state === "mounted");
      const firstTarget = host.querySelector(".workspace-pane__mount");
      expect(firstTarget?.textContent).toBe("controller 1");

      setGeneration(undefined);
      setGeneration({});
      await waitFor(
        () => firstDisposalStarted && views.snapshot()[0]?.state === "loading",
      );

      expect(firstDisposalStarted).toBe(true);
      expect(controllerNumber).toBe(1);
      expect(views.snapshot()[0]?.state).toBe("loading");
      expect(host.querySelector(".workspace-pane__mount")).not.toBe(firstTarget);

      resolveFirstDisposal?.();
      await waitFor(() => views.snapshot()[0]?.state === "mounted");
      expect(controllerNumber).toBe(2);
      expect(host.querySelector(".workspace-pane__mount")?.textContent).toBe(
        "controller 2",
      );
    } finally {
      resolveFirstDisposal?.();
      disposeSolid();
      await views.closeAll().catch(() => undefined);
      await modules.disposeAll().catch(() => undefined);
      hostRegistration.dispose();
      host.remove();
    }
  });

  test("renames a tab, remeasures overflow, and keeps the browser title as a projection", async () => {
    const renamedTitle =
      "Renamed durable session with a substantially longer title";
    vi.stubGlobal("prompt", vi.fn(() => renamedTitle));
    const { host } = renderWorkspace(agenticHost());
    await waitFor(() => host.querySelectorAll("[role='tab']").length === 1);
    const tabList = host.querySelector<HTMLDivElement>(".workspace-tab-list");
    if (tabList === null) throw new Error("Missing workspace tab scrollport.");
    let contentWidth = 240;
    Object.defineProperties(tabList, {
      clientWidth: { configurable: true, value: 320 },
      scrollWidth: {
        configurable: true,
        get: () => contentWidth,
      },
    });
    window.dispatchEvent(new Event("resize"));
    expect(
      host.querySelector('button[aria-label="Scroll workspace tabs right"]'),
    ).toBeNull();
    const rename = Array.from(
      openSessionOptions(host).panel.querySelectorAll<HTMLButtonElement>("button"),
    ).find((button) => button.textContent?.trim() === "Rename");

    contentWidth = 640;
    rename?.click();

    await waitFor(
      () => vi.mocked(sessionWorkspace.renameAgentSession).mock.calls.length === 1,
    );
    expect(sessionWorkspace.renameAgentSession).toHaveBeenCalledWith({
      sessionId: spatialAgentSession().summary.sessionId,
      title: renamedTitle,
    });
    expect(host.querySelector("[role='tab']")?.textContent).toContain(
      renamedTitle,
    );
    const forward = await waitForElement<HTMLButtonElement>(
      host,
      'button[aria-label="Scroll workspace tabs right"]',
    );
    expect(forward.disabled).toBe(false);
  });

  test("opens a fresh default view when the product chrome requests one", async () => {
    const host = document.createElement("div");
    document.body.append(host);
    const [openViewRequest, setOpenViewRequest] = createSignal(0);
    const disposeSolid = render(
      () => (
        <ShellCompositionWorkspace
          agenticHost={agenticHost()}
          openViewRequest={openViewRequest()}
          showViewMenu={false}
        />
      ),
      host,
    );
    activeDisposers.push(() => {
      disposeSolid();
      host.remove();
    });

    await waitFor(() => host.querySelectorAll(".agentic-workspace").length === 1);
    expect(host.querySelector(".workspace-view-menu")).toBeNull();

    setOpenViewRequest(1);
    await waitFor(() => host.querySelectorAll(".agentic-workspace").length === 2);
    expect(bindAgenticView).toHaveBeenCalledTimes(2);
  });

  test("bounds a stalled create response and reconciles the durable view from Core", async () => {
    vi.useFakeTimers();
    try {
      const original = spatialAgentSession().summary;
      const reconciled = {
        ...original,
        sessionId: "9bbbbbbb-0000-4000-8000-000000000001",
        title: "Reconciled session",
        turnCount: 0,
        latestTurnId: null,
        latestTurnState: null,
        activeTurnId: null,
        activeTurnState: null,
      };
      let listCount = 0;
      sessionWorkspace.listAgentSessions = vi.fn(async () => {
        listCount += 1;
        return { sessions: listCount === 1 ? [original] : [reconciled, original] };
      });
      sessionWorkspace.createAgentSession = vi.fn<
        AgentSessionWorkspaceOperations["createAgentSession"]
      >(
        ({ signal } = {}) =>
          new Promise<never>((_resolve, reject) => {
            signal?.addEventListener(
              "abort",
              () => reject(new Error("request aborted")),
              { once: true },
            );
          }),
      );
      const { host } = renderWorkspace(agenticHost());
      await vi.advanceTimersByTimeAsync(0);
      await flushMicrotasks();
      expect(host.querySelectorAll("[role='tab']")).toHaveLength(1);

      chooseViewType(host, "Conversation");
      expect(document.body.querySelector(".workspace-toast")?.textContent).toContain(
        "Creating a view…",
      );

      await vi.advanceTimersByTimeAsync(3_000);
      await flushMicrotasks();

      expect(host.querySelectorAll("[role='tab']")).toHaveLength(2);
      expect(host.textContent).toContain("Reconciled session");
      expect(document.body.querySelector(".workspace-toast")?.textContent).toContain(
        "reconciling with Core",
      );
      expect(sessionWorkspace.createAgentSession).toHaveBeenCalledTimes(1);
    } finally {
      vi.useRealTimers();
    }
  });

  test("bounds a stalled archive response and removes a Core-confirmed archived view", async () => {
    vi.useFakeTimers();
    try {
      let listCount = 0;
      sessionWorkspace.listAgentSessions = vi.fn(async () => {
        listCount += 1;
        const active = spatialAgentSession().summary;
        return {
          sessions:
            listCount === 1
              ? [active]
              : [{ ...active, archived: true, revision: active.revision + 1 }],
        };
      });
      sessionWorkspace.archiveAgentSession = vi.fn<
        AgentSessionWorkspaceOperations["archiveAgentSession"]
      >(
        ({ signal }) =>
          new Promise<never>((_resolve, reject) => {
            signal?.addEventListener(
              "abort",
              () => reject(new Error("request aborted")),
              { once: true },
            );
          }),
      );
      const { host } = renderWorkspace(agenticHost());
      await vi.advanceTimersByTimeAsync(0);
      await flushMicrotasks();
      const archive = Array.from(
        openSessionOptions(host).panel.querySelectorAll<HTMLButtonElement>("button"),
      ).find((button) => button.textContent?.trim() === "Archive");

      archive?.click();
      expect(document.body.querySelector(".workspace-toast")?.textContent).toContain(
        "Archiving the session…",
      );

      await vi.advanceTimersByTimeAsync(3_000);
      await flushMicrotasks();

      expect(host.querySelectorAll("[role='tab']")).toHaveLength(0);
      expect(document.body.querySelector(".workspace-toast")?.textContent).toContain(
        "reconciling with Core",
      );
      expect(sessionWorkspace.archiveAgentSession).toHaveBeenCalledTimes(1);
    } finally {
      vi.useRealTimers();
    }
  });

  test("explains missing command authority instead of silently ignoring + View", async () => {
    const host = document.createElement("div");
    const tabsMount = document.createElement("nav");
    document.body.append(tabsMount, host);
    const disposeSolid = render(
      () => (
        <ShellCompositionWorkspace
          agenticHost={undefined}
          compactControls
          tabMount={tabsMount}
        />
      ),
      host,
    );
    activeDisposers.push(() => {
      disposeSolid();
      tabsMount.remove();
      host.remove();
    });

    await waitFor(() => viewMenuSummary(tabsMount) !== undefined);
    expect(host.textContent).toContain(
      "Reconnect this browser to open your saved work. Your workspace and setup remain on this computer.",
    );

    chooseViewType(tabsMount, "Conversation");

    await waitFor(() =>
      document.body.querySelector(".workspace-toast")?.textContent?.includes(
        "This browser is not connected. Reconnect to Branespace to open your saved work.",
      ),
    );
    expect(tabsMount.querySelector("[role='tab']")).toBeNull();
    expect(bindAgenticView).not.toHaveBeenCalled();
  });

  test("preserves open view custody while transient command authority is locked", async () => {
    const host = document.createElement("div");
    const stableHost = agenticHost();
    const [authorityState, setAuthorityState] = createSignal<
      "active" | "locked" | "suspended"
    >("active");
    document.body.append(host);
    const disposeSolid = render(
      () => (
        <ShellCompositionWorkspace
          agenticHost={stableHost}
          authorityState={authorityState()}
        />
      ),
      host,
    );
    activeDisposers.push(() => {
      disposeSolid();
      host.remove();
    });

    await waitFor(() => host.querySelectorAll(".agentic-workspace").length === 1);
    const retainedView = host.querySelector(".agentic-workspace");
    const retainedTab = host.querySelector("[role='tab']");

    setAuthorityState("locked");
    await waitFor(
      () =>
        host
          .querySelector("[data-frontend-contribution-host]")
          ?.getAttribute("data-command-authority-state") === "locked" &&
        host.textContent?.includes("Reconnecting to local Core"),
    );

    expect(host.querySelector(".agentic-workspace")).toBe(retainedView);
    expect(host.querySelector("[role='tab']")).toBe(retainedTab);
    expect(host.querySelectorAll(".agentic-workspace")).toHaveLength(1);
    expect(bindAgenticView).toHaveBeenCalledTimes(1);

    setAuthorityState("active");
    await waitFor(
      () =>
        host
          .querySelector("[data-frontend-contribution-host]")
          ?.getAttribute("data-command-authority-state") === "active",
    );
    expect(host.querySelector(".agentic-workspace")).toBe(retainedView);
    expect(host.querySelector("[role='tab']")).toBe(retainedTab);
    expect(bindAgenticView).toHaveBeenCalledTimes(1);
  });

  test("automatically dismisses workspace notifications after five seconds", async () => {
    vi.useFakeTimers();
    try {
      const host = document.createElement("div");
      document.body.append(host);
      const disposeSolid = render(
        () => <ShellCompositionWorkspace agenticHost={undefined} />,
        host,
      );
      activeDisposers.push(() => {
        disposeSolid();
        host.remove();
      });

      await vi.advanceTimersByTimeAsync(0);
      expect(document.body.querySelector(".workspace-toast")?.textContent).toContain(
        "This browser is not connected. Reconnect to Branespace to open your saved work.",
      );

      await vi.advanceTimersByTimeAsync(4_999);
      expect(document.body.querySelector(".workspace-toast")).not.toBeNull();

      await vi.advanceTimersByTimeAsync(1);
      expect(document.body.querySelector(".workspace-toast")).toBeNull();
    } finally {
      vi.useRealTimers();
    }
  });

  test("projects real tabs into product chrome and preserves the spatial canvas across semantic refreshes", async () => {
    const host = document.createElement("div");
    const tabsMount = document.createElement("nav");
    document.body.append(tabsMount, host);
    const operations = agenticViewOperations();
    bindAgenticView.mockImplementation(() => operations);
    const disposeSolid = render(
      () => (
        <ShellCompositionWorkspace
          agenticHost={agenticHost()}
          compactControls
          spatialEnabledByDefault
          tabMount={tabsMount}
        />
      ),
      host,
    );
    activeDisposers.push(() => {
      disposeSolid();
      tabsMount.remove();
      host.remove();
    });

    await waitFor(() => host.querySelectorAll(".agentic-workspace").length === 1);
    await waitFor(() => host.querySelectorAll(".spatial-enhancement").length === 1);
    expect(host.querySelector("[role='tab']")).toBeNull();
    expect(tabsMount.querySelectorAll("[role='tab']")).toHaveLength(1);
    expect(tabsMount.textContent).toContain("Spatial durable session");
    const toolbarTabs = tabsMount.querySelector(".workspace-tabs");
    expect(
      toolbarTabs?.lastElementChild?.classList.contains(
        "workspace-view-menu--toolbar",
      ),
    ).toBe(true);
    const tabWrap = tabsMount.querySelector(".workspace-tab-wrap");
    expect(
      tabWrap?.firstElementChild?.classList.contains("workspace-tab-menu"),
    ).toBe(true);
    expect(tabWrap?.querySelector(".workspace-tab__icon")).toBeNull();
    expect(toolbarTabs?.textContent).toContain("+ View");
    expect(host.textContent).toContain("Spatial: loaded");

    const field = host.querySelector<HTMLElement>(".spatial-field");
    expect(field).not.toBeNull();
    await waitFor(() => field?.querySelectorAll(".spatial-card").length === 2);
    const initialUserCard = field?.querySelector<HTMLElement>(
      ".spatial-card--user",
    );
    const initialAssistantCard = field?.querySelector<HTMLElement>(
      ".spatial-card--assistant",
    );
    const canvas = document.createElement("canvas");
    canvas.className = "spatial-three-canvas";
    field?.prepend(canvas);
    queryButton(host, "Refresh")?.click();
    await waitFor(
      () =>
        vi.mocked(operations.getAgentSession!).mock.calls.length >= 2,
    );
    await waitFor(() => field?.querySelectorAll(".spatial-card").length === 2);
    expect(field?.querySelectorAll(".spatial-card--user")).toHaveLength(1);
    expect(field?.querySelectorAll(".spatial-card--assistant")).toHaveLength(1);
    expect(field?.querySelectorAll(".spatial-card__header")).toHaveLength(2);
    expect(field?.querySelectorAll(".spatial-card__footer")).toHaveLength(2);
    expect(field?.querySelector(".spatial-card--user")).toBe(initialUserCard);
    expect(field?.querySelector(".spatial-card--assistant")).toBe(
      initialAssistantCard,
    );
    expect(field?.textContent).toContain("Preserve this turn across refreshes.");
    expect(field?.textContent).toContain("Durable spatial lifecycle evidence.");
    expect(canvas.isConnected).toBe(true);
    expect(field?.firstElementChild).toBe(canvas);
  });

  test("keeps many product tabs locally scrollable through active-session archive", async () => {
    const sessions = Array.from({ length: 8 }, (_, index) =>
      numberedAgentSession(index + 1),
    );
    sessionWorkspace.listAgentSessions = vi.fn(async () => ({
      sessions: sessions.map((session) => session.summary),
    }));
    sessionWorkspace.createAgentSession = vi.fn();
    bindAgenticView.mockImplementation(() =>
      agenticViewOperationsForSessions(sessions),
    );

    const host = document.createElement("div");
    const tabsMount = document.createElement("nav");
    tabsMount.className = "product-toolbar-tabs";
    document.body.append(tabsMount, host);
    const disposeSolid = render(
      () => (
        <ShellCompositionWorkspace
          agenticHost={agenticHost()}
          compactControls
          tabMount={tabsMount}
        />
      ),
      host,
    );
    activeDisposers.push(() => {
      disposeSolid();
      tabsMount.remove();
      host.remove();
    });

    await waitFor(() => tabsMount.querySelectorAll("[role='tab']").length === 8);
    const tabList = tabsMount.querySelector<HTMLDivElement>(
      ".workspace-tab-list",
    );
    if (tabList === null) throw new Error("Missing workspace tab scrollport.");
    let scrollLeft = 0;
    Object.defineProperties(tabList, {
      clientWidth: { configurable: true, value: 320 },
      scrollWidth: { configurable: true, value: 1_200 },
      scrollLeft: {
        configurable: true,
        get: () => scrollLeft,
        set: (value: number) => {
          scrollLeft = value;
        },
      },
    });
    const scrollBy = vi.fn(({ left = 0 }: ScrollToOptions) => {
      scrollLeft = Math.min(880, Math.max(0, scrollLeft + left));
      tabList.dispatchEvent(new Event("scroll"));
    });
    Object.defineProperty(tabList, "scrollBy", {
      configurable: true,
      value: scrollBy,
    });
    window.dispatchEvent(new Event("resize"));

    const backward = await waitForElement<HTMLButtonElement>(
      tabsMount,
      'button[aria-label="Scroll workspace tabs left"]',
    );
    const forward = await waitForElement<HTMLButtonElement>(
      tabsMount,
      'button[aria-label="Scroll workspace tabs right"]',
    );
    expect(tabList.contains(backward)).toBe(false);
    expect(tabList.contains(forward)).toBe(false);
    expect(backward.disabled).toBe(true);
    expect(forward.disabled).toBe(false);

    forward.click();
    expect(scrollBy).toHaveBeenCalledWith(
      expect.objectContaining({ left: expect.any(Number) }),
    );
    expect(backward.disabled).toBe(false);
    scrollLeft = 880;
    tabList.dispatchEvent(new Event("scroll"));
    expect(forward.disabled).toBe(true);

    const tabs = Array.from(
      tabsMount.querySelectorAll<HTMLButtonElement>("[role='tab']"),
    );
    const finalTab = tabs.at(-1);
    if (finalTab === undefined) throw new Error("Missing final workspace tab.");
    tabList.getBoundingClientRect = () =>
      ({ left: 0, right: 320 }) as DOMRect;
    finalTab.getBoundingClientRect = () =>
      ({ left: 1_000, right: 1_200 }) as DOMRect;
    const unboundedReveal = vi.fn();
    Object.defineProperty(finalTab, "scrollIntoView", {
      configurable: true,
      value: unboundedReveal,
    });
    scrollBy.mockClear();
    tabs[0]?.dispatchEvent(
      new KeyboardEvent("keydown", { key: "End", bubbles: true }),
    );
    expect(finalTab.getAttribute("aria-selected")).toBe("true");
    expect(scrollBy).toHaveBeenCalledWith(
      expect.objectContaining({ left: 880 }),
    );
    expect(unboundedReveal).not.toHaveBeenCalled();

    const { trigger, panel } = openSessionOptions(tabsMount, 7);
    expect(trigger.getAttribute("aria-expanded")).toBe("true");
    expect(panel.getAttribute("role")).toBe("menu");
    expect(tabList.contains(panel)).toBe(false);
    expect(document.body.contains(panel)).toBe(true);
    const menuItems = Array.from(
      panel.querySelectorAll<HTMLElement>('[role="menuitem"]'),
    );
    await waitFor(() => document.activeElement === menuItems[0]);
    expect(menuItems[0]?.textContent?.trim()).toBe("Close");
    menuItems[0]?.dispatchEvent(
      new KeyboardEvent("keydown", {
        key: "ArrowDown",
        bubbles: true,
        cancelable: true,
      }),
    );
    expect(document.activeElement?.textContent?.trim()).toBe("Rename");

    document.activeElement?.dispatchEvent(
      new KeyboardEvent("keydown", {
        key: "Escape",
        bubbles: true,
        cancelable: true,
      }),
    );
    expect(document.body.contains(panel)).toBe(false);
    expect(trigger.getAttribute("aria-expanded")).toBe("false");
    expect(document.activeElement).toBe(trigger);

    const fallbackTab = tabs.at(-2);
    if (fallbackTab === undefined) {
      throw new Error("Missing fallback workspace tab.");
    }
    fallbackTab.getBoundingClientRect = () =>
      ({ left: 800, right: 1_020 }) as DOMRect;
    scrollBy.mockClear();
    const archivePanel = openSessionOptions(tabsMount, 7).panel;
    const archive = Array.from(
      archivePanel.querySelectorAll<HTMLButtonElement>("button"),
    ).find((button) => button.textContent?.trim() === "Archive");
    archive?.click();

    await waitFor(
      () => tabsMount.querySelectorAll("[role='tab']").length === 7,
    );
    const survivingTabs = Array.from(
      tabsMount.querySelectorAll<HTMLButtonElement>("[role='tab']"),
    );
    expect(sessionWorkspace.archiveAgentSession).toHaveBeenCalledOnce();
    expect(sessionWorkspace.archiveAgentSession).toHaveBeenCalledWith({
      sessionId: sessions[0]?.summary.sessionId,
      signal: expect.any(AbortSignal),
    });
    expect(survivingTabs.at(-1)).toBe(fallbackTab);
    expect(fallbackTab.getAttribute("aria-selected")).toBe("true");
    expect(fallbackTab.tabIndex).toBe(0);
    expect(document.activeElement).toBe(fallbackTab);
    expect(
      host.querySelectorAll(".workspace-pane:not([hidden])"),
    ).toHaveLength(1);
    expect(new URL(window.location.href).searchParams.get("session")).toBe(
      sessions[1]?.summary.sessionId,
    );
    await waitFor(() => scrollBy.mock.calls.length > 0);
    expect(scrollBy).toHaveBeenCalledWith(
      expect.objectContaining({ left: 700 }),
    );
  });

  test("degrades retained semantic navigation on corpus-monitor loss and recovers only after a catalog fence", async () => {
    const focusSession = spatialAgentSession();
    const targetSession = secondaryAgentSession();
    let rejectLongWait: ((reason: unknown) => void) | undefined;
    let longWaitCount = 0;
    sessionWorkspace.waitForAgentSessionCorpusRevision = vi.fn(
      async ({ afterRevision, waitMilliseconds, signal }) => {
        if (waitMilliseconds === 0) {
          return { revision: 1, changed: afterRevision < 1 };
        }
        longWaitCount += 1;
        if (longWaitCount === 1) {
          return await new Promise<never>((_, reject) => {
            rejectLongWait = reject;
          });
        }
        await waitUntilAborted(signal);
        throw new DOMException("Aborted", "AbortError");
      },
    );
    sessionWorkspace.listAgentSessions = vi.fn(async () => ({
      sessions: [focusSession.summary, targetSession.summary],
    }));
    const operations = agenticViewOperationsForSessions([
      focusSession,
      targetSession,
    ]);
    operations.querySpatialSemanticNeighborhood = vi.fn(async (request) =>
      semanticNeighborhoodForSessions(
        focusSession,
        targetSession,
        request.focusSessionId,
        request.focusTurnId,
      ),
    );
    bindAgenticView.mockImplementation(() => operations);
    const { host } = renderWorkspace(agenticHost(), {
      spatialEnabledByDefault: true,
    });

    const enhancement = await waitForElement<HTMLElement>(
      host,
      '[role="tabpanel"]:not([hidden]) .spatial-enhancement',
    );
    await waitFor(() => enhancement.dataset.semanticProjectionState === "current");
    const relatedLabel = 'button[aria-label="Open related session: Related answer"]';
    expect(host.querySelector(relatedLabel)).not.toBeNull();
    await waitFor(() => rejectLongWait !== undefined);

    rejectLongWait?.(new TypeError("canonical monitor disconnected"));
    await waitFor(
      () => enhancement.dataset.semanticProjectionState === "degraded",
    );
    expect(
      host.querySelector<HTMLButtonElement>(relatedLabel)?.disabled,
    ).toBe(true);

    await new Promise((resolve) => window.setTimeout(resolve, 1_050));
    await waitFor(
      () => vi.mocked(sessionWorkspace.listAgentSessions).mock.calls.length >= 2,
    );
    await waitFor(() => enhancement.dataset.semanticProjectionState === "current");
    expect(
      host.querySelector<HTMLButtonElement>(relatedLabel)?.disabled,
    ).toBe(false);
    expect(
      vi.mocked(operations.querySpatialSemanticNeighborhood!).mock.calls.length,
    ).toBeGreaterThanOrEqual(2);
  });

  test("fetches, renders, and focuses an exact semantic target outside the bounded transcript window", async () => {
    const focusSession = spatialAgentSession();
    const ordinaryTargetSession = secondaryAgentSession();
    const ordinaryTargetTurn = ordinaryTargetSession.turns[0]!;
    const exactTargetTurn = {
      ...ordinaryTargetTurn,
      turnId: "6bbbbbbb-0000-4000-8000-000000000006",
      submittedMessageId: "7bbbbbbb-0000-4000-8000-000000000007",
      submittedTextBlocks: ["Restore an exact turn beyond the page cap."],
      outputMessageId: "8bbbbbbb-0000-4000-8000-000000000008",
      outputTextBlocks: ["Exact durable lifecycle evidence beyond page 20."],
      acceptedEventSequence: 2_501,
      latestEventSequence: 2_502,
    };
    const targetSession: AgentSessionView = {
      ...ordinaryTargetSession,
      summary: {
        ...ordinaryTargetSession.summary,
        turnCount: 2_501,
        latestTurnId: exactTargetTurn.turnId,
      },
      hasMore: true,
      nextCursor: 2_000,
    };
    sessionWorkspace.listAgentSessions = vi.fn(async () => ({
      sessions: [focusSession.summary],
    }));
    const operations = agenticViewOperationsForSessions([
      focusSession,
      targetSession,
    ]);
    operations.getAgentSession = vi.fn<
      NonNullable<AgenticViewOperations["getAgentSession"]>
    >(async ({ sessionId, afterSequence }) => {
      if (sessionId === focusSession.summary.sessionId) return focusSession;
      if (sessionId !== targetSession.summary.sessionId) {
        throw new Error("Unknown durable test session.");
      }
      return {
        summary: targetSession.summary,
        turns: afterSequence === undefined ? [ordinaryTargetTurn] : [],
        hasMore: true,
        nextCursor: (afterSequence ?? 0) + 100,
      };
    });
    operations.getAgentSessionTurn = vi.fn<
      NonNullable<AgenticViewOperations["getAgentSessionTurn"]>
    >(async ({ sessionId, turnId }) => {
      if (
        sessionId !== targetSession.summary.sessionId ||
        turnId !== exactTargetTurn.turnId
      ) {
        throw new Error("Unknown exact durable test turn.");
      }
      return exactTargetTurn;
    });
    operations.querySpatialSemanticNeighborhood = vi.fn<
      NonNullable<AgenticViewOperations["querySpatialSemanticNeighborhood"]>
    >(async ({ focusSessionId, focusTurnId }) => {
      if (focusSessionId !== focusSession.summary.sessionId) {
        return {
          schemaId: "spatial.semantic_neighborhood.v1",
          state: "empty",
          focusSessionId,
          focusTurnId: focusTurnId ?? null,
          sourceWatermark: 12,
          providerId: "ai.branespace.spatial.local_lexical.default",
          providerPluginId: "ai.branespace.spatial.local_lexical",
          providerCapabilityName: "spatial.semantic_neighborhood.rank",
          truncated: false,
          nodes: [],
          edges: [],
        };
      }
      const focusTurn = focusSession.turns[0]!;
      return {
        schemaId: "spatial.semantic_neighborhood.v1",
        state: "ready",
        focusSessionId,
        focusTurnId: focusTurnId ?? null,
        sourceWatermark: 12,
        providerId: "ai.branespace.spatial.local_lexical.default",
        providerPluginId: "ai.branespace.spatial.local_lexical",
        providerCapabilityName: "spatial.semantic_neighborhood.rank",
        truncated: false,
        nodes: [
          {
            braneId: focusTurn.outputMessageId!,
            sessionId: focusSessionId,
            turnId: focusTurn.turnId,
            role: "assistant",
            title: "Current answer",
            summary: focusTurn.outputTextBlocks.join(" "),
            createdAt: focusTurn.updatedAt,
            sourceEventSequence: focusTurn.latestEventSequence,
            isFocus: true,
          },
          {
            braneId: exactTargetTurn.outputMessageId!,
            sessionId: targetSession.summary.sessionId,
            turnId: exactTargetTurn.turnId,
            role: "assistant",
            title: "Related answer",
            summary: exactTargetTurn.outputTextBlocks.join(" "),
            createdAt: exactTargetTurn.updatedAt,
            sourceEventSequence: exactTargetTurn.latestEventSequence,
            isFocus: false,
          },
        ],
        edges: [
          {
            sourceBraneId: focusTurn.outputMessageId!,
            targetBraneId: exactTargetTurn.outputMessageId!,
            kind: "semantic_similarity",
            score: 0.9,
            rank: 1,
          },
        ],
      };
    });
    bindAgenticView.mockImplementation(() => operations);
    const { host } = renderWorkspace(agenticHost());

    await waitFor(() => host.querySelectorAll(".agentic-workspace").length === 1);
    queryButton(host, "Enable spatial")?.click();
    const related = await waitForElement<HTMLButtonElement>(
      host,
      'button[aria-label="Open related session: Related answer"]',
    );
    related.click();

    await waitFor(() => host.querySelectorAll(".agentic-workspace").length === 2);
    const exactMessage = await waitForElement<HTMLElement>(
      host,
      `[data-spatial-id="${exactTargetTurn.outputMessageId}"]`,
    );
    await waitFor(() => document.activeElement === exactMessage);
    expect(exactMessage.dataset.spatialTurnId).toBe(exactTargetTurn.turnId);
    expect(exactMessage.classList).toContain(
      "agentic-session-message--semantic-target",
    );
    expect(
      host
        .querySelector(`[role="tabpanel"]:not([hidden])`)
        ?.contains(exactMessage),
    ).toBe(true);
    expect(new URL(window.location.href).searchParams.get("session")).toBe(
      targetSession.summary.sessionId,
    );
    expect(new URL(window.location.href).searchParams.get("turn")).toBe(
      exactTargetTurn.turnId,
    );
    expect(new URL(window.location.href).searchParams.get("message")).toBe(
      exactTargetTurn.outputMessageId,
    );
    expect(operations.getAgentSession).toHaveBeenCalledWith(
      expect.objectContaining({ sessionId: targetSession.summary.sessionId }),
    );
    expect(
      vi.mocked(operations.getAgentSession!).mock.calls.filter(
        ([request]) => request.sessionId === targetSession.summary.sessionId,
      ),
    ).toHaveLength(20);
    expect(operations.getAgentSessionTurn).toHaveBeenCalledWith({
      sessionId: targetSession.summary.sessionId,
      turnId: exactTargetTurn.turnId,
      signal: expect.any(AbortSignal),
    });
  });

  test("fails closed when a semantic particle targets a known archived session", async () => {
    const focusSession = spatialAgentSession();
    const targetBase = secondaryAgentSession();
    const archivedTarget: AgentSessionView = {
      ...targetBase,
      summary: { ...targetBase.summary, archived: true },
    };
    sessionWorkspace.listAgentSessions = vi.fn(async () => ({
      sessions: [focusSession.summary, archivedTarget.summary],
    }));
    sessionWorkspace.createAgentSession = vi.fn();
    const operations = agenticViewOperationsForSessions([
      focusSession,
      archivedTarget,
    ]);
    operations.getAgentSessionTurn = vi.fn();
    operations.querySpatialSemanticNeighborhood = vi.fn(async (request) =>
      semanticNeighborhoodForSessions(
        focusSession,
        archivedTarget,
        request.focusSessionId,
        request.focusTurnId,
      ),
    );
    bindAgenticView.mockImplementation(() => operations);

    const { host } = renderWorkspace(agenticHost(), {
      spatialEnabledByDefault: true,
    });
    const related = await waitForElement<HTMLButtonElement>(
      host,
      'button[aria-label="Open related session: Related answer"]',
    );
    related.click();
    await waitFor(() =>
      Array.from(host.querySelectorAll<HTMLElement>(".spatial-live")).some(
        (candidate) =>
          candidate.textContent ===
            "Could not open the exact related message: Related answer.",
      ),
    );

    expect(host.querySelectorAll(".agentic-workspace")).toHaveLength(1);
    expect(new URL(window.location.href).searchParams.get("session")).toBe(
      focusSession.summary.sessionId,
    );
    expect(new URL(window.location.href).searchParams.get("turn")).toBeNull();
    expect(new URL(window.location.href).searchParams.get("message")).toBeNull();
    expect(
      vi.mocked(operations.getAgentSession!).mock.calls.some(
        ([request]) => request.sessionId === archivedTarget.summary.sessionId,
      ),
    ).toBe(false);
  });

  test("does not acknowledge semantic navigation when the exact canonical target is absent", async () => {
    const focusSession = spatialAgentSession();
    const targetSession = secondaryAgentSession();
    const missingMessageId = "9ddddddd-0000-4000-8000-000000000001";
    sessionWorkspace.listAgentSessions = vi.fn(async () => ({
      sessions: [focusSession.summary],
    }));
    const operations = agenticViewOperationsForSessions([
      focusSession,
      targetSession,
    ]);
    operations.querySpatialSemanticNeighborhood = vi.fn<
      NonNullable<AgenticViewOperations["querySpatialSemanticNeighborhood"]>
    >(async ({ focusSessionId, focusTurnId }) => {
      if (focusSessionId !== focusSession.summary.sessionId) {
        return {
          schemaId: "spatial.semantic_neighborhood.v1",
          state: "empty",
          focusSessionId,
          focusTurnId: focusTurnId ?? null,
          sourceWatermark: 12,
          providerId: "ai.branespace.spatial.local_lexical.default",
          providerPluginId: "ai.branespace.spatial.local_lexical",
          providerCapabilityName: "spatial.semantic_neighborhood.rank",
          truncated: false,
          nodes: [],
          edges: [],
        };
      }
      const focusTurn = focusSession.turns[0]!;
      const targetTurn = targetSession.turns[0]!;
      return {
        schemaId: "spatial.semantic_neighborhood.v1",
        state: "ready",
        focusSessionId,
        focusTurnId: focusTurnId ?? null,
        sourceWatermark: 12,
        providerId: "ai.branespace.spatial.local_lexical.default",
        providerPluginId: "ai.branespace.spatial.local_lexical",
        providerCapabilityName: "spatial.semantic_neighborhood.rank",
        truncated: false,
        nodes: [
          {
            braneId: focusTurn.outputMessageId!,
            sessionId: focusSessionId,
            turnId: focusTurn.turnId,
            role: "assistant",
            title: "Current answer",
            summary: focusTurn.outputTextBlocks.join(" "),
            createdAt: focusTurn.updatedAt,
            sourceEventSequence: focusTurn.latestEventSequence,
            isFocus: true,
          },
          {
            braneId: missingMessageId,
            sessionId: targetSession.summary.sessionId,
            turnId: targetTurn.turnId,
            role: "assistant",
            title: "Stale related answer",
            summary: targetTurn.outputTextBlocks.join(" "),
            createdAt: targetTurn.updatedAt,
            sourceEventSequence: targetTurn.latestEventSequence,
            isFocus: false,
          },
        ],
        edges: [
          {
            sourceBraneId: focusTurn.outputMessageId!,
            targetBraneId: missingMessageId,
            kind: "semantic_similarity",
            score: 0.9,
            rank: 1,
          },
        ],
      };
    });
    bindAgenticView.mockImplementation(() => operations);
    const { host } = renderWorkspace(agenticHost());

    await waitFor(() => host.querySelectorAll(".agentic-workspace").length === 1);
    queryButton(host, "Enable spatial")?.click();
    const related = await waitForElement<HTMLButtonElement>(
      host,
      'button[aria-label="Open related session: Stale related answer"]',
    );

    vi.useFakeTimers();
    try {
      related.click();
      await vi.advanceTimersByTimeAsync(SEMANTIC_NAVIGATION_TEST_DEADLINE_MS);
      await flushMicrotasks();

      const failure = Array.from(
        host.querySelectorAll<HTMLElement>(".spatial-live"),
      ).find((candidate) =>
        candidate.textContent?.includes("Could not open the exact related message"),
      );
      expect(failure?.textContent).toBe(
        "Could not open the exact related message: Stale related answer.",
      );
      expect(host.textContent).not.toContain(
        "Opened related session: Stale related answer.",
      );
      expect(
        host.querySelector(".agentic-session-message--semantic-target"),
      ).toBeNull();
      expect(new URL(window.location.href).searchParams.get("session")).toBe(
        targetSession.summary.sessionId,
      );
      expect(new URL(window.location.href).searchParams.get("turn")).toBeNull();
      expect(new URL(window.location.href).searchParams.get("message")).toBeNull();

      window.history.pushState(
        {},
        "",
        `/?session=${targetSession.summary.sessionId}` +
          `&turn=${targetSession.turns[0]!.turnId}` +
          `&message=${missingMessageId}`,
      );
      window.dispatchEvent(new PopStateEvent("popstate", { state: {} }));
      await vi.advanceTimersByTimeAsync(SEMANTIC_NAVIGATION_TEST_DEADLINE_MS);
      await flushMicrotasks();
      expect(new URL(window.location.href).searchParams.get("session")).toBe(
        targetSession.summary.sessionId,
      );
      expect(new URL(window.location.href).searchParams.get("turn")).toBeNull();
      expect(new URL(window.location.href).searchParams.get("message")).toBeNull();
    } finally {
      vi.useRealTimers();
    }
  });

  test("closes feature views in safe mode and creates a fresh view on exit", async () => {
    const { host } = renderWorkspace(agenticHost());
    await waitFor(() => host.querySelectorAll(".agentic-workspace").length === 1);
    queryButton(host, "Enable spatial")?.click();
    await waitFor(() => host.querySelectorAll(".spatial-enhancement").length === 1);

    queryButton(host, "Enter safe mode")?.click();
    await waitFor(() =>
      document.body
        .querySelector(".workspace-toast")
        ?.textContent?.includes("Safe mode is active"),
    );
    expect(host.querySelectorAll(".agentic-workspace")).toHaveLength(0);
    expect(host.querySelectorAll(".spatial-enhancement")).toHaveLength(0);
    expect(host.textContent).toContain("Feature modules paused");

    queryButton(host, "Leave safe mode")?.click();
    await waitFor(() => host.querySelectorAll(".agentic-workspace").length === 1);
    expect(bindAgenticView).toHaveBeenCalledTimes(2);
    expect(host.textContent).toContain("Module: loaded");
    expect(host.textContent).toContain("Spatial: unloaded");
  });

  test("accepts product System-menu utility commands without duplicating workspace controls", async () => {
    const host = document.createElement("div");
    document.body.append(host);
    const [request, setRequest] = createSignal<
      | {
          id: number;
          command: "toggle-spatial" | "toggle-safe-mode" | "open-archive";
        }
      | undefined
    >();
    const states: Array<{
      activeSessionId?: string;
      archiveDialogOpen: boolean;
      archivedSessionCount: number;
      busy: boolean;
      safeMode: boolean;
      spatialEnabled: boolean;
    }> = [];
    const disposeSolid = render(
      () => (
        <ShellCompositionWorkspace
          agenticHost={agenticHost()}
          compactControls
          onUtilityStateChange={(state) => states.push(state)}
          utilityRequest={request()}
        />
      ),
      host,
    );
    activeDisposers.push(() => {
      disposeSolid();
      host.remove();
    });

    await waitFor(() => host.querySelectorAll(".agentic-workspace").length === 1);
    await waitFor(() => states.at(-1)?.activeSessionId !== undefined);
    expect(states.at(-1)?.activeSessionId).toBe(
      spatialAgentSession().summary.sessionId,
    );
    expect(queryButton(host, "Enable spatial")).toBeUndefined();
    expect(queryButton(host, "Enter safe mode")).toBeUndefined();

    setRequest({ id: 1, command: "open-archive" });
    await waitFor(() =>
      host.querySelector<HTMLDialogElement>(".workspace-archive-dialog")?.open,
    );
    expect(states.at(-1)).toMatchObject({
      archiveDialogOpen: true,
      archivedSessionCount: 0,
    });
    host
      .querySelector<HTMLButtonElement>(
        "button[aria-label='Close archived conversations']",
      )
      ?.click();

    setRequest({ id: 2, command: "toggle-spatial" });
    await waitFor(() => host.querySelectorAll(".spatial-enhancement").length === 1);
    expect(states.at(-1)).toMatchObject({ spatialEnabled: true, safeMode: false });

    setRequest({ id: 3, command: "toggle-safe-mode" });
    await waitFor(() => host.textContent?.includes("Feature modules paused"));
    expect(states.at(-1)).toMatchObject({ spatialEnabled: false, safeMode: true });
  });

  test("keeps the DOM reader available when 3D acceleration is unavailable", async () => {
    const { host } = renderWorkspace(agenticHost());
    await waitFor(() => host.querySelectorAll(".agentic-workspace").length === 1);
    queryButton(host, "Enable spatial")?.click();
    await waitFor(() => host.querySelectorAll(".spatial-card").length === 2);
    expect(
      Array.from(host.querySelectorAll<HTMLButtonElement>(".spatial-card")).every(
        (card) => card.hidden,
      ),
    ).toBe(true);

    const reader = host.querySelector<HTMLElement>(".agentic-reader");
    const composer = host.querySelector<HTMLElement>(".agentic-composer");
    const unavailable = queryButton(host, "Spatial unavailable");
    expect(unavailable?.disabled).toBe(true);
    expect(unavailable?.getAttribute("aria-label")).toBe(
      "Semantic 3D spatial perspective",
    );
    expect(unavailable?.getAttribute("data-ui-tooltip")).toBe(
      "Semantic 3D spatial perspective",
    );
    expect(unavailable?.getAttribute("aria-pressed")).toBe("false");
    unavailable?.click();
    expect(reader?.hidden).toBe(false);
    expect(reader?.inert).not.toBe(true);
    expect(composer?.hidden).toBe(false);
    expect(composer?.inert).not.toBe(true);
    expect(
      Array.from(host.querySelectorAll<HTMLButtonElement>(".spatial-card")).every(
        (card) => card.hidden,
      ),
    ).toBe(true);
    queryButton(host, "Disable spatial")?.click();
    await waitFor(() => host.querySelectorAll(".spatial-enhancement").length === 0);
    expect(reader?.hidden).toBe(false);
    expect(reader?.inert).not.toBe(true);
    expect(composer?.hidden).toBe(false);
    expect(composer?.inert).not.toBe(true);
  });

  test("keeps a background computer approval discoverable until its exact view is activated", async () => {
    const base = spatialAgentSession();
    const runningTurn: AgentSessionTurn = {
      ...base.turns[0]!,
      state: "running",
      revision: 4,
      outputMessageId: null,
      outputTextBlocks: [],
      reasonCode: "dispatch_started",
      reason: "Core started durable turn execution.",
      terminalAt: null,
    };
    const runningSession: AgentSessionView = {
      ...base,
      summary: {
        ...base.summary,
        latestTurnState: "running",
        activeTurnId: runningTurn.turnId,
        activeTurnState: "running",
        revision: 2,
      },
      turns: [runningTurn],
    };
    const foregroundSession = secondaryAgentSession();
    const approval = deferred<
      Awaited<
        ReturnType<
          NonNullable<
            AgenticViewOperations["getAgentSessionComputerOperationApproval"]
          >
        >
      >
    >();
    const operations = agenticViewOperationsForSessions([
      runningSession,
      foregroundSession,
    ]);
    const getApproval = vi.fn<
      NonNullable<
        AgenticViewOperations["getAgentSessionComputerOperationApproval"]
      >
    >(({ sessionId }) =>
      sessionId === runningSession.summary.sessionId
        ? approval.promise
        : Promise.resolve({ state: "none", operation: null }),
    );
    operations.getAgentSessionComputerOperationApproval = getApproval;
    sessionWorkspace.listAgentSessions = vi.fn(async () => ({
      sessions: [runningSession.summary, foregroundSession.summary],
    }));
    bindAgenticView.mockImplementation(() => operations);
    window.history.replaceState(
      {},
      "",
      `/?session=${runningSession.summary.sessionId}`,
    );
    const { host } = renderWorkspace(agenticHost());

    await waitFor(() => host.querySelectorAll("[role='tab']").length === 2);
    await waitFor(() =>
      getApproval.mock.calls.some(
        ([request]) => request.sessionId === runningSession.summary.sessionId,
      ),
    );
    const tabs = Array.from(
      host.querySelectorAll<HTMLButtonElement>("[role='tab']"),
    );
    const runningTab = tabs.find((tab) =>
      tab.textContent?.includes(runningSession.summary.title),
    );
    const foregroundTab = tabs.find((tab) =>
      tab.textContent?.includes(foregroundSession.summary.title),
    );
    if (runningTab === undefined || foregroundTab === undefined) {
      throw new Error("Expected both durable workspace tabs.");
    }
    foregroundTab.focus();
    foregroundTab.click();
    await waitFor(() => foregroundTab.getAttribute("aria-selected") === "true");
    const tabList = host.querySelector<HTMLElement>(".workspace-tab-list");
    if (tabList === null) throw new Error("Missing workspace tab scrollport.");
    tabList.getBoundingClientRect = () =>
      ({ left: 0, right: 500 }) as DOMRect;
    runningTab.getBoundingClientRect = () =>
      ({ left: -100, right: 120 }) as DOMRect;
    const scrollToPendingTab = vi.fn();
    Object.defineProperty(tabList, "scrollBy", {
      configurable: true,
      value: scrollToPendingTab,
    });
    const unboundedReveal = vi.fn();
    Object.defineProperty(runningTab, "scrollIntoView", {
      configurable: true,
      value: unboundedReveal,
    });

    approval.resolve({
      state: "pending",
      operation: {
        approvalId: "7aaaaaaa-0000-4000-8000-000000000007",
        executable: "/usr/bin/env",
        arguments: ["lp", "summary.pdf"],
        cwd: "/tmp/branespace-work/outputs",
        resourceReference: "aaaaaaaa-0000-4000-8000-00000000000a",
        principalClass: "current_user",
        fingerprint: "aaaaaaaaaaaaaaaa",
        expiresAt: "2026-08-27T10:05:00Z",
      },
    });

    await waitFor(() =>
      runningTab.classList.contains("workspace-tab--attention"),
    );
    expect(runningTab.getAttribute("aria-label")).toContain("approval needed");
    expect(runningTab.querySelector(".workspace-tab__attention")?.textContent)
      .toBe("Approval");
    expect(runningTab.textContent).not.toContain("/usr/bin/env");
    expect(runningTab.getAttribute("aria-selected")).toBe("false");
    expect(scrollToPendingTab).toHaveBeenCalledWith(
      expect.objectContaining({ left: -100 }),
    );
    expect(unboundedReveal).not.toHaveBeenCalled();
    expect(document.activeElement).toBe(foregroundTab);

    runningTab.click();
    const panel = await waitForElement<HTMLElement>(
      host,
      '[role="tabpanel"]:not([hidden]) .agentic-operation-approval:not([hidden])',
    );
    await waitFor(() => document.activeElement === panel);
    expect(panel.textContent).toContain('"/usr/bin/env" "lp" "summary.pdf"');
    expect(runningTab.classList).toContain("workspace-tab--attention");
  });

  test("repeated spatial load and disposal does not recreate the Agentic view", async () => {
    const { host } = renderWorkspace(agenticHost());
    await waitFor(() => host.querySelectorAll(".agentic-workspace").length === 1);

    for (let cycle = 0; cycle < 5; cycle += 1) {
      queryButton(host, "Enable spatial")?.click();
      await waitFor(() => host.querySelectorAll(".spatial-enhancement").length === 1);
      const unavailable = queryButton(host, "Spatial unavailable");
      expect(unavailable?.disabled).toBe(true);
      unavailable?.click();
      expect(host.querySelector<HTMLElement>(".agentic-reader")?.hidden).toBe(
        false,
      );
      queryButton(host, "Disable spatial")?.click();
      await waitFor(() => host.querySelectorAll(".spatial-enhancement").length === 0);
      expect(host.querySelectorAll(".agentic-workspace")).toHaveLength(1);
      expect(host.querySelector<HTMLElement>(".agentic-reader")?.hidden).toBe(false);
    }

    expect(bindAgenticView).toHaveBeenCalledTimes(1);
    expect(host.querySelectorAll(".spatial-card")).toHaveLength(0);
  });
});

function agenticHost(): AgenticHostOperations {
  return { sessionWorkspace, bindAgenticView };
}

function installedViewDescriptor(): PluginViewTypeDescriptor {
  return {
    declaringPluginId: "ai.example.records",
    pluginName: "Example records",
    pluginVersion: "1.0.0",
    viewTypeId: "example.records.view.v1",
    title: "Example records",
    description: "Browse local example records.",
    declarationDigest: `sha256:${"a".repeat(64)}`,
    manifestDigest: `sha256:${"b".repeat(64)}`,
    activationLifecycleRevision: 7,
    runtimeArtifactRevision: `sha256:${"c".repeat(64)}`,
    assets: [
      {
        role: "script",
        path: "web/example.js",
        sizeBytes: 32,
        contentDigest: `sha256:${"d".repeat(64)}`,
      },
    ],
    recordAccess: [
      {
        recordTypeId: "example.record.v1",
        declarationDigest: `sha256:${"e".repeat(64)}`,
        operations: ["query", "read", "present_create"],
      },
    ],
  };
}

function emptyDomainRecordOperations(): DomainRecordOperations {
  return {
    listDomainRecordTypes: vi.fn(async () => ({
      schemaVersion: 1,
      recordTypes: [],
    })),
    queryDomainRecords: vi.fn(),
    readDomainRecord: vi.fn(),
    createDomainRecord: vi.fn(),
    replaceDomainRecord: vi.fn(),
    tombstoneDomainRecord: vi.fn(),
  } as unknown as DomainRecordOperations;
}

function renderWorkspace(
  agenticHost: AgenticHostOperations,
  options: {
    onArchiveDialogClose?: () => void;
    spatialEnabledByDefault?: boolean;
    pluginViews?: PluginViewOperations;
    domainRecords?: DomainRecordOperations;
  } = {},
) {
  const host = document.createElement("div");
  const [utilityRequest, setUtilityRequest] = createSignal<
    | {
        id: number;
        command: "toggle-spatial" | "toggle-safe-mode" | "open-archive";
      }
    | undefined
  >();
  let utilityRequestId = 0;
  document.body.append(host);
  const disposeSolid = render(
    () => (
      <ShellCompositionWorkspace
        agenticHost={agenticHost}
        domainRecords={options.domainRecords}
        onArchiveDialogClose={options.onArchiveDialogClose}
        pluginViews={options.pluginViews}
        spatialEnabledByDefault={options.spatialEnabledByDefault}
        utilityRequest={utilityRequest()}
      />
    ),
    host,
  );
  const dispose = () => {
    disposeSolid();
    host.remove();
  };
  activeDisposers.push(dispose);
  return {
    host,
    dispose,
    requestUtility(command: "toggle-spatial" | "toggle-safe-mode" | "open-archive") {
      utilityRequestId += 1;
      setUtilityRequest({ id: utilityRequestId, command });
    },
  };
}

function agenticViewOperations(): AgenticViewOperations {
  const session = spatialAgentSession();
  return {
    importLocalArtifact: vi.fn<AgenticViewOperations["importLocalArtifact"]>(),
    listModelOnlyCompositionPresets: vi
      .fn<AgenticViewOperations["listModelOnlyCompositionPresets"]>()
      .mockResolvedValue({
      defaultPresetId: "preset_aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
      presets: [
        {
          presetId: "preset_aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
          displayName: "Local model",
          agentProviderId: "ai.branespace.agent.default",
          agentProviderPluginId: "ai.branespace.agent",
          modelProviderId: "ai.branespace.model.default",
          modelProviderPluginId: "ai.branespace.model",
          modelId: "local-model:latest",
          revision: "rev_bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb",
          availability: "available",
          availabilityReason: null,
        },
      ],
      }),
    inspectModelOnlyRunAuthority: vi
      .fn<AgenticViewOperations["inspectModelOnlyRunAuthority"]>()
      .mockResolvedValue({
      operation: "inspect",
      state: "active",
      reason: "active",
      agentProviderId: "ai.branespace.agent.default",
      agentProviderPluginId: "ai.branespace.agent",
      modelProviderId: "ai.branespace.model.default",
      modelProviderPluginId: "ai.branespace.model",
      modelId: "local-model:latest",
      providerClass: "local_process",
      dataEgressClass: "local_only",
      connectionTypeId: null,
      callerPluginId: "ai.branespace.agent",
      capabilityName: "model.infer",
      riskClass: "high",
      executionProfile:
        "agent.run.single_move.conversation_history.model_only.v1",
      bindingDigest: `sha256:${"1".repeat(64)}`,
      requiredGrants: [
        {
          kind: "leaf_model",
          state: "active",
          authorityScopeSchemaId: "model.infer.authority_scope.v1",
          authorityScopeDigest: `sha256:${"2".repeat(64)}`,
        },
        {
          kind: "conversation_history",
          state: "active",
          authorityScopeSchemaId:
            "agent.run.conversation_context_egress_authority_scope.v2",
          authorityScopeDigest: `sha256:${"3".repeat(64)}`,
        },
      ],
      conjunctionActive: true,
      alreadyGranted: false,
      reactivated: false,
      grantFound: false,
      alreadyRevoked: false,
      }),
    grantModelOnlyRunAuthority: vi.fn(),
    revokeModelOnlyRunAuthority: vi.fn(),
    listModelOptions: vi
      .fn<AgenticViewOperations["listModelOptions"]>()
      .mockImplementation(async (providerId) => ({
        state: "ready",
        reason: null,
        requestedProviderId: providerId,
        providerId,
        providerPluginId: "ai.branespace.model",
        capabilityName: "model.infer",
        providerClass: "local_process",
        dataEgressClass: "local_only",
        connectionTypeId: null,
        providerArtifactDigest: null,
        options: [
          { modelId: "local-model:latest", availability: "available" },
        ],
      })),
    listProviderAccountModels: vi
      .fn<AgenticViewOperations["listProviderAccountModels"]>()
      .mockImplementation(async (providerId) => ({
        state: "unavailable",
        reason: "model provider account catalog unavailable.",
        requestedProviderId: providerId,
        providerId: null,
        providerPluginId: null,
        capabilityName: null,
        providerClass: null,
        dataEgressClass: null,
        connectionTypeId: null,
        providerArtifactDigest: null,
        models: [],
      })),
    listEmbeddingModelOptions: vi.fn(),
    submitModelOnlyRun: vi.fn(),
    listDurableModelOnlyRuns: vi.fn(async () => ({
      runs: [
        {
          jobId: "job-spatial-1",
          createdAt: "2026-08-19T10:00:00Z",
          inspectionState: "completed",
          inspectionReason: "Durable spatial lifecycle evidence.",
          agentRunInvocationId: "agent-invocation-spatial-1",
          runId: "run-spatial-1",
          moveId: "move-spatial-1",
          childModelInvocationId: "model-invocation-spatial-1",
          jobState: "completed",
          runState: "completed",
          moveState: "completed",
          relationId: "relation-spatial-1",
          outerTraceEventId: "trace-spatial-1",
          failureClosureEventId: null,
          diagnosticCount: 0,
        },
      ],
      scannedThroughSequence: 0,
      historyTruncated: false,
    })),
    listAgentSessions: vi.fn(async () => ({ sessions: [session.summary] })),
    createAgentSession: vi.fn(async () => ({
      session: session.summary,
      duplicate: false,
    })),
    getAgentSession: vi.fn(async () => session),
    submitAgentSessionTurn: vi.fn(async () => ({
      turn: session.turns[0]!,
      duplicate: false,
    })),
  };
}

function agenticViewOperationsForSessions(
  sessions: readonly AgentSessionView[],
): AgenticViewOperations {
  const operations = agenticViewOperations();
  return {
    ...operations,
    listAgentSessions: vi.fn(async () => ({
      sessions: sessions.map((session) => session.summary),
    })),
    getAgentSession: vi.fn(async ({ sessionId }) => {
      const session = sessions.find(
        (candidate) => candidate.summary.sessionId === sessionId,
      );
      if (session === undefined) throw new Error("Unknown durable test session.");
      return session;
    }),
    cancelAgentSessionTurn: vi.fn(),
  };
}

function spatialAgentSession(): AgentSessionView {
  const sessionId = "1aaaaaaa-0000-4000-8000-000000000001";
  const turnId = "2aaaaaaa-0000-4000-8000-000000000002";
  const createdAt = "2026-08-19T10:00:00.000Z";
  const updatedAt = "2026-08-19T10:00:02.000Z";
  return {
    summary: {
      sessionId,
      title: "Spatial durable session",
      createdAt,
      updatedAt,
      turnCount: 1,
      latestTurnId: turnId,
      latestTurnState: "completed",
      activeTurnId: null,
      activeTurnState: null,
      archived: false,
      revision: 1,
    },
    turns: [
      {
        turnId,
        sessionId,
        state: "completed",
        revision: 3,
        selection: {
          presetId: "preset_aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
          presetRevision: "rev_bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb",
          presetDisplayName: "Local model",
          agentProviderId: AGENT_PROVIDER,
          agentProviderPluginId: "ai.branespace.agent",
          modelProviderId: MODEL_PROVIDER,
          modelProviderPluginId: "ai.branespace.model",
          modelId: "local-model:latest",
        },
        submittedMessageId: "3aaaaaaa-0000-4000-8000-000000000003",
        submittedTextBlocks: ["Preserve this turn across refreshes."],
        submittedContentError: null,
        attachments: [],
        attachmentEgressConfirmed: false,
        outputMessageId: "4aaaaaaa-0000-4000-8000-000000000004",
        outputTextBlocks: ["Durable spatial lifecycle evidence."],
        outputContentError: null,
        outputArtifacts: [],
        outputArtifactsError: null,
        agentRunInvocationId: "agent-invocation-spatial-1",
        jobId: "job-spatial-1",
        runId: "run-spatial-1",
        moveId: "move-spatial-1",
        reasonCode: "completed",
        reason: "Durable spatial lifecycle evidence.",
        providerFailureCode: null,
        acceptedEventSequence: 10,
        latestEventSequence: 12,
        createdAt,
        updatedAt,
        startedAt: "2026-08-19T10:00:01.000Z",
        terminalAt: updatedAt,
      },
    ],
    hasMore: false,
    nextCursor: null,
  };
}

function secondaryAgentSession(): AgentSessionView {
  const base = spatialAgentSession();
  const sessionId = "5aaaaaaa-0000-4000-8000-000000000005";
  const turnId = "6aaaaaaa-0000-4000-8000-000000000006";
  return {
    ...base,
    summary: {
      ...base.summary,
      sessionId,
      title: "Secondary durable session",
      latestTurnId: turnId,
      revision: 2,
    },
    turns: base.turns.map((turn) => ({
      ...turn,
      sessionId,
      turnId,
      submittedMessageId: "7aaaaaaa-0000-4000-8000-000000000007",
      submittedTextBlocks: ["Restore this second session after refresh."],
      outputMessageId: "8aaaaaaa-0000-4000-8000-000000000008",
      outputTextBlocks: ["Durable secondary lifecycle evidence."],
      jobId: "job-spatial-2",
      runId: "run-spatial-2",
      moveId: "move-spatial-2",
    })),
  };
}

function numberedAgentSession(index: number): AgentSessionView {
  const base = spatialAgentSession();
  const serial = index.toString(16).padStart(12, "0");
  const sessionId = `10000000-0000-4000-8000-${serial}`;
  const turnId = `20000000-0000-4000-8000-${serial}`;
  return {
    ...base,
    summary: {
      ...base.summary,
      sessionId,
      title: `Overflow conversation ${index}`,
      latestTurnId: turnId,
      revision: index,
    },
    turns: base.turns.map((turn) => ({
      ...turn,
      sessionId,
      turnId,
      submittedMessageId: `30000000-0000-4000-8000-${serial}`,
      submittedTextBlocks: [`Overflow prompt ${index}.`],
      outputMessageId: `40000000-0000-4000-8000-${serial}`,
      outputTextBlocks: [`Overflow response ${index}.`],
      jobId: `job-overflow-${index}`,
      runId: `run-overflow-${index}`,
      moveId: `move-overflow-${index}`,
    })),
  };
}

function semanticNeighborhoodForSessions(
  focusSession: AgentSessionView,
  targetSession: AgentSessionView,
  focusSessionId: string,
  focusTurnId: string | undefined,
): SpatialSemanticNeighborhood {
  const focusTurn = focusSession.turns[0]!;
  const targetTurn = targetSession.turns[0]!;
  return {
    schemaId: "spatial.semantic_neighborhood.v1",
    state: "ready",
    focusSessionId,
    focusTurnId: focusTurnId ?? null,
    sourceWatermark: 12,
    providerId: "ai.branespace.spatial.local_lexical.default",
    providerPluginId: "ai.branespace.spatial.local_lexical",
    providerCapabilityName: "spatial.semantic_neighborhood.rank",
    truncated: false,
    nodes: [
      {
        braneId: focusTurn.outputMessageId!,
        sessionId: focusSession.summary.sessionId,
        turnId: focusTurn.turnId,
        role: "assistant",
        title: "Current answer",
        summary: focusTurn.outputTextBlocks.join(" "),
        createdAt: focusTurn.updatedAt,
        sourceEventSequence: focusTurn.latestEventSequence,
        isFocus: true,
      },
      {
        braneId: targetTurn.outputMessageId!,
        sessionId: targetSession.summary.sessionId,
        turnId: targetTurn.turnId,
        role: "assistant",
        title: "Related answer",
        summary: targetTurn.outputTextBlocks.join(" "),
        createdAt: targetTurn.updatedAt,
        sourceEventSequence: targetTurn.latestEventSequence,
        isFocus: false,
      },
    ],
    edges: [
      {
        sourceBraneId: focusTurn.outputMessageId!,
        targetBraneId: targetTurn.outputMessageId!,
        kind: "semantic_similarity",
        score: 0.9,
        rank: 1,
      },
    ],
  };
}

function runtimeProjection() {
  return {
    started: true,
    lifecycle_error: null,
    activation_error: null,
    active_providers: [
      {
        provider_id: AGENT_PROVIDER,
        provider_plugin_id: "ai.branespace.agent",
        capability_name: "agent.run",
        risk_class: "high",
        handler_registered: true,
      },
      {
        provider_id: MODEL_PROVIDER,
        provider_plugin_id: "ai.branespace.model",
        capability_name: "model.infer",
        risk_class: "high",
        handler_registered: true,
      },
    ],
  };
}

function queryButton(root: ParentNode, label: string) {
  return Array.from(root.querySelectorAll("button")).find(
    (button) => button.textContent?.trim() === label,
  );
}

function viewMenuSummary(root: ParentNode): HTMLElement | undefined {
  return Array.from(root.querySelectorAll<HTMLElement>("summary")).find(
    (summary) => summary.textContent?.replace(/\s+/gu, " ").trim() === "+ View",
  );
}

function chooseViewType(root: ParentNode, title: string): void {
  const summary = viewMenuSummary(root);
  if (summary === undefined) throw new Error("Missing + View menu.");
  summary.click();
  const item = Array.from(
    root.querySelectorAll<HTMLButtonElement>("[role='menuitem']"),
  ).find((button) => button.querySelector("strong")?.textContent === title);
  if (item === undefined) throw new Error(`Missing ${title} view type.`);
  item.click();
}

function openSessionOptions(
  root: ParentNode,
  index = 0,
): { trigger: HTMLButtonElement; panel: HTMLElement } {
  const trigger = root.querySelectorAll<HTMLButtonElement>(
    'button[aria-label^="Session options for "]',
  )[index];
  if (trigger === undefined) throw new Error(`Missing session menu ${index}.`);
  trigger.click();
  const label = trigger.getAttribute("aria-label");
  const panel = Array.from(
    document.body.querySelectorAll<HTMLElement>(
      ".workspace-tab-menu__items[role='menu']",
    ),
  ).find((candidate) => candidate.getAttribute("aria-label") === label);
  if (panel === undefined) throw new Error(`Missing portaled session menu ${index}.`);
  return { trigger, panel };
}

async function waitForElement<T extends Element>(
  root: ParentNode,
  selector: string,
): Promise<T> {
  await waitFor(() => root.querySelector(selector) !== null);
  const value = root.querySelector<T>(selector);
  if (value === null) throw new Error(`Missing ${selector}.`);
  return value;
}

function jsonResponse(value: unknown): Response {
  return new Response(JSON.stringify(value), {
    status: 200,
    headers: { "Content-Type": "application/json" },
  });
}

function deferred<T>(): {
  readonly promise: Promise<T>;
  readonly resolve: (value: T) => void;
} {
  let resolve: ((value: T) => void) | undefined;
  const promise = new Promise<T>((complete) => {
    resolve = complete;
  });
  return {
    promise,
    resolve(value) {
      if (resolve === undefined) {
        throw new Error("Deferred promise is unavailable.");
      }
      resolve(value);
    },
  };
}

async function waitUntilAborted(signal: AbortSignal): Promise<void> {
  if (signal.aborted) return;
  await new Promise<void>((resolve) => {
    signal.addEventListener("abort", () => resolve(), { once: true });
  });
}

async function waitFor(assertion: () => boolean | undefined): Promise<void> {
  for (let attempt = 0; attempt < 150; attempt += 1) {
    if (assertion()) {
      return;
    }
    await new Promise((resolve) => window.setTimeout(resolve, 2));
  }
  throw new Error("Timed out waiting for contribution workspace state.");
}

async function flushMicrotasks(): Promise<void> {
  for (let attempt = 0; attempt < 8; attempt += 1) {
    await Promise.resolve();
  }
}
