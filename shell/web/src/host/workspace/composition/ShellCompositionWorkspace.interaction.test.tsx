import { createSignal } from "solid-js";
import { render } from "solid-js/web";
import {
  describe,
  expect,
  test,
  vi,
} from "vitest";
import type { FrontendViewSnapshot } from "../../../composition/contracts";
import { nativeDomHost } from "../../../composition/hostRegistry";
import { FrontendViewManager } from "../../../composition/viewManager";
import type {
  AgentSessionCatalog,
  AgentSessionTurn,
  AgentSessionView,
  AgenticViewOperations,
} from "../../../contracts/agents/agentic";
import type { PluginViewOperations } from "../../../contracts/plugins/pluginViews";
import { LiveAppDocument } from "../appAgent/liveAppDocument";
import { SandboxedPluginViewController } from "../../pluginViews/sandboxedPluginView";
import { ShellCompositionWorkspace, WorkspaceViewPane } from "./ShellCompositionWorkspace";
import {
  activeDisposers,
  agenticHost,
  agenticViewOperationsForSessions,
  bindAgenticView,
  chooseViewType,
  deferred,
  emptyDomainRecordOperations,
  installedViewDescriptor,
  numberedAgentSession,
  openSessionOptions,
  activateMenuItem,
  openViewMenu,
  queryButton,
  renderWorkspace,
  secondaryAgentSession,
  sessionWorkspace,
  setupWorkspaceFixtures,
  spatialAgentSession,
  viewMenuTrigger,
  waitFor,
  waitForElement,
} from "./workspaceFixtures";

describe("Shell contribution workspace", () => {
  setupWorkspaceFixtures();

  test("shows shared progress while restoring durable workspaces", async () => {
    const catalog = deferred<AgentSessionCatalog>();
    sessionWorkspace.listAgentSessions = vi.fn(() => catalog.promise);

    const { host } = renderWorkspace(agenticHost());
    const loading = await waitForElement<HTMLElement>(
      host,
      ".workspace-empty .ui-loading-indicator",
    );

    expect(document.body.querySelector(".workspace-empty")?.getAttribute("aria-busy")).toBe(
      "true",
    );
    expect(loading.getAttribute("role")).toBe("status");
    expect(loading.classList.contains("ui-loading-indicator--circular")).toBe(
      true,
    );
    expect(loading.textContent).toContain("Restoring workspaces…");

    catalog.resolve({ sessions: [spatialAgentSession().summary] });
    await waitFor(() => document.body.querySelectorAll(".agentic-workspace").length === 1);
    expect(document.body.querySelector(".workspace-empty")).toBeNull();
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
          interactive={true}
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

    const pane = document.body.querySelector(".workspace-pane");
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
        async () => ({ schemaVersion: 1, viewTypes: [
          view,
          { ...view, bridgeVersion: 3, placement: "contextual",
            viewTypeId: "example.records.contextual.v1", title: "Contextual record view",
            subjectAccess: [{ kind: "domain_record", recordTypeId: "example.record.v1",
              declarationDigest: view.recordAccess[0]!.declarationDigest }] },
          { ...view, bridgeVersion: 2, placement: "system.module",
            viewTypeId: "example.records.settings.v1", title: "Record settings" },
        ] }),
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

    await waitFor(() => document.body.querySelectorAll(".agentic-workspace").length === 1);
    expect(pluginViews.listPluginViewTypes).not.toHaveBeenCalled();
    expect(pluginViews.readPluginViewAsset).not.toHaveBeenCalled();
    const picker = viewMenuTrigger(host);
    expect(picker).not.toBeNull();
    expect(picker?.getAttribute("aria-expanded")).toBe("false");
    const viewChoices = openViewMenu(host);
    await waitFor(() => pluginViews.listPluginViewTypes.mock.calls.length === 1);
    await waitFor(() =>
      Array.from(viewChoices.querySelectorAll<HTMLElement>('[role="menuitem"]'))
        .some((button) => button.querySelector("strong")?.textContent === view.title),
    );
    const exactChoice = Array.from(
      viewChoices.querySelectorAll<HTMLElement>('[role="menuitem"]'),
    ).find((button) => button.querySelector("strong")?.textContent === view.title);
    expect(exactChoice).not.toBeUndefined();
    expect(viewChoices.textContent).not.toContain("Contextual record view");
    expect(viewChoices.textContent).not.toContain("Record settings");
    chooseViewType(host, view.title);

    const consent = await waitForElement<HTMLElement>(host, ".plugin-view-consent");
    expect(consent.textContent).toContain(view.declaringPluginId);
    expect(consent.textContent).toContain(view.manifestDigest);
    expect(consent.textContent).toContain(view.runtimeArtifactRevision);
    expect(consent.textContent).toContain(view.assets[0]?.contentDigest);
    expect(consent.textContent).toContain(view.recordAccess[0]?.recordTypeId);
    expect(pluginViews.readPluginViewAsset).not.toHaveBeenCalled();
    expect(document.body.querySelectorAll("[role='tab']")).toHaveLength(2);
    expect(document.body.querySelector(".workspace-plugin-pane")?.hasAttribute("hidden")).toBe(
      false,
    );
    expect(
      document.body
        .querySelector(".agentic-workspace")
        ?.closest(".workspace-pane")
        ?.hasAttribute("hidden"),
    ).toBe(true);

    const options = document.body.querySelector<HTMLButtonElement>(
      'button[aria-label^="View options for "]',
    );
    expect(options).not.toBeNull();
    options?.dispatchEvent(new KeyboardEvent("keydown", { key: "ArrowDown", bubbles: true, cancelable: true }));
    const panel = document.getElementById(options?.getAttribute("aria-controls") ?? "");
    const close = Array.from(
      panel?.querySelectorAll<HTMLElement>('[role="menuitem"]') ?? [],
    ).find((button) => button.textContent?.trim() === "Close view");
    expect(close).not.toBeUndefined();
    activateMenuItem(close);
    await waitFor(() => document.body.querySelectorAll("[role='tab']").length === 1);
    expect(sessionWorkspace.archiveAgentSession).not.toHaveBeenCalled();
    expect(pluginViews.readPluginViewAsset).not.toHaveBeenCalled();
  });

  test("an app command opens and focuses its own modeless chat without remounting either pane", async () => {
    const view = {
      ...installedViewDescriptor(), bridgeVersion: 6 as const, placement: "workspace" as const,
      recordAccess: [], agentAccess: { describe: "board.inspect.v1", propose: "board.preview.v1" },
    };
    const pluginViews = {
      listPluginViewTypes: vi.fn(async () => ({ schemaVersion: 1 as const, viewTypes: [view] })),
      readPluginViewAsset: vi.fn<PluginViewOperations["readPluginViewAsset"]>(),
    };
    const doc = new LiveAppDocument(view, "Board", 1, "window", "nonce", {} as MessagePort, vi.fn());
    const dedicated = numberedAgentSession(7);
    const chat = { sessionId: dedicated.summary.sessionId, title: "Example records · Board" };
    const openWorkspaceConversation = vi.fn(async () => chat);
    const mount = vi.spyOn(SandboxedPluginViewController.prototype, "mount").mockResolvedValue();
    const host = document.createElement("div");
    document.body.append(host);
    const dispose = render(() => <ShellCompositionWorkspace
      agenticHost={{ ...agenticHost(), openWorkspaceConversation }} domainRecords={emptyDomainRecordOperations()} pluginViews={pluginViews}
    />, host);
    try {
      const conversation = await waitForElement<HTMLElement>(host, ".agentic-workspace");
      const menu = openViewMenu(host);
      await waitFor(() => Array.from(menu.querySelectorAll('[role="menuitem"] strong'))
        .some(choice => choice.textContent === view.title));
      chooseViewType(host, view.title);
      queryButton(host, "Authorize exact release and open")!.click();
      await waitFor(() => mount.mock.instances.length === 1 && !host.querySelector(".workspace-plugin-pane__loading"));
      const controller = mount.mock.instances[0] as unknown as SandboxedPluginViewController;
      controller.options.onAgentDocument?.(doc);
      expect(queryButton(host, "Open conversation")).toBeUndefined();
      controller.options.onAgentConversation?.(doc);
      const panes = () => host.querySelectorAll(".workspace-pane:not([hidden])").length;
      await waitFor(() => panes() === 2);
      const dialog = host.querySelector<HTMLElement>('[role="dialog"][aria-modal="false"]')!;
      expect(dialog.querySelector("h2")?.textContent).toBe(chat.title);
      expect(host.ownerDocument.activeElement).toBe(dialog.querySelector("h2"));
      expect(conversation.closest(".workspace-pane")?.hasAttribute("hidden")).toBe(true);
      const target = dialog.querySelector(".workspace-pane__mount");
      const result = document.createElement("iframe");
      target!.append(result);
      const navigation = result.contentWindow;
      controller.options.onAgentConversation?.(doc);
      await Promise.resolve();
      expect(openWorkspaceConversation).toHaveBeenCalledTimes(1);
      expect(dialog.querySelectorAll("[data-edge]")).toHaveLength(8);
      expect(sessionWorkspace.createAgentSession).not.toHaveBeenCalled();
      dialog.querySelector<HTMLButtonElement>('button[aria-label="Close conversation"]')!.click();
      expect(panes()).toBe(1);
      controller.options.onAgentConversation?.(doc);
      await waitFor(() => panes() === 2);
      expect(host.querySelector('[role="dialog"]')).toBe(dialog);
      expect(dialog.querySelector(".workspace-pane__mount")).toBe(target);
      expect(result.contentWindow).toBe(navigation);
      expect(mount).toHaveBeenCalledOnce();
    } finally { dispose(); host.remove(); mount.mockRestore(); }
  });

  test("restores tab summaries without mounting unvisited sessions and retains visited drafts", async () => {
    const sessions = Array.from({ length: 66 }, (_, index) => numberedAgentSession(index + 1));
    sessionWorkspace.listAgentSessions = vi.fn(async () => ({ sessions: sessions.map(session => session.summary) }));
    bindAgenticView.mockImplementation(() => agenticViewOperationsForSessions(sessions));
    const selected = sessions[32]!;
    window.history.replaceState({}, "", `/?session=${selected.summary.sessionId}`);
    const { host } = renderWorkspace(agenticHost());

    await vi.waitFor(() => expect(host.querySelectorAll(".agentic-workspace").length).toBeGreaterThan(0), { timeout: 10_000 });
    expect(host.querySelectorAll("[role='tab']")).toHaveLength(66);
    expect(host.querySelectorAll(".agentic-workspace")).toHaveLength(1);
    expect(bindAgenticView).toHaveBeenCalledTimes(1);
    const originalTab = host.querySelector<HTMLButtonElement>("[role='tab'][aria-selected='true']")!;
    expect(originalTab.textContent).toContain(selected.summary.title);
    const draft = await waitForElement<HTMLTextAreaElement>(host, "[role='tabpanel']:not([hidden]) textarea");
    draft.value = "Keep this unfinished draft";
    draft.dispatchEvent(new Event("input", { bubbles: true }));

    const nextTab = Array.from(host.querySelectorAll<HTMLButtonElement>("[role='tab']"))
      .find(tab => tab.textContent?.includes(sessions[65]!.summary.title))!;
    nextTab.dispatchEvent(new KeyboardEvent("keydown", { key: "Enter", bubbles: true }));
    await waitFor(() => host.querySelectorAll(".agentic-workspace").length === 2);
    expect(bindAgenticView).toHaveBeenCalledTimes(2);
    originalTab.dispatchEvent(new KeyboardEvent("keydown", { key: "Enter", bubbles: true }));
    await waitFor(() => originalTab.getAttribute("aria-selected") === "true");
    expect(host.querySelector("[role='tabpanel']:not([hidden]) textarea")).toBe(draft);
    expect(draft.value).toBe("Keep this unfinished draft");
    expect(bindAgenticView).toHaveBeenCalledTimes(2);
  });

  test("restores from the catalog watermark before starting its revision wait", async () => {
    sessionWorkspace.listAgentSessions = vi.fn(async () => ({
      sessions: [spatialAgentSession().summary], corpusRevision: 17,
    }));
    const waiting = deferred<{ revision: number; changed: boolean }>();
    sessionWorkspace.waitForAgentSessionCorpusRevision = vi.fn(() => waiting.promise);
    const { host } = renderWorkspace(agenticHost());
    await waitFor(() => host.querySelectorAll(".agentic-workspace").length === 1);
    await waitFor(() => vi.mocked(sessionWorkspace.waitForAgentSessionCorpusRevision).mock.calls.length > 0);
    expect(sessionWorkspace.listAgentSessions).toHaveBeenCalledTimes(1);
    expect(sessionWorkspace.waitForAgentSessionCorpusRevision).toHaveBeenCalledWith(
      expect.objectContaining({ afterRevision: 17, waitMilliseconds: 15_000 }),
    );
    waiting.resolve({ revision: 17, changed: false });
  });

  test("mounts lazy independent Agentic views with keyboard tabs and close handoff", async () => {
    const { host } = renderWorkspace(agenticHost());

    await waitFor(() => document.body.querySelectorAll(".agentic-workspace").length === 1);
    expect(document.body.textContent).toContain("Module: loaded");
    expect(document.body.textContent).toContain("Spatial: unloaded");
    expect(document.body.querySelectorAll(".spatial-enhancement")).toHaveLength(0);

    queryButton(document.body, "Enable spatial")?.click();
    await waitFor(() => document.body.querySelectorAll(".spatial-enhancement").length === 1);
    expect(document.body.textContent).toContain("Spatial: loaded");
    await waitFor(() =>
      document.body.querySelector(".spatial-status[data-renderer-state]")
        ?.getAttribute("data-renderer-state") === "reader-only",
    );
    expect(viewMenuTrigger(host)?.getAttribute("aria-expanded")).toBe("false");
    chooseViewType(host, "Conversation");

    await waitFor(() => document.body.querySelectorAll(".agentic-workspace").length === 2);
    await waitFor(() => document.body.querySelectorAll(".spatial-enhancement").length === 2);
    expect(bindAgenticView).toHaveBeenCalledTimes(2);
    const attributions = bindAgenticView.mock.calls.map(([value]) => value);
    expect(new Set(attributions.map((value) => value.viewId)).size).toBe(2);
    expect(attributions.every((value) => value.moduleId.endsWith(".agentic"))).toBe(
      true,
    );

    const tabs = Array.from(
      document.body.querySelectorAll<HTMLButtonElement>("[role='tab']"),
    );
    expect(tabs).toHaveLength(2);
    expect(tabs[1]?.getAttribute("aria-selected")).toBe("true");
    tabs[1]?.focus();
    tabs[1]?.dispatchEvent(
      new KeyboardEvent("keydown", { key: "ArrowLeft", bubbles: true }),
    );
    await Promise.resolve();
    expect(tabs[0]?.getAttribute("aria-selected")).toBe("true");

    const firstSessionMenu = openSessionOptions(host);
    const info = Array.from(firstSessionMenu.panel.querySelectorAll<HTMLElement>('[role="menuitem"]'))
      .find(item => item.textContent === "Info");
    info?.dispatchEvent(new KeyboardEvent("keydown", { key: "ArrowRight", bubbles: true, cancelable: true }));
    expect(document.querySelector(".workspace-tab-info")?.textContent).toContain("1 durable turn");
    document.querySelector(".workspace-tab-info")?.dispatchEvent(
      new KeyboardEvent("keydown", { key: "Escape", bubbles: true, cancelable: true }),
    );
    await waitFor(() => !document.body.contains(firstSessionMenu.panel));
    const closeMenu = openSessionOptions(host);
    const closeButtons = Array.from(
      closeMenu.panel.querySelectorAll<HTMLElement>('[role="menuitem"]'),
    ).filter(
      (button) => button.textContent?.trim() === "Close",
    );
    expect(closeButtons[0]?.getAttribute("aria-label")).toContain(
      "without archiving",
    );
    closeButtons[0]?.focus();
    expect(document.activeElement).toBe(closeButtons[0]);
    activateMenuItem(closeButtons[0]);
    await waitFor(() => document.body.querySelectorAll("[role='tab']").length === 1);
    expect(sessionWorkspace.archiveAgentSession).not.toHaveBeenCalled();
    expect(sessionWorkspace.restoreAgentSession).not.toHaveBeenCalled();
    expect(window.confirm).not.toHaveBeenCalled();
    expect(document.body.querySelectorAll(".agentic-workspace")).toHaveLength(1);
    expect(document.body.querySelectorAll("[role='tab']")).toHaveLength(1);
    expect(document.body.querySelector("[role='tab']")?.getAttribute("aria-selected")).toBe(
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
    expect(document.activeElement).toBe(document.body.querySelector("[role='tab']"));
    const closedToast = document.body.querySelector(".workspace-toast");
    expect(closedToast?.getAttribute("role")).toBe("status");
    const dismissToast = document.body.querySelector<HTMLButtonElement>(
      ".workspace-toast__close[aria-label='Dismiss notification']",
    );
    expect(dismissToast).not.toBeNull();
    dismissToast?.click();
    expect(document.body.querySelector(".workspace-toast")).toBeNull();

    queryButton(document.body, "Disable spatial")?.click();
    await waitFor(() => document.body.querySelectorAll(".spatial-enhancement").length === 0);
    expect(document.body.querySelectorAll(".agentic-workspace")).toHaveLength(1);
    expect(document.body.textContent).toContain("Spatial: unloaded");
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

    const { host: _host } = renderWorkspace(agenticHost());

    await waitFor(() => document.body.querySelectorAll("[role='tab']").length === 2);
    const tabs = Array.from(
      document.body.querySelectorAll<HTMLButtonElement>("[role='tab']"),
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

  test("closes feature views in safe mode and creates a fresh view on exit", async () => {
    const { host: _host } = renderWorkspace(agenticHost());
    await waitFor(() => document.body.querySelectorAll(".agentic-workspace").length === 1);
    queryButton(document.body, "Enable spatial")?.click();
    await waitFor(() => document.body.querySelectorAll(".spatial-enhancement").length === 1);

    queryButton(document.body, "Enter safe mode")?.click();
    await waitFor(() =>
      document.body
        .querySelector(".workspace-toast")
        ?.textContent?.includes("Safe mode is active"),
    );
    expect(document.body.querySelectorAll(".agentic-workspace")).toHaveLength(0);
    expect(document.body.querySelectorAll(".spatial-enhancement")).toHaveLength(0);
    expect(document.body.textContent).toContain("Feature modules paused");

    queryButton(document.body, "Leave safe mode")?.click();
    await waitFor(() => document.body.querySelectorAll(".agentic-workspace").length === 1);
    expect(bindAgenticView).toHaveBeenCalledTimes(2);
    expect(document.body.textContent).toContain("Module: loaded");
    expect(document.body.textContent).toContain("Spatial: unloaded");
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

    await waitFor(() => document.body.querySelectorAll(".agentic-workspace").length === 1);
    await waitFor(() => states.at(-1)?.activeSessionId !== undefined);
    expect(states.at(-1)?.activeSessionId).toBe(
      spatialAgentSession().summary.sessionId,
    );
    expect(queryButton(document.body, "Enable spatial")).toBeUndefined();
    expect(queryButton(document.body, "Enter safe mode")).toBeUndefined();

    setRequest({ id: 1, command: "open-archive" });
    await waitFor(() =>
      document.body.querySelector<HTMLDivElement>(".workspace-archive-dialog")?.hasAttribute("data-expanded") ?? false,
    );
    expect(states.at(-1)).toMatchObject({
      archiveDialogOpen: true,
      archivedSessionCount: 0,
    });
    document.body
      .querySelector<HTMLButtonElement>(
        "button[aria-label='Close archived conversations']",
      )
      ?.click();

    setRequest({ id: 2, command: "toggle-spatial" });
    await waitFor(() => document.body.querySelectorAll(".spatial-enhancement").length === 1);
    expect(states.at(-1)).toMatchObject({ spatialEnabled: true, safeMode: false });

    setRequest({ id: 3, command: "toggle-safe-mode" });
    await waitFor(() => document.body.textContent?.includes("Feature modules paused"));
    expect(states.at(-1)).toMatchObject({ spatialEnabled: false, safeMode: true });
  });

  test("keeps the DOM reader available when 3D acceleration is unavailable", async () => {
    const { host: _host } = renderWorkspace(agenticHost());
    await waitFor(() => document.body.querySelectorAll(".agentic-workspace").length === 1);
    queryButton(document.body, "Enable spatial")?.click();
    await waitFor(() => document.body.querySelectorAll(".spatial-card").length === 2);
    expect(
      Array.from(document.body.querySelectorAll<HTMLButtonElement>(".spatial-card")).every(
        (card) => card.hidden,
      ),
    ).toBe(true);

    const reader = document.body.querySelector<HTMLElement>(".agentic-reader");
    const composer = document.body.querySelector<HTMLElement>(".agentic-composer");
    const unavailable = queryButton(document.body, "Spatial unavailable");
    expect(unavailable?.disabled).toBe(true);
    expect(unavailable?.getAttribute("aria-label")).toBe(
      "Semantic 3D spatial perspective",
    );
    expect(unavailable?.getAttribute("data-ui-tooltip")).toBe(
      "Spatial unavailable",
    );
    expect(unavailable?.getAttribute("aria-pressed")).toBe("false");
    unavailable?.click();
    expect(reader?.hidden).toBe(false);
    expect(reader?.inert).not.toBe(true);
    expect(composer?.hidden).toBe(false);
    expect(composer?.inert).not.toBe(true);
    expect(
      Array.from(document.body.querySelectorAll<HTMLButtonElement>(".spatial-card")).every(
        (card) => card.hidden,
      ),
    ).toBe(true);
    queryButton(document.body, "Disable spatial")?.click();
    await waitFor(() => document.body.querySelectorAll(".spatial-enhancement").length === 0);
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

    await waitFor(() => document.body.querySelectorAll("[role='tab']").length === 2);
    await waitFor(() =>
      getApproval.mock.calls.some(
        ([request]) => request.sessionId === runningSession.summary.sessionId,
      ),
    );
    const tabs = Array.from(
      document.body.querySelectorAll<HTMLButtonElement>("[role='tab']"),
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
    const tabList = document.body.querySelector<HTMLElement>(".workspace-tab-list");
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
    const { host: _host } = renderWorkspace(agenticHost());
    await waitFor(() => document.body.querySelectorAll(".agentic-workspace").length === 1);

    for (let cycle = 0; cycle < 5; cycle += 1) {
      queryButton(document.body, "Enable spatial")?.click();
      await waitFor(() => document.body.querySelectorAll(".spatial-enhancement").length === 1);
      const unavailable = queryButton(document.body, "Spatial unavailable");
      expect(unavailable?.disabled).toBe(true);
      unavailable?.click();
      expect(document.body.querySelector<HTMLElement>(".agentic-reader")?.hidden).toBe(
        false,
      );
      queryButton(document.body, "Disable spatial")?.click();
      await waitFor(() => document.body.querySelectorAll(".spatial-enhancement").length === 0);
      expect(document.body.querySelectorAll(".agentic-workspace")).toHaveLength(1);
      expect(document.body.querySelector<HTMLElement>(".agentic-reader")?.hidden).toBe(false);
    }

    expect(bindAgenticView).toHaveBeenCalledTimes(1);
    expect(document.body.querySelectorAll(".spatial-card")).toHaveLength(0);
  });
});
