import {
  describe,
  expect,
  test,
  vi,
} from "vitest";
import type { AgentSessionSummary, AgentSessionView, AgenticViewOperations } from "../../../contracts/agents/agentic";
import type { PluginViewOperations } from "../../../contracts/plugins/pluginViews";
import {
  AGENT_PROVIDER,
  MODEL_PROVIDER,
  agenticHost,
  agenticViewOperationsForSessions,
  bindAgenticView,
  deferred,
  emptyDomainRecordOperations,
  flushMicrotasks,
  installedViewDescriptor,
  openSessionOptions,
  activateMenuItem,
  renderWorkspace,
  secondaryAgentSession,
  sessionWorkspace,
  setupWorkspaceFixtures,
  spatialAgentSession,
  openViewMenu,
  chooseViewType,
  waitFor,
  waitForElement,
} from "./workspaceFixtures";

describe("Shell contribution workspace", () => {
  setupWorkspaceFixtures();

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
    const viewChoices = openViewMenu(host);
    await waitFor(() => pluginViews.listPluginViewTypes.mock.calls.length > 0);
    await waitFor(() =>
      Array.from(viewChoices.querySelectorAll<HTMLElement>('[role="menuitem"]'))
        .some((button) =>
          button.querySelector("strong")?.textContent === installedView.title
        ),
    );
    const installedChoice = Array.from(
      viewChoices.querySelectorAll<HTMLElement>('[role="menuitem"]'),
    ).find((button) =>
      button.querySelector("strong")?.textContent === installedView.title
    );
    if (installedChoice === undefined) {
      throw new Error("Installed view choice was not rendered.");
    }
    chooseViewType(host, installedView.title);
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
        HTMLElement
      >('[role="menuitem"]'),
    ).find((button) => button.textContent?.trim() === "Close");
    if (close === undefined) {
      throw new Error("Target view close action is missing.");
    }
    activateMenuItem(close);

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
});
