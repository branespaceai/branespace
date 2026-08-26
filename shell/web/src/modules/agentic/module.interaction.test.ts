import { afterEach, describe, expect, test, vi } from "vitest";

import type {
  Disposable,
  FrontendModuleContext,
  FrontendViewContext,
} from "../../composition/contracts";
import type {
  AgenticSpatialSurfaceV1,
  SpatialSemanticNavigationTarget,
  SpatialSemanticNeighborhood,
} from "../../contracts/spatial";
import type {
  AgenticHostOperations,
  AgenticRuntimeOperations,
  AgenticViewOperations,
  AgentSessionExecutionProfile,
  AgentSessionActivity,
  AgentSessionSummary,
  AgentSessionTurn,
  AgentSessionView,
  DurableModelOnlyAgentRunCatalog,
  ImportedLocalArtifact,
  LocalArtifactImportOutcome,
  ModelOnlyCompositionPreset,
  ModelOnlyCompositionPresetCatalog,
  ModelOnlyAgentRunSubmission,
  ModelOnlyRunAuthority,
  ModelOptionCatalog,
} from "../../contracts/agentic";
import {
  AGENTIC_FRONTEND_MODULE_ID,
  AGENTIC_WORKSPACE_CONTRIBUTION_ID,
} from "./descriptor";
import {
  createAgenticModule,
  type AgenticModuleBindings,
} from "./module";
import { ApiClientError } from "../../bridge/apiClient";

const AGENT_PROVIDER = "ai.branespace.core.agentic_engine.agent_run";
const AGENT_PLUGIN = "ai.branespace.core.agentic_engine";
const MODEL_PROVIDER = "ai.branespace.provider.openai.default";
const MODEL_PLUGIN = "ai.branespace.provider.openai";
const MODEL_ID = "gpt-5.6";
const PRESET_ID = `preset_${"a".repeat(32)}`;
const SESSION_ID = "3aaaaaaa-0000-4000-8000-000000000003";
const disposers: Disposable[] = [];

describe("Agentic workspace interaction boundary", () => {
  afterEach(async () => {
    for (const disposable of disposers.splice(0).reverse()) {
      await disposable.dispose();
    }
    document.body.replaceChildren();
  });

  test("selects the profile compiled by onboarding after Core configuration changes", async () => {
    let invalidate: ((preferredPresetId?: string) => void) | undefined;
    const subscribeCoreConfigurationInvalidation = vi.fn<
      NonNullable<AgenticModuleBindings["subscribeCoreConfigurationInvalidation"]>
    >((listener) => {
      invalidate = listener;
      return { dispose: vi.fn() };
    });
    const oldPreset = preset({
      availability: "unavailable",
      availabilityReason: "Old runtime binding is unavailable.",
    });
    const configuredPresetId = `preset_${"c".repeat(32)}`;
    const configuredPreset = preset({
      presetId: configuredPresetId,
      displayName: "OpenAI inference — newly configured",
    });
    const { host, operations } = await renderAgentic({
      subscribeCoreConfigurationInvalidation,
      catalog: { defaultPresetId: PRESET_ID, presets: [oldPreset] },
    });
    const listPresets = vi.mocked(operations.listModelOnlyCompositionPresets);
    expect(listPresets).toHaveBeenCalledTimes(1);
    listPresets.mockResolvedValueOnce({
      defaultPresetId: configuredPresetId,
      presets: [oldPreset, configuredPreset],
    });

    invalidate?.(configuredPresetId);

    await waitFor(() => listPresets.mock.calls.length === 2);
    await waitFor(
      () =>
        host.querySelector<HTMLSelectElement>(".agentic-field--profile select")
          ?.value === configuredPresetId,
    );
    expect(host.textContent).toContain("OpenAI inference — newly configured");
    expect(host.textContent).not.toContain("Old runtime binding is unavailable.");
    await waitFor(
      () =>
        vi.mocked(operations.inspectModelOnlyRunAuthority).mock.calls.length === 1,
    );
    expect(operations.inspectModelOnlyRunAuthority).toHaveBeenCalledWith(
      expect.objectContaining({
        selection: expect.objectContaining({ modelId: MODEL_ID }),
      }),
    );
    expect(subscribeCoreConfigurationInvalidation).toHaveBeenCalledTimes(1);
  });

  test("renders minimal messages and exposes exact copy and response-fork actions", async () => {
    const response = [
      "## Result\n\n- durable\n- inspectable\n\nInline math: $E = mc^2$",
      "```typescript\nconst owner: string = \"Core\";\n```",
    ];
    const turn = {
      ...completedSessionTurn(["**Keep this as plain user text.**"], completedSubmission()),
      outputTextBlocks: response,
    };
    const onForkResponse = vi.fn<
      NonNullable<AgenticModuleBindings["onForkResponse"]>
    >(async () => undefined);
    const clipboardWrite = vi.fn(async (_text: string) => undefined);
    const clipboardDescriptor = Object.getOwnPropertyDescriptor(
      navigator,
      "clipboard",
    );
    Object.defineProperty(navigator, "clipboard", {
      configurable: true,
      value: { writeText: clipboardWrite },
    });

    try {
      const { host } = await renderAgentic({
        durableSession: sessionWithTurn(emptySession(), turn),
        onForkResponse,
      });

      const assistant = await waitForElement<HTMLElement>(
        host,
        ".agentic-session-message--assistant",
      );
      const user = await waitForElement<HTMLElement>(
        host,
        ".agentic-session-message--user",
      );
      expect(assistant.querySelector(".agentic-session-message__header")).toBeNull();
      expect(assistant.querySelector("details.agentic-session-message__details")).toBeNull();
      expect(assistant.querySelector(".agentic-markdown h2")?.textContent).toBe(
        "Result",
      );
      expect(assistant.querySelector(".katex")).not.toBeNull();
      expect(assistant.querySelector("pre code.hljs")).not.toBeNull();
      expect(user.querySelector("strong")).toBeNull();
      expect(user.textContent).toContain("**Keep this as plain user text.**");

      const copy = await waitForElement<HTMLButtonElement>(
        assistant,
        'button[aria-label="Copy response"]',
      );
      copy.click();
      await waitFor(() => copy.dataset.state === "done");
      expect(clipboardWrite).toHaveBeenCalledWith(response.join("\n\n"));
      expect(copy.dataset.state).toBe("done");

      const fork = await waitForElement<HTMLButtonElement>(
        assistant,
        'button[aria-label="Start a new conversation from this response"]',
      );
      fork.click();
      await waitFor(() => fork.dataset.state === "done");
      expect(onForkResponse).toHaveBeenCalledWith({
        sourceViewId: "2aaaaaaa-0000-0000-8000-000000000002",
        sourceSessionId: SESSION_ID,
        sourceTurnId: turn.turnId,
        responseText: response.join("\n\n"),
      });
      expect(fork.dataset.state).toBe("done");
    } finally {
      if (clipboardDescriptor === undefined) {
        Reflect.deleteProperty(navigator, "clipboard");
      } else {
        Object.defineProperty(navigator, "clipboard", clipboardDescriptor);
      }
    }
  });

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
      focusTurnId: sessionA.turns[0]?.turnId,
      maxNeighbors: 12,
    });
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
    const streamSessionB = vi.fn<
      NonNullable<AgenticViewOperations["streamAgentSession"]>
    >(async ({ signal }) => {
      streamSessionBSignal = signal;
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
    let invalidateCorpus:
      | ((observation: "changed" | "unavailable" | "recovered") => void)
      | undefined;
    const moduleRuntime = await createAgenticModule({
      runtime: { listProviders: vi.fn() },
      commands,
      subscribeSpatialCandidateCorpusInvalidation(listener) {
        invalidateCorpus = listener;
        return { dispose: () => (invalidateCorpus = undefined) };
      },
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
    let spatialSurfaceA: AgenticSpatialSurfaceV1 | undefined;
    let spatialSurfaceB: AgenticSpatialSurfaceV1 | undefined;
    contextA.extensions.createOutlet = (descriptor) => {
      spatialSurfaceA = descriptor.getSnapshot() as AgenticSpatialSurfaceV1;
      return { dispose() {} };
    };
    contextB.extensions.createOutlet = (descriptor) => {
      spatialSurfaceB = descriptor.getSnapshot() as AgenticSpatialSurfaceV1;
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

    invalidateCorpus?.("changed");

    await waitFor(() => querySessionA.mock.calls.length === 2);
    expect(spatialSurfaceB?.getSemanticNeighborhoodFreshness()).toBe(
      "unavailable",
    );
    expect(querySessionB).not.toHaveBeenCalled();
    expect(streamSessionB).not.toHaveBeenCalled();

    invalidateCorpus?.("changed");
    await waitFor(() => querySessionA.mock.calls.length === 3);
    await controllerA.deactivate?.();
    await controllerB.activate?.();
    await waitFor(() => streamSessionB.mock.calls.length === 1);
    expect(querySessionB).not.toHaveBeenCalled();
    expect(spatialSurfaceA?.getSemanticNeighborhoodFreshness()).toBe(
      "degraded",
    );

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

  test("coalesces activation refreshes and keeps the last valid semantic projection on failure", async () => {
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

    await rendered.controller.deactivate?.();
    await rendered.controller.activate?.();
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

    await rendered.controller.deactivate?.();
    await rendered.controller.activate?.();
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
    expect(rendered.getSpatialSurface().getSemanticNeighborhood()).toBeNull();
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
    let observeCorpus:
      | ((observation: "changed" | "unavailable" | "recovered") => void)
      | undefined;
    const rendered = await renderAgentic({
      durableSession: durable,
      querySpatialSemanticNeighborhood: query,
      subscribeSpatialCandidateCorpusInvalidation(listener) {
        observeCorpus = listener;
        return { dispose: () => (observeCorpus = undefined) };
      },
    });
    await waitFor(
      () =>
        rendered.getSpatialSurface().getSemanticNeighborhoodFreshness() ===
        "current",
    );
    expect(
      rendered.getSpatialSurface().getSemanticNeighborhood()?.sourceWatermark,
    ).toBe(41);

    observeCorpus?.("unavailable");

    expect(
      rendered.getSpatialSurface().getSemanticNeighborhoodFreshness(),
    ).toBe("degraded");
    expect(query).toHaveBeenCalledTimes(1);

    // A local invalidation cannot manufacture recovery while the canonical
    // observation boundary is still unavailable.
    observeCorpus?.("changed");
    expect(query).toHaveBeenCalledTimes(1);
    expect(
      rendered.getSpatialSurface().getSemanticNeighborhoodFreshness(),
    ).toBe("degraded");

    observeCorpus?.("recovered");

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

  test("uses the exact default saved profile and submits its gpt-5.6 composition", async () => {
    const submitModelOnlyRun = vi
      .fn<AgenticViewOperations["submitModelOnlyRun"]>()
      .mockResolvedValue(completedSubmission());
    const { host } = await renderAgentic({ submitModelOnlyRun });

    await waitFor(() => host.textContent?.includes("OpenAI inference — gpt-5.6"));
    const profile = await waitForElement<HTMLSelectElement>(
      host,
      ".agentic-field--profile select",
    );
    expect(profile.value).toBe(PRESET_ID);
    expect(Array.from(profile.options).map((option) => option.textContent)).toEqual([
      "Choose a saved run profile",
      "OpenAI inference — gpt-5.6 · Default",
    ]);
    expect(profile.options[1]?.textContent).not.toContain("ai.branespace");
    expect(host.textContent).toContain("Model gpt-5.6");
    expect(host.textContent).toContain("saved default");
    expect(host.querySelector<HTMLDetailsElement>("details")?.open).toBe(false);

    const goal = await waitForElement<HTMLTextAreaElement>(host, "textarea");
    goal.value = "Inspect this bounded task.";
    goal.dispatchEvent(new Event("input", { bubbles: true }));
    await waitFor(() => queryButton(host, "Send")?.disabled === false);
    queryButton(host, "Send")?.click();

    await waitFor(() => submitModelOnlyRun.mock.calls.length === 1);
    expect(submitModelOnlyRun).toHaveBeenCalledWith({
      intent: {
        agentProviderId: AGENT_PROVIDER,
        modelProviderId: MODEL_PROVIDER,
        modelId: MODEL_ID,
        goal: "Inspect this bounded task.",
      },
      signal: expect.any(AbortSignal),
    });
    await waitFor(() => host.textContent?.includes("real model output"));
    expect(host.textContent).toContain("job-1");
  });

  test("reconstructs a running session after mount and its completed output after reopening", async () => {
    const completed = completedSessionTurn(
      ["Finish this while the browser is closed."],
      completedSubmission(),
    );
    const running: AgentSessionTurn = {
      ...completed,
      state: "running",
      revision: 2,
      outputMessageId: null,
      outputTextBlocks: [],
      agentRunInvocationId: null,
      jobId: null,
      runId: null,
      moveId: null,
      reasonCode: "dispatch_started",
      reason: "Core started durable turn execution.",
      terminalAt: null,
    };
    const runningView = sessionWithTurn(emptySession(), running);
    const first = await renderAgentic({ durableSession: runningView });

    await waitFor(() => first.host.textContent?.includes("Working…"));
    expect(first.host.textContent).not.toContain("safe to close or refresh this Shell");
    await disposeRenderedAgenticViews();
    document.body.replaceChildren();

    const completedView = sessionWithTurn(emptySession(), completed);
    const reopened = await renderAgentic({ durableSession: completedView });

    await waitFor(() => reopened.host.textContent?.includes("real model output"));
    expect(
      reopened.host.querySelector(".agentic-session-status")?.textContent,
    ).toBe("");
    expect(reopened.host.textContent).toContain("Finish this while the browser is closed.");
    expect(reopened.host.textContent).toContain("completed");
  });

  test.each([
    "queued",
    "running",
    "cancellation_requested",
    "cancelled",
    "completed",
    "failed",
    "outcome_unknown",
  ] as const)("renders the exact durable %s state on the assistant turn", async (state) => {
    const base = completedSessionTurn(
      ["Durable state projection."],
      completedSubmission(),
    );
    const active =
      state === "queued" ||
      state === "running" ||
      state === "cancellation_requested";
    const turn: AgentSessionTurn = {
      ...base,
      state,
      outputMessageId: state === "completed" ? base.outputMessageId : null,
      outputTextBlocks: state === "completed" ? base.outputTextBlocks : [],
      reasonCode: state,
      reason: `${state} without private provider detail`,
      startedAt: state === "queued" ? null : base.startedAt,
      terminalAt: active ? null : base.terminalAt,
    };

    const rendered = await renderAgentic({
      durableSession: sessionWithTurn(emptySession(), turn),
    });

    const marker = rendered.host.querySelector<HTMLElement>(
      ".agentic-session-message--assistant .agentic-session-turn-state",
    );
    expect(marker?.dataset.state).toBe(state);
    expect(marker?.getAttribute("aria-label")).toBe(`Turn state: ${state}`);
    expect(marker?.querySelector(".agentic-session-turn-state__value")?.textContent).toBe(
      state,
    );
    expect(marker?.textContent).not.toContain(turn.reason);
  });

  test("applies streamed Core lifecycle snapshots without making the browser own the run", async () => {
    const completed = completedSessionTurn(
      ["Keep working while this projection reconnects."],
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
    let emitSnapshot: ((snapshot: AgentSessionView) => void) | undefined;
    let emitActivity: ((activity: AgentSessionActivity) => void) | undefined;
    let streamSignal: AbortSignal | undefined;
    const streamAgentSession = vi.fn<
      NonNullable<AgenticViewOperations["streamAgentSession"]>
    >(async ({ onSnapshot, onActivity, signal }) => {
      emitSnapshot = onSnapshot;
      emitActivity = onActivity;
      streamSignal = signal;
      await waitForAbort(signal);
    });
    const cancelAgentSessionTurn = vi.fn<
      NonNullable<AgenticViewOperations["cancelAgentSessionTurn"]>
    >();
    const rendered = await renderAgentic({
      durableSession: sessionWithTurn(emptySession(), running),
      streamAgentSession,
      cancelAgentSessionTurn,
    });

    await waitFor(() => streamAgentSession.mock.calls.length === 1);
    expect(rendered.host.textContent).toContain("Working…");
    const runningUser = rendered.host.querySelector<HTMLElement>(
      ".agentic-session-message--user",
    );
    const runningAssistant = rendered.host.querySelector<HTMLElement>(
      ".agentic-session-message--assistant",
    );
    expect(runningUser?.dataset.spatialId).toBe(running.submittedMessageId);
    expect(runningAssistant?.dataset.spatialId).toBeUndefined();
    emitActivity?.({
      sessionId: SESSION_ID,
      turnId: running.turnId,
      sequence: 1,
      timestamp: "2026-08-23T10:00:00.000Z",
      kind: "reasoning_summary",
      sourceClass: "agent",
      payload: { summary: "Inspecting the bounded request." },
    });
    emitActivity?.({
      sessionId: SESSION_ID,
      turnId: running.turnId,
      sequence: 2,
      timestamp: "2026-08-23T10:00:00.100Z",
      kind: "tool_started",
      sourceClass: "tool",
      payload: { tool_name: "Search", summary: "Searching approved context." },
    });
    emitActivity?.({
      sessionId: SESSION_ID,
      turnId: running.turnId,
      sequence: 3,
      timestamp: "2026-08-23T10:00:00.200Z",
      kind: "output_text_delta",
      sourceClass: "model",
      payload: { text: "A real streamed fragment." },
    });
    emitActivity?.({
      sessionId: SESSION_ID,
      turnId: running.turnId,
      sequence: 4,
      timestamp: "2026-08-23T10:00:00.300Z",
      kind: "tool_progress",
      sourceClass: "tool",
      payload: { tool_name: "Search", summary: "Read 1 result." },
    });
    emitActivity?.({
      sessionId: SESSION_ID,
      turnId: running.turnId,
      sequence: 5,
      timestamp: "2026-08-23T10:00:00.400Z",
      kind: "tool_progress",
      sourceClass: "tool",
      payload: { tool_name: "Search", summary: "Read 2 results." },
    });
    emitActivity?.({
      sessionId: SESSION_ID,
      turnId: running.turnId,
      sequence: 3,
      timestamp: "2026-08-23T10:00:00.200Z",
      kind: "output_text_delta",
      sourceClass: "model",
      payload: { text: "A real streamed fragment." },
    });

    await waitFor(() =>
      rendered.host.textContent?.includes("A real streamed fragment."),
    );
    expect(rendered.host.textContent).toContain("Inspecting the bounded request.");
    expect(
      rendered.host.querySelector('[data-activity-kind="reasoning_summary"]')
        ?.textContent,
    ).toContain("Reasoning summaryInspecting the bounded request.");
    expect(
      rendered.host.querySelector('[data-activity-kind="tool_started"]')
        ?.textContent,
    ).toContain("Search · StartedSearching approved context.");
    const progress = rendered.host.querySelectorAll(
      '[data-activity-kind="tool_progress"]',
    );
    expect(progress).toHaveLength(1);
    expect(progress[0]?.textContent).toContain("Search · WorkingRead 2 results.");
    expect(
      rendered.host.querySelector<HTMLElement>(
        ".agentic-session-message--assistant",
      )?.dataset.spatialId,
    ).toBeUndefined();
    expect(
      rendered.host.textContent?.match(/A real streamed fragment\./g),
    ).toHaveLength(1);
    emitSnapshot?.(
      sessionWithTurn(emptySession(), {
        ...completed,
        outputTextBlocks: ["  "],
      }),
    );
    await waitFor(
      () =>
        rendered.host.querySelector<HTMLElement>(
          ".agentic-session-message--assistant",
        )?.dataset.spatialId === undefined,
    );
    emitSnapshot?.(sessionWithTurn(emptySession(), completed));

    await waitFor(() => rendered.host.textContent?.includes("real model output"));
    expect(rendered.host.textContent).toContain("Inspecting the bounded request.");
    expect(
      rendered.host.querySelector(".agentic-live-activity--settled"),
    ).not.toBeNull();
    expect(rendered.host.textContent).not.toContain("A real streamed fragment.");
    expect(rendered.host.textContent).toContain(
      "Keep working while this projection reconnects.",
    );
    expect(
      rendered.host.querySelector<HTMLElement>(
        ".agentic-session-message--assistant",
      )?.dataset.spatialId,
    ).toBe(completed.outputMessageId);

    await rendered.controller.deactivate?.();
    expect(streamSignal?.aborted).toBe(true);
    expect(cancelAgentSessionTurn).not.toHaveBeenCalled();
  });

  test("keeps an idle durable session quiescent without polling or opening an SSE stream", async () => {
    const getAgentSession = vi.fn(async () => emptySession());
    const streamAgentSession = vi.fn<
      NonNullable<AgenticViewOperations["streamAgentSession"]>
    >(async ({ signal }) => waitForAbort(signal));
    vi.useFakeTimers();
    try {
      const rendered = renderAgentic({ getAgentSession, streamAgentSession });
      await vi.advanceTimersByTimeAsync(250);
      const { controller } = await rendered;
      expect(getAgentSession).toHaveBeenCalledTimes(1);
      expect(streamAgentSession).not.toHaveBeenCalled();

      await vi.advanceTimersByTimeAsync(30_000);
      expect(getAgentSession).toHaveBeenCalledTimes(1);
      expect(streamAgentSession).not.toHaveBeenCalled();

      await controller.deactivate?.();
    } finally {
      vi.useRealTimers();
    }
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

  test("rejects an Agentic browser view that is not bound to one exact Core session", async () => {
    const commands: AgenticHostOperations = {
      sessionWorkspace: {
        waitForAgentSessionCorpusRevision: vi.fn(),
        listAgentSessions: vi.fn(),
        createAgentSession: vi.fn(),
        renameAgentSession: vi.fn(),
        archiveAgentSession: vi.fn(),
        restoreAgentSession: vi.fn(),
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

  test("applies an advertised model override to one run without mutating the preset", async () => {
    const submitModelOnlyRun = vi
      .fn<AgenticViewOperations["submitModelOnlyRun"]>()
      .mockResolvedValue(completedSubmission());
    const inspectModelOnlyRunAuthority = vi.fn(
      async ({ selection }: Parameters<AgenticViewOperations["inspectModelOnlyRunAuthority"]>[0]) =>
        authority("inspect", "active", selection.modelId),
    );
    const { host } = await renderAgentic({
      submitModelOnlyRun,
      inspectModelOnlyRunAuthority,
    });

    const model = await waitForElement<HTMLSelectElement>(
      host,
      ".agentic-field--model select",
    );
    expect(Array.from(model.options).map((item) => item.textContent)).toEqual([
      "gpt-5.6 · saved default",
      "gpt-5.5",
    ]);
    model.value = "gpt-5.5";
    model.dispatchEvent(new Event("change", { bubbles: true }));
    await waitFor(() => host.textContent?.includes("Model gpt-5.5 · this run only"));

    const goal = await waitForElement<HTMLTextAreaElement>(host, "textarea");
    goal.value = "Use the temporary model choice.";
    goal.dispatchEvent(new Event("input", { bubbles: true }));
    await waitFor(() => queryButton(host, "Send")?.disabled === false);
    queryButton(host, "Send")?.click();

    await waitFor(() => submitModelOnlyRun.mock.calls.length === 1);
    expect(submitModelOnlyRun.mock.calls[0]?.[0].intent.modelId).toBe("gpt-5.5");
    expect(inspectModelOnlyRunAuthority).toHaveBeenLastCalledWith({
      selection: expect.objectContaining({ modelId: "gpt-5.5" }),
      signal: expect.any(AbortSignal),
    });
    expect(defaultCatalog().presets[0]?.modelId).toBe("gpt-5.6");
  });

  test("prefers the live account catalog and disables models without adapter compatibility", async () => {
    const submitModelOnlyRun = vi
      .fn<AgenticViewOperations["submitModelOnlyRun"]>()
      .mockResolvedValue(completedSubmission());
    const listModelOptions = vi.fn<AgenticViewOperations["listModelOptions"]>();
    const { host } = await renderAgentic({
      submitModelOnlyRun,
      listModelOptions,
      listProviderAccountModels: vi.fn(async () => ({
        state: "ready" as const,
        reason: null,
        requestedProviderId: MODEL_PROVIDER,
        providerId: MODEL_PROVIDER,
        providerPluginId: MODEL_PLUGIN,
        capabilityName: "model.infer",
        providerClass: "cloud_api",
        dataEgressClass: "external_provider",
        connectionTypeId: "ai.branespace.provider.openai.connection.account",
        providerArtifactDigest: `sha256:${"d".repeat(64)}`,
        models: [
          {
            modelId: "gpt-5.6",
            classification: "recommended" as const,
            ownedBy: "openai",
            createdAt: 3,
          },
          {
            modelId: "gpt-4.1",
            classification: "adapter_supported" as const,
            ownedBy: "openai",
            createdAt: 2,
          },
          {
            modelId: "text-embedding-3-small",
            classification: "account_available" as const,
            ownedBy: "openai",
            createdAt: 1,
          },
        ],
      })),
      inspectModelOnlyRunAuthority: vi.fn(
        async ({ selection }) => authority("inspect", "active", selection.modelId),
      ),
    });

    const model = await waitForElement<HTMLSelectElement>(
      host,
      ".agentic-field--model select",
    );
    expect(Array.from(model.options).map((item) => item.textContent)).toEqual([
      "gpt-5.6 · saved default",
      "gpt-4.1 · supported by this adapter",
      "text-embedding-3-small · account-visible · compatibility unconfirmed",
    ]);
    expect(model.options[2]?.disabled).toBe(true);
    expect(listModelOptions).not.toHaveBeenCalled();

    model.value = "gpt-4.1";
    model.dispatchEvent(new Event("change", { bubbles: true }));
    const goal = await waitForElement<HTMLTextAreaElement>(host, "textarea");
    goal.value = "Use the account-visible supported model.";
    goal.dispatchEvent(new Event("input", { bubbles: true }));
    await waitFor(() => queryButton(host, "Send")?.disabled === false);
    queryButton(host, "Send")?.click();

    await waitFor(() => submitModelOnlyRun.mock.calls.length === 1);
    expect(submitModelOnlyRun.mock.calls[0]?.[0].intent.modelId).toBe("gpt-4.1");
    expect(defaultCatalog().presets[0]?.modelId).toBe("gpt-5.6");
  });

  test("never submits a saved model absent from the authoritative account catalog", async () => {
    const submitModelOnlyRun = vi
      .fn<AgenticViewOperations["submitModelOnlyRun"]>()
      .mockResolvedValue(completedSubmission());
    const inspectModelOnlyRunAuthority = vi.fn(
      async ({ selection }: Parameters<AgenticViewOperations["inspectModelOnlyRunAuthority"]>[0]) =>
        authority("inspect", "active", selection.modelId),
    );
    const { host } = await renderAgentic({
      submitModelOnlyRun,
      inspectModelOnlyRunAuthority,
      listProviderAccountModels: vi.fn(async () => ({
        state: "ready" as const,
        reason: null,
        requestedProviderId: MODEL_PROVIDER,
        providerId: MODEL_PROVIDER,
        providerPluginId: MODEL_PLUGIN,
        capabilityName: "model.infer",
        providerClass: "cloud_api",
        dataEgressClass: "external_provider",
        connectionTypeId: "ai.branespace.provider.openai.connection.account",
        providerArtifactDigest: `sha256:${"d".repeat(64)}`,
        models: [
          {
            modelId: "gpt-5.5",
            classification: "recommended" as const,
            ownedBy: "openai",
            createdAt: 3,
          },
        ],
      })),
    });

    const model = await waitForElement<HTMLSelectElement>(
      host,
      ".agentic-field--model select",
    );
    expect(Array.from(model.options).map((item) => item.textContent)).toEqual([
      "gpt-5.6 · saved default · unavailable to this account",
      "gpt-5.5 · recommended",
    ]);
    expect(model.options[0]?.disabled).toBe(true);
    expect(model.value).toBe("gpt-5.5");
    expect(host.textContent).toContain(
      "The saved model is unavailable to this account. gpt-5.5 was selected for this run",
    );
    await waitFor(() => inspectModelOnlyRunAuthority.mock.calls.length > 0);
    expect(inspectModelOnlyRunAuthority).toHaveBeenLastCalledWith({
      selection: expect.objectContaining({ modelId: "gpt-5.5" }),
      signal: expect.any(AbortSignal),
    });

    const goal = await waitForElement<HTMLTextAreaElement>(host, "textarea");
    goal.value = "Use an account-visible compatible model.";
    goal.dispatchEvent(new Event("input", { bubbles: true }));
    await waitFor(() => queryButton(host, "Send")?.disabled === false);
    queryButton(host, "Send")?.click();
    await waitFor(() => submitModelOnlyRun.mock.calls.length === 1);
    expect(submitModelOnlyRun.mock.calls[0]?.[0].intent.modelId).toBe("gpt-5.5");
  });

  test("fails closed when the account catalog has no adapter-compatible inference model", async () => {
    const submitModelOnlyRun = vi.fn<AgenticViewOperations["submitModelOnlyRun"]>();
    const inspectModelOnlyRunAuthority = vi.fn<
      AgenticViewOperations["inspectModelOnlyRunAuthority"]
    >();
    const { host } = await renderAgentic({
      submitModelOnlyRun,
      inspectModelOnlyRunAuthority,
      listProviderAccountModels: vi.fn(async () => ({
        state: "ready" as const,
        reason: null,
        requestedProviderId: MODEL_PROVIDER,
        providerId: MODEL_PROVIDER,
        providerPluginId: MODEL_PLUGIN,
        capabilityName: "model.infer",
        providerClass: "cloud_api",
        dataEgressClass: "external_provider",
        connectionTypeId: "ai.branespace.provider.openai.connection.account",
        providerArtifactDigest: `sha256:${"d".repeat(64)}`,
        models: [
          {
            modelId: "text-embedding-3-small",
            classification: "account_available" as const,
            ownedBy: "openai",
            createdAt: 1,
          },
        ],
      })),
    });

    const model = await waitForElement<HTMLSelectElement>(
      host,
      ".agentic-field--model select",
    );
    expect(model.value).toBe("");
    expect(host.textContent).toContain(
      "The configured account exposes no inference model supported by this adapter.",
    );
    const goal = await waitForElement<HTMLTextAreaElement>(host, "textarea");
    goal.value = "This must not run.";
    goal.dispatchEvent(new Event("input", { bubbles: true }));
    expect(queryButton(host, "Send")?.disabled).toBe(true);
    expect(inspectModelOnlyRunAuthority).not.toHaveBeenCalled();
    expect(submitModelOnlyRun).not.toHaveBeenCalled();
  });

  test("requires an explicit durable authorization and never runs as a grant side effect", async () => {
    const submitModelOnlyRun = vi.fn<AgenticViewOperations["submitModelOnlyRun"]>();
    const grantModelOnlyRunAuthority = vi
      .fn<AgenticViewOperations["grantModelOnlyRunAuthority"]>()
      .mockResolvedValue(authority("grant", "active"));
    const { host } = await renderAgentic({
      submitModelOnlyRun,
      inspectModelOnlyRunAuthority: vi.fn(async () => authority("inspect", "missing")),
      grantModelOnlyRunAuthority,
    });

    await waitFor(() => queryButton(host, "Authorize this profile")?.hidden === false);
    const profile = await waitForElement<HTMLSelectElement>(
      host,
      ".agentic-field--profile select",
    );
    const model = await waitForElement<HTMLSelectElement>(
      host,
      ".agentic-field--model select",
    );
    const authorityPrompt = await waitForElement<HTMLDetailsElement>(
      host,
      ".agentic-run-details",
    );
    expect(profile.closest(".agentic-session-bar")).toBeNull();
    expect(profile.closest(".agentic-composer")).not.toBeNull();
    const composerEnd = profile.closest(".agentic-composer-footer__end");
    expect(composerEnd).not.toBeNull();
    expect(model.closest(".agentic-composer-footer__end")).toBe(composerEnd);
    expect(Array.from(composerEnd?.querySelectorAll("select") ?? [])).toEqual([
      profile,
      model,
    ]);
    expect(authorityPrompt.hidden).toBe(false);
    expect(authorityPrompt.querySelector("summary")?.textContent).toBe(
      "Authorization required",
    );
    expect(authorityPrompt.textContent).toContain(
      "prior completed-turn text to be sent to the exact selected provider",
    );
    expect(authorityPrompt.textContent).toContain(
      "Prior attachments are excluded from that history",
    );
    expect(authorityPrompt.textContent).toContain(
      "conversation-history grant persists until revoked",
    );
    expect(host.textContent).not.toContain("Profile & authorization");
    const goal = await waitForElement<HTMLTextAreaElement>(host, "textarea");
    expect(goal.rows).toBe(2);
    goal.value = "Wait until I explicitly run.";
    goal.dispatchEvent(new Event("input", { bubbles: true }));
    expect(queryButton(host, "Send")?.disabled).toBe(true);

    queryButton(host, "Authorize this profile")?.click();
    await waitFor(() => grantModelOnlyRunAuthority.mock.calls.length === 1);
    await waitFor(() => queryButton(host, "Send")?.disabled === false);
    expect(submitModelOnlyRun).not.toHaveBeenCalled();
    expect(host.textContent).toContain("Authorized for this exact profile");
    expect(authorityPrompt.hidden).toBe(false);
    expect(authorityPrompt.open).toBe(true);
    expect(authorityPrompt.querySelector("summary")?.textContent).toBe(
      "Conversation-history access active",
    );
    expect(
      queryButton(host, "Revoke conversation-history access")?.hidden,
    ).toBe(false);
    expect(host.textContent).toContain(
      "leaves the separate leaf-model authorization active",
    );
  });

  test("revokes only conversation-history authority through an explicit safe action", async () => {
    const submitModelOnlyRun = vi.fn<AgenticViewOperations["submitModelOnlyRun"]>();
    const revokeModelOnlyRunAuthority = vi
      .fn<AgenticViewOperations["revokeModelOnlyRunAuthority"]>()
      .mockResolvedValue(historyRevokedAuthority());
    const { host } = await renderAgentic({
      submitModelOnlyRun,
      revokeModelOnlyRunAuthority,
    });

    const revoke = await waitForElement<HTMLButtonElement>(
      host,
      ".agentic-history-authority-revoke",
    );
    await waitFor(() => revoke.hidden === false);
    revoke.click();

    await waitFor(() => revokeModelOnlyRunAuthority.mock.calls.length === 1);
    expect(
      revokeModelOnlyRunAuthority.mock.calls[0]?.[0].selection.executionProfile,
    ).toBe("agent.run.single_move.conversation_history.model_only.v1");
    await waitFor(
      () => queryButton(host, "Authorize this profile")?.hidden === false,
    );
    expect(revoke.hidden).toBe(true);
    expect(queryButton(host, "Send")?.disabled).toBe(true);
    expect(submitModelOnlyRun).not.toHaveBeenCalled();
    expect(host.textContent).toContain("Authorization required");
    expect(host.textContent).toContain("Leaf-model authorization: active");
    expect(host.textContent).toContain(
      "Conversation-history authorization: revoked",
    );
  });

  test("reconciles one ambiguous history revoke without exposing private failure text", async () => {
    const privateFailureText = "credential-and-private-history-must-not-render";
    const revokeModelOnlyRunAuthority = vi
      .fn<AgenticViewOperations["revokeModelOnlyRunAuthority"]>()
      .mockRejectedValueOnce(new ApiClientError(privateFailureText, "network"));
    const inspectModelOnlyRunAuthority = vi
      .fn<AgenticViewOperations["inspectModelOnlyRunAuthority"]>()
      .mockResolvedValueOnce(authority("inspect", "active"))
      .mockResolvedValueOnce(historyRevokedAuthority());
    const { host } = await renderAgentic({
      inspectModelOnlyRunAuthority,
      revokeModelOnlyRunAuthority,
    });

    const revoke = await waitForElement<HTMLButtonElement>(
      host,
      ".agentic-history-authority-revoke",
    );
    await waitFor(() => revoke.hidden === false);
    revoke.click();

    await waitFor(() => inspectModelOnlyRunAuthority.mock.calls.length === 2);
    expect(revokeModelOnlyRunAuthority).toHaveBeenCalledTimes(1);
    expect(host.textContent).toContain(
      "current state was reconciled after an uncertain response",
    );
    expect(host.textContent).not.toContain(privateFailureText);
    expect(queryButton(host, "Send")?.disabled).toBe(true);
  });

  test("fails a rejected history revoke visibly without exposing private failure text", async () => {
    const privateFailureText = "secret-provider-payload-must-not-render";
    const revokeModelOnlyRunAuthority = vi
      .fn<AgenticViewOperations["revokeModelOnlyRunAuthority"]>()
      .mockRejectedValueOnce(new ApiClientError(privateFailureText, "http", 409));
    const { host } = await renderAgentic({ revokeModelOnlyRunAuthority });

    const revoke = await waitForElement<HTMLButtonElement>(
      host,
      ".agentic-history-authority-revoke",
    );
    await waitFor(() => revoke.hidden === false);
    revoke.click();

    await waitFor(() => host.textContent?.includes("HTTP 409") === true);
    expect(revokeModelOnlyRunAuthority).toHaveBeenCalledTimes(1);
    expect(host.textContent).toContain("Core rejected the command");
    expect(host.textContent).not.toContain(privateFailureText);
    expect(queryButton(host, "Send")?.disabled).toBe(true);
  });

  test("reinspects conjunctive history authority across both attachment-profile transitions", async () => {
    const importedFile = new File(["bounded context"], "context.txt", {
      type: "text/plain",
    });
    const inspectModelOnlyRunAuthority = vi.fn<
      AgenticViewOperations["inspectModelOnlyRunAuthority"]
    >(async ({ selection }) =>
      authority(
        "inspect",
        "missing",
        selection.modelId,
        selection.executionProfile,
      ),
    );
    const grantModelOnlyRunAuthority = vi.fn<
      AgenticViewOperations["grantModelOnlyRunAuthority"]
    >(async ({ selection }) =>
      authority(
        "grant",
        "active",
        selection.modelId,
        selection.executionProfile,
      ),
    );
    const { host } = await renderAgentic({
      inspectModelOnlyRunAuthority,
      grantModelOnlyRunAuthority,
      importLocalArtifact: vi.fn(async ({ input }) =>
        completedArtifactImport(input.content),
      ),
    });

    const goal = await waitForElement<HTMLTextAreaElement>(host, "textarea");
    goal.value = "Use the bounded conversation.";
    goal.dispatchEvent(new Event("input", { bubbles: true }));
    await waitFor(() => queryButton(host, "Authorize this profile")?.hidden === false);
    expect(inspectModelOnlyRunAuthority.mock.calls[0]?.[0].selection.executionProfile)
      .toBe("agent.run.single_move.conversation_history.model_only.v1");
    expect(host.textContent).toContain(
      "prior completed-turn text to be sent to the exact selected provider",
    );
    expect(host.textContent).toContain("Prior attachments are excluded from that history");
    expect(host.textContent).toContain("conversation-history grant persists until revoked");
    expect(queryButton(host, "Send")?.disabled).toBe(true);

    queryButton(host, "Authorize this profile")?.click();
    await waitFor(() => grantModelOnlyRunAuthority.mock.calls.length === 1);
    await waitFor(() => queryButton(host, "Send")?.disabled === false);

    const attachments = await waitForElement<HTMLInputElement>(
      host,
      'input[type="file"]',
    );
    Object.defineProperty(attachments, "files", {
      configurable: true,
      value: [importedFile],
    });
    attachments.dispatchEvent(new Event("change", { bubbles: true }));

    await waitFor(() => inspectModelOnlyRunAuthority.mock.calls.length === 2);
    expect(inspectModelOnlyRunAuthority.mock.calls[1]?.[0].selection.executionProfile)
      .toBe("agent.run.single_move.conversation_history.contextual.v1");
    expect(queryButton(host, "Send")?.disabled).toBe(true);
    await waitFor(() => queryButton(host, "Authorize this profile")?.hidden === false);
    expect(host.textContent).toContain(
      "prior completed-turn text to be sent to the exact selected provider",
    );
    expect(host.textContent).toContain("Prior attachments are excluded from that history");
    expect(host.textContent).toContain("conversation-history grant persists until revoked");

    queryButton(host, "Authorize this profile")?.click();
    await waitFor(() => grantModelOnlyRunAuthority.mock.calls.length === 2);
    const consent = await waitForElement<HTMLInputElement>(
      host,
      ".agentic-attachment-consent__input",
    );
    consent.checked = true;
    consent.dispatchEvent(new Event("change", { bubbles: true }));
    await waitFor(() => queryButton(host, "Send")?.disabled === false);

    host.querySelector<HTMLButtonElement>(".agentic-attachment-remove")?.click();
    await waitFor(() => inspectModelOnlyRunAuthority.mock.calls.length === 3);
    expect(inspectModelOnlyRunAuthority.mock.calls[2]?.[0].selection.executionProfile)
      .toBe("agent.run.single_move.conversation_history.model_only.v1");
    expect(queryButton(host, "Send")?.disabled).toBe(true);
    await waitFor(() => queryButton(host, "Authorize this profile")?.hidden === false);
  });

  test("does not select a profile by ordering when Core has no default", async () => {
    const inspect = vi.fn<AgenticViewOperations["inspectModelOnlyRunAuthority"]>();
    const { host } = await renderAgentic({
      catalog: { defaultPresetId: null, presets: [preset()] },
      inspectModelOnlyRunAuthority: inspect,
    });

    await waitFor(() => host.textContent?.includes("No run profile selected"));
    expect(
      host.querySelector<HTMLSelectElement>(".agentic-field--profile select")?.value,
    ).toBe("");
    expect(queryButton(host, "Send")?.disabled).toBe(true);
    expect(inspect).not.toHaveBeenCalled();
  });

  test("explains lost trusted-session authority instead of claiming no profile exists", async () => {
    const { host } = await renderAgenticWithoutCommands();

    await waitFor(() => host.textContent?.includes("could not reattach"));
    const profile = await waitForElement<HTMLSelectElement>(
      host,
      ".agentic-field--profile select",
    );
    const goal = await waitForElement<HTMLTextAreaElement>(host, "textarea");
    expect(profile.disabled).toBe(true);
    expect(profile.options[0]?.textContent).toBe("Trusted Shell session unavailable");
    expect(goal.disabled).toBe(true);
    expect(host.textContent).not.toContain(
      "No profile is selected implicitly when Core has no default",
    );
  });

  test("preserves an unavailable default and explains why without substituting", async () => {
    const inspect = vi.fn<AgenticViewOperations["inspectModelOnlyRunAuthority"]>();
    const unavailable = preset({
      availability: "unavailable",
      availabilityReason: "Configured model is not currently advertised.",
    });
    const { host } = await renderAgentic({
      catalog: { defaultPresetId: PRESET_ID, presets: [unavailable] },
      inspectModelOnlyRunAuthority: inspect,
    });

    await waitFor(() =>
      host.textContent?.includes("Configured model is not currently advertised."),
    );
    expect(
      host.querySelector<HTMLSelectElement>(".agentic-field--profile select")?.value,
    ).toBe(PRESET_ID);
    expect(queryButton(host, "Send")?.disabled).toBe(true);
    expect(inspect).not.toHaveBeenCalled();
    expect(host.textContent).toContain("Profile unavailable");
    expect(host.textContent).toContain("Run profile unavailable");
    expect(host.textContent).toContain(
      "This is a runtime-binding problem, not an authorization decision.",
    );
    expect(host.textContent).not.toContain(
      "Core requires an explicit decision for this exact profile",
    );
    expect(queryButton(host, "Authorize this profile")?.hidden).toBe(true);
  });

  test("keeps the saved model visible and revalidates a per-run override when the saved model is unavailable", async () => {
    const inspectModelOnlyRunAuthority = vi.fn(
      async ({ selection }: Parameters<AgenticViewOperations["inspectModelOnlyRunAuthority"]>[0]) =>
        authority("inspect", "active", selection.modelId),
    );
    const unavailable = preset({
      availability: "unavailable",
      availabilityReason: "The selected model is unavailable from the exact provider.",
    });
    const { host } = await renderAgentic({
      catalog: { defaultPresetId: PRESET_ID, presets: [unavailable] },
      inspectModelOnlyRunAuthority,
      listModelOptions: vi.fn(async () => ({
        ...defaultModelOptions(),
        options: [{ modelId: "gpt-5.5", availability: "available" }],
      })),
    });

    const model = await waitForElement<HTMLSelectElement>(
      host,
      ".agentic-field--model select",
    );
    await waitFor(() => model.options.length === 2);
    expect(Array.from(model.options).map((item) => item.textContent)).toEqual([
      "gpt-5.6 · saved default",
      "gpt-5.5",
    ]);
    expect(model.value).toBe("gpt-5.6");
    expect(model.disabled).toBe(false);

    model.value = "gpt-5.5";
    model.dispatchEvent(new Event("change", { bubbles: true }));

    await waitFor(() =>
      host.textContent?.includes("Model gpt-5.5 · this run only"),
    );
    await waitFor(() => inspectModelOnlyRunAuthority.mock.calls.length === 1);
    expect(inspectModelOnlyRunAuthority).toHaveBeenCalledWith({
      selection: expect.objectContaining({ modelId: "gpt-5.5" }),
      signal: expect.any(AbortSignal),
    });
  });

  test("imports selected files and submits exact durable selectors after per-turn confirmation", async () => {
    const submitModelOnlyRun = vi
      .fn<AgenticViewOperations["submitModelOnlyRun"]>()
      .mockResolvedValue(completedSubmission());
    const importedFile = new File(["local image bytes"], "workspace.png", {
      type: "image/png",
    });
    const objectUrls = mockObjectUrls();
    disposers.push(objectUrls.disposable);
    const importLocalArtifact = vi
      .fn<AgenticViewOperations["importLocalArtifact"]>()
      .mockResolvedValue(completedArtifactImport(importedFile));
    const { host, operations } = await renderAgentic({
      importLocalArtifact,
      submitModelOnlyRun,
    });

    const goal = await waitForElement<HTMLTextAreaElement>(host, "textarea");
    goal.value = "Inspect the selected image.";
    goal.dispatchEvent(new Event("input", { bubbles: true }));
    await waitFor(() => queryButton(host, "Send")?.disabled === false);

    const attachments = await waitForElement<HTMLInputElement>(
      host,
      'input[type="file"]',
    );
    Object.defineProperty(attachments, "files", {
      configurable: true,
      value: [importedFile],
    });
    attachments.dispatchEvent(new Event("change", { bubbles: true }));

    await waitFor(() => importLocalArtifact.mock.calls.length === 1);
    expect(importLocalArtifact).toHaveBeenCalledWith({
      input: {
        content: importedFile,
        displayName: "workspace.png",
        mediaType: "image/png",
      },
      signal: expect.any(AbortSignal),
    });
    await waitFor(() => host.textContent?.includes("1 file was stored locally"));
    expect(host.textContent).toContain("workspace.png");
    expect(objectUrls.create).toHaveBeenCalledWith(importedFile);
    const preview = host.querySelector<HTMLImageElement>(
      ".agentic-attachment-preview__image",
    );
    expect(preview?.getAttribute("src")).toBe("blob:workspace-preview");
    expect(preview?.closest(".agentic-attachment-item")?.getAttribute("title"))
      .toContain("image/png");
    expect(queryButton(host, "Send")?.disabled).toBe(true);
    const consent = await waitForElement<HTMLInputElement>(
      host,
      ".agentic-attachment-consent__input",
    );
    expect(host.textContent).toContain("Send the selected file to OpenAI for this turn.");
    consent.checked = true;
    consent.dispatchEvent(new Event("change", { bubbles: true }));
    await waitFor(() => queryButton(host, "Send")?.disabled === false);
    queryButton(host, "Send")?.click();

    await waitFor(() => submitModelOnlyRun.mock.calls.length === 1);
    expect(operations.submitAgentSessionTurn).toHaveBeenCalledWith({
      sessionId: SESSION_ID,
      presetId: PRESET_ID,
      presetRevision: `rev_${"b".repeat(32)}`,
      modelId: MODEL_ID,
      goalTextBlocks: ["Inspect the selected image."],
      attachments: [completedArtifactImport(importedFile).artifact],
      attachmentEgressConfirmed: true,
      signal: expect.any(AbortSignal),
    });
    await waitFor(() => host.querySelector(".agentic-attachment-item") === null);
    expect(objectUrls.revoke).toHaveBeenCalledWith("blob:workspace-preview");
    expect(host.textContent).toContain("workspace.png");
    expect(host.querySelector(".agentic-turn-attachment")?.getAttribute("title"))
      .toContain("image/png");
  });

  test("locks the view after an uncertain run outcome and never submits twice", async () => {
    const submitModelOnlyRun = vi
      .fn<AgenticViewOperations["submitModelOnlyRun"]>()
      .mockResolvedValue({
        state: "outcome_unknown",
        attemptId: "attempt-unknown",
        result: null,
      });
    const { host } = await renderAgentic({ submitModelOnlyRun });

    const goal = await waitForElement<HTMLTextAreaElement>(host, "textarea");
    goal.value = "Do not retry this effect.";
    goal.dispatchEvent(new Event("input", { bubbles: true }));
    await waitFor(() => queryButton(host, "Send")?.disabled === false);
    queryButton(host, "Send")?.click();

    await waitFor(() => host.textContent?.includes("acceptance response was uncertain"));
    const locked = queryButton(host, "Locked pending reconciliation");
    expect(locked?.disabled).toBe(true);
    host.querySelector("form")?.dispatchEvent(
      new SubmitEvent("submit", { bubbles: true, cancelable: true }),
    );
    await Promise.resolve();
    expect(submitModelOnlyRun).toHaveBeenCalledTimes(1);
  });

  test("reconciles a confirmed acceptance without presenting it as uncertain", async () => {
    const acceptedTurn = completedSessionTurn(
      ["Keep the accepted message."],
      completedSubmission(),
    );
    const acceptedSession = sessionWithTurn(emptySession(), acceptedTurn);
    const getAgentSession = vi
      .fn<NonNullable<AgenticViewOperations["getAgentSession"]>>()
      .mockResolvedValueOnce(emptySession())
      .mockResolvedValue(acceptedSession);
    const submitAgentSessionTurn = vi
      .fn<NonNullable<AgenticViewOperations["submitAgentSessionTurn"]>>()
      .mockRejectedValue(
        new ApiClientError("accepted projection unavailable", "invalid_json", 202),
      );
    const { host } = await renderAgentic({
      getAgentSession,
      submitAgentSessionTurn,
    });

    const goal = await waitForElement<HTMLTextAreaElement>(host, "textarea");
    goal.value = "Keep the accepted message.";
    goal.dispatchEvent(new Event("input", { bubbles: true }));
    await waitFor(() => queryButton(host, "Send")?.disabled === false);
    queryButton(host, "Send")?.click();

    await waitFor(() => host.textContent?.includes("Keep the accepted message."));
    expect(host.textContent).not.toContain("acceptance response was uncertain");
    expect(submitAgentSessionTurn).toHaveBeenCalledTimes(1);
    expect(getAgentSession.mock.calls.length).toBeGreaterThanOrEqual(2);
  });

  test("keeps a newer terminal stream snapshot after an older reconciliation read fails", async () => {
    const failedTurn: AgentSessionTurn = {
      ...completedSessionTurn(
        ["Keep the durable terminal result."],
        completedSubmission(),
      ),
      state: "failed",
      outputMessageId: null,
      outputTextBlocks: [],
      reasonCode: "agent_run_failed",
      reason: "The Agent Run did not complete successfully.",
    };
    const failedSession = sessionWithTurn(emptySession(), failedTurn);
    let rejectReconciliation: ((reason?: unknown) => void) | undefined;
    const reconciliation = new Promise<AgentSessionView>((_resolve, reject) => {
      rejectReconciliation = reject;
    });
    const getAgentSession = vi
      .fn<NonNullable<AgenticViewOperations["getAgentSession"]>>()
      .mockResolvedValueOnce(emptySession())
      .mockImplementationOnce(() => reconciliation);
    let publishSnapshot: ((snapshot: AgentSessionView) => void) | undefined;
    const streamAgentSession = vi.fn<
      NonNullable<AgenticViewOperations["streamAgentSession"]>
    >(async (options) => {
      publishSnapshot = options.onSnapshot;
      await waitForAbort(options.signal);
    });
    const submitAgentSessionTurn = vi
      .fn<NonNullable<AgenticViewOperations["submitAgentSessionTurn"]>>()
      .mockRejectedValue(
        new ApiClientError("accepted response lost", "network"),
      );
    const { host } = await renderAgentic({
      getAgentSession,
      streamAgentSession,
      submitAgentSessionTurn,
    });

    const goal = await waitForElement<HTMLTextAreaElement>(host, "textarea");
    goal.value = "Keep the durable terminal result.";
    goal.dispatchEvent(new Event("input", { bubbles: true }));
    await waitFor(() => queryButton(host, "Send")?.disabled === false);
    queryButton(host, "Send")?.click();
    await waitFor(() => getAgentSession.mock.calls.length === 2);
    await waitFor(() => publishSnapshot !== undefined);

    publishSnapshot?.(failedSession);
    await waitFor(() =>
      host.textContent?.includes("The Agent Run did not complete successfully."),
    );
    rejectReconciliation?.(new ApiClientError("offline", "network"));

    await waitFor(() => goal.disabled === false);
    expect(
      host.querySelector(".agentic-session-status")?.textContent,
    ).toBe("");
    expect(host.textContent).not.toContain("Reconnecting…");
    expect(submitAgentSessionTurn).toHaveBeenCalledTimes(1);
  });

  test("cancels a scheduled recovery poll when a half-open stream resumes", async () => {
    const failedTurn: AgentSessionTurn = {
      ...completedSessionTurn(
        ["Recover this durable conversation."],
        completedSubmission(),
      ),
      state: "failed",
      outputMessageId: null,
      outputTextBlocks: [],
      reasonCode: "agent_run_failed",
      reason: "The Agent Run did not complete successfully.",
    };
    const getAgentSession = vi
      .fn<NonNullable<AgenticViewOperations["getAgentSession"]>>()
      .mockResolvedValueOnce(emptySession())
      .mockRejectedValueOnce(new ApiClientError("offline", "network"));
    let publishSnapshot: ((snapshot: AgentSessionView) => void) | undefined;
    const streamAgentSession = vi.fn<
      NonNullable<AgenticViewOperations["streamAgentSession"]>
    >(async (options) => {
      publishSnapshot = options.onSnapshot;
      await waitForAbort(options.signal);
    });
    const submitAgentSessionTurn = vi
      .fn<NonNullable<AgenticViewOperations["submitAgentSessionTurn"]>>()
      .mockRejectedValue(
        new ApiClientError("accepted response lost", "network"),
      );
    const clearTimeout = vi.spyOn(window, "clearTimeout");
    try {
      const { host } = await renderAgentic({
        getAgentSession,
        streamAgentSession,
        submitAgentSessionTurn,
      });

      const goal = await waitForElement<HTMLTextAreaElement>(host, "textarea");
      goal.value = "Recover this durable conversation.";
      goal.dispatchEvent(new Event("input", { bubbles: true }));
      await waitFor(() => queryButton(host, "Send")?.disabled === false);
      queryButton(host, "Send")?.click();
      await waitFor(
        () => queryButton(host, "Locked pending reconciliation") !== undefined,
      );
      await waitFor(() => publishSnapshot !== undefined);
      expect(host.textContent).toContain("Reconnecting…");
      const clearCountBeforeSnapshot = clearTimeout.mock.calls.length;

      publishSnapshot?.(sessionWithTurn(emptySession(), failedTurn));

      await waitFor(() => goal.disabled === false);
      expect(clearTimeout.mock.calls.length).toBeGreaterThan(
        clearCountBeforeSnapshot,
      );
      expect(host.textContent).not.toContain("Reconnecting…");
      expect(submitAgentSessionTurn).toHaveBeenCalledTimes(1);
    } finally {
      clearTimeout.mockRestore();
    }
  });

  test("retries a failed active durable read at the 750 ms fallback cadence", async () => {
    const completed = completedSessionTurn(
      ["Preserve the last-known durable state."],
      completedSubmission(),
    );
    const selectedSession = sessionWithTurn(emptySession(), {
      ...completed,
      state: "running",
      revision: 2,
      outputMessageId: null,
      outputTextBlocks: [],
      reasonCode: "dispatch_started",
      reason: "Core started durable turn execution.",
      terminalAt: null,
    });
    const getAgentSession = vi
      .fn<NonNullable<AgenticViewOperations["getAgentSession"]>>()
      .mockResolvedValueOnce(selectedSession)
      .mockRejectedValueOnce(new ApiClientError("offline", "network"))
      .mockResolvedValue(selectedSession);
    const streamAgentSession = vi.fn<
      NonNullable<AgenticViewOperations["streamAgentSession"]>
    >(async ({ signal }) => waitForAbort(signal));
    vi.useFakeTimers();
    try {
      const rendered = renderAgentic({
        getAgentSession,
        streamAgentSession,
      });
      await vi.advanceTimersByTimeAsync(250);
      const { host } = await rendered;
      expect(getAgentSession).toHaveBeenCalledTimes(1);
      expect(streamAgentSession).toHaveBeenCalledTimes(1);

      host.querySelector<HTMLButtonElement>(
        ".agentic-history-card button",
      )?.click();
      await vi.advanceTimersByTimeAsync(0);
      expect(getAgentSession).toHaveBeenCalledTimes(2);
      expect(host.textContent).toContain("Reconnecting…");

      await vi.advanceTimersByTimeAsync(749);
      expect(getAgentSession).toHaveBeenCalledTimes(2);
      await vi.advanceTimersByTimeAsync(1);
      expect(getAgentSession).toHaveBeenCalledTimes(3);
    } finally {
      vi.useRealTimers();
    }
  });

  test("keeps the last conversation visible while a background sync reconnects", async () => {
    const durable = sessionWithTurn(
      emptySession(),
      completedSessionTurn(["Already durable."], completedSubmission()),
    );
    const getAgentSession = vi
      .fn<NonNullable<AgenticViewOperations["getAgentSession"]>>()
      .mockResolvedValueOnce(durable)
      .mockRejectedValue(new ApiClientError("offline", "network"));
    const { host } = await renderAgentic({ getAgentSession });
    await waitFor(() => host.textContent?.includes("Already durable."));

    host.querySelector<HTMLButtonElement>(".agentic-history-card button")?.click();
    await waitFor(() => host.textContent?.includes("Reconnecting…"));

    expect(host.textContent).toContain("Already durable.");
    expect(host.textContent).not.toContain("Syncing conversation");
    expect(host.textContent).not.toContain("bounded Core query");
  });
});

interface RenderOptions {
  readonly catalog?: ModelOnlyCompositionPresetCatalog;
  readonly durableSession?: AgentSessionView;
  readonly importLocalArtifact?: AgenticViewOperations["importLocalArtifact"];
  readonly submitModelOnlyRun?: AgenticViewOperations["submitModelOnlyRun"];
  readonly inspectModelOnlyRunAuthority?: AgenticViewOperations["inspectModelOnlyRunAuthority"];
  readonly grantModelOnlyRunAuthority?: AgenticViewOperations["grantModelOnlyRunAuthority"];
  readonly revokeModelOnlyRunAuthority?: AgenticViewOperations["revokeModelOnlyRunAuthority"];
  readonly listModelOptions?: AgenticViewOperations["listModelOptions"];
  readonly listProviderAccountModels?: AgenticViewOperations["listProviderAccountModels"];
  readonly cancelAgentSessionTurn?: AgenticViewOperations["cancelAgentSessionTurn"];
  readonly streamAgentSession?: AgenticViewOperations["streamAgentSession"];
  readonly getAgentSession?: AgenticViewOperations["getAgentSession"];
  readonly getAgentSessionTurn?: AgenticViewOperations["getAgentSessionTurn"];
  readonly submitAgentSessionTurn?: AgenticViewOperations["submitAgentSessionTurn"];
  readonly querySpatialSemanticNeighborhood?: AgenticViewOperations["querySpatialSemanticNeighborhood"];
  readonly onForkResponse?: AgenticModuleBindings["onForkResponse"];
  readonly subscribeAgentSessionSummary?: AgenticModuleBindings["subscribeAgentSessionSummary"];
  readonly subscribeCoreConfigurationInvalidation?: AgenticModuleBindings["subscribeCoreConfigurationInvalidation"];
  readonly subscribeSpatialCandidateCorpusInvalidation?: AgenticModuleBindings["subscribeSpatialCandidateCorpusInvalidation"];
  readonly subscribeSemanticNavigationTargets?: AgenticModuleBindings["subscribeSemanticNavigationTargets"];
}

async function renderAgentic(options: RenderOptions = {}) {
  let durableSession = options.durableSession ?? emptySession();
  const submitLegacy =
    options.submitModelOnlyRun ?? vi.fn(async () => completedSubmission());
  const operations: AgenticViewOperations = {
    importLocalArtifact:
      options.importLocalArtifact ??
      vi.fn(async ({ input }) => completedArtifactImport(input.content)),
    listModelOnlyCompositionPresets: vi.fn(async () =>
      options.catalog ?? defaultCatalog(),
    ),
    inspectModelOnlyRunAuthority:
      options.inspectModelOnlyRunAuthority ??
      vi.fn(async ({ selection }) =>
        authority(
          "inspect",
          "active",
          selection.modelId,
          selection.executionProfile,
        ),
      ),
    grantModelOnlyRunAuthority:
      options.grantModelOnlyRunAuthority ??
      vi.fn(async ({ selection }) =>
        authority(
          "grant",
          "active",
          selection.modelId,
          selection.executionProfile,
        ),
      ),
    revokeModelOnlyRunAuthority:
      options.revokeModelOnlyRunAuthority ??
      vi.fn(async ({ selection }) =>
        historyRevokedAuthority(selection.modelId, selection.executionProfile),
      ),
    listModelOptions:
      options.listModelOptions ?? vi.fn(async () => defaultModelOptions()),
    listProviderAccountModels:
      options.listProviderAccountModels ??
      vi.fn(async (providerId) => ({
        state: "unavailable" as const,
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
    submitModelOnlyRun: submitLegacy,
    listDurableModelOnlyRuns: vi.fn(async () => emptyHistory()),
    listAgentSessions: vi.fn(async () => ({
      sessions: [durableSession.summary],
    })),
    createAgentSession: vi.fn(async () => ({
      session: durableSession.summary,
      duplicate: false,
    })),
    getAgentSession:
      options.getAgentSession ?? vi.fn(async () => durableSession),
    getAgentSessionTurn: options.getAgentSessionTurn,
    submitAgentSessionTurn: options.submitAgentSessionTurn ?? vi.fn(async (submission) => {
      const legacy = await submitLegacy({
        intent: {
          agentProviderId: AGENT_PROVIDER,
          modelProviderId: MODEL_PROVIDER,
          modelId: submission.modelId ?? MODEL_ID,
          goal: submission.goalTextBlocks.join("\n"),
        },
        signal: submission.signal,
      });
      if (legacy.state === "outcome_unknown") {
        throw new Error("lost durable acceptance response");
      }
      const turn = {
        ...completedSessionTurn(submission.goalTextBlocks, legacy),
        attachments: (submission.attachments ?? []).map(
          (attachment: ImportedLocalArtifact, index: number) => ({
          ...attachment,
          position: index + 1,
          }),
        ),
        attachmentEgressConfirmed: submission.attachmentEgressConfirmed ?? false,
      };
      durableSession = sessionWithTurn(durableSession, turn);
      return { turn, duplicate: false };
    }),
    cancelAgentSessionTurn: options.cancelAgentSessionTurn,
    streamAgentSession: options.streamAgentSession,
    querySpatialSemanticNeighborhood:
      options.querySpatialSemanticNeighborhood,
  };
  const commands: AgenticHostOperations = {
    sessionWorkspace: {
      waitForAgentSessionCorpusRevision: async ({ afterRevision }) => ({
        revision: afterRevision,
        changed: false,
      }),
      listAgentSessions: async () => ({ sessions: [durableSession.summary] }),
      createAgentSession: async () => ({
        session: durableSession.summary,
        duplicate: false,
      }),
      renameAgentSession: async () => ({
        session: durableSession.summary,
        duplicate: false,
      }),
      archiveAgentSession: async () => ({
        session: { ...durableSession.summary, archived: true },
        duplicate: false,
      }),
      restoreAgentSession: async () => ({
        session: durableSession.summary,
        duplicate: false,
      }),
    },
    bindAgenticView: vi.fn(() => operations),
  };
  const runtime: AgenticRuntimeOperations = {
    listProviders: vi.fn(),
  };
  const module = createAgenticModule({
    runtime,
    commands,
    onForkResponse: options.onForkResponse,
    subscribeAgentSessionSummary: options.subscribeAgentSessionSummary,
    subscribeCoreConfigurationInvalidation:
      options.subscribeCoreConfigurationInvalidation,
    subscribeSpatialCandidateCorpusInvalidation:
      options.subscribeSpatialCandidateCorpusInvalidation,
    subscribeSemanticNavigationTargets:
      options.subscribeSemanticNavigationTargets,
  });
  const moduleRuntime = await module.activate(moduleContext());
  disposers.push(moduleRuntime);
  let spatialSurface: AgenticSpatialSurfaceV1 | undefined;
  const context = viewContext();
  context.extensions.createOutlet = (descriptor) => {
    spatialSurface = descriptor.getSnapshot() as AgenticSpatialSurfaceV1;
    return { dispose() {} };
  };
  const controller = await moduleRuntime.createView(
    AGENTIC_WORKSPACE_CONTRIBUTION_ID,
    context,
  );
  disposers.push(controller);
  const host = document.createElement("div");
  document.body.append(host);
  const mounted = await controller.mount(host, context);
  if (mounted !== undefined) disposers.push(mounted);
  await controller.activate?.();
  await waitFor(() => host.textContent?.includes("OpenAI inference — gpt-5.6"));
  return {
    host,
    operations,
    controller,
    getSpatialSurface() {
      if (spatialSurface === undefined) {
        throw new Error("Agentic spatial surface was not mounted.");
      }
      return spatialSurface;
    },
  };
}

async function disposeRenderedAgenticViews(): Promise<void> {
  for (const disposable of disposers.splice(0).reverse()) {
    await disposable.dispose();
  }
}

async function renderAgenticWithoutCommands() {
  const runtime: AgenticRuntimeOperations = { listProviders: vi.fn() };
  const module = createAgenticModule({ runtime, commands: undefined });
  const moduleRuntime = await module.activate(moduleContext());
  disposers.push(moduleRuntime);
  const controller = await moduleRuntime.createView(
    AGENTIC_WORKSPACE_CONTRIBUTION_ID,
    viewContext(),
  );
  disposers.push(controller);
  const host = document.createElement("div");
  document.body.append(host);
  const mounted = await controller.mount(host, viewContext());
  if (mounted !== undefined) disposers.push(mounted);
  return { host };
}

function defaultCatalog(): ModelOnlyCompositionPresetCatalog {
  return { defaultPresetId: PRESET_ID, presets: [preset()] };
}

function preset(
  overrides: Partial<ModelOnlyCompositionPreset> = {},
): ModelOnlyCompositionPreset {
  return {
    presetId: PRESET_ID,
    displayName: "OpenAI inference — gpt-5.6",
    agentProviderId: AGENT_PROVIDER,
    agentProviderPluginId: AGENT_PLUGIN,
    modelProviderId: MODEL_PROVIDER,
    modelProviderPluginId: MODEL_PLUGIN,
    modelId: MODEL_ID,
    revision: `rev_${"b".repeat(32)}`,
    availability: "available",
    availabilityReason: null,
    ...overrides,
  };
}

function authority(
  operation: ModelOnlyRunAuthority["operation"],
  state: ModelOnlyRunAuthority["state"],
  modelId = MODEL_ID,
  executionProfile: AgentSessionExecutionProfile =
    "agent.run.single_move.conversation_history.model_only.v1",
): ModelOnlyRunAuthority {
  return {
    operation,
    state,
    reason: `authority is ${state}`,
    agentProviderId: AGENT_PROVIDER,
    agentProviderPluginId: AGENT_PLUGIN,
    modelProviderId: MODEL_PROVIDER,
    modelProviderPluginId: MODEL_PLUGIN,
    modelId,
    providerClass: "cloud_api",
    dataEgressClass: "external_provider",
    connectionTypeId: "ai.branespace.provider.openai",
    callerPluginId: AGENT_PLUGIN,
    capabilityName: "model.infer",
    riskClass: "high",
    executionProfile,
    bindingDigest: `sha256:${"1".repeat(64)}`,
    requiredGrants: [
      {
        kind: "leaf_model",
        state,
        authorityScopeSchemaId: "model.infer.authority_scope.v1",
        authorityScopeDigest: `sha256:${"2".repeat(64)}`,
      },
      {
        kind: "conversation_history",
        state,
        authorityScopeSchemaId:
          "agent.run.conversation_history_egress_authority_scope.v1",
        authorityScopeDigest: `sha256:${"3".repeat(64)}`,
      },
    ],
    conjunctionActive: state === "active",
    alreadyGranted: false,
    reactivated: false,
    grantFound: state === "revoked",
    alreadyRevoked: false,
  };
}

function historyRevokedAuthority(
  modelId = MODEL_ID,
  executionProfile: AgentSessionExecutionProfile =
    "agent.run.single_move.conversation_history.model_only.v1",
): ModelOnlyRunAuthority {
  const value = authority("revoke", "revoked", modelId, executionProfile);
  return {
    ...value,
    requiredGrants: [
      { ...value.requiredGrants[0]!, state: "active" },
      { ...value.requiredGrants[1]!, state: "revoked" },
    ],
    conjunctionActive: false,
  };
}

function defaultModelOptions(): ModelOptionCatalog {
  return {
    state: "ready",
    reason: null,
    requestedProviderId: MODEL_PROVIDER,
    providerId: MODEL_PROVIDER,
    providerPluginId: MODEL_PLUGIN,
    capabilityName: "model.infer",
    providerClass: "cloud_api",
    dataEgressClass: "external_provider",
    connectionTypeId: "ai.branespace.provider.openai.connection.account",
    providerArtifactDigest: `sha256:${"c".repeat(64)}`,
    options: [
      { modelId: "gpt-5.6", availability: "available" },
      { modelId: "gpt-5.5", availability: "available" },
    ],
  };
}

function moduleContext(): FrontendModuleContext {
  const disposable = () => ({ dispose() {} });
  return {
    moduleId: AGENTIC_FRONTEND_MODULE_ID,
    abortSignal: new AbortController().signal,
    extensions: { contribute: disposable },
    presentations: { register: disposable, decorate: disposable },
    uiCommands: { register: disposable },
  };
}

function viewContext(
  state: unknown = { schemaVersion: 1, sessionId: SESSION_ID },
  viewId = "2aaaaaaa-0000-0000-8000-000000000002",
): FrontendViewContext {
  return {
    view: {
      id: viewId,
      moduleId: AGENTIC_FRONTEND_MODULE_ID,
      contributionId: AGENTIC_WORKSPACE_CONTRIBUTION_ID,
      hostId: "ai.branespace.shell.native",
      title: "Agentic",
      state,
      createdAt: 1,
    },
    abortSignal: new AbortController().signal,
    extensions: { createOutlet: () => ({ dispose() {} }) },
    setTitle() {},
  };
}

function testHostOperations(
  sessions: readonly AgentSessionSummary[],
  operationsByViewId: ReadonlyMap<string, AgenticViewOperations>,
): AgenticHostOperations {
  const fallback = sessions[0];
  if (fallback === undefined) throw new TypeError("Expected a test session.");
  return {
    sessionWorkspace: {
      waitForAgentSessionCorpusRevision: async ({ afterRevision }) => ({
        revision: afterRevision,
        changed: false,
      }),
      listAgentSessions: async () => ({ sessions }),
      createAgentSession: async () => ({ session: fallback, duplicate: false }),
      renameAgentSession: async ({ sessionId }) => ({
        session: sessions.find((session) => session.sessionId === sessionId) ?? fallback,
        duplicate: false,
      }),
      archiveAgentSession: async ({ sessionId }) => ({
        session: {
          ...(sessions.find((session) => session.sessionId === sessionId) ?? fallback),
          archived: true,
        },
        duplicate: false,
      }),
      restoreAgentSession: async ({ sessionId }) => ({
        session: {
          ...(sessions.find((session) => session.sessionId === sessionId) ?? fallback),
          archived: false,
        },
        duplicate: false,
      }),
    },
    bindAgenticView({ viewId }) {
      const operations = operationsByViewId.get(viewId);
      if (operations === undefined) {
        throw new TypeError(`Missing Agentic operations for ${viewId}.`);
      }
      return operations;
    },
  };
}

function testSessionOperations(
  session: AgentSessionView,
  overrides: Partial<AgenticViewOperations> = {},
): AgenticViewOperations {
  return {
    importLocalArtifact: vi.fn(async ({ input }) =>
      completedArtifactImport(input.content),
    ),
    listModelOnlyCompositionPresets: vi.fn(async () => defaultCatalog()),
    inspectModelOnlyRunAuthority: vi.fn(async ({ selection }) =>
      authority(
        "inspect",
        "active",
        selection.modelId,
        selection.executionProfile,
      ),
    ),
    grantModelOnlyRunAuthority: vi.fn(async ({ selection }) =>
      authority(
        "grant",
        "active",
        selection.modelId,
        selection.executionProfile,
      ),
    ),
    revokeModelOnlyRunAuthority: vi.fn(async ({ selection }) =>
      authority(
        "revoke",
        "revoked",
        selection.modelId,
        selection.executionProfile,
      ),
    ),
    listModelOptions: vi.fn(async () => defaultModelOptions()),
    listProviderAccountModels: vi.fn(async (providerId) => ({
      state: "unavailable" as const,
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
    submitModelOnlyRun: vi.fn(async () => completedSubmission()),
    listDurableModelOnlyRuns: vi.fn(async () => emptyHistory()),
    getAgentSession: vi.fn(async () => session),
    submitAgentSessionTurn: vi.fn(async () => {
      throw new Error("Unexpected Agentic turn submission in projection test.");
    }),
    ...overrides,
  };
}

function emptySession(): AgentSessionView {
  return {
    summary: {
      sessionId: SESSION_ID,
      title: "New session",
      createdAt: "2026-08-22T10:00:00.000Z",
      updatedAt: "2026-08-22T10:00:00.000Z",
      turnCount: 0,
      latestTurnId: null,
      latestTurnState: null,
      activeTurnId: null,
      activeTurnState: null,
      archived: false,
      revision: 1,
    },
    turns: [],
    hasMore: false,
    nextCursor: null,
  };
}

function emptySessionFor(sessionId: string): AgentSessionView {
  const view = emptySession();
  return {
    ...view,
    summary: { ...view.summary, sessionId },
  };
}

function completedTurnForSession(
  sessionId: string,
  turnId: string,
  submittedMessageId: string,
  outputMessageId: string,
): AgentSessionTurn {
  return {
    ...completedSessionTurn(["John von Neumann"], completedSubmission()),
    sessionId,
    turnId,
    submittedMessageId,
    outputMessageId,
  };
}

function completedSessionTurn(
  submittedTextBlocks: readonly string[],
  submission: ModelOnlyAgentRunSubmission,
): AgentSessionTurn {
  if (submission.state !== "received") {
    throw new TypeError("Expected a completed test submission.");
  }
  const result = submission.result;
  return {
    turnId: "4aaaaaaa-0000-4000-8000-000000000004",
    sessionId: SESSION_ID,
    state: result.resultState === "completed" ? "completed" : "failed",
    revision: 3,
    selection: {
      presetId: PRESET_ID,
      presetRevision: `rev_${"b".repeat(32)}`,
      presetDisplayName: "OpenAI inference — gpt-5.6",
      agentProviderId: AGENT_PROVIDER,
      agentProviderPluginId: AGENT_PLUGIN,
      modelProviderId: MODEL_PROVIDER,
      modelProviderPluginId: MODEL_PLUGIN,
      modelId: MODEL_ID,
    },
    submittedMessageId: "5aaaaaaa-0000-4000-8000-000000000005",
    submittedTextBlocks,
    submittedContentError: null,
    attachments: [],
    attachmentEgressConfirmed: false,
    outputMessageId: "6aaaaaaa-0000-4000-8000-000000000006",
    outputTextBlocks: result.output ?? [],
    outputContentError: null,
    agentRunInvocationId: result.agentRunInvocationId,
    jobId: result.jobId,
    runId: result.runId,
    moveId: result.moveId,
    reasonCode: result.resultState,
    reason: result.resultReason,
    providerFailureCode: null,
    acceptedEventSequence: 40,
    latestEventSequence: 42,
    createdAt: "2026-08-22T10:01:00.000Z",
    updatedAt: "2026-08-22T10:01:02.000Z",
    startedAt: "2026-08-22T10:01:01.000Z",
    terminalAt: "2026-08-22T10:01:02.000Z",
  };
}

function sessionWithTurn(
  view: AgentSessionView,
  turn: AgentSessionTurn,
): AgentSessionView {
  const active =
    turn.state === "queued" ||
    turn.state === "running" ||
    turn.state === "cancellation_requested";
  return {
    summary: {
      ...view.summary,
      title: turn.submittedTextBlocks[0] ?? view.summary.title,
      updatedAt: turn.updatedAt,
      turnCount: 1,
      latestTurnId: turn.turnId,
      latestTurnState: turn.state,
      activeTurnId: active ? turn.turnId : null,
      activeTurnState: active ? turn.state : null,
    },
    turns: [turn],
    hasMore: false,
    nextCursor: null,
  };
}

async function waitForAbort(signal: AbortSignal | undefined): Promise<void> {
  if (signal === undefined || signal.aborted) return;
  await new Promise<void>((resolve) =>
    signal.addEventListener("abort", () => resolve(), { once: true }),
  );
}

function emptyHistory(): DurableModelOnlyAgentRunCatalog {
  return { runs: [], scannedThroughSequence: 0, historyTruncated: false };
}

function completedSubmission(): ModelOnlyAgentRunSubmission {
  return {
    state: "received",
    attemptId: "attempt-1",
    result: {
      resultState: "completed",
      resultReason: "agent run completed.",
      invocationState: "succeeded",
      invocationReason: "agent run completed.",
      agentRunInvocationId: "agent-invocation-1",
      jobId: "job-1",
      runId: "run-1",
      moveId: "move-1",
      childModelInvocationId: "model-invocation-1",
      traceEventId: "trace-event-1",
      traceEventSequence: 42,
      output: ["real model output"],
    },
  };
}

function completedArtifactImport(content: Blob): LocalArtifactImportOutcome {
  return {
    resultState: "completed",
    resultReason: "artifact import completed.",
    artifactId: `brane_${"e".repeat(32)}`,
    artifact: {
      artifactId: `brane_${"e".repeat(32)}`,
      versionId: `brane_${"f".repeat(32)}`,
      contentObjectId: "a".repeat(64),
      contentSizeBytes: content.size,
      displayName: content instanceof File ? content.name : "artifact.bin",
      mediaType: content.type || "application/octet-stream",
    },
  };
}

function semanticNeighborhood(
  sessionId: string,
  sourceWatermark: number,
): SpatialSemanticNeighborhood {
  return {
    schemaId: "spatial.semantic_neighborhood.v1",
    state: "empty",
    focusSessionId: sessionId,
    focusTurnId: null,
    sourceWatermark,
    providerId: "ai.branespace.spatial.local_lexical.default",
    providerPluginId: "ai.branespace.spatial.local_lexical",
    providerCapabilityName: "spatial.semantic_neighborhood.rank",
    truncated: false,
    nodes: [],
    edges: [],
  };
}

function deferred<T>(): {
  readonly promise: Promise<T>;
  resolve(value: T): void;
  reject(reason?: unknown): void;
} {
  let resolve!: (value: T) => void;
  let reject!: (reason?: unknown) => void;
  const promise = new Promise<T>((onResolve, onReject) => {
    resolve = onResolve;
    reject = onReject;
  });
  return { promise, resolve, reject };
}

function mockObjectUrls() {
  const createDescriptor = Object.getOwnPropertyDescriptor(URL, "createObjectURL");
  const revokeDescriptor = Object.getOwnPropertyDescriptor(URL, "revokeObjectURL");
  const create = vi.fn(() => "blob:workspace-preview");
  const revoke = vi.fn();
  Object.defineProperty(URL, "createObjectURL", { configurable: true, value: create });
  Object.defineProperty(URL, "revokeObjectURL", { configurable: true, value: revoke });
  return {
    create,
    revoke,
    disposable: {
      dispose() {
        restoreProperty(URL, "createObjectURL", createDescriptor);
        restoreProperty(URL, "revokeObjectURL", revokeDescriptor);
      },
    },
  };
}

function restoreProperty(
  target: object,
  key: PropertyKey,
  descriptor: PropertyDescriptor | undefined,
): void {
  if (descriptor === undefined) {
    Reflect.deleteProperty(target, key);
    return;
  }
  Object.defineProperty(target, key, descriptor);
}

function queryButton(root: ParentNode, label: string) {
  return Array.from(root.querySelectorAll("button")).find(
    (button) => button.textContent?.trim() === label,
  );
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

async function waitFor(assertion: () => boolean | undefined): Promise<void> {
  for (let attempt = 0; attempt < 100; attempt += 1) {
    if (assertion()) return;
    await new Promise((resolve) => window.setTimeout(resolve, 2));
  }
  throw new Error("Timed out waiting for Agentic workspace state.");
}
