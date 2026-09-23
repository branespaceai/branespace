import { createWorkspaceFixture } from "../interactionFixtures/workspace.test.fixture";
import { describe, test, vi, expect } from "vitest";
import { deferred, waitForElement, waitFor, waitForAbort, queryButton } from "../interactionFixtures/browser.test.fixture";
import type { AgentSessionView, AgenticViewOperations, AgentSessionSummary, AgentSessionTurn, AgenticHostOperations } from "../../../contracts/agents/agentic";
import { emptySession, SESSION_ID, completedSessionTurn, completedSubmission, sessionWithTurn } from "../interactionFixtures/sessions.test.fixture";
import type { AgenticModuleBindings } from "../workspace/module";
import { defaultCatalog, defaultSequentialCatalog } from "../interactionFixtures/profiles.test.fixture";
import { testSessionOperations, testHostOperations, moduleContext, viewContext } from "../interactionFixtures/workspace.test.fixture";
import { createAgenticModule } from "../workspace/module";
import { AGENTIC_WORKSPACE_CONTRIBUTION_ID } from "../workspace/descriptor";
import { SequentialPresetCompatibilityError } from "../../../bridge/onboarding/onboardingClient";
describe("Agentic workspace interaction boundary", () => {
  const { disposers, renderAgentic } = createWorkspaceFixture();


  test("does not let an older conversation query hide a newer conversation loader", async () => {
    const olderQuery = deferred<AgentSessionView>();
    const currentQuery = deferred<AgentSessionView>();
    const getAgentSession = vi
      .fn<NonNullable<AgenticViewOperations["getAgentSession"]>>()
      .mockImplementationOnce(() => olderQuery.promise)
      .mockImplementationOnce(() => currentQuery.promise);
    const { host, controller } = await renderAgentic({ getAgentSession });
    const sessionLoading = await waitForElement<HTMLElement>(
      host,
      ".agentic-session-loading",
    );
    expect(sessionLoading.hidden).toBe(false);

    await controller.deactivate?.();
    await controller.activate?.();
    await waitFor(() => getAgentSession.mock.calls.length === 2);
    olderQuery.resolve(emptySession());
    await new Promise((resolve) => window.setTimeout(resolve, 0));
    expect(sessionLoading.hidden).toBe(false);

    currentQuery.resolve(emptySession());
    await waitFor(() => sessionLoading.hidden === true);
  });

  test("refreshes an idle view only when its catalog-fenced session revision advances", async () => {
    const initial = emptySession();
    const advanced = {
      ...initial,
      summary: {
        ...initial.summary,
        title: "Advanced durable session",
        revision: initial.summary.revision + 1,
      },
    };
    let current = initial;
    let observeSummary:
      | ((summary: AgentSessionSummary | undefined) => void)
      | undefined;
    const getAgentSession = vi.fn(async () => current);
    const subscribeAgentSessionSummary = vi.fn<
      NonNullable<AgenticModuleBindings["subscribeAgentSessionSummary"]>
    >((_sessionId, listener) => {
      observeSummary = listener;
      return { dispose: () => (observeSummary = undefined) };
    });
    await renderAgentic({
      getAgentSession,
      subscribeAgentSessionSummary,
    });

    await waitFor(() => getAgentSession.mock.calls.length === 1);
    expect(subscribeAgentSessionSummary).toHaveBeenCalledWith(
      SESSION_ID,
      expect.any(Function),
    );

    observeSummary?.(initial.summary);
    observeSummary?.({
      ...initial.summary,
      sessionId: "4bbbbbbb-0000-4000-8000-000000000004",
      revision: initial.summary.revision + 10,
    });
    await Promise.resolve();
    expect(getAgentSession).toHaveBeenCalledTimes(1);

    current = advanced;
    observeSummary?.(advanced.summary);
    await waitFor(() => getAgentSession.mock.calls.length === 2);
    await new Promise((resolve) => window.setTimeout(resolve, 0));

    observeSummary?.(advanced.summary);
    await Promise.resolve();
    expect(getAgentSession).toHaveBeenCalledTimes(2);
  });

  test("requests exact durable turn cancellation and preserves its pending outcome", async () => {
    const completed = completedSessionTurn(
      ["Stop only this exact turn."],
      completedSubmission(),
    );
    const running: AgentSessionTurn = {
      ...completed,
      state: "running",
      revision: 2,
      outputMessageId: null,
      outputTextBlocks: [],
      reasonCode: "dispatch_started",
      reason: "Core started durable turn execution.",
      terminalAt: null,
    };
    const cancellationRequested: AgentSessionTurn = {
      ...running,
      state: "cancellation_requested",
      revision: 3,
      reasonCode: "cancellation_requested",
      reason: "Cancellation was requested; the provider outcome is pending.",
    };
    const cancelAgentSessionTurn = vi.fn<
      NonNullable<AgenticViewOperations["cancelAgentSessionTurn"]>
    >(async () => ({ turn: cancellationRequested, duplicate: false }));
    const streamAgentSession = vi.fn<
      NonNullable<AgenticViewOperations["streamAgentSession"]>
    >(async ({ signal }) => waitForAbort(signal));
    const { host } = await renderAgentic({
      durableSession: sessionWithTurn(emptySession(), running),
      streamAgentSession,
      cancelAgentSessionTurn,
    });

    await waitFor(() => queryButton(host, "Stop") !== undefined);
    queryButton(host, "Stop")?.click();

    await waitFor(() => cancelAgentSessionTurn.mock.calls.length === 1);
    expect(cancelAgentSessionTurn).toHaveBeenCalledWith({
      sessionId: SESSION_ID,
      turnId: running.turnId,
      signal: expect.any(AbortSignal),
    });
    await waitFor(() => host.textContent?.includes("Stopping when safe…"));
    expect(queryButton(host, "Stopping when safe…")?.disabled).toBe(true);
  });

  test("does not duplicate the initial Core session read during the mount activation handshake", async () => {
    const getAgentSession = vi.fn(async () => emptySession());
    const { controller } = await renderAgentic({ getAgentSession });

    await waitFor(() => getAgentSession.mock.calls.length === 1);
    await controller.activate?.();
    await Promise.resolve();
    expect(getAgentSession).toHaveBeenCalledTimes(1);

    await controller.deactivate?.();
    await controller.activate?.();
    await waitFor(() => getAgentSession.mock.calls.length === 2);
    expect(getAgentSession).toHaveBeenCalledTimes(2);
  });

  test("does not cold-load profiles for a restored background view before activation", async () => {
    const listModelOnlyCompositionPresets = vi.fn(async () => defaultCatalog());
    const listSequentialCompositionPresets = vi.fn(async () =>
      defaultSequentialCatalog(),
    );
    const operations = testSessionOperations(emptySession(), {
      listModelOnlyCompositionPresets,
      listSequentialCompositionPresets,
    });
    const viewId = "2aaaaaaa-0000-0000-8000-000000000002";
    const commands = testHostOperations(
      [emptySession().summary],
      new Map([[viewId, operations]]),
    );
    const runtime = await createAgenticModule({
      runtime: { listProviders: vi.fn() },
      commands,
    }).activate(moduleContext());
    disposers.push(runtime);
    const context = viewContext(
      { schemaVersion: 1, sessionId: SESSION_ID },
      viewId,
    );
    const controller = await runtime.createView(
      AGENTIC_WORKSPACE_CONTRIBUTION_ID,
      context,
    );
    disposers.push(controller);
    const host = document.createElement("div");
    document.body.append(host);
    const mounted = await controller.mount(host, context);
    if (mounted !== undefined) disposers.push(mounted);

    await Promise.resolve();
    expect(listModelOnlyCompositionPresets).not.toHaveBeenCalled();
    expect(listSequentialCompositionPresets).not.toHaveBeenCalled();

    await controller.activate?.();
    await waitFor(() => listModelOnlyCompositionPresets.mock.calls.length === 1);
    expect(listSequentialCompositionPresets).toHaveBeenCalledTimes(1);
  });

  test("explains how to recover when Core returns a newer run-profile format", async () => {
    const { host } = await renderAgentic({
      awaitReady: false,
      listSequentialCompositionPresets: vi.fn(async () => {
        throw new SequentialPresetCompatibilityError();
      }),
    });

    await waitFor(() =>
      host.textContent?.includes(
        "This browser does not support the current run-profile format",
      ),
    );
    expect(host.textContent).toContain("Refresh the page");
    expect(host.textContent).toContain("update Branespace");
    expect(host.querySelector(".agentic-profile-load-notice .ui-alert--warning")).not.toBeNull();
    expect(queryButton(host, "Send")?.disabled).toBe(true);
  });

  test("rejects an Agentic browser view that is not bound to one exact Core session", async () => {
    const commands: AgenticHostOperations = {
      sessionWorkspace: {
        waitForAgentSessionCorpusRevision: vi.fn(),
        listAgentSessions: vi.fn(),
        createAgentSession: vi.fn(),
        renameAgentSession: vi.fn(),
        archiveAgentSession: vi.fn(),
        restoreAgentSession: vi.fn(),
        deleteAgentSessionPermanently: vi.fn(),
      },
      bindAgenticView: vi.fn(() => ({} as AgenticViewOperations)),
    };
    const module = createAgenticModule({
      runtime: { listProviders: vi.fn() },
      commands,
    });
    const runtime = await module.activate(moduleContext());
    disposers.push(runtime);

    expect(() =>
      runtime.createView(
        AGENTIC_WORKSPACE_CONTRIBUTION_ID,
        viewContext({ schemaVersion: 1 }),
      ),
    ).toThrow("session binding is invalid");
    expect(commands.bindAgenticView).not.toHaveBeenCalled();
  });
});
