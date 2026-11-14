import { Show, createSignal } from "solid-js";
import { render } from "solid-js/web";
import {
  describe,
  expect,
  test,
  vi,
} from "vitest";
import { FrontendModuleCatalog } from "../../../composition/catalog";
import type { FrontendContributionModule } from "../../../composition/contracts";
import { ExtensionRegistry } from "../../../composition/extensionRegistry";
import { FrontendHostRegistry, nativeDomHost } from "../../../composition/hostRegistry";
import { LocalUiCommandRegistry } from "../../../composition/localUiCommandRegistry";
import { FrontendModuleRuntimeManager } from "../../../composition/moduleRuntime";
import { PresentationRegistry } from "../../../composition/presentationRegistry";
import { FrontendViewManager } from "../../../composition/viewManager";
import type { AgenticViewOperations, AgentSessionView, AgentSessionWorkspaceOperations } from "../../../contracts/agents/agentic";
import { testSessionOperations } from "../../../modules/agentic/interactionFixtures/workspace.test.fixture";
import { authority, runControlsFixture } from "../../../modules/agentic/interactionFixtures/profiles.test.fixture";
import { CONVERSATION_TOOL_PROFILE, functionToolOperations } from "../../../../test-support/functionToolConversation";
import { ShellCompositionWorkspace, WorkspaceViewPane } from "./ShellCompositionWorkspace";
import {
  activeDisposers,
  agenticHost,
  agenticViewOperations,
  agenticViewOperationsForSessions,
  bindAgenticView,
  chooseViewType,
  flushMicrotasks,
  numberedAgentSession,
  openSessionOptions,
  activateMenuItem,
  queryButton,
  renderWorkspace,
  sessionWorkspace,
  setupWorkspaceFixtures,
  spatialAgentSession,
  viewMenuTrigger,
  waitFor,
  waitForElement,
} from "./workspaceFixtures";

describe("Shell contribution workspace", () => {
  setupWorkspaceFixtures();

  test.each(["sequential", "tools"] as const)("retains %s profile state across actual A → B → A tab switches", async (family) => {
    const sessions = [numberedAgentSession(1), numberedAgentSession(2)];
    sessionWorkspace.listAgentSessions = vi.fn(async () => ({ sessions: sessions.map(session => session.summary) }));
    const viewOperations: AgenticViewOperations[] = [];
    const tools = functionToolOperations();
    bindAgenticView.mockImplementation(() => {
      const operations = testSessionOperations(sessions[0]!, {
        getAgentSession: vi.fn(async ({ sessionId }) => sessions.find(session => session.summary.sessionId === sessionId)!),
        ...(family === "tools" ? {
          functionTools: tools,
          listSequentialCompositionPresets: vi.fn(async () => ({ defaultPresetId: CONVERSATION_TOOL_PROFILE.presetId, presets: [] })),
        } : {}),
      });
      viewOperations.push(operations);
      return operations;
    });
    const host = document.createElement("div");
    document.body.append(host);
    const controls = runControlsFixture({ computerAllowance: 16, delegationLifetimeSeconds: 1800, responseOperators: null });
    const dispose = render(() => <ShellCompositionWorkspace agenticHost={agenticHost()} runControls={controls.source} />, host);
    activeDisposers.push(() => { dispose(); host.remove(); });
    await waitFor(() => host.querySelectorAll<HTMLButtonElement>("[role='tab']").length === 2);
    const tabs = Array.from(host.querySelectorAll<HTMLButtonElement>("[role='tab']"));
    const panes = tabs.map(tab => document.getElementById(tab.getAttribute("aria-controls")!)!);
    const activate = async (index: number) => {
      tabs[index]!.click();
      await waitFor(() => tabs[index]!.getAttribute("aria-selected") === "true" &&
        panes[index]!.querySelector<HTMLElement>(".agentic-profile-loading")?.hidden === true);
    };
    await activate(0);
    await activate(1);
    const workspaces = panes.map(pane => pane.querySelector(".agentic-workspace"));
    const triggers = panes.map(pane => pane.querySelector<HTMLButtonElement>(".agentic-profile-trigger")!);
    const selections = triggers.map(trigger => trigger.value);
    const drafts = panes.map((pane, index) => {
      const goal = pane.querySelector<HTMLTextAreaElement>("textarea")!;
      goal.value = `Unsent draft in view ${index}`;
      goal.dispatchEvent(new Event("input", { bubbles: true }));
      return goal;
    });
    const readCounts = viewOperations.map(operations => [
      vi.mocked(operations.listModelOnlyCompositionPresets).mock.calls.length,
      vi.mocked(operations.listSequentialCompositionPresets!).mock.calls.length,
      vi.mocked(operations.listProviderAccountModels).mock.calls.length,
      vi.mocked(operations.inspectModelOnlyRunAuthority).mock.calls.length,
    ]);
    expect(readCounts).toEqual(family === "sequential" ? [[1, 1, 1, 1], [1, 1, 1, 1]] : [[1, 1, 0, 0], [1, 1, 0, 0]]);
    const toolReads = tools.listFunctionToolProfiles.mock.calls.length;
    const grantReads = tools.inspectFunctionToolGrants.mock.calls.length;
    expect(toolReads).toBe(family === "tools" ? 2 : 0);
    expect(grantReads).toBe(family === "tools" ? 2 : 0);

    for (const index of [0, 1, 0]) {
      await activate(index);
      expect(panes[index]!.querySelector(".agentic-workspace")).toBe(workspaces[index]);
      expect(panes[index]!.querySelector<HTMLElement>(".agentic-profile-loading")?.hidden).toBe(true);
      expect(triggers[index]!.value).toBe(selections[index]);
      expect(drafts[index]!.value).toBe(`Unsent draft in view ${index}`);
    }

    expect(bindAgenticView).toHaveBeenCalledTimes(2);
    expect(viewOperations.map(operations => [
      vi.mocked(operations.listModelOnlyCompositionPresets).mock.calls.length,
      vi.mocked(operations.listSequentialCompositionPresets!).mock.calls.length,
      vi.mocked(operations.listProviderAccountModels).mock.calls.length,
      vi.mocked(operations.inspectModelOnlyRunAuthority).mock.calls.length,
    ])).toEqual(readCounts);
    expect(tools.listFunctionToolProfiles).toHaveBeenCalledTimes(toolReads);
    expect(tools.inspectFunctionToolGrants).toHaveBeenCalledTimes(grantReads);
    for (const operations of viewOperations) expect(operations.submitAgentSessionTurn).not.toHaveBeenCalled();
    expect(tools.submit).not.toHaveBeenCalled();
  });

  test("onboarding restores the conversation source that was unavailable on blank startup", async () => {
    sessionWorkspace.listAgentSessions = vi.fn<AgentSessionWorkspaceOperations["listAgentSessions"]>()
      .mockRejectedValueOnce(new Error("conversation source not mounted"))
      .mockResolvedValue({ sessions: [spatialAgentSession().summary] });
    const [revision, setRevision] = createSignal(0);
    const host = document.createElement("div"); document.body.append(host);
    const dispose = render(() => <ShellCompositionWorkspace agenticHost={agenticHost()}
      coreConfigurationRevision={revision()} />, host);
    activeDisposers.push(() => { dispose(); host.remove(); });
    await waitFor(() => document.body.textContent?.includes("Durable sessions could not be restored"));
    expect(host.querySelectorAll(".agentic-workspace")).toHaveLength(0);
    setRevision(1);
    await waitFor(() => host.querySelectorAll(".agentic-workspace").length === 1);
    expect(sessionWorkspace.createAgentSession).not.toHaveBeenCalled();
    const restoredReads = vi.mocked(sessionWorkspace.listAgentSessions).mock.calls.length;
    expect(restoredReads).toBeGreaterThanOrEqual(2);
    setRevision(2);
    await flushMicrotasks();
    expect(sessionWorkspace.listAgentSessions).toHaveBeenCalledTimes(restoredReads);
  });

  test("keeps the active workspace when navigating an inactive tab's menu", async () => {
    const { host } = renderWorkspace(agenticHost());
    await waitFor(() => host.querySelectorAll(".agentic-workspace").length === 1);
    chooseViewType(host, "Conversation");
    await waitFor(() => host.querySelectorAll(".agentic-workspace").length === 2);
    const tabs = Array.from(host.querySelectorAll<HTMLButtonElement>("[role='tab']"));
    const activeTab = tabs[1]!;
    const activePanel = document.getElementById(activeTab.getAttribute("aria-controls") ?? "");
    expect(activeTab.getAttribute("aria-selected")).toBe("true");
    expect(activePanel?.getAttribute("aria-labelledby")).toBe(activeTab.id);
    expect(activePanel?.hasAttribute("hidden")).toBe(false);

    const { trigger, panel } = openSessionOptions(host, 0);
    const close = panel.querySelector<HTMLElement>("[role='menuitem']")!;
    await waitFor(() => document.activeElement === close);
    close.dispatchEvent(new KeyboardEvent("keydown", {
      key: "ArrowDown", bubbles: true, cancelable: true,
    }));
    expect(document.activeElement?.textContent).toBe("Rename");
    expect(activeTab.getAttribute("aria-selected")).toBe("true");
    expect(activePanel?.hasAttribute("hidden")).toBe(false);

    document.activeElement?.dispatchEvent(new KeyboardEvent("keydown", {
      key: "Escape", bubbles: true, cancelable: true,
    }));
    await waitFor(() => !document.body.contains(panel));
    await waitFor(() => document.activeElement === trigger);
    expect(activeTab.getAttribute("aria-selected")).toBe("true");
    expect(tabs[0]?.getAttribute("aria-selected")).toBe("false");
    expect(bindAgenticView).toHaveBeenCalledTimes(2);
    expect(sessionWorkspace.archiveAgentSession).not.toHaveBeenCalled();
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
            interactive={true}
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
      openSessionOptions(host).panel.querySelectorAll<HTMLElement>('[role="menuitem"]'),
    ).find((button) => button.textContent?.trim() === "Rename");

    contentWidth = 640;
    activateMenuItem(rename);
    const renameDialog = await waitForElement<HTMLElement>(document.body, '[role="dialog"]');
    const name = renameDialog.querySelector<HTMLInputElement>("input")!;
    name.value = renamedTitle;
    name.dispatchEvent(new Event("input", { bubbles: true }));
    queryButton(renameDialog, "Save name")?.click();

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
        openSessionOptions(host).panel.querySelectorAll<HTMLElement>('[role="menuitem"]'),
      ).find((button) => button.getAttribute("aria-label")?.startsWith("Archive "));

      activateMenuItem(archive);
      await vi.waitFor(() => expect(queryButton(document.body, "Archive conversation")).toBeDefined());
      const archiveConfirm = queryButton(document.body, "Archive conversation");
      expect(archiveConfirm).toBeDefined();
      archiveConfirm?.click();
      await flushMicrotasks();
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

    await waitFor(() => viewMenuTrigger(tabsMount) !== undefined);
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
    const operations = testSessionOperations(spatialAgentSession());
    bindAgenticView.mockReturnValue(operations);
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
    await waitFor(() => host.querySelector<HTMLTextAreaElement>("textarea")?.disabled === false);
    const draft = host.querySelector<HTMLTextAreaElement>("textarea")!;
    draft.value = "Keep this unsent draft";
    draft.dispatchEvent(new Event("input", { bubbles: true }));
    const selection = host.querySelector<HTMLButtonElement>(".agentic-profile-trigger")!.value;
    expect(draft.closest<HTMLElement>(".workspace-pane__mount")?.inert).toBe(false);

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
    expect(draft.closest<HTMLElement>(".workspace-pane__mount")?.inert).toBe(true);
    expect(host.querySelector('button[aria-label="Send message"]')?.closest<HTMLElement>(".workspace-pane__mount")?.inert).toBe(true);
    expect(bindAgenticView).toHaveBeenCalledTimes(1);
    expect(operations.listSequentialCompositionPresets).toHaveBeenCalledTimes(1);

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
    await waitFor(() => vi.mocked(operations.listSequentialCompositionPresets!).mock.calls.length === 2 && !draft.disabled);
    expect(draft.value).toBe("Keep this unsent draft");
    expect(draft.closest<HTMLElement>(".workspace-pane__mount")?.inert).toBe(false);
    expect(host.querySelector<HTMLButtonElement>(".agentic-profile-trigger")!.value).toBe(selection);
    setAuthorityState("active");
    await flushMicrotasks();
    expect(operations.listSequentialCompositionPresets).toHaveBeenCalledTimes(2);
    expect(operations.submitAgentSessionTurn).not.toHaveBeenCalled();
    expect(operations.grantModelOnlyRunAuthority).not.toHaveBeenCalled();
  });

  test.each(["active", "revoked"] as const)("refreshes failed profiles on connection recovery with %s run authority", async (runAuthority) => {
    const operations = testSessionOperations(spatialAgentSession());
    for (const read of [operations.listModelOnlyCompositionPresets, operations.listSequentialCompositionPresets!]) {
      vi.mocked(read).mockRejectedValueOnce(new DOMException("Core disconnected", "AbortError"));
    }
    vi.mocked(operations.inspectModelOnlyRunAuthority).mockImplementation(async ({ selection }) =>
      authority("inspect", runAuthority, selection.modelId, selection.executionProfile));
    bindAgenticView.mockReturnValue(operations);
    const stableHost = agenticHost();
    const [authorityState, setAuthorityState] = createSignal<"active" | "locked" | "suspended">("locked");
    const host = document.createElement("div"); document.body.append(host);
    const dispose = render(() => <ShellCompositionWorkspace agenticHost={stableHost}
      authorityState={authorityState()} />, host);
    activeDisposers.push(() => { dispose(); host.remove(); });
    await waitFor(() => host.textContent?.includes("Run profiles unavailable"));
    const retainedView = host.querySelector(".agentic-workspace");
    const draft = host.querySelector<HTMLTextAreaElement>("textarea")!;
    draft.value = "Do not submit this after reconnecting";
    draft.dispatchEvent(new Event("input", { bubbles: true }));
    expect(draft.disabled).toBe(true);
    expect(draft.closest<HTMLElement>(".workspace-pane__mount")?.inert).toBe(true);

    setAuthorityState("suspended");
    await flushMicrotasks();
    expect(draft.closest<HTMLElement>(".workspace-pane__mount")?.inert).toBe(true);
    expect(operations.listSequentialCompositionPresets).toHaveBeenCalledTimes(1);
    setAuthorityState("active");
    await waitFor(() => vi.mocked(operations.inspectModelOnlyRunAuthority).mock.calls.length === 1 &&
      host.querySelector<HTMLElement>(".agentic-profile-loading")?.hidden === true);
    expect(host.textContent).not.toContain("Run profiles unavailable");
    expect(host.querySelector(".agentic-workspace")).toBe(retainedView);
    expect(draft.value).toBe("Do not submit this after reconnecting");
    expect(draft.disabled).toBe(false);
    expect(draft.closest<HTMLElement>(".workspace-pane__mount")?.inert).toBe(false);
    expect(host.querySelector<HTMLButtonElement>('button[aria-label="Send message"]')!.disabled).toBe(runAuthority !== "active");
    expect(operations.listSequentialCompositionPresets).toHaveBeenCalledTimes(2);
    expect(operations.submitAgentSessionTurn).not.toHaveBeenCalled();
    expect(operations.grantModelOnlyRunAuthority).not.toHaveBeenCalled();
    expect(operations.revokeModelOnlyRunAuthority).not.toHaveBeenCalled();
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
    let receiveSnapshot: ((snapshot: AgentSessionView) => void) | undefined;
    operations.streamAgentSession = vi.fn(({ onSnapshot, signal }) => {
      receiveSnapshot = onSnapshot;
      return new Promise<void>(resolve => signal?.addEventListener("abort", () => resolve(), { once: true }));
    });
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
      tabWrap?.lastElementChild?.classList.contains("workspace-tab-menu"),
    ).toBe(true);
    const sessionMenu = tabWrap?.querySelector<HTMLButtonElement>(".workspace-tab-menu__trigger");
    expect(sessionMenu?.getAttribute("aria-label")).toBe("Session options for Spatial durable session");
    expect(sessionMenu?.hasAttribute("aria-describedby")).toBe(false);
    expect(tabWrap?.querySelector(".ui-tooltip-anchor")).toBeNull();
    const sessionTab = tabWrap?.querySelector<HTMLButtonElement>("[role='tab']")!;
    sessionTab.focus();
    const nextControl = new KeyboardEvent("keydown", { key: "Tab", bubbles: true, cancelable: true });
    sessionTab.dispatchEvent(nextControl);
    // jsdom does not perform native Tab navigation. Kobalte must leave it alone
    // instead of focusing the last control and skipping the trailing menu.
    expect(nextControl.defaultPrevented).toBe(false);
    expect(document.activeElement).toBe(sessionTab);
    expect(tabWrap?.querySelector(".workspace-tab__icon")).toBeNull();
    expect(viewMenuTrigger(tabsMount)?.textContent?.trim()).toBe("View");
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
    await waitFor(() => receiveSnapshot !== undefined);
    const refreshed = spatialAgentSession();
    receiveSnapshot!({ ...refreshed, summary: { ...refreshed.summary, revision: refreshed.summary.revision + 1 },
      turns: refreshed.turns.map(turn => ({ ...turn, outputTextBlocks: ["Durable spatial lifecycle evidence. Refreshed from Core."] })),
    });
    await waitFor(() => field?.textContent?.includes("Refreshed from Core."));
    await waitFor(() => field?.querySelectorAll(".spatial-card").length === 2);
    expect(field?.querySelectorAll(".spatial-card--user")).toHaveLength(1);
    expect(field?.querySelectorAll(".spatial-card--assistant")).toHaveLength(1);
    // Each tile keeps exactly one facts strip and one lead after the refresh.
    expect(field?.querySelectorAll(".spatial-card__strip")).toHaveLength(2);
    expect(field?.querySelectorAll(".spatial-card__lead")).toHaveLength(2);
    expect(field?.querySelector(".spatial-card--user")).toBe(initialUserCard);
    expect(field?.querySelector(".spatial-card--assistant")).toBe(
      initialAssistantCard,
    );
    expect(field?.textContent).toContain("Preserve this turn across refreshes.");
    expect(field?.textContent).toContain("Durable spatial lifecycle evidence.");
    expect(canvas.isConnected).toBe(true);
    expect(field?.firstElementChild).toBe(canvas);
  });

  test("keeps product tabs locally scrollable after menu reveal and active-session archive", async () => {
    const resizeObservers: TestResizeObserver[] = [];
    class TestResizeObserver {
      readonly targets = new Map<Element, ResizeObserverOptions | undefined>();
      constructor(readonly callback: ResizeObserverCallback) { resizeObservers.push(this); }
      observe(target: Element, options?: ResizeObserverOptions) { this.targets.set(target, options); }
      unobserve(target: Element) { this.targets.delete(target); }
      disconnect() { this.targets.clear(); }
    }
    vi.stubGlobal("ResizeObserver", TestResizeObserver);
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
    let scrollWidth = 320;
    Object.defineProperties(tabList, {
      clientWidth: { configurable: true, value: 320 },
      scrollWidth: { configurable: true, get: () => scrollWidth },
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
    await flushMicrotasks();
    expect(tabsMount.querySelector(".workspace-tab-scroll")).toBeNull();

    // Revealing a menu changes the tab's width without resizing the scrollport.
    const tabResizeObserver = resizeObservers.find(observer => observer.targets.has(tabList));
    expect(tabResizeObserver?.targets.get(tabList.querySelector("[role='tab']")!)?.box).toBe("border-box");
    scrollWidth = 1_200;
    tabResizeObserver?.callback([], tabResizeObserver);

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
    tabs[0]?.focus();
    tabs[0]?.click();
    await Promise.resolve();
    scrollBy.mockClear();
    tabs[0]?.dispatchEvent(
      new KeyboardEvent("keydown", { key: "End", bubbles: true }),
    );
    await Promise.resolve();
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
    await waitFor(() => !document.body.contains(panel));
    expect(trigger.getAttribute("aria-expanded")).toBe("false");
    await waitFor(() => document.activeElement === trigger);

    const fallbackTab = tabs.at(-2);
    if (fallbackTab === undefined) {
      throw new Error("Missing fallback workspace tab.");
    }
    fallbackTab.getBoundingClientRect = () =>
      ({ left: 800, right: 1_020 }) as DOMRect;
    scrollBy.mockClear();
    const archivePanel = openSessionOptions(tabsMount, 7).panel;
    const archive = Array.from(
      archivePanel.querySelectorAll<HTMLElement>('[role="menuitem"]'),
    ).find((button) => button.getAttribute("aria-label")?.startsWith("Archive "));
    activateMenuItem(archive);
    const confirmation = await waitForElement<HTMLElement>(document.body, '.workspace-session-action-dialog[role="alertdialog"]');
    queryButton(confirmation, "Archive conversation")?.click();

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
});
