import { SpatialCandidateCorpusMonitor } from "../../../../host/workspace/runtime/spatialCandidateCorpus";
import { createWorkspaceFixture } from "../../interactionFixtures/workspace.test.fixture";
import { describe, test, vi, expect } from "vitest";
import { sessionWithTurn, emptySessionFor, SESSION_ID, completedTurnForSession, emptySession, completedSessionTurn, completedSubmission } from "../../interactionFixtures/sessions.test.fixture";
import type { AgentSessionTurn, AgenticViewOperations, AgentSessionView } from "../../../../contracts/agents/agentic";
import { semanticNeighborhood, pagedSemanticNeighborhood } from "../../interactionFixtures/semantics.test.fixture";
import { waitForAbort, waitFor, deferred } from "../../interactionFixtures/browser.test.fixture";
import { testSessionOperations, testHostOperations, moduleContext, viewContext } from "../../interactionFixtures/workspace.test.fixture";
import { createAgenticModule } from "../../workspace/module";
import { AGENTIC_WORKSPACE_CONTRIBUTION_ID } from "../../workspace/descriptor";
import { defaultSequentialCatalog } from "../../interactionFixtures/profiles.test.fixture";
import { ApiClientError } from "../../../../bridge/transport/apiClient";
import type { SpatialSemanticNeighborhood, AgenticSpatialSurfaceV3 } from "../../../../contracts/relevance/spatial";
import { SpatialRelevanceQueryError, SpatialRelevanceIndexingPending } from "../../../../contracts/relevance/spatial";
describe("Agentic workspace interaction boundary", () => {
  const { disposers, renderAgentic } = createWorkspaceFixture();

  test("keeps optional check details available without Spatial and dismisses them on deactivation", async () => {
    const result = deferred<SpatialSemanticNeighborhood>();
    const query = vi.fn<NonNullable<AgenticViewOperations["querySpatialSemanticNeighborhood"]>>(() => result.promise);
    const durableSession = sessionWithTurn(emptySession(), completedSessionTurn(["Find related work."], completedSubmission()));
    // This fixture has no Spatial contribution: only the conversation owner's outlet is mounted.
    const { host, controller, getSpatialSurface } = await renderAgentic({ durableSession, querySpatialSemanticNeighborhood: query });
    await waitFor(() => query.mock.calls.length === 1);
    vi.useFakeTimers();
    result.reject(new ApiClientError("Unavailable", "http", 503));
    await vi.advanceTimersByTimeAsync(5_000);
    expect(getSpatialSurface().getSemanticNeighborhoodProblem?.()).toBe("unavailable");
    const trigger = host.querySelector<HTMLButtonElement>(".related-read-status-button")!;
    expect(trigger.hidden).toBe(false);
    expect(trigger.closest<HTMLElement>(".related-read-status-fallback")?.hidden).toBe(false);
    expect(host.querySelector(".spatial-enhancement")).toBeNull();
    expect(host.textContent).not.toContain("Related conversations could not be checked.");
    trigger.click();
    await vi.advanceTimersByTimeAsync(0);
    expect(document.querySelector('[role="dialog"]')?.textContent).toContain("Related conversations could not be checked.");
    await controller.deactivate?.();
    await vi.advanceTimersByTimeAsync(0);
    expect(document.querySelector('[role="dialog"]')).toBeNull();
    expect(trigger.getAttribute("aria-expanded")).toBe("false");
    expect(query).toHaveBeenCalledOnce();
  });

  test("refreshes session A's semantic neighborhood when session B completes without reloading A", async () => {
    const sessionA = sessionWithTurn(
      emptySessionFor(SESSION_ID),
      completedTurnForSession(
        SESSION_ID,
        "4aaaaaaa-0000-4000-8000-000000000004",
        "5aaaaaaa-0000-4000-8000-000000000005",
        "6aaaaaaa-0000-4000-8000-000000000006",
      ),
    );
    const sessionBId = "3bbbbbbb-0000-4000-8000-000000000003";
    const completedB = completedTurnForSession(
      sessionBId,
      "4bbbbbbb-0000-4000-8000-000000000004",
      "5bbbbbbb-0000-4000-8000-000000000005",
      "6bbbbbbb-0000-4000-8000-000000000006",
    );
    const runningB: AgentSessionTurn = {
      ...completedB,
      state: "running",
      revision: 2,
      outputMessageId: null,
      outputTextBlocks: [],
      reasonCode: "dispatch_started",
      reason: "Core started durable turn execution.",
      terminalAt: null,
    };
    const sessionBRunning = sessionWithTurn(
      emptySessionFor(sessionBId),
      runningB,
    );
    const sessionBCompleted = sessionWithTurn(
      emptySessionFor(sessionBId),
      completedB,
    );
    const getSessionA = vi.fn(async () => sessionA);
    const querySessionA = vi.fn<
      NonNullable<AgenticViewOperations["querySpatialSemanticNeighborhood"]>
    >(async () => semanticNeighborhood(SESSION_ID, 1));
    let publishSessionB: ((snapshot: AgentSessionView) => void) | undefined;
    const streamSessionB = vi.fn<
      NonNullable<AgenticViewOperations["streamAgentSession"]>
    >(async ({ onSnapshot, signal }) => {
      publishSessionB = onSnapshot;
      await waitForAbort(signal);
    });
    const operationsA = testSessionOperations(sessionA, {
      getAgentSession: getSessionA,
      querySpatialSemanticNeighborhood: querySessionA,
    });
    const operationsB = testSessionOperations(sessionBRunning, {
      streamAgentSession: streamSessionB,
      querySpatialSemanticNeighborhood: vi.fn(async () =>
        semanticNeighborhood(sessionBId, 1),
      ),
    });
    const viewAId = "2aaaaaaa-0000-4000-8000-000000000002";
    const viewBId = "2bbbbbbb-0000-4000-8000-000000000002";
    const commands = testHostOperations(
      [sessionA.summary, sessionBRunning.summary],
      new Map([
        [viewAId, operationsA],
        [viewBId, operationsB],
      ]),
    );
    const moduleRuntime = await createAgenticModule({
      runtime: { listProviders: vi.fn() },
      commands,
    }).activate(moduleContext());
    disposers.push(moduleRuntime);

    const controllerA = await moduleRuntime.createView(
      AGENTIC_WORKSPACE_CONTRIBUTION_ID,
      viewContext(
        { schemaVersion: 1, sessionId: SESSION_ID },
        viewAId,
      ),
    );
    const controllerB = await moduleRuntime.createView(
      AGENTIC_WORKSPACE_CONTRIBUTION_ID,
      viewContext(
        { schemaVersion: 1, sessionId: sessionBId },
        viewBId,
      ),
    );
    disposers.push(controllerA, controllerB);
    const hostA = document.createElement("div");
    const hostB = document.createElement("div");
    document.body.append(hostA, hostB);
    const mountedA = await controllerA.mount(
      hostA,
      viewContext({ schemaVersion: 1, sessionId: SESSION_ID }, viewAId),
    );
    const mountedB = await controllerB.mount(
      hostB,
      viewContext({ schemaVersion: 1, sessionId: sessionBId }, viewBId),
    );
    if (mountedA !== undefined) disposers.push(mountedA);
    if (mountedB !== undefined) disposers.push(mountedB);
    await controllerA.activate?.();
    await controllerB.activate?.();

    await waitFor(() => querySessionA.mock.calls.length === 1);
    await waitFor(() => publishSessionB !== undefined);
    expect(getSessionA).toHaveBeenCalledTimes(1);

    publishSessionB?.(sessionBCompleted);

    await waitFor(() => querySessionA.mock.calls.length === 2);
    expect(getSessionA).toHaveBeenCalledTimes(1);
    expect(querySessionA.mock.calls[1]?.[0]).toMatchObject({
      focusSessionId: SESSION_ID,
      pageSize: 24,
    });
    expect(querySessionA.mock.calls[1]?.[0]).not.toHaveProperty("focusTurnId");
  });

  test("reuses an unchanged semantic projection through repeated view activation", async () => {
    const durableSession = sessionWithTurn(
      emptySession(), completedSessionTurn(["Find related work."], completedSubmission()),
    );
    const query = vi.fn<NonNullable<AgenticViewOperations["querySpatialSemanticNeighborhood"]>>()
      .mockResolvedValue(semanticNeighborhood(SESSION_ID, 1));
    const { controller, getSpatialSurface } = await renderAgentic({
      durableSession, querySpatialSemanticNeighborhood: query,
    });
    await waitFor(() => getSpatialSurface().getSemanticNeighborhoodFreshness() === "current");
    const projection = getSpatialSurface().getSemanticNeighborhood();
    for (let index = 0; index < 3; index += 1) {
      await controller.deactivate?.();
      await controller.activate?.();
      await new Promise(resolve => setTimeout(resolve, 0));
      expect(getSpatialSurface().getSemanticNeighborhoodFreshness()).toBe("current");
      expect(getSpatialSurface().getSemanticNeighborhood()).toBe(projection);
    }
    expect(query).toHaveBeenCalledOnce();
  });

  test("loads the semantic neighborhood while required profile loading is pending", async () => {
    const catalog = deferred<ReturnType<typeof defaultSequentialCatalog>>();
    const durableSession = sessionWithTurn(
      emptySession(),
      completedSessionTurn(["Find related work."], completedSubmission()),
    );
    const query = vi.fn<
      NonNullable<AgenticViewOperations["querySpatialSemanticNeighborhood"]>
    >(async () => semanticNeighborhood(SESSION_ID, 1));

    const { host, getSpatialSurface } = await renderAgentic({
      awaitReady: false,
      durableSession,
      listSequentialCompositionPresets: () => catalog.promise,
      querySpatialSemanticNeighborhood: query,
    });

    await waitFor(
      () =>
        host.querySelector<HTMLElement>(".agentic-session-loading")?.hidden ===
        true,
    );
    expect(host.textContent).toContain("Find related work.");
    await waitFor(() => getSpatialSurface().getSemanticNeighborhoodFreshness() === "current");
    expect(query).toHaveBeenCalledOnce();
    expect(getSpatialSurface().getSemanticNeighborhoodProblem?.()).toBeUndefined();
    expect(host.querySelector(".agentic-form")?.getAttribute("aria-busy")).toBe("true");

    catalog.resolve(defaultSequentialCatalog());
    await waitFor(() => host.querySelector(".agentic-form")?.getAttribute("aria-busy") !== "true");
    expect(query).toHaveBeenCalledOnce();
    expect(query.mock.calls[0]?.[0]).toMatchObject({
      focusSessionId: SESSION_ID,
      pageSize: 24,
    });
    expect(query.mock.calls[0]?.[0]).not.toHaveProperty("focusTurnId");
  });

  test("loads and appends the next exact semantic page without reranking it", async () => {
    const durable = sessionWithTurn(
      emptySession(),
      completedSessionTurn(["Find related work."], completedSubmission()),
    );
    const query = vi
      .fn<
        NonNullable<AgenticViewOperations["querySpatialSemanticNeighborhood"]>
      >()
      .mockResolvedValueOnce(
        pagedSemanticNeighborhood(SESSION_ID, 1, "a", "cursor-page-2", 0.2),
      )
      .mockResolvedValueOnce(
        pagedSemanticNeighborhood(SESSION_ID, 2, "b", null, 0.99),
      );
    const rendered = await renderAgentic({
      durableSession: durable,
      querySpatialSemanticNeighborhood: query,
    });
    const surface = rendered.getSpatialSurface();
    await waitFor(
      () => surface.getSemanticNeighborhoodFreshness() === "current",
    );

    await expect(surface.loadMoreSemanticNeighborhood?.()).resolves.toBe(true);

    expect(query).toHaveBeenCalledTimes(2);
    expect(query.mock.calls[0]?.[0]).toMatchObject({
      focusSessionId: SESSION_ID,
      pageSize: 24,
    });
    expect(query.mock.calls[1]?.[0]).toMatchObject({
      focusSessionId: SESSION_ID,
      cursor: "cursor-page-2",
    });
    expect(query.mock.calls[1]?.[0]).not.toHaveProperty("pageSize");
    const merged = surface.getSemanticNeighborhood();
    expect(merged?.schemaId).toBe("spatial.semantic_neighborhood.v2");
    expect(merged?.edges.map((edge) => [edge.rank, edge.score])).toEqual([
      [1, 0.2],
      [2, 0.99],
    ]);
    expect(merged?.nodes).toHaveLength(3);
    expect(
      merged?.schemaId === "spatial.semantic_neighborhood.v2"
        ? merged.nextCursor
        : undefined,
    ).toBeNull();
    expect(surface.getSemanticNeighborhoodFreshness()).toBe("current");
  });

  test.each([
    new ApiClientError("semantic cursor expired", "http", 409),
    new SpatialRelevanceIndexingPending(),
  ])("offers a fresh read without replaying a discarded cursor after %s", async failure => {
    const durable = sessionWithTurn(
      emptySession(),
      completedSessionTurn(["Find related work."], completedSubmission()),
    );
    const query = vi
      .fn<
        NonNullable<AgenticViewOperations["querySpatialSemanticNeighborhood"]>
      >()
      .mockResolvedValueOnce(
        pagedSemanticNeighborhood(SESSION_ID, 1, "a", "cursor-page-2", 0.9),
      )
      .mockRejectedValueOnce(failure)
      .mockResolvedValueOnce(pagedSemanticNeighborhood(SESSION_ID, 1, "b", null, 0.8));
    const rendered = await renderAgentic({
      durableSession: durable,
      querySpatialSemanticNeighborhood: query,
    });
    const surface = rendered.getSpatialSurface();
    await waitFor(
      () => surface.getSemanticNeighborhoodFreshness() === "current",
    );

    vi.useFakeTimers();
    await expect(surface.loadMoreSemanticNeighborhood?.()).resolves.toBe(false);

    expect(surface.getSemanticNeighborhoodFreshness()).toBe("degraded");
    const retained = surface.getSemanticNeighborhood();
    expect(retained?.edges.map((edge) => edge.rank)).toEqual([1]);
    expect(
      retained?.schemaId === "spatial.semantic_neighborhood.v2"
        ? retained.nextCursor
        : undefined,
    ).toBeNull();
    expect(surface.getSemanticNeighborhoodProblem?.()).toBeUndefined();
    await vi.advanceTimersByTimeAsync(5_000);
    expect(query).toHaveBeenCalledTimes(2);
    const trigger = rendered.host.querySelector<HTMLButtonElement>(".related-read-status-button")!;
    expect(trigger.hidden).toBe(false);
    trigger.click();
    const refresh = document.querySelector<HTMLButtonElement>(".related-read-status-details button")!;
    expect(refresh.textContent).toBe("Refresh related conversations");
    refresh.click();
    expect(refresh.disabled).toBe(true);
    await vi.advanceTimersByTimeAsync(0);
    expect(query).toHaveBeenCalledTimes(3);
    expect(query.mock.calls[2]?.[0]).toMatchObject({ focusSessionId: SESSION_ID, pageSize: 24 });
    expect(query.mock.calls[2]?.[0]).not.toHaveProperty("cursor");
    expect(surface.getSemanticNeighborhoodFreshness()).toBe("current");
    expect(trigger.hidden).toBe(true);
  });

  test("refetches active semantics from the bounded host corpus while a background view stays inactive", async () => {
    const sessionA = sessionWithTurn(
      emptySessionFor(SESSION_ID),
      completedTurnForSession(
        SESSION_ID,
        "4aaaaaaa-0000-4000-8000-000000000004",
        "5aaaaaaa-0000-4000-8000-000000000005",
        "6aaaaaaa-0000-4000-8000-000000000006",
      ),
    );
    const sessionBId = "3bbbbbbb-0000-4000-8000-000000000003";
    const completedB = completedTurnForSession(
      sessionBId,
      "4bbbbbbb-0000-4000-8000-000000000004",
      "5bbbbbbb-0000-4000-8000-000000000005",
      "6bbbbbbb-0000-4000-8000-000000000006",
    );
    const runningB: AgentSessionTurn = {
      ...completedTurnForSession(
        sessionBId,
        "4ccccccc-0000-4000-8000-000000000004",
        "5ccccccc-0000-4000-8000-000000000005",
        "6ccccccc-0000-4000-8000-000000000006",
      ),
      state: "running",
      revision: 2,
      outputMessageId: null,
      outputTextBlocks: [],
      reasonCode: "dispatch_started",
      reason: "Core started durable turn execution.",
      terminalAt: null,
    };
    const sessionBActiveTurn = sessionWithTurn(
      emptySessionFor(sessionBId),
      runningB,
    );
    const sessionBRunning: AgentSessionView = {
      ...sessionBActiveTurn,
      summary: { ...sessionBActiveTurn.summary, turnCount: 2 },
      turns: [completedB, runningB],
    };
    const pendingSessionAQuery = deferred<SpatialSemanticNeighborhood>();
    let sessionAQueryCount = 0;
    const querySessionA = vi.fn<
      NonNullable<AgenticViewOperations["querySpatialSemanticNeighborhood"]>
    >(() => {
      const call = ++sessionAQueryCount;
      if (call === 3) return pendingSessionAQuery.promise;
      return Promise.resolve(semanticNeighborhood(SESSION_ID, call));
    });
    const querySessionB = vi.fn<
      NonNullable<AgenticViewOperations["querySpatialSemanticNeighborhood"]>
    >(async () => semanticNeighborhood(sessionBId, 1));
    let streamSessionBSignal: AbortSignal | undefined;
    let publishSessionB: ((snapshot: AgentSessionView) => void) | undefined;
    const streamSessionB = vi.fn<
      NonNullable<AgenticViewOperations["streamAgentSession"]>
    >(async ({ signal, onSnapshot }) => {
      streamSessionBSignal = signal;
      publishSessionB = onSnapshot;
      await waitForAbort(signal);
    });
    const viewAId = "2aaaaaaa-0000-4000-8000-000000000002";
    const viewBId = "2bbbbbbb-0000-4000-8000-000000000002";
    const commands = testHostOperations(
      [sessionA.summary, sessionBRunning.summary],
      new Map([
        [
          viewAId,
          testSessionOperations(sessionA, {
            querySpatialSemanticNeighborhood: querySessionA,
          }),
        ],
        [
          viewBId,
          testSessionOperations(sessionBRunning, {
            streamAgentSession: streamSessionB,
            querySpatialSemanticNeighborhood: querySessionB,
          }),
        ],
      ]),
    );
    const corpus = new SpatialCandidateCorpusMonitor();
    const moduleRuntime = await createAgenticModule({
      runtime: { listProviders: vi.fn() },
      commands,
      subscribeSpatialCandidateCorpusInvalidation: listener => corpus.subscribe(reason => listener(reason === "index_changed" ? "changed" : reason)),
    }).activate(moduleContext());
    disposers.push(moduleRuntime);

    const contextA = viewContext(
      { schemaVersion: 1, sessionId: SESSION_ID },
      viewAId,
    );
    const contextB = viewContext(
      { schemaVersion: 1, sessionId: sessionBId },
      viewBId,
    );
    let spatialSurfaceA: AgenticSpatialSurfaceV3 | undefined;
    let spatialSurfaceB: AgenticSpatialSurfaceV3 | undefined;
    contextA.extensions.createOutlet = (descriptor) => {
      spatialSurfaceA = descriptor.getSnapshot() as AgenticSpatialSurfaceV3;
      return { dispose() {} };
    };
    contextB.extensions.createOutlet = (descriptor) => {
      spatialSurfaceB = descriptor.getSnapshot() as AgenticSpatialSurfaceV3;
      return { dispose() {} };
    };
    const controllerA = await moduleRuntime.createView(
      AGENTIC_WORKSPACE_CONTRIBUTION_ID,
      contextA,
    );
    const controllerB = await moduleRuntime.createView(
      AGENTIC_WORKSPACE_CONTRIBUTION_ID,
      contextB,
    );
    disposers.push(controllerA, controllerB);
    const hostA = document.createElement("div");
    const hostB = document.createElement("div");
    document.body.append(hostA, hostB);
    const mountedA = await controllerA.mount(hostA, contextA);
    const mountedB = await controllerB.mount(hostB, contextB);
    if (mountedA !== undefined) disposers.push(mountedA);
    if (mountedB !== undefined) disposers.push(mountedB);
    await controllerA.activate?.();
    await controllerB.deactivate?.();

    await waitFor(() => querySessionA.mock.calls.length === 1);
    expect(querySessionB).not.toHaveBeenCalled();
    expect(streamSessionB).not.toHaveBeenCalled();
    expect(streamSessionBSignal).toBeUndefined();
    expect(spatialSurfaceB?.getSemanticNeighborhoodFreshness()).toBe(
      "unavailable",
    );
    expect(spatialSurfaceB?.getSemanticNeighborhood()).toBeNull();

    corpus.invalidate();

    await waitFor(() => querySessionA.mock.calls.length === 2);
    expect(spatialSurfaceB?.getSemanticNeighborhoodFreshness()).toBe(
      "unavailable",
    );
    expect(querySessionB).not.toHaveBeenCalled();
    expect(streamSessionB).not.toHaveBeenCalled();

    corpus.invalidate();
    await waitFor(() => querySessionA.mock.calls.length === 3);
    await controllerA.deactivate?.();
    await controllerB.activate?.();
    await waitFor(() => streamSessionB.mock.calls.length === 1);
    expect(querySessionB).not.toHaveBeenCalled();
    expect(spatialSurfaceA?.getSemanticNeighborhoodFreshness()).toBe(
      "refreshing",
    );

    const settledB = sessionWithTurn(emptySessionFor(sessionBId), {
      ...runningB,
      state: "completed",
      revision: 3,
      outputMessageId: "6ccccccc-0000-4000-8000-000000000006",
      terminalAt: completedB.terminalAt,
    });
    publishSessionB?.(settledB);
    await new Promise((resolve) => setTimeout(resolve, 0));
    expect(querySessionB).not.toHaveBeenCalled(); // A still owns the shared read lane.
    pendingSessionAQuery.resolve(semanticNeighborhood(SESSION_ID, 99));

    await waitFor(() => querySessionB.mock.calls.length === 1);
    await waitFor(
      () => spatialSurfaceB?.getSemanticNeighborhoodFreshness() === "current",
    );
    expect(spatialSurfaceA?.getSemanticNeighborhood()?.sourceWatermark).toBe(2);
    expect(spatialSurfaceB?.getSemanticNeighborhood()?.focusSessionId).toBe(
      sessionBId,
    );
  });

  test("coalesces invalidated activation refreshes and keeps the last valid semantic projection on failure", async () => {
    const durable = sessionWithTurn(
      emptySession(),
      completedSessionTurn(["Durable focus."], completedSubmission()),
    );
    const secondQuery = deferred<SpatialSemanticNeighborhood>();
    let secondSignal: AbortSignal | undefined;
    const query = vi.fn<
      NonNullable<AgenticViewOperations["querySpatialSemanticNeighborhood"]>
    >(({ signal }) => {
      const call = query.mock.calls.length;
      if (call === 1) return Promise.resolve(semanticNeighborhood(SESSION_ID, 1));
      if (call === 2) {
        secondSignal = signal;
        signal?.addEventListener(
          "abort",
          () => secondQuery.reject(new DOMException("Aborted", "AbortError")),
          { once: true },
        );
        return secondQuery.promise;
      }
      if (call === 3) return Promise.resolve(semanticNeighborhood(SESSION_ID, 3));
      return Promise.reject(new ApiClientError("offline", "network"));
    });
    const rendered = await renderAgentic({
      durableSession: durable,
      querySpatialSemanticNeighborhood: query,
    });
    await waitFor(
      () =>
        rendered.getSpatialSurface().getSemanticNeighborhood()?.sourceWatermark ===
        1,
    );
    expect(
      rendered.getSpatialSurface().getSemanticNeighborhoodFreshness(),
    ).toBe("current");

    rendered.getSpatialSurface().refreshSemanticNeighborhood?.();
    await waitFor(() => query.mock.calls.length === 2);
    expect(
      rendered.getSpatialSurface().getSemanticNeighborhoodFreshness(),
    ).toBe("refreshing");
    await rendered.controller.deactivate?.();
    await rendered.controller.activate?.();
    await Promise.resolve();
    expect(query).toHaveBeenCalledTimes(2);
    expect(secondSignal?.aborted).toBe(false);
    secondQuery.resolve(semanticNeighborhood(SESSION_ID, 2));
    await waitFor(() => query.mock.calls.length === 3);

    await waitFor(
      () =>
        rendered.getSpatialSurface().getSemanticNeighborhood()?.sourceWatermark ===
        3,
    );
    expect(
      rendered.getSpatialSurface().getSemanticNeighborhoodFreshness(),
    ).toBe("current");

    rendered.getSpatialSurface().refreshSemanticNeighborhood?.();
    await waitFor(() => query.mock.calls.length === 4);
    await waitFor(
      () =>
        rendered.getSpatialSurface().getSemanticNeighborhoodFreshness() ===
        "degraded",
    );
    expect(
      rendered.getSpatialSurface().getSemanticNeighborhood()?.sourceWatermark,
    ).toBe(3);
    expect(
      rendered.getSpatialSurface().getSemanticNeighborhoodFreshness(),
    ).toBe("degraded");
  });

  test("does not retry an unavailable semantic query automatically", async () => {
    const durable = sessionWithTurn(
      emptySession(),
      completedSessionTurn(["Durable focus."], completedSubmission()),
    );
    const query = vi
      .fn<
        NonNullable<AgenticViewOperations["querySpatialSemanticNeighborhood"]>
      >()
      .mockRejectedValue(
        new ApiClientError("provider unavailable", "http", 503),
      );

    const rendered = await renderAgentic({
      durableSession: durable,
      querySpatialSemanticNeighborhood: query,
    });

    await waitFor(
      () =>
        rendered.getSpatialSurface().getSemanticNeighborhoodFreshness() ===
        "unavailable",
    );
    expect(query).toHaveBeenCalledTimes(1);
    expect(rendered.getSpatialSurface().getSemanticNeighborhoodProblem?.()).toBe("unavailable");
    expect(rendered.getSpatialSurface().getSemanticNeighborhood()).toBeNull();
  });

  test.each([
    [new ApiClientError("Snapshot changed", "http", 409), undefined],
    [new SpatialRelevanceQueryError("no_routes", "No configured sources"), undefined],
    [new ApiClientError("Permission needed", "http", 403), "permission_needed"],
    [new SpatialRelevanceQueryError("indexing_needs_attention", "Indexing paused"), "indexing_needs_attention"],
  ] as const)("distinguishes semantic read outcomes: %s", async (failure, problem) => {
    const query = vi.fn().mockRejectedValueOnce(failure)
      .mockResolvedValueOnce(semanticNeighborhood(SESSION_ID, 2));
    const rendered = await renderAgentic({
      durableSession: sessionWithTurn(emptySession(),
        completedSessionTurn(["Find related work."], completedSubmission())),
      querySpatialSemanticNeighborhood: query,
    });
    const surface = rendered.getSpatialSurface();
    await waitFor(() => query.mock.calls.length === 1 &&
      surface.getSemanticNeighborhoodFreshness() === "unavailable");
    expect(surface.getSemanticNeighborhoodProblem?.()).toBe(problem);
    await rendered.controller.deactivate?.();
    await rendered.controller.activate?.();
    expect(query).toHaveBeenCalledOnce();
    surface.refreshSemanticNeighborhood?.();
    await waitFor(() => surface.getSemanticNeighborhoodFreshness() === "current");
    expect(surface.getSemanticNeighborhoodProblem?.()).toBeUndefined();
  });

  test("keeps semantic indexing quiet and loading until results arrive", async () => {
    vi.useFakeTimers();
    try {
      const query = vi.fn().mockRejectedValueOnce(new SpatialRelevanceIndexingPending())
        .mockResolvedValueOnce(semanticNeighborhood(SESSION_ID, 1));
      const rendered = await renderAgentic({
        awaitReady: false,
        durableSession: sessionWithTurn(emptySession(),
          completedSessionTurn(["Find related work."], completedSubmission())),
        querySpatialSemanticNeighborhood: query,
      });
      await vi.advanceTimersByTimeAsync(100);
      const surface = rendered.getSpatialSurface();
      expect(query).toHaveBeenCalledTimes(1);
      expect(surface.getSemanticNeighborhoodFreshness()).toBe("refreshing");
      expect(surface.getSemanticNeighborhoodProblem?.()).toBeUndefined();
      await vi.advanceTimersByTimeAsync(2_000);
      expect(surface.getSemanticNeighborhoodFreshness()).toBe("current");
      expect(surface.getSemanticNeighborhoodProblem?.()).toBeUndefined();
    } finally { vi.useRealTimers(); }
  });

  test("settles a timed-out semantic read instead of leaving loading stuck", async () => {
    vi.useFakeTimers();
    try {
      const query = vi.fn<NonNullable<AgenticViewOperations["querySpatialSemanticNeighborhood"]>>(
        ({ signal }) => new Promise((_, reject) => {
          signal?.addEventListener("abort", () => reject(new DOMException("Timed out", "AbortError")));
        }),
      );
      const rendered = await renderAgentic({
        awaitReady: false,
        durableSession: sessionWithTurn(emptySession(),
          completedSessionTurn(["Find related work."], completedSubmission())),
        querySpatialSemanticNeighborhood: query,
      });
      await vi.advanceTimersByTimeAsync(100);
      const surface = rendered.getSpatialSurface();
      expect(surface.getSemanticNeighborhoodFreshness()).toBe("refreshing");
      await vi.advanceTimersByTimeAsync(20_000);
      expect(query).toHaveBeenCalledTimes(1);
      expect(surface.getSemanticNeighborhoodFreshness()).toBe("unavailable");
      expect(surface.getSemanticNeighborhoodProblem?.()).toBe("unavailable");
    } finally { vi.useRealTimers(); }
  });

  test("mounts without a discarded-page notice when corpus observation is already unavailable", async () => {
    const corpus = new SpatialCandidateCorpusMonitor();
    corpus.markUnavailable();
    const query = vi.fn().mockResolvedValue(semanticNeighborhood(SESSION_ID, 1));
    const { host } = await renderAgentic({
      durableSession: sessionWithTurn(emptySession(), completedSessionTurn(["Durable focus."], completedSubmission())),
      querySpatialSemanticNeighborhood: query,
      subscribeSpatialCandidateCorpusInvalidation: listener => corpus.subscribe(reason => listener(reason === "index_changed" ? "changed" : reason)),
    });
    expect(query).not.toHaveBeenCalled();
    expect(host.querySelector<HTMLButtonElement>(".related-read-status-button")!.hidden).toBe(true);
    corpus.observeRevision(1);
    await waitFor(() => query.mock.calls.length === 1);
  });

  test("degrades immediately on corpus monitor loss and becomes current only after recovery query", async () => {
    const durable = sessionWithTurn(
      emptySession(),
      completedSessionTurn(["Durable focus."], completedSubmission()),
    );
    const query = vi
      .fn<
        NonNullable<AgenticViewOperations["querySpatialSemanticNeighborhood"]>
      >()
      .mockResolvedValueOnce(semanticNeighborhood(SESSION_ID, 41))
      .mockResolvedValueOnce(semanticNeighborhood(SESSION_ID, 42));
    const corpus = new SpatialCandidateCorpusMonitor();
    const rendered = await renderAgentic({
      durableSession: durable,
      querySpatialSemanticNeighborhood: query,
      subscribeSpatialCandidateCorpusInvalidation: listener => corpus.subscribe(reason => listener(reason === "index_changed" ? "changed" : reason)),
    });
    await waitFor(
      () =>
        rendered.getSpatialSurface().getSemanticNeighborhoodFreshness() ===
        "current",
    );
    expect(
      rendered.getSpatialSurface().getSemanticNeighborhood()?.sourceWatermark,
    ).toBe(41);

    corpus.markUnavailable();

    expect(
      rendered.getSpatialSurface().getSemanticNeighborhoodFreshness(),
    ).toBe("degraded");
    expect(query).toHaveBeenCalledTimes(1);
    expect(rendered.getSpatialSurface().getSemanticNeighborhoodProblem?.()).toBeUndefined();

    // A local invalidation cannot manufacture recovery while the canonical
    // observation boundary is still unavailable.
    corpus.invalidate();
    expect(query).toHaveBeenCalledTimes(1);
    expect(rendered.getSpatialSurface().getSemanticNeighborhoodProblem?.()).toBeUndefined();
    expect(
      rendered.getSpatialSurface().getSemanticNeighborhoodFreshness(),
    ).toBe("degraded");

    corpus.observeRevision(1);

    await waitFor(() => query.mock.calls.length === 2);
    await waitFor(
      () =>
        rendered.getSpatialSurface().getSemanticNeighborhoodFreshness() ===
        "current",
    );
    expect(
      rendered.getSpatialSurface().getSemanticNeighborhood()?.sourceWatermark,
    ).toBe(42);
  });
});
