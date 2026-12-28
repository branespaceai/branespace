import { createWorkspaceFixture } from "../interactionFixtures/workspace.test.fixture";
import { describe, test, vi, expect } from "vitest";
import { deferred, waitForElement, waitFor, waitForAbort, queryButton, flushMicrotasks } from "../interactionFixtures/browser.test.fixture";
import type { AgentSessionView, AgenticViewOperations, AgentSessionSummary, AgentSessionTurn, AgenticHostOperations } from "../../../contracts/agents/agentic";
import { emptySession, emptySessionFor, SESSION_ID, completedSessionTurn, completedSubmission, sessionWithTurn, pendingComputerOperationApproval } from "../interactionFixtures/sessions.test.fixture";
import type { AgenticModuleBindings } from "../workspace/module";
import { authority, defaultCatalog, defaultSequentialCatalog } from "../interactionFixtures/profiles.test.fixture";
import { testSessionOperations, testHostOperations, moduleContext, viewContext } from "../interactionFixtures/workspace.test.fixture";
import { createAgenticModule } from "../workspace/module";
import { AGENTIC_WORKSPACE_CONTRIBUTION_ID } from "../workspace/descriptor";
import { SequentialPresetCompatibilityError } from "../../../bridge/onboarding/onboardingClient";
describe("Agentic workspace interaction boundary", () => {
  const { disposers, renderAgentic } = createWorkspaceFixture();

  test.each([false, true])("refreshes an inactive idle title, retrying a failed read: %s", async failOnce => {
    let publish!: (summary: AgentSessionSummary | undefined) => void;
    let canonical = emptySession();
    const read = vi.fn(async () => canonical);
    const { controller, context } = await renderAgentic({ getAgentSession: read,
      subscribeAgentSessionSummary: (_id, listener) => { publish = listener; return { dispose() {} }; } });
    const title = vi.spyOn(context, "setTitle");
    await controller.deactivate?.();
    vi.useFakeTimers();
    try {
      canonical = { ...canonical, summary: { ...canonical.summary, title: "Generated title", revision: 2 } };
      if (failOnce) read.mockRejectedValueOnce(new Error("Temporary read failure"));
      publish(canonical.summary);
      await vi.advanceTimersByTimeAsync(4_000);
      publish(canonical.summary);
      expect(title).not.toHaveBeenCalled();
      await vi.advanceTimersByTimeAsync(1_001);
      if (failOnce) {
        expect(title).not.toHaveBeenCalled();
        await vi.advanceTimersByTimeAsync(5_000);
      }
      expect(title).toHaveBeenCalledWith("Generated title");
      expect(read).toHaveBeenCalledTimes(failOnce ? 3 : 2);
      await vi.advanceTimersByTimeAsync(10_000);
      expect(read).toHaveBeenCalledTimes(failOnce ? 3 : 2);
      await controller.dispose();
    } finally { vi.useRealTimers(); }
  });

  test("ignores a late decision response after the session moves to a different active turn", async () => {
    vi.useFakeTimers();
    try {
      const turn = { ...completedSessionTurn(["Work"], completedSubmission()),
        state: "running" as const, outputMessageId: null, outputTextBlocks: [], terminalAt: null };
      const next = { ...turn, turnId: "8aaaaaaa-0000-4000-8000-000000000008" };
      const decision = deferred<{ state: "outcome_unknown"; approvalId: string }>();
      let publish: ((view: AgentSessionView) => void) | undefined;
      const get = vi.fn(async () => pendingComputerOperationApproval());
      const { host } = await renderAgentic({ awaitReady: false,
        durableSession: sessionWithTurn(emptySession(), turn),
        streamAgentSession: async ({ onSnapshot, signal }) => { publish = onSnapshot; await waitForAbort(signal); },
        getAgentSessionComputerOperationApproval: get,
        decideAgentSessionComputerOperation: () => decision.promise });
      await flushMicrotasks();
      await vi.advanceTimersByTimeAsync(0);
      const panel = host.querySelector<HTMLElement>(".agentic-operation-approval")!;
      queryButton(panel, "Approve once")!.click();
      await flushMicrotasks();
      publish!(sessionWithTurn(emptySession(), next));
      await flushMicrotasks();
      expect(panel.hidden).toBe(true);
      decision.resolve({ state: "outcome_unknown", approvalId: pendingComputerOperationApproval().operation!.approvalId });
      await flushMicrotasks();
      expect(panel.hidden).toBe(true);
      await vi.advanceTimersByTimeAsync(500);
      expect(get.mock.calls.length).toBeGreaterThan(1);
      expect(panel.textContent).toContain("Allow this computer operation?");
      expect(panel.textContent).not.toContain("state unknown");
      expect(queryButton(panel, "Approve once")?.disabled).toBe(false);
    } finally { vi.useRealTimers(); }
  });

  test("revalidates a warm view quietly without rebuilding an unchanged transcript", async () => {
    const session = sessionWithTurn(emptySession(), completedSessionTurn(
      ["Keep this conversation in place."], completedSubmission(),
    ));
    const next = deferred<AgentSessionView>();
    const getAgentSession = vi.fn<NonNullable<AgenticViewOperations["getAgentSession"]>>()
      .mockResolvedValueOnce(session).mockReturnValueOnce(next.promise)
      .mockResolvedValue({ ...session, turns: session.turns.map(turn => ({
        ...turn, outputTextBlocks: ["Recovered canonical content."],
      })) });
    const { host, controller } = await renderAgentic({ durableSession: session, getAgentSession });
    await waitFor(() => host.querySelector(".agentic-session-message--assistant") !== null);
    const message = host.querySelector(".agentic-session-message--assistant");
    await controller.deactivate?.();
    await controller.activate?.();
    expect(getAgentSession).toHaveBeenCalledTimes(2);
    expect(host.querySelector<HTMLElement>(".agentic-session-loading")?.hidden).toBe(true);
    expect(host.querySelector(".agentic-session-message--assistant")).toBe(message);
    next.resolve(structuredClone(session));
    await waitFor(() => host.querySelector(".agentic-session-status")?.hasAttribute("aria-busy") === false);
    expect(host.querySelector(".agentic-session-message--assistant")).toBe(message);

    await controller.deactivate?.();
    await controller.activate?.();
    await waitFor(() => host.textContent?.includes("Recovered canonical content."));
    expect(host.querySelector(".agentic-session-message--assistant")).not.toBe(message);
  });

  test("defers a hidden tab's initial read when its catalog already reports an idle conversation", async () => {
    const visibility = vi.spyOn(document, "visibilityState", "get").mockReturnValue("hidden");
    const getAgentSession = vi.fn(async () => emptySession());
    try {
      await renderAgentic({ getAgentSession, subscribeAgentSessionSummary: (_id, notify) => {
        notify(emptySession().summary);
        return { dispose() {} };
      } });
      expect(getAgentSession).not.toHaveBeenCalled();
      visibility.mockReturnValue("visible");
      document.dispatchEvent(new Event("visibilitychange"));
      await waitFor(() => getAgentSession.mock.calls.length === 1);
    } finally {
      visibility.mockRestore();
    }
  });

  test("discovers a new active turn while the browser tab remains hidden", async () => {
    const visibility = vi.spyOn(document, "visibilityState", "get").mockReturnValue("hidden");
    const idle = emptySession();
    const running = sessionWithTurn(idle, {
      ...completedSessionTurn(["Check for an approval"], completedSubmission()),
      state: "running", outputMessageId: null, outputTextBlocks: [], terminalAt: null,
    });
    let notify!: (summary: AgentSessionSummary) => void;
    const getAgentSession = vi.fn(async () => running);
    try {
      await renderAgentic({ getAgentSession, subscribeAgentSessionSummary: (_id, listener) => {
        notify = listener;
        notify(idle.summary);
        return { dispose() {} };
      } });
      expect(getAgentSession).not.toHaveBeenCalled();
      vi.useFakeTimers();
      notify({ ...running.summary, revision: idle.summary.revision + 1 });
      await vi.advanceTimersByTimeAsync(5_000);
      expect(getAgentSession).toHaveBeenCalledOnce();
    } finally {
      vi.useRealTimers();
      visibility.mockRestore();
    }
  });

  test("reads a hidden conversation once when there is no catalog evidence", async () => {
    const visibility = vi.spyOn(document, "visibilityState", "get").mockReturnValue("hidden");
    const getAgentSession = vi.fn(async () => emptySession());
    try {
      await renderAgentic({ getAgentSession });
      await waitFor(() => getAgentSession.mock.calls.length === 1);
    } finally {
      visibility.mockRestore();
    }
  });

  test("releases the transcript stream in a hidden browser tab and resumes only after visible readback", async () => {
    const visibility = vi.spyOn(document, "visibilityState", "get").mockReturnValue("visible");
    const running: AgentSessionTurn = {
      ...completedSessionTurn(["Continue while this browser tab is hidden."], completedSubmission()),
      state: "running", revision: 2, outputMessageId: null,
      outputTextBlocks: [], terminalAt: null,
    };
    const session = sessionWithTurn(emptySession(), running);
    const getAgentSession = vi.fn(async () => session);
    const streamAgentSession = vi.fn<NonNullable<AgenticViewOperations["streamAgentSession"]>>(
      async ({ signal }) => waitForAbort(signal),
    );
    const cancelAgentSessionTurn = vi.fn<NonNullable<AgenticViewOperations["cancelAgentSessionTurn"]>>();
    try {
      const { controller } = await renderAgentic({
        durableSession: session, getAgentSession, streamAgentSession, cancelAgentSessionTurn,
      });
      await waitFor(() => streamAgentSession.mock.calls.length === 1);
      vi.useFakeTimers();
      visibility.mockReturnValue("hidden");
      document.dispatchEvent(new Event("visibilitychange"));
      expect(streamAgentSession.mock.calls[0]![0].signal?.aborted).toBe(true);
      await vi.advanceTimersByTimeAsync(5_000);
      expect(getAgentSession).toHaveBeenCalledTimes(2);
      expect(streamAgentSession).toHaveBeenCalledTimes(1);

      visibility.mockReturnValue("visible");
      document.dispatchEvent(new Event("visibilitychange"));
      await vi.advanceTimersByTimeAsync(0);
      expect(getAgentSession).toHaveBeenCalledTimes(3);
      expect(streamAgentSession).toHaveBeenCalledTimes(2);
      expect(cancelAgentSessionTurn).not.toHaveBeenCalled();

      await controller.dispose();
      document.dispatchEvent(new Event("visibilitychange"));
      await vi.advanceTimersByTimeAsync(5_000);
      expect(getAgentSession).toHaveBeenCalledTimes(3);
    } finally {
      visibility.mockRestore();
      vi.useRealTimers();
    }
  });

  test("does not start a stream from a read that completes after its browser tab becomes hidden", async () => {
    const visibility = vi.spyOn(document, "visibilityState", "get").mockReturnValue("visible");
    const query = deferred<AgentSessionView>();
    const getAgentSession = vi.fn(() => query.promise);
    const streamAgentSession = vi.fn<NonNullable<AgenticViewOperations["streamAgentSession"]>>(
      async ({ signal }) => waitForAbort(signal),
    );
    try {
      await renderAgentic({ getAgentSession, streamAgentSession });
      visibility.mockReturnValue("hidden");
      document.dispatchEvent(new Event("visibilitychange"));
      query.resolve(emptySession());
      await getAgentSession.mock.results[0]!.value;
      await Promise.resolve();
      expect(streamAgentSession).not.toHaveBeenCalled();
      visibility.mockReturnValue("visible");
      document.dispatchEvent(new Event("visibilitychange"));
      await waitFor(() => streamAgentSession.mock.calls.length === 1);
      expect(getAgentSession).toHaveBeenCalledTimes(2);
    } finally {
      visibility.mockRestore();
    }
  });

  function workingSessions(length: number) {
    return Array.from({ length }, (_, index) => {
      const sessionId = `3aaaaaaa-0000-4000-8000-${String(index + 1).padStart(12, "0")}`;
      return sessionWithTurn(emptySessionFor(sessionId), {
        ...completedSessionTurn([`Working session ${index + 1}.`], completedSubmission()),
        sessionId, state: "running", revision: 2,
        outputMessageId: null, outputTextBlocks: [], terminalAt: null,
      });
    });
  }

  test("keeps one slow transcript read per working session when the browser returns", async () => {
    const sessions = workingSessions(4);
    const visibility = vi.spyOn(document, "visibilityState", "get").mockReturnValue("visible");
    const blocked = deferred<void>();
    const stream = vi.fn<NonNullable<AgenticViewOperations["streamAgentSession"]>>(async ({ signal }) => waitForAbort(signal));
    const read = vi.fn<NonNullable<AgenticViewOperations["getAgentSession"]>>(async ({ sessionId }) => {
      if (document.visibilityState === "hidden") await blocked.promise;
      return sessions.find(view => view.summary.sessionId === sessionId)!;
    });
    const commands = testHostOperations(sessions.map(s => s.summary), new Map(sessions.map((session, index) =>
      [`view-${index}`, testSessionOperations(session, { getAgentSession: read, streamAgentSession: stream })])));
    const runtime = await createAgenticModule({ runtime: { listProviders: vi.fn() }, commands }).activate(moduleContext());
    disposers.push(runtime);
    try {
      for (const [index, { summary }] of sessions.entries()) {
        const context = viewContext({ schemaVersion: 1, sessionId: summary.sessionId }, `view-${index}`);
        const controller = await runtime.createView(AGENTIC_WORKSPACE_CONTRIBUTION_ID, context);
        disposers.push(controller);
        const mounted = await controller.mount(document.createElement("div"), context);
        if (mounted) disposers.push(mounted);
        await controller.activate?.();
        await waitFor(() => stream.mock.calls.length === index + 1);
        if (index < sessions.length - 1) await controller.deactivate?.();
      }
      vi.useFakeTimers();
      visibility.mockReturnValue("hidden");
      document.dispatchEvent(new Event("visibilitychange"));
      expect(stream.mock.calls.every(([request]) => request.signal?.aborted)).toBe(true);
      await vi.advanceTimersByTimeAsync(5_000);
      expect(read).toHaveBeenCalledTimes(8);
      visibility.mockReturnValue("visible");
      document.dispatchEvent(new Event("visibilitychange"));
      expect(read).toHaveBeenCalledTimes(8);
      blocked.resolve();
      await vi.advanceTimersByTimeAsync(0);
      expect(stream.mock.calls.map(([request]) => request.sessionId)).toEqual([
        ...sessions.map(s => s.summary.sessionId), sessions.at(-1)!.summary.sessionId,
      ]);
      await vi.advanceTimersByTimeAsync(5_000);
      expect(read).toHaveBeenCalledTimes(11);
    } finally { blocked.resolve(); visibility.mockRestore(); vi.useRealTimers(); }
  });

  test("reconnects the stream when a slow read trails a catalog revision already on screen", async () => {
    let publish!: (summary: AgentSessionSummary) => void;
    const older = emptySession();
    const current = { ...older, summary: { ...older.summary, title: "Current", revision: 3 } };
    const pending = deferred<AgentSessionView>();
    const stream = vi.fn<NonNullable<AgenticViewOperations["streamAgentSession"]>>(async ({ signal }) => waitForAbort(signal));
    const read = vi.fn().mockResolvedValueOnce(current).mockReturnValueOnce(pending.promise);
    const { controller, context } = await renderAgentic({ getAgentSession: read, streamAgentSession: stream,
      subscribeAgentSessionSummary: (_id, listener) => { publish = listener; return { dispose() {} }; } });
    await waitFor(() => stream.mock.calls.length === 1);
    const title = vi.spyOn(context, "setTitle");
    await controller.deactivate?.();
    await controller.activate?.();
    await waitFor(() => read.mock.calls.length === 2);
    publish(current.summary);
    pending.resolve(older);
    await waitFor(() => stream.mock.calls.length === 2);
    expect(title).not.toHaveBeenCalledWith(older.summary.title);
    expect(read).toHaveBeenCalledTimes(2);
  });

  test.each([false, true])("coalesces newer catalog revisions while a read is slow (already current: %s)", async caughtUp => {
    let publish!: (summary: AgentSessionSummary) => void;
    const initial = emptySession();
    const latest = { ...initial, summary: { ...initial.summary, title: "Latest", revision: 4 } };
    const pending = deferred<AgentSessionView>();
    const read = vi.fn<NonNullable<AgenticViewOperations["getAgentSession"]>>()
      .mockResolvedValueOnce(initial).mockReturnValueOnce(pending.promise).mockResolvedValue(latest);
    const { context } = await renderAgentic({ getAgentSession: read,
      subscribeAgentSessionSummary: (_id, listener) => { publish = listener; return { dispose() {} }; } });
    const title = vi.spyOn(context, "setTitle");
    for (const revision of [2, 3, 4]) publish({ ...initial.summary, revision });
    expect(read).toHaveBeenCalledTimes(2);
    pending.resolve(caughtUp ? latest : initial);
    await waitFor(() => title.mock.calls.some(([value]) => value === "Latest"));
    expect(read).toHaveBeenCalledTimes(caughtUp ? 2 : 3);
    expect(title).not.toHaveBeenCalledWith(initial.summary.title);
  });

  test("keeps the transcript retry delay when the catalog advances during a timeout and backoff", async () => {
    let publish!: (summary: AgentSessionSummary) => void;
    const initial = emptySession();
    const latest = { ...initial, summary: { ...initial.summary, title: "Recovered", revision: 4 } };
    const read = vi.fn<NonNullable<AgenticViewOperations["getAgentSession"]>>()
      .mockResolvedValueOnce(initial).mockImplementationOnce(async ({ signal }) => {
        await waitForAbort(signal);
        throw new DOMException("Timed out", "AbortError");
      }).mockResolvedValue(latest);
    const { context } = await renderAgentic({ getAgentSession: read,
      subscribeAgentSessionSummary: (_id, listener) => { publish = listener; return { dispose() {} }; } });
    const title = vi.spyOn(context, "setTitle");
    vi.useFakeTimers();
    try {
      publish({ ...initial.summary, revision: 2 });
      await vi.advanceTimersByTimeAsync(7_999);
      publish({ ...initial.summary, revision: 3 });
      await vi.advanceTimersByTimeAsync(1);
      expect(read.mock.calls[1]![0].signal?.aborted).toBe(true);
      expect(read).toHaveBeenCalledTimes(2);
      publish(latest.summary);
      await vi.advanceTimersByTimeAsync(749);
      expect(read).toHaveBeenCalledTimes(2);
      await vi.advanceTimersByTimeAsync(1);
      expect(read).toHaveBeenCalledTimes(3);
      expect(title).toHaveBeenCalledWith("Recovered");
    } finally { vi.useRealTimers(); }
  });

  test("leaves bounded transport capacity for authorization when navigating many working sessions", async () => {
    const maximumConnections = 6;
    let occupied = 0;
    let peak = 0;
    const waiters = new Set<() => void>();
    const acquire = async (signal: AbortSignal | undefined) => {
      while (occupied === maximumConnections && !signal?.aborted) {
        await new Promise<void>((resolve) => {
          const ready = () => { waiters.delete(ready); signal?.removeEventListener("abort", ready); resolve(); };
          waiters.add(ready);
          signal?.addEventListener("abort", ready, { once: true });
        });
      }
      if (signal?.aborted) throw new DOMException("Cancelled", "AbortError");
      occupied += 1;
      peak = Math.max(peak, occupied);
      return () => { occupied -= 1; waiters.values().next().value?.(); };
    };
    const sessions = workingSessions(maximumConnections + 2);
    const viewIds = sessions.map((_, index) => `2aaaaaaa-0000-4000-8000-${String(index + 1).padStart(12, "0")}`);
    const operations = sessions.map(session => testSessionOperations(session, {
      inspectModelOnlyRunAuthority: vi.fn(async ({ selection, signal }) => {
        const release = await acquire(signal);
        try { return authority("inspect", "active", selection.modelId, selection.executionProfile); }
        finally { release(); }
      }),
      streamAgentSession: vi.fn(async ({ signal }) => {
        const release = await acquire(signal);
        try { await waitForAbort(signal); }
        finally { release(); }
      }),
      cancelAgentSessionTurn: vi.fn(),
    }));
    const runtime = await createAgenticModule({
      runtime: { listProviders: vi.fn() },
      commands: testHostOperations(sessions.map(session => session.summary),
        new Map(viewIds.map((id, index) => [id, operations[index]!]))),
    }).activate(moduleContext());
    disposers.push(runtime);
    let previous: Awaited<ReturnType<typeof runtime.createView>> | undefined;
    for (const [index, session] of sessions.entries()) {
      await previous?.deactivate?.();
      const context = viewContext({ schemaVersion: 1, sessionId: session.summary.sessionId }, viewIds[index]);
      const controller = await runtime.createView(AGENTIC_WORKSPACE_CONTRIBUTION_ID, context);
      disposers.push(controller);
      const host = document.createElement("div");
      document.body.append(host);
      const mounted = await controller.mount(host, context);
      if (mounted) disposers.push(mounted);
      await controller.activate?.();
      await waitFor(() => host.querySelector<HTMLElement>(".agentic-profile-loading")?.hidden === true);
      expect(host.textContent).not.toContain("Authorization unavailable");
      previous = controller;
    }
    expect(peak).toBeLessThan(maximumConnections);
    for (const operation of operations) expect(operation.cancelAgentSessionTurn).not.toHaveBeenCalled();
  });

  test("opens and authorizes another exact session while the first continues working", async () => {
    const running: AgentSessionTurn = {
      ...completedSessionTurn(["Keep working in the first session."], completedSubmission()),
      state: "running", revision: 2, outputMessageId: null,
      outputTextBlocks: [], terminalAt: null,
    };
    const firstSession = sessionWithTurn(emptySession(), running);
    const secondSession = emptySessionFor("3bbbbbbb-0000-4000-8000-000000000003");
    const secondAuthority = deferred<void>();
    const cancelAgentSessionTurn = vi.fn<NonNullable<AgenticViewOperations["cancelAgentSessionTurn"]>>();
    const firstOperations = testSessionOperations(firstSession, {
      streamAgentSession: vi.fn(async ({ signal }) => waitForAbort(signal)),
      cancelAgentSessionTurn,
    });
    const inspectSecond = vi.fn<AgenticViewOperations["inspectModelOnlyRunAuthority"]>(async ({ selection, signal }) => {
      await secondAuthority.promise;
      expect(signal?.aborted).toBe(false);
      return authority("inspect", "active", selection.modelId, selection.executionProfile);
    });
    const secondOperations = testSessionOperations(secondSession, {
      inspectModelOnlyRunAuthority: inspectSecond,
    });
    const firstView = "2aaaaaaa-0000-4000-8000-000000000002";
    const secondView = "2bbbbbbb-0000-4000-8000-000000000002";
    const commands = testHostOperations(
      [firstSession.summary, secondSession.summary],
      new Map([[firstView, firstOperations], [secondView, secondOperations]]),
    );
    const runtime = await createAgenticModule({ runtime: { listProviders: vi.fn() }, commands }).activate(moduleContext());
    disposers.push(runtime);
    const mount = async (sessionId: string, viewId: string) => {
      const context = viewContext({ schemaVersion: 1, sessionId }, viewId);
      const controller = await runtime.createView(AGENTIC_WORKSPACE_CONTRIBUTION_ID, context);
      disposers.push(controller);
      const host = document.createElement("div");
      document.body.append(host);
      const mounted = await controller.mount(host, context);
      if (mounted) disposers.push(mounted);
      await controller.activate?.();
      return { host, controller };
    };
    const first = await mount(SESSION_ID, firstView);
    await waitFor(() => first.host.textContent?.includes("Working…"));
    await first.controller.deactivate?.();

    const second = await mount(secondSession.summary.sessionId, secondView);
    await waitFor(() => inspectSecond.mock.calls.length === 1);
    expect(second.host.querySelector<HTMLElement>(".agentic-profile-loading")?.hidden).toBe(false);
    secondAuthority.resolve(undefined);
    await waitFor(() => second.host.querySelector<HTMLTextAreaElement>("textarea")?.disabled === false);

    expect(second.host.textContent).not.toContain("Authorization unavailable");
    expect(second.host.textContent).not.toContain("Keep working in the first session.");
    expect(first.host.textContent).toContain("Working…");
    expect(cancelAgentSessionTurn).not.toHaveBeenCalled();
    expect(secondOperations.submitAgentSessionTurn).not.toHaveBeenCalled();
    await second.controller.dispose();
    expect(cancelAgentSessionTurn).not.toHaveBeenCalled();
    expect(first.host.textContent).toContain("Working…");
  });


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
    expect(getAgentSession.mock.calls[0]![0].signal?.aborted).toBe(true);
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

  test("replaces composer Send with exact-turn Stop and restores Send after cancellation settles", async () => {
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
    const cancellation = deferred<{ turn: AgentSessionTurn; duplicate: boolean }>();
    const cancelAgentSessionTurn = vi.fn<
      NonNullable<AgenticViewOperations["cancelAgentSessionTurn"]>
    >(async () => cancellation.promise);
    let publishSnapshot: ((view: AgentSessionView) => void) | undefined;
    const streamAgentSession = vi.fn<
      NonNullable<AgenticViewOperations["streamAgentSession"]>
    >(async ({ signal, onSnapshot }) => { publishSnapshot = onSnapshot; await waitForAbort(signal); });
    const { host } = await renderAgentic({
      durableSession: sessionWithTurn(emptySession(), running),
      streamAgentSession,
      cancelAgentSessionTurn,
    });

    await waitFor(() => queryButton(host, "Stop") !== undefined);
    const stop = queryButton(host, "Stop")!;
    const send = queryButton(host, "Send")!;
    const stopIcon = stop.querySelector(".br-icon");
    expect(stop.closest(".agentic-composer-footer__end")).not.toBeNull();
    expect(stop.type).toBe("button");
    expect(stop.getAttribute("aria-label")).toBe("Stop");
    expect(stopIcon).not.toBeNull();
    expect(send.hidden).toBe(true);
    expect(host.querySelector<HTMLElement>(".agentic-session-status")?.hidden).toBe(true);
    expect(host.querySelector(".agentic-session-bar button")).toBeNull();
    host.querySelector("textarea")!.dispatchEvent(new KeyboardEvent("keydown", { key: "Enter", bubbles: true }));
    expect(cancelAgentSessionTurn).not.toHaveBeenCalled();
    stop.click();
    stop.click();

    await waitFor(() => cancelAgentSessionTurn.mock.calls.length === 1);
    expect(cancelAgentSessionTurn).toHaveBeenCalledWith({
      sessionId: SESSION_ID,
      turnId: running.turnId,
      signal: expect.any(AbortSignal),
    });
    // A canonical refresh while the command is pending must not re-enable it.
    publishSnapshot?.(sessionWithTurn(emptySession(), running));
    expect(stop.disabled).toBe(true);
    expect(stop.getAttribute("aria-label")).toBe("Requesting stop…");
    cancellation.resolve({ turn: cancellationRequested, duplicate: false });
    await waitFor(() => host.textContent?.includes("Stopping when safe…"));
    expect(queryButton(host, "Stopping when safe…")?.disabled).toBe(true);
    expect(stop.querySelector(".br-icon")).toBe(stopIcon);
    expect(stop.hidden).toBe(false);
    expect(send.hidden).toBe(true);
    expect(cancelAgentSessionTurn).toHaveBeenCalledOnce();
    publishSnapshot?.(sessionWithTurn(emptySession(), {
      ...cancellationRequested, state: "cancelled", revision: 4,
      terminalAt: completed.terminalAt, reasonCode: "cancelled", reason: "Stopped at a safe boundary.",
    }));
    await waitFor(() => stop.hidden === true);
    expect(send.hidden).toBe(false);
    expect(send.getAttribute("aria-label")).toBe("Send message");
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
        readAgentSessionCreationReceipt: async () => null,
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
