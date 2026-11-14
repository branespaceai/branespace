import { createWorkspaceFixture } from "../../interactionFixtures/workspace.test.fixture";
import { describe, test, expect, vi } from "vitest";
import { completedSessionTurn, completedSubmission, sessionWithTurn, emptySession, SESSION_ID, completedTurnForSession } from "../../interactionFixtures/sessions.test.fixture";
import type { AgentSessionTurn, AgenticViewOperations, AgentSessionView } from "../../../../contracts/agents/agentic";
import { waitForAbort, waitFor, waitForElement } from "../../interactionFixtures/browser.test.fixture";
import type { SpatialSemanticNavigationTarget } from "../../../../contracts/relevance/spatial";
import type { AgenticModuleBindings } from "../../workspace/module";
import { defaultCatalog } from "../../interactionFixtures/profiles.test.fixture";
import { neighborhoodFixture } from "../projection/testFixtures";
describe("Agentic workspace interaction boundary", () => {
  const { renderAgentic, disposeRenderedAgenticViews } = createWorkspaceFixture();


  test("publishes spatial metadata only for durable message content", async () => {
    const completed = completedSessionTurn(
      ["A durable user message."],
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
    const pending = await renderAgentic({
      durableSession: sessionWithTurn(emptySession(), running),
    });

    expect(
      pending.host.querySelector<HTMLElement>(
        ".agentic-session-message--user",
      )?.dataset.spatialId,
    ).toBe(running.submittedMessageId);
    expect(
      pending.host.querySelector<HTMLElement>(
        ".agentic-session-message--assistant",
      )?.dataset.spatialId,
    ).toBeUndefined();

    await disposeRenderedAgenticViews();
    document.body.replaceChildren();
    const unreadable = await renderAgentic({
      durableSession: sessionWithTurn(emptySession(), {
        ...completed,
        outputTextBlocks: ["  "],
      }),
    });
    expect(
      unreadable.host.querySelector<HTMLElement>(
        ".agentic-session-message--assistant",
      )?.dataset.spatialId,
    ).toBeUndefined();

    await disposeRenderedAgenticViews();
    document.body.replaceChildren();
    const durable = await renderAgentic({
      durableSession: sessionWithTurn(emptySession(), completed),
    });
    expect(
      durable.host.querySelector<HTMLElement>(
        ".agentic-session-message--assistant",
      )?.dataset.spatialId,
    ).toBe(completed.outputMessageId);
  });

  test("does not expose a relevance query focus for an empty conversation", async () => {
    const query = vi.fn<NonNullable<AgenticViewOperations["querySpatialSemanticNeighborhood"]>>();
    const { getSpatialSurface } = await renderAgentic({
      durableSession: emptySession(),
      querySpatialSemanticNeighborhood: query,
    });
    const surface = getSpatialSurface();
    expect(surface.getSemanticFocus?.()).toBeUndefined();
    expect(surface.getSemanticNeighborhoodProblem?.()).toBeUndefined();
    expect(query).not.toHaveBeenCalled();
  });

  test("loads related items while the profile chooser is pending without repeating the query", async () => {
    const completed = completedSessionTurn(["Saved question"], completedSubmission());
    let finishProfiles!: (value: ReturnType<typeof defaultCatalog>) => void;
    const profiles = new Promise<ReturnType<typeof defaultCatalog>>(resolve => { finishProfiles = resolve; });
    const query = vi.fn<NonNullable<AgenticViewOperations["querySpatialSemanticNeighborhood"]>>(async () => ({
      ...neighborhoodFixture(), focusSessionId: SESSION_ID,
    }));
    const { host, getSpatialSurface } = await renderAgentic({
      awaitReady: false,
      durableSession: sessionWithTurn(emptySession(), completed),
      listModelOnlyCompositionPresets: () => profiles,
      querySpatialSemanticNeighborhood: query,
    });
    await waitFor(() => getSpatialSurface().getSemanticNeighborhoodFreshness() === "current");
    expect(query).toHaveBeenCalledOnce();
    expect(host.querySelector("form")?.getAttribute("aria-busy")).toBe("true");
    finishProfiles(defaultCatalog());
    await waitFor(() => host.querySelector("form")?.getAttribute("aria-busy") !== "true");
    expect(query).toHaveBeenCalledOnce();
  });

  test("advances the whole-conversation semantic fence when a new turn completes", async () => {
    const first = completedSessionTurn(
      ["A durable first topic."],
      completedSubmission(),
    );
    const secondRunning: AgentSessionTurn = {
      ...first,
      turnId: "4bbbbbbb-0000-4000-8000-000000000004",
      submittedMessageId: "5bbbbbbb-0000-4000-8000-000000000005",
      outputMessageId: null,
      submittedTextBlocks: ["A second topic is running."],
      outputTextBlocks: [],
      state: "running",
      revision: 2,
      latestEventSequence: first.latestEventSequence + 8,
      reasonCode: "dispatch_started",
      reason: "Core started durable turn execution.",
      terminalAt: null,
    };
    const secondCompleted: AgentSessionTurn = {
      ...secondRunning,
      outputMessageId: "6bbbbbbb-0000-4000-8000-000000000006",
      outputTextBlocks: ["The second topic completed."],
      state: "completed",
      revision: 3,
      latestEventSequence: first.latestEventSequence + 10,
      reasonCode: "completed",
      reason: "The bounded model call completed.",
      terminalAt: "2026-08-22T10:02:02.000Z",
    };
    const viewWithTurns = (
      turns: readonly AgentSessionTurn[],
    ): AgentSessionView => {
      const latest = turns.at(-1)!;
      const active = latest.state === "running" ? latest : undefined;
      return {
        summary: {
          ...emptySession().summary,
          title: turns[0]?.submittedTextBlocks[0] ?? "Conversation",
          updatedAt: latest.updatedAt,
          turnCount: turns.length,
          latestTurnId: latest.turnId,
          latestTurnState: latest.state,
          activeTurnId: active?.turnId ?? null,
          activeTurnState: active === undefined ? null : "running",
        },
        turns,
        hasMore: false,
        nextCursor: null,
      };
    };
    let publish: ((snapshot: AgentSessionView) => void) | undefined;
    const stream = vi.fn<
      NonNullable<AgenticViewOperations["streamAgentSession"]>
    >(async ({ onSnapshot, signal }) => {
      publish = onSnapshot;
      await waitForAbort(signal);
    });
    const { getSpatialSurface } = await renderAgentic({
      durableSession: viewWithTurns([first]),
      streamAgentSession: stream,
    });
    const surface = getSpatialSurface();
    await waitFor(() => publish !== undefined);

    expect(surface.getSemanticFocus?.()).toEqual({
      sessionId: SESSION_ID,
      sourceTitle: first.submittedTextBlocks[0],
      turnId: first.turnId,
      conversationRevision: first.latestEventSequence,
    });

    publish?.(viewWithTurns([first, secondRunning]));
    await waitFor(() => surface.getItems().some(
      (item) => item.braneId === secondRunning.submittedMessageId,
    ));
    expect(surface.getSemanticFocus?.()).toEqual({
      sessionId: SESSION_ID,
      sourceTitle: first.submittedTextBlocks[0],
      turnId: first.turnId,
      conversationRevision: first.latestEventSequence,
    });

    publish?.(viewWithTurns([first, secondCompleted]));
    await waitFor(() =>
      surface.getSemanticFocus?.()?.conversationRevision ===
        secondCompleted.latestEventSequence
    );
    expect(surface.getSemanticFocus?.()).toEqual({
      sessionId: SESSION_ID,
      sourceTitle: first.submittedTextBlocks[0],
      turnId: secondCompleted.turnId,
      conversationRevision: secondCompleted.latestEventSequence,
    });
  });

  test("materializes an exact semantic target omitted from the bounded 20-page transcript", async () => {
    const ordinaryTurn = completedTurnForSession(
      SESSION_ID,
      "4bbbbbbb-0000-4000-8000-000000000004",
      "5bbbbbbb-0000-4000-8000-000000000005",
      "6bbbbbbb-0000-4000-8000-000000000006",
    );
    const exactTurn: AgentSessionTurn = {
      ...completedTurnForSession(
        SESSION_ID,
        "4ccccccc-0000-4000-8000-000000000004",
        "5ccccccc-0000-4000-8000-000000000005",
        "6ccccccc-0000-4000-8000-000000000006",
      ),
      submittedTextBlocks: ["Find the exact bounded-away turn."],
      outputTextBlocks: ["This exact turn was outside the ordinary page window."],
      acceptedEventSequence: 2_501,
      latestEventSequence: 2_502,
    };
    const boundedSession: AgentSessionView = {
      ...sessionWithTurn(emptySession(), ordinaryTurn),
      summary: {
        ...sessionWithTurn(emptySession(), ordinaryTurn).summary,
        turnCount: 2_501,
      },
      hasMore: true,
      nextCursor: 2_000,
    };
    const getAgentSession = vi.fn<
      NonNullable<AgenticViewOperations["getAgentSession"]>
    >(async ({ afterSequence }) => ({
      summary: boundedSession.summary,
      turns: afterSequence === undefined ? [ordinaryTurn] : [],
      hasMore: true,
      nextCursor: (afterSequence ?? 0) + 100,
    }));
    const getAgentSessionTurn = vi.fn<
      NonNullable<AgenticViewOperations["getAgentSessionTurn"]>
    >(async () => exactTurn);
    let navigate:
      | ((target: SpatialSemanticNavigationTarget) => void | Promise<void>)
      | undefined;
    const subscribeSemanticNavigationTargets = vi.fn<
      NonNullable<AgenticModuleBindings["subscribeSemanticNavigationTargets"]>
    >((_viewId, listener) => {
      navigate = listener;
      return { dispose: () => (navigate = undefined) };
    });
    const { host } = await renderAgentic({
      durableSession: boundedSession,
      getAgentSession,
      getAgentSessionTurn,
      subscribeSemanticNavigationTargets,
    });

    await waitFor(() => getAgentSession.mock.calls.length === 20);
    expect(
      host.querySelector(`[data-spatial-id="${exactTurn.outputMessageId}"]`),
    ).toBeNull();
    expect(navigate).toBeDefined();

    await navigate?.({
      sessionId: SESSION_ID,
      turnId: exactTurn.turnId,
      messageBraneId: exactTurn.outputMessageId!,
    });

    const exactMessage = await waitForElement<HTMLElement>(
      host,
      `[data-spatial-id="${exactTurn.outputMessageId}"]`,
    );
    expect(exactMessage.dataset.spatialTurnId).toBe(exactTurn.turnId);
    expect(exactMessage.textContent).toContain(
      "This exact turn was outside the ordinary page window.",
    );
    expect(getAgentSessionTurn).toHaveBeenCalledWith({
      sessionId: SESSION_ID,
      turnId: exactTurn.turnId,
      signal: expect.any(AbortSignal),
    });
    expect(subscribeSemanticNavigationTargets).toHaveBeenCalledWith(
      "2aaaaaaa-0000-0000-8000-000000000002",
      expect.any(Function),
    );
  });
});
