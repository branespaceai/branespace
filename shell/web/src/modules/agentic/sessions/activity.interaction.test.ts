import { createWorkspaceFixture } from "../interactionFixtures/workspace.test.fixture";
import { describe, test, vi, expect } from "vitest";
import { completedSessionTurn, completedSubmission, sessionWithTurn, emptySession, sessionActivity, SESSION_ID } from "../interactionFixtures/sessions.test.fixture";
import type { AgentSessionTurn, AgentSessionView, AgentSessionActivity, AgenticViewOperations } from "../../../contracts/agents/agentic";
import { parseAgentSessionActivity, parseDurableCompaction } from "../../../bridge/agents/agentSessionProjections";
import { waitForAbort, waitFor, flushMicrotasks } from "../interactionFixtures/browser.test.fixture";
describe("Agentic workspace interaction boundary", () => {
  const { renderAgentic } = createWorkspaceFixture();

  test("bounded live snapshots preserve the loaded transcript and settle the latest turn", async () => {
    const history = Array.from({ length: 20 }, (_, index): AgentSessionTurn => ({
      ...completedSessionTurn([`Earlier message ${index}.`], completedSubmission()),
      turnId: `10000000-0000-4000-8000-${String(index).padStart(12, "0")}`,
      acceptedEventSequence: index * 10 + 1, latestEventSequence: index * 10 + 3,
    }));
    const latest: AgentSessionTurn = {
      ...completedSessionTurn(["Latest prompt."], completedSubmission()),
      state: "running", revision: 2, outputMessageId: null, outputTextBlocks: [], terminalAt: null,
      acceptedEventSequence: 201, latestEventSequence: 202,
    };
    const initial = sessionWithTurn(emptySession(), latest);
    const summary = { ...initial.summary, turnCount: history.length + 1 };
    let publish!: (view: AgentSessionView) => void;
    const stream = vi.fn<NonNullable<AgenticViewOperations["streamAgentSession"]>>(
      async ({ onSnapshot, signal }) => { publish = onSnapshot; await waitForAbort(signal); },
    );
    const durableSession = { ...initial, summary, turns: [...history, latest] };
    const readSession = vi.fn(async () => durableSession);
    const { host } = await renderAgentic({
      durableSession, getAgentSession: readSession, streamAgentSession: stream,
    });
    await waitFor(() => publish !== undefined);
    const reads = readSession.mock.calls.length;
    publish({ summary, turns: [history[0]!, latest], hasMore: true, nextCursor: 1 });
    await flushMicrotasks();
    const completed: AgentSessionTurn = {
      ...latest, state: "completed", revision: 3, latestEventSequence: 203,
      outputMessageId: "latest-output", outputTextBlocks: ["Latest result."],
      terminalAt: "2026-08-22T10:02:00.000Z",
    };
    publish({
      summary: { ...summary, revision: summary.revision + 1, activeTurnId: null,
        activeTurnState: null, latestTurnState: "completed" },
      turns: [history[0]!, completed], hasMore: true, nextCursor: 1,
    });
    await waitFor(() => host.textContent?.includes("Latest result.") === true);
    for (let index = 0; index < history.length; index += 1) {
      expect(host.textContent).toContain(`Earlier message ${index}.`);
    }
    expect(host.textContent).not.toContain("Reconnecting…");
    expect(readSession.mock.calls.length).toBe(reads);
  });

  test("shows typed context compaction progress without exposing summary content", async () => {
    const running: AgentSessionTurn = {
      ...completedSessionTurn(["Continue the conversation."], completedSubmission()),
      state: "running", revision: 2, outputMessageId: null, outputTextBlocks: [], terminalAt: null,
    };
    const stream = vi.fn<NonNullable<AgenticViewOperations["streamAgentSession"]>>(
      async ({ signal }) => waitForAbort(signal),
    );
    const { host } = await renderAgentic({
      durableSession: sessionWithTurn(emptySession(), running), streamAgentSession: stream,
    });
    await waitFor(() => stream.mock.calls.length === 1);
    const current = stream.mock.calls[0]![0];
    const emit = (sequence: number, payload: Record<string, unknown>) => current.onActivity?.(
      parseAgentSessionActivity({
        session_id: running.sessionId, turn_id: running.turnId, sequence,
        timestamp: "2026-10-25T10:00:00Z", kind: "context_compaction", source_class: "core", payload,
      }, running.sessionId),
    );
    emit(1, { operation_id: "operation", phase: "compacting", input_tokens: 32000, count_kind: "estimated" });
    await waitFor(() => host.textContent?.includes("Context compaction…") === true);
    emit(2, { operation_id: "operation", phase: "completed", input_tokens: 32000, prepared_tokens: 12000, count_kind: "estimated" });
    await waitFor(() => host.textContent?.includes("estimated tokens") === true);
    expect(() => emit(3, { operation_id: "operation", phase: "completed", summary: "private" })).toThrow();
    expect(() => emit(3, { operation_id: "operation", phase: "failed", reason: "private" })).toThrow();
    expect(host.textContent).not.toContain("private");
    emit(4, { operation_id: "next-operation", phase: "measuring", input_tokens: 1500, count_kind: "estimated" });
    emit(5, { operation_id: "next-operation", phase: "completed", input_tokens: 1500, prepared_tokens: 1500, count_kind: "estimated" });
    await waitFor(() => host.textContent?.includes("Context is ready (no compaction needed).") === true);
  });

  test("context compaction snapshots advance and stale live events cannot regress them", async () => {
    const running: AgentSessionTurn = {
      ...completedSessionTurn(["Continue."], completedSubmission()),
      state: "running", revision: 2, outputMessageId: null, outputTextBlocks: [], terminalAt: null,
    };
    let snapshot!: (view: AgentSessionView) => void;
    const stream = vi.fn<NonNullable<AgenticViewOperations["streamAgentSession"]>>(
      async ({ onSnapshot, signal }) => { snapshot = onSnapshot; await waitForAbort(signal); },
    );
    const durable = (phase: string, revision: number) => sessionWithTurn(emptySession(), {
      ...running, contextCompaction: { timestamp: "2026-10-25T10:00:00Z",
        progress: { operation_id: "operation", phase, revision } },
    });
    const { host } = await renderAgentic({ durableSession: durable("measuring", 100), streamAgentSession: stream });
    await waitFor(() => snapshot !== undefined);
    expect(host.textContent).toContain("Checking context size…");
    snapshot(durable("compacting", 110));
    await waitFor(() => host.textContent?.includes("Context compaction…") === true);
    snapshot(durable("measuring", 100));
    stream.mock.calls[0]![0].onActivity?.(parseAgentSessionActivity({
      session_id: running.sessionId, turn_id: running.turnId, sequence: 1,
      timestamp: "2026-10-25T10:00:00Z", kind: "context_compaction", source_class: "core",
      payload: { operation_id: "operation", phase: "measuring", revision: 100 },
    }, running.sessionId));
    await flushMicrotasks();
    expect(host.textContent).toContain("Context compaction…");
    expect(host.textContent).not.toContain("Checking context size…");
  });

  test.each([
    ["context_budget_unavailable", "Core couldn’t verify that this request fits the selected model’s input limit."],
    ["storage_busy", "Context preparation stopped while waiting for database access."],
    ["context_progress_unavailable", "Core couldn’t record progress while preparing this turn’s context."],
  ])("explains %s when the turn is reopened", async (reason, explanation) => {
    const turn: AgentSessionTurn = {
      ...completedSessionTurn(["Continue."], completedSubmission()),
      state: "failed",
      contextCompaction: parseDurableCompaction({
        timestamp: "2026-10-25T10:00:00Z",
        progress: { operation_id: "operation", phase: "failed", reason },
      }),
    };
    const { host } = await renderAgentic({ durableSession: sessionWithTurn(emptySession(), turn) });
    expect(host.textContent).toContain(explanation);
  });

  test.each([
    [{ input_tokens: 32000, prepared_tokens: 12000, count_kind: "measured" }, "Context compacted:"],
    [{ input_tokens: 1500, prepared_tokens: 1500, count_kind: "measured" }, "Context is ready (no compaction needed)."],
    [{ input_tokens: 1500, prepared_tokens: 1500, count_kind: "estimated" }, "Context is ready (no compaction needed)."],
    [{ input_tokens: 0, prepared_tokens: 0, count_kind: "measured" }, "Context is ready (no compaction needed)."],
    [{ prepared_tokens: 1500, count_kind: "measured" }, "Context is ready."],
    [{ input_tokens: 1500, count_kind: "measured" }, "Context is ready."],
    [{ count_kind: "unsupported" }, "Context is ready."],
    [{ input_tokens: 1500, prepared_tokens: 1600, count_kind: "measured" }, "Context is ready."],
  ])("restores the completed context preparation outcome after reopening (%#)", async (counts, label) => {
    const completed: AgentSessionTurn = {
      ...completedSessionTurn(["Continue."], completedSubmission()),
      contextCompaction: {
        timestamp: "2026-10-25T10:00:00Z",
        progress: { operation_id: "operation", phase: "completed", ...counts },
      },
    };
    const { host, operations } = await renderAgentic({ durableSession: sessionWithTurn(emptySession(), completed) });
    const activity = host.querySelector(".agentic-session-activity__item--context_compaction .agentic-session-activity__text");
    expect(activity?.textContent).toContain(label);
    expect(operations.submitAgentSessionTurn).not.toHaveBeenCalled();
  });

  test.each([
    [{ inputTokens: 1000, outputTokens: 250, totalTokens: 1250, modelCalls: 3, reportedCalls: 3, unreportedCalls: 0 }, "1,250 tokens", "All model calls reported"],
    [{ inputTokens: 1000, outputTokens: null, totalTokens: 1000, modelCalls: 3, reportedCalls: 2, unreportedCalls: 2 }, "1,000+ tokens", "2 calls have missing counts"],
    [{ inputTokens: 0, outputTokens: 0, totalTokens: 0, modelCalls: 1, reportedCalls: 1, unreportedCalls: 0 }, "0 tokens", "Input: 0. Output: 0."],
    [{ inputTokens: null, outputTokens: null, totalTokens: null, modelCalls: 1, reportedCalls: 0, unreportedCalls: 1 }, undefined, "1 call has missing counts"],
    [null, undefined, "Token usage could not be read"],
    [undefined, undefined, undefined],
  ] as const)("shows a token badge only for a reported total (%#)", async (tokenUsage, label, detail) => {
    const completed = {
      ...completedSessionTurn(["Count this job."], completedSubmission()),
      ...(tokenUsage === undefined ? {} : { tokenUsage }),
    };
    const { host, operations } = await renderAgentic({ durableSession: sessionWithTurn(emptySession(), completed) });
    const disclosure = host.querySelector<HTMLDetailsElement>(".agentic-live-activity")!;
    expect(disclosure.open).toBe(false);
    expect(disclosure.querySelector("summary")?.textContent).toContain("Worked for");
    expect(disclosure.querySelector("summary .agentic-live-activity__tokens")?.textContent).toBe(label);
    const usageDetail = disclosure.querySelector(".agentic-session-activity__usage");
    if (detail === undefined) expect(usageDetail).toBeNull();
    else expect(usageDetail?.textContent).toContain(detail);
    expect(operations.submitAgentSessionTurn).not.toHaveBeenCalled();
    disclosure.open = true;
    disclosure.dispatchEvent(new Event("toggle"));
    expect(disclosure.open).toBe(true);
  });

  test("shows running token totals as they arrive and restores the completed total on reopen", async () => {
    const completed: AgentSessionTurn = {
      ...completedSessionTurn(["Several model rounds."], completedSubmission()), revision: 3,
      tokenUsage: { inputTokens: 1000, outputTokens: 250, totalTokens: 1250, modelCalls: 3, reportedCalls: 3, unreportedCalls: 0 },
    };
    const running: AgentSessionTurn = {
      ...completed, state: "running", revision: 2, outputMessageId: null, outputTextBlocks: [], terminalAt: null,
      tokenUsage: { inputTokens: 100, outputTokens: 25, totalTokens: 125, modelCalls: 2, reportedCalls: 1, unreportedCalls: 1 },
    };
    let snapshot!: (view: AgentSessionView) => void;
    const { host, controller } = await renderAgentic({
      durableSession: sessionWithTurn(emptySession(), { ...running, tokenUsage: null }),
      streamAgentSession: async ({ onSnapshot, signal }) => { snapshot = onSnapshot; await waitForAbort(signal); },
    });
    await waitFor(() => snapshot !== undefined);
    expect(host.querySelector(".agentic-live-activity__tokens")).toBeNull();
    expect(host.querySelector(".agentic-session-activity__usage")).toBeNull();
    snapshot(sessionWithTurn(emptySession(), running));
    await waitFor(() => host.querySelector(".agentic-live-activity__tokens")?.textContent === "125+ tokens so far");
    snapshot(sessionWithTurn(emptySession(), {
      ...running,
      tokenUsage: { inputTokens: 200, outputTokens: 50, totalTokens: 250, modelCalls: 2, reportedCalls: 2, unreportedCalls: 0 },
    }));
    await waitFor(() => host.querySelector(".agentic-live-activity__tokens")?.textContent === "250 tokens so far");
    snapshot(sessionWithTurn(emptySession(), completed));
    await waitFor(() => host.querySelector(".agentic-live-activity__tokens")?.textContent === "1,250 tokens");
    await controller.dispose();
    const reopened = await renderAgentic({ durableSession: sessionWithTurn(emptySession(), completed) });
    expect(reopened.host.querySelector(".agentic-live-activity__tokens")?.textContent).toBe("1,250 tokens");
  });

  test("resumes a background run's activity cursor without accepting its closed stream", async () => {
    const running: AgentSessionTurn = {
      ...completedSessionTurn(["Work while another session is open."], completedSubmission()),
      state: "running", revision: 2, outputMessageId: null,
      outputTextBlocks: [], terminalAt: null,
    };
    const streamAgentSession = vi.fn<NonNullable<AgenticViewOperations["streamAgentSession"]>>(
      async ({ signal }) => waitForAbort(signal),
    );
    const { host, controller } = await renderAgentic({
      durableSession: sessionWithTurn(emptySession(), running), streamAgentSession,
    });
    await waitFor(() => streamAgentSession.mock.calls.length === 1);
    const firstStream = streamAgentSession.mock.calls[0]![0];
    firstStream.onActivity?.(sessionActivity(running.turnId, 7, "First live update."));
    await flushMicrotasks();
    expect(host.textContent).toContain("First live update.");

    await controller.deactivate?.();
    expect(firstStream.signal?.aborted).toBe(true);
    firstStream.onActivity?.(sessionActivity(running.turnId, 8, "Closed stream must be ignored."));
    expect(host.textContent).not.toContain("Closed stream must be ignored.");
    await controller.activate?.();
    await waitFor(() => streamAgentSession.mock.calls.length === 2);
    const nextStream = streamAgentSession.mock.calls[1]![0];
    expect(nextStream.activityAfterByTurn).toEqual({ [running.turnId]: 7 });
    nextStream.onActivity?.(sessionActivity(running.turnId, 7, "Duplicate replay must be ignored."));
    nextStream.onActivity?.(sessionActivity(running.turnId, 8, "Resumed live update."));
    await flushMicrotasks();
    expect(host.textContent).not.toContain("Duplicate replay must be ignored.");
    expect(host.textContent).toContain("Resumed live update.");
    const history = host.querySelector<HTMLElement>(".agentic-history")!;
    const removeChild = vi.spyOn(history, "removeChild");
    nextStream.onActivity?.(sessionActivity(running.turnId, 9, "Disposed pending update."));
    await controller.dispose();
    await flushMicrotasks();
    expect(removeChild).not.toHaveBeenCalled();
    removeChild.mockRestore();
  });


  test.each([
    "cancellation_requested", "cancelled", "completed", "failed", "outcome_unknown",
  ] as const)("replaces complete output snapshots atomically and suppresses them after %s", async (state) => {
    const completed = completedSessionTurn(["A complete answer preview."], completedSubmission());
    const running: AgentSessionTurn = {
      ...completed,
      state: "running",
      revision: 2,
      outputMessageId: null,
      outputTextBlocks: [],
      terminalAt: null,
    };
    let emitSnapshot: ((snapshot: AgentSessionView) => void) | undefined;
    let emitActivity: ((activity: AgentSessionActivity) => void) | undefined;
    const streamAgentSession = vi.fn<NonNullable<AgenticViewOperations["streamAgentSession"]>>(
      async ({ onSnapshot, onActivity, signal }) => {
        emitSnapshot = onSnapshot;
        emitActivity = onActivity;
        await waitForAbort(signal);
      },
    );
    const { host } = await renderAgentic({
      durableSession: sessionWithTurn(emptySession(), running), streamAgentSession,
    });
    await waitFor(() => emitActivity !== undefined);
    const preview = (sequence: number, blocks: readonly string[]) => emitActivity?.({
      ...sessionActivity(running.turnId, sequence, ""),
      kind: "output_text_snapshot", sourceClass: "core", payload: { text_blocks: blocks },
    });
    preview(2, ["First complete answer. \\(x=5\\)"]);
    await flushMicrotasks();
    expect(host.querySelector(".agentic-session-live-output")?.textContent).toBe("First complete answer. \\(x=5\\)");
    expect(host.querySelector(".agentic-session-live-output .katex")).toBeNull();
    preview(3, ["Replacement answer.", "Second block."]);
    preview(3, ["Duplicate must not replace."]);
    preview(1, ["Older must not replace."]);
    emitActivity?.({
      ...sessionActivity(running.turnId, 4, ""),
      kind: "output_text_delta", sourceClass: "model", payload: { text: "Late delta." },
    });
    await flushMicrotasks();
    expect(host.querySelector(".agentic-session-live-output")?.textContent)
      .toBe("Replacement answer.\n\nSecond block.");
    const assistant = host.querySelector<HTMLElement>(".agentic-session-message--assistant");
    expect(assistant?.dataset.spatialId).toBeUndefined();
    expect(assistant?.querySelectorAll(".agentic-session-message__actions button")).toHaveLength(0);
    expect(assistant?.textContent).toContain("Finishing…");
    emitSnapshot?.(sessionWithTurn(emptySession(), { ...running, revision: 3 }));
    expect(host.querySelector(".agentic-session-message--assistant small")?.textContent).toBe("Finishing…");
    const stopped: AgentSessionTurn = {
      ...running, state, revision: 4,
      terminalAt: state === "cancellation_requested" ? null : completed.terminalAt,
      outputMessageId: state === "completed" ? completed.outputMessageId : null,
      outputTextBlocks: state === "completed" ? ["Canonical final answer.\n\n\\[\n\\boxed{x=5}\n\\]"] : [],
    };
    preview(5, ["Queued preview must not survive the canonical snapshot."]);
    emitSnapshot?.(sessionWithTurn(emptySession(), stopped));
    const history = host.querySelector<HTMLElement>(".agentic-history")!;
    const removeChild = vi.spyOn(history, "removeChild");
    await flushMicrotasks();
    expect(removeChild).not.toHaveBeenCalled();
    removeChild.mockRestore();
    preview(6, ["Late snapshot must not revive."]);
    emitSnapshot?.(sessionWithTurn(emptySession(), running));
    preview(7, ["Stale running state must not revive."]);
    await flushMicrotasks();
    expect(host.querySelector(".agentic-session-live-output")).toBeNull();
    expect(host.textContent).not.toContain("Replacement answer.");
    expect(host.textContent).not.toContain("Queued preview");
    expect(host.textContent).not.toContain("Finishing…");
    expect(host.textContent).not.toContain("must not revive");
    expect(host.querySelector(".agentic-live-output-announcer")?.textContent).toBe("");
    if (state === "completed") {
      expect(host.textContent).toContain("Canonical final answer.");
      expect(host.querySelector(".katex-display annotation")?.textContent?.trim()).toBe(String.raw`\boxed{x=5}`);
      expect(host.querySelector<HTMLElement>(".agentic-session-message--assistant")?.dataset.spatialId)
        .toBe(completed.outputMessageId);
    }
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
      payload: {
        tool_name: "Search",
        summary: "Searching approved context.",
        arguments: ["private tool argument"],
        result: "private tool result",
        prompt: "private model prompt",
      },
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
    expect(progress).toHaveLength(2);
    expect(progress[0]?.textContent).toContain("Search · WorkingRead 1 result.");
    expect(progress[1]?.textContent).toContain("Search · WorkingRead 2 results.");
    expect(rendered.host.textContent).not.toContain("private tool argument");
    expect(rendered.host.textContent).not.toContain("private tool result");
    expect(rendered.host.textContent).not.toContain("private model prompt");
    emitActivity?.({
      sessionId: SESSION_ID,
      turnId: running.turnId,
      sequence: 6,
      timestamp: "2026-08-23T10:00:00.500Z",
      kind: "output_text_delta",
      sourceClass: "model",
      payload: { text: " Another streamed fragment." },
    });
    await flushMicrotasks();
    const activeProgress = rendered.host.querySelector<HTMLDetailsElement>(
      "details.agentic-live-activity",
    );
    expect(activeProgress?.open).toBe(true);
    expect(
      activeProgress?.querySelector(".agentic-session-turn-state__value")
        ?.textContent,
    ).toBe("Working…");
    expect(activeProgress?.querySelector("summary")?.textContent).toContain(
      "4 updates",
    );
    expect(
      activeProgress
        ?.querySelector(".agentic-session-activity")
        ?.hasAttribute("aria-live"),
    ).toBe(false);
    expect(
      rendered.host
        .querySelector(".agentic-session-live-output")
        ?.hasAttribute("aria-live"),
    ).toBe(false);
    const activityAnnouncer = rendered.host.querySelector<HTMLElement>(
      ".agentic-session-status",
    )!;
    const outputAnnouncer = rendered.host.querySelector<HTMLElement>(
      ".agentic-live-output-announcer",
    )!;
    expect(activityAnnouncer.textContent).toBe("Read 2 results.");
    expect(activityAnnouncer.getAttribute("role")).toBe("status");
    expect(outputAnnouncer.textContent).toBe(" Another streamed fragment.");

    activeProgress!.open = false;
    activeProgress!.dispatchEvent(new Event("toggle"));
    const focusedSummary = activeProgress!.querySelector<HTMLElement>("summary")!;
    focusedSummary.focus();
    expect(document.activeElement).toBe(focusedSummary);
    emitActivity?.({
      sessionId: SESSION_ID,
      turnId: running.turnId,
      sequence: 7,
      timestamp: "2026-08-23T10:00:00.600Z",
      kind: "status",
      sourceClass: "agent",
      payload: { message: "Continuing bounded work." },
    });
    await flushMicrotasks();
    const replacedProgress = rendered.host.querySelector<HTMLDetailsElement>(
      "details.agentic-live-activity",
    )!;
    const replacedSummary = replacedProgress.querySelector<HTMLElement>("summary")!;
    expect(replacedProgress.open).toBe(false);
    expect(replacedSummary).not.toBe(focusedSummary);
    expect(document.activeElement).toBe(replacedSummary);
    expect(activityAnnouncer.textContent).toBe("Continuing bounded work.");
    expect(activityAnnouncer.textContent).not.toContain("Read 2 results.");
    expect(outputAnnouncer.textContent).toBe(" Another streamed fragment.");

    const reopenedActiveProgress = rendered.host.querySelector<HTMLDetailsElement>(
      "details.agentic-live-activity",
    )!;
    reopenedActiveProgress.open = true;
    reopenedActiveProgress.dispatchEvent(new Event("toggle"));
    emitActivity?.({
      sessionId: SESSION_ID,
      turnId: running.turnId,
      sequence: 8,
      timestamp: "2026-08-23T10:00:00.700Z",
      kind: "status",
      sourceClass: "agent",
      payload: { message: "Preparing the final response." },
    });
    await flushMicrotasks();
    expect(
      rendered.host.querySelector<HTMLElement>(".agentic-session-status")
        ?.textContent,
    ).toBe("Preparing the final response.");
    expect(activityAnnouncer.textContent).toBe("Preparing the final response.");
    expect(
      rendered.host.querySelector<HTMLDetailsElement>(
        "details.agentic-live-activity",
      )?.open,
    ).toBe(true);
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
    const settledProgress = rendered.host.querySelector<HTMLDetailsElement>(
      "details.agentic-live-activity",
    )!;
    expect(settledProgress.open).toBe(false);
    expect(
      settledProgress.querySelector(".agentic-session-turn-state__value")
        ?.textContent,
    ).toBe("Worked for 1s");
    expect(rendered.host.textContent).not.toContain("A real streamed fragment.");
    expect(rendered.host.textContent).toContain(
      "Keep working while this projection reconnects.",
    );
    expect(
      rendered.host.querySelector<HTMLElement>(
        ".agentic-session-message--assistant",
      )?.dataset.spatialId,
    ).toBe(completed.outputMessageId);

    const durableTerminalStatus = rendered.host.querySelector<HTMLElement>(
      ".agentic-session-status",
    )?.textContent;
    emitActivity?.({
      sessionId: SESSION_ID,
      turnId: completed.turnId,
      sequence: 9,
      timestamp: "2026-08-23T10:00:00.800Z",
      kind: "status",
      sourceClass: "agent",
      payload: { message: "Retained terminal activity." },
    });
    await flushMicrotasks();
    expect(rendered.host.textContent).toContain("Retained terminal activity.");
    expect(
      rendered.host.querySelector<HTMLElement>(".agentic-session-status")
        ?.textContent,
    ).toBe(durableTerminalStatus);
    expect(
      rendered.host.querySelector<HTMLElement>(".agentic-session-status")
        ?.textContent,
    ).not.toBe("Retained terminal activity.");
    expect(activityAnnouncer.textContent).toBe(durableTerminalStatus);
    expect(outputAnnouncer.textContent).toBe("");

    const retainedProgress = rendered.host.querySelector<HTMLDetailsElement>(
      "details.agentic-live-activity",
    )!;
    retainedProgress.open = true;
    retainedProgress.dispatchEvent(new Event("toggle"));
    emitSnapshot?.(
      sessionWithTurn(emptySession(), {
        ...completed,
        revision: completed.revision + 1,
      }),
    );
    expect(
      rendered.host.querySelector<HTMLDetailsElement>(
        "details.agentic-live-activity",
      )?.open,
    ).toBe(true);

    await rendered.controller.deactivate?.();
    expect(streamSignal?.aborted).toBe(true);
    expect(cancelAgentSessionTurn).not.toHaveBeenCalled();
  });

  test("retains the newest 512 distinct safe activity items without rendering private payload fields", async () => {
    const completed = completedSessionTurn(
      ["Exercise the bounded activity projection."],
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
    let emitActivity: ((activity: AgentSessionActivity) => void) | undefined;
    const streamAgentSession = vi.fn<
      NonNullable<AgenticViewOperations["streamAgentSession"]>
    >(async ({ onActivity, signal }) => {
      emitActivity = onActivity;
      await waitForAbort(signal);
    });
    const rendered = await renderAgentic({
      durableSession: sessionWithTurn(emptySession(), running),
      streamAgentSession,
    });

    await waitFor(() => streamAgentSession.mock.calls.length === 1);
    const history = rendered.host.querySelector<HTMLElement>(".agentic-history")!;
    const removeChild = vi.spyOn(history, "removeChild");
    for (let sequence = 1; sequence <= 512; sequence += 1) {
      emitActivity?.({
        sessionId: SESSION_ID,
        turnId: running.turnId,
        sequence,
        timestamp: "2026-08-23T10:00:00.000Z",
        kind: "status",
        sourceClass: "agent",
        payload: {
          message: `Safe progress ${sequence.toString().padStart(4, "0")}.`,
          prompt: "private prompt must stay hidden",
          result: "private result must stay hidden",
        },
      });
    }
    for (const sequence of [513, 514]) {
      emitActivity?.({
        sessionId: SESSION_ID,
        turnId: running.turnId,
        sequence,
        timestamp: "2026-08-23T10:00:00.000Z",
        kind: "status",
        sourceClass: "agent",
        payload: { message: "Repeated but distinct safe update." },
      });
    }

    expect(removeChild).not.toHaveBeenCalled();
    await flushMicrotasks();
    // One transcript replacement for the whole decoded burst, while all 512
    // retained events and the latest cursor remain represented.
    expect(removeChild).toHaveBeenCalledTimes(2);
    removeChild.mockRestore();
    const items = rendered.host.querySelectorAll(
      ".agentic-session-activity__item",
    );
    expect(items).toHaveLength(512);
    expect(rendered.host.textContent).not.toContain("Safe progress 0001.");
    expect(rendered.host.textContent).not.toContain("Safe progress 0002.");
    expect(rendered.host.textContent).toContain("Safe progress 0003.");
    expect(
      Array.from(items).filter((item) =>
        item.textContent?.includes("Repeated but distinct safe update."),
      ),
    ).toHaveLength(2);
    expect(rendered.host.textContent).not.toContain(
      "private prompt must stay hidden",
    );
    expect(rendered.host.textContent).not.toContain(
      "private result must stay hidden",
    );

    await rendered.controller.deactivate?.();
    await rendered.controller.activate?.();
    await waitFor(() => streamAgentSession.mock.calls.length === 2);
    expect(streamAgentSession.mock.calls[1]?.[0].activityAfterByTurn).toEqual({
      [running.turnId]: 514,
    });
  }, 10_000);

  test("replays retained terminal activity once after load and explicit refresh without polling", async () => {
    const completed = completedSessionTurn(
      ["Reload retained process history."],
      completedSubmission(),
    );
    const durable = sessionWithTurn(emptySession(), completed);
    const getAgentSession = vi.fn(async () => durable);
    let replaySequence = 0;
    const streamAgentSession = vi.fn<
      NonNullable<AgenticViewOperations["streamAgentSession"]>
    >(async ({ onSnapshot, onActivity }) => {
      replaySequence += 1;
      onSnapshot(durable);
      onActivity?.({
        sessionId: SESSION_ID,
        turnId: completed.turnId,
        sequence: replaySequence,
        timestamp: "2026-08-23T10:00:00.000Z",
        kind: "reasoning_summary",
        sourceClass: "agent",
        payload: { summary: `Retained process update ${replaySequence}.` },
      });
    });
    vi.useFakeTimers();
    try {
      const rendered = renderAgentic({
        durableSession: durable,
        getAgentSession,
        streamAgentSession,
      });
      await vi.advanceTimersByTimeAsync(250);
      const { host, controller } = await rendered;
      expect(getAgentSession).toHaveBeenCalledTimes(1);
      expect(streamAgentSession).toHaveBeenCalledTimes(1);
      expect(streamAgentSession.mock.calls[0]?.[0].activityAfterByTurn).toEqual(
        {},
      );
      expect(host.textContent).toContain("Retained process update 1.");
      const replayed = host.querySelector<HTMLDetailsElement>(
        "details.agentic-live-activity",
      );
      expect(replayed?.classList.contains("agentic-live-activity--settled")).toBe(
        true,
      );
      expect(replayed?.open).toBe(false);
      expect(
        host.querySelector(".agentic-live-output-announcer")?.textContent,
      ).toBe("");

      await vi.advanceTimersByTimeAsync(30_000);
      expect(getAgentSession).toHaveBeenCalledTimes(1);
      expect(streamAgentSession).toHaveBeenCalledTimes(1);

      await controller.deactivate?.();
      await controller.activate?.();
      await vi.advanceTimersByTimeAsync(250);
      expect(getAgentSession).toHaveBeenCalledTimes(2);
      expect(streamAgentSession).toHaveBeenCalledTimes(2);
      expect(streamAgentSession.mock.calls[1]?.[0].activityAfterByTurn).toEqual({
        [completed.turnId]: 1,
      });
      expect(host.textContent).toContain("Retained process update 2.");
      expect(
        host.querySelector<HTMLDetailsElement>("details.agentic-live-activity")
          ?.open,
      ).toBe(false);

      await vi.advanceTimersByTimeAsync(30_000);
      expect(getAgentSession).toHaveBeenCalledTimes(2);
      expect(streamAgentSession).toHaveBeenCalledTimes(2);

      await controller.deactivate?.();
    } finally {
      vi.useRealTimers();
    }
  });
});
