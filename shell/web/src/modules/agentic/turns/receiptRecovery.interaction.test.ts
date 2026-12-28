import { createWorkspaceFixture } from "../interactionFixtures/workspace.test.fixture";
import { describe, test, vi, expect } from "vitest";
import { functionToolOperations, CONVERSATION_TOOL_PROFILE, toolReview } from "../../../../test-support/functionToolConversation";
import { ApiClientError } from "../../../bridge/transport/apiClient";
import { FunctionToolProfileToolsChangedError } from "../../../contracts/functionTools/functionToolGrants";
import { completedSessionTurn, completedSubmission, emptySession, sessionWithTurn, functionToolSessionTurn, pendingComputerOperationApproval, SESSION_ID } from "../interactionFixtures/sessions.test.fixture";
import type { AgenticViewOperations, AgentSessionTurn } from "../../../contracts/agents/agentic";
import { queryButton, waitForAbort, deferred } from "../interactionFixtures/browser.test.fixture";
describe("Agentic workspace interaction boundary", () => {
  const { renderAgentic, disposeRenderedAgenticViews } = createWorkspaceFixture();

  test.each(["queued", "running"] as const)("defers computer-operation discovery for a %s receipt until its Run is bound", async state => {
    vi.useFakeTimers();
    const preparing = { ...functionToolSessionTurn("queued"), state, jobId: null, runId: null };
    let visible = sessionWithTurn(emptySession(), preparing);
    let publish: ((view: typeof visible) => void) | undefined;
    const getApproval = vi.fn(async () => pendingComputerOperationApproval());
    const decide = vi.fn();
    const pending = renderAgentic({
      functionTools: functionToolOperations(), durableSession: visible,
      getAgentSession: vi.fn(async () => visible),
      streamAgentSession: vi.fn(async ({ onSnapshot, signal }) => { publish = onSnapshot; await waitForAbort(signal); }),
      getAgentSessionComputerOperationApproval: getApproval, decideAgentSessionComputerOperation: decide,
    });
    await vi.advanceTimersByTimeAsync(250);
    const { host } = await pending;
    await vi.advanceTimersByTimeAsync(5_000);
    expect(getApproval).not.toHaveBeenCalled();
    expect(publish).toBeDefined();
    visible = sessionWithTurn(emptySession(), { ...preparing, state: "running", revision: 3,
      latestEventSequence: preparing.latestEventSequence + 1,
      jobId: "10000000-0000-4000-8000-000000000001", runId: "10000000-0000-4000-8000-000000000002" });
    publish!(visible);
    await vi.advanceTimersByTimeAsync(0);
    expect(getApproval).toHaveBeenCalledOnce();
    expect(host.querySelector<HTMLElement>(".agentic-operation-approval")?.hidden).toBe(false);
    expect(decide).not.toHaveBeenCalled();
    await disposeRenderedAgenticViews();
  });

  test("an unavailable acceptance receipt preserves the transcript and warning during background reconciliation", async () => {
    const tools = functionToolOperations();
    tools.submit.mockRejectedValue(new ApiClientError("Acceptance response lost", "network"));
    tools.recoverSubmission.mockRejectedValue(new ApiClientError("Receipt unavailable", "http", 503));
    const prior = sessionWithTurn(emptySession(), completedSessionTurn(["Earlier message."], completedSubmission()));
    const poll = deferred<typeof prior>();
    const getAgentSession = vi.fn<NonNullable<AgenticViewOperations["getAgentSession"]>>()
      .mockResolvedValue(prior).mockResolvedValueOnce(prior).mockResolvedValueOnce(prior)
      .mockImplementationOnce(() => poll.promise);
    const streamAgentSession = vi.fn<NonNullable<AgenticViewOperations["streamAgentSession"]>>(async ({ onSnapshot }) => onSnapshot(prior));
    vi.useFakeTimers();
    const mounted = renderAgentic({ functionTools: tools, getAgentSession, streamAgentSession,
      sequentialCatalog: { defaultPresetId: CONVERSATION_TOOL_PROFILE.presetId, presets: [] } });
    await vi.advanceTimersByTimeAsync(250);
    const { host } = await mounted;
    const goal = host.querySelector<HTMLTextAreaElement>(".agentic-field--goal textarea")!;
    goal.value = "Try again";
    goal.dispatchEvent(new Event("input", { bubbles: true }));
    queryButton(host, "Send")!.click();
    await vi.advanceTimersByTimeAsync(0);
    const history = host.querySelector(".agentic-history")!;
    const message = history.firstElementChild;
    const warning = host.querySelector(".agentic-result-card .agentic-notice--warning");
    expect(warning).not.toBeNull();
    await vi.advanceTimersByTimeAsync(4_999);
    expect(getAgentSession).toHaveBeenCalledTimes(2);
    await vi.advanceTimersByTimeAsync(1);
    expect(getAgentSession).toHaveBeenCalledTimes(3);
    expect(host.querySelector<HTMLElement>(".agentic-session-loading")?.hidden).toBe(true);
    const waitingReceipts = tools.recoverSubmission.mock.calls.length;
    await vi.advanceTimersByTimeAsync(5_000);
    expect(tools.recoverSubmission).toHaveBeenCalledTimes(waitingReceipts + 1);
    expect(getAgentSession).toHaveBeenCalledTimes(3);
    poll.resolve(prior);
    await vi.advanceTimersByTimeAsync(0);
    expect(history.firstElementChild).toBe(message);
    expect(host.querySelector(".agentic-result-card .agentic-notice--warning")).toBe(warning);
    expect(goal.value).toBe("Try again");
    expect(queryButton(host, "Checking delivery")?.disabled).toBe(true);
    expect(tools.submit).toHaveBeenCalledOnce();
    const receipts = tools.recoverSubmission.mock.calls.length;
    await vi.advanceTimersByTimeAsync(4_999);
    expect(tools.recoverSubmission).toHaveBeenCalledTimes(receipts);
    await vi.advanceTimersByTimeAsync(1);
    expect(tools.recoverSubmission).toHaveBeenCalledTimes(receipts + 1);
    expect(history.firstElementChild).toBe(message);
    expect(host.querySelector(".agentic-result-card .agentic-notice--warning")).toBe(warning);
    tools.recoverSubmission.mockRejectedValue(new FunctionToolProfileToolsChangedError());
    await vi.advanceTimersByTimeAsync(5_000);
    expect(goal.value).toBe("Try again");
    expect(goal.disabled).toBe(false);
    expect(queryButton(host, "Checking delivery")).toBeUndefined();
    expect(host.textContent).toContain("Tools or their model provider changed. Review and save this profile’s tools before continuing.");
    const stoppedReads = getAgentSession.mock.calls.length;
    const stoppedReceipts = tools.recoverSubmission.mock.calls.length;
    await vi.advanceTimersByTimeAsync(10_000);
    expect(getAgentSession).toHaveBeenCalledTimes(stoppedReads);
    expect(tools.recoverSubmission).toHaveBeenCalledTimes(stoppedReceipts);
    expect(tools.submit).toHaveBeenCalledOnce();
  });

  test("ordinary acceptance ignores another browser's turn and recovers only its exact receipt", async () => {
    const original = completedSessionTurn(["My original message."], completedSubmission());
    const unrelated = { ...completedSessionTurn(["Another browser's message."], completedSubmission()),
      turnId: "10000000-0000-4000-8000-000000000001" };
    let visible = emptySession();
    let receiptAvailable = false;
    const submitAgentSessionTurn = vi.fn<NonNullable<AgenticViewOperations["submitAgentSessionTurn"]>>()
      .mockRejectedValue(new ApiClientError("Acceptance response lost", "network"));
    const recoverAgentSessionTurnSubmission = vi.fn<NonNullable<AgenticViewOperations["recoverAgentSessionTurnSubmission"]>>(async () =>
      receiptAvailable ? { turn: original, duplicate: true } : null);
    const getAgentSession = vi.fn<NonNullable<AgenticViewOperations["getAgentSession"]>>(async () => visible);
    const streamAgentSession = vi.fn<NonNullable<AgenticViewOperations["streamAgentSession"]>>(async ({ onSnapshot }) => onSnapshot(visible));
    vi.useFakeTimers();
    const pending = renderAgentic({ submitAgentSessionTurn, recoverAgentSessionTurnSubmission,
      getAgentSession, streamAgentSession });
    await vi.advanceTimersByTimeAsync(250);
    const { host } = await pending;
    const goal = host.querySelector<HTMLTextAreaElement>(".agentic-field--goal textarea")!;
    goal.value = "My original message.";
    goal.dispatchEvent(new Event("input", { bubbles: true }));
    queryButton(host, "Send")!.click();
    await vi.advanceTimersByTimeAsync(0);
    visible = sessionWithTurn(emptySession(), unrelated);
    await vi.advanceTimersByTimeAsync(1_500);
    expect(host.textContent).toContain("Another browser's message.");
    expect(goal.value).toBe("My original message.");
    expect(queryButton(host, "Checking delivery")?.disabled).toBe(true);
    receiptAvailable = true;
    visible = sessionWithTurn(visible, original);
    await vi.advanceTimersByTimeAsync(1_500);
    expect(goal.value).toBe("");
    expect(queryButton(host, "Checking delivery")).toBeUndefined();
    expect(submitAgentSessionTurn).toHaveBeenCalledOnce();
    const recoveryCount = recoverAgentSessionTurnSubmission.mock.calls.length;
    await vi.advanceTimersByTimeAsync(3_000);
    expect(recoverAgentSessionTurnSubmission).toHaveBeenCalledTimes(recoveryCount);
  });


  test("keeps unknown function-tool acceptance locked when recovery is pending and another tab adds a canonical turn", async () => {
    const tools = functionToolOperations();
    tools.submit.mockRejectedValue(new ApiClientError("Acceptance response lost", "network"));
    tools.recoverSubmission.mockResolvedValue(null);
    const unrelated = completedSessionTurn(["Message from another tab."], completedSubmission());
    let visible = emptySession();
    const getAgentSession = vi.fn<NonNullable<AgenticViewOperations["getAgentSession"]>>(async () => visible);
    const streamAgentSession = vi.fn<NonNullable<AgenticViewOperations["streamAgentSession"]>>(async ({ onSnapshot }) => {
      onSnapshot(visible);
    });
    vi.useFakeTimers();
    const pending = renderAgentic({ functionTools: tools, getAgentSession, streamAgentSession,
      sequentialCatalog: { defaultPresetId: CONVERSATION_TOOL_PROFILE.presetId, presets: [] } });
    await vi.advanceTimersByTimeAsync(250);
    const { host } = await pending;
    const goal = host.querySelector<HTMLTextAreaElement>(".agentic-field--goal textarea")!;
    goal.value = "My original message.";
    goal.dispatchEvent(new Event("input", { bubbles: true }));
    queryButton(host, "Send")!.click();
    await vi.advanceTimersByTimeAsync(0);
    visible = sessionWithTurn(emptySession(), unrelated);
    await vi.advanceTimersByTimeAsync(1_500);
    expect(host.textContent).toContain("Message from another tab.");
    expect(goal.value).toBe("My original message.");
    expect(goal.disabled).toBe(true);
    expect(queryButton(host, "Checking delivery")?.disabled).toBe(true);
    expect(tools.recoverSubmission.mock.calls.length).toBeGreaterThan(1);
    expect(tools.observeInitial).not.toHaveBeenCalled();
    expect(tools.decideInitial).not.toHaveBeenCalled();
    expect(tools.submit).toHaveBeenCalledOnce();
  });

  test("resumes unknown function-tool acceptance only after its exact queued receipt is recovered", async () => {
    const tools = functionToolOperations();
    tools.submit.mockRejectedValue(new ApiClientError("Acceptance response lost", "network"));
    const turn = functionToolSessionTurn("queued");
    let visible = emptySession();
    let receiptAvailable = false;
    tools.recoverSubmission.mockImplementation(async () => {
      if (!receiptAvailable) return null;
      visible = sessionWithTurn(emptySession(), turn);
      return { turn, duplicate: true };
    });
    const review = toolReview("recovered-initial-review");
    tools.observeInitial.mockResolvedValueOnce({
      revision: 1, state: "prepared", jobId: null, runId: null,
      toolPresenterReady: false, review,
    });
    const getAgentSession = vi.fn<NonNullable<AgenticViewOperations["getAgentSession"]>>(async () => visible);
    const streamAgentSession = vi.fn<NonNullable<AgenticViewOperations["streamAgentSession"]>>(async ({ onSnapshot, signal }) => {
      onSnapshot(visible);
      if (visible.summary.activeTurnId !== null) await waitForAbort(signal);
    });
    vi.useFakeTimers();
    const pending = renderAgentic({ functionTools: tools, getAgentSession, streamAgentSession,
      sequentialCatalog: { defaultPresetId: CONVERSATION_TOOL_PROFILE.presetId, presets: [] } });
    await vi.advanceTimersByTimeAsync(250);
    const { host, operations } = await pending;
    const goal = host.querySelector<HTMLTextAreaElement>(".agentic-field--goal textarea")!;
    goal.value = "hi";
    goal.dispatchEvent(new Event("input", { bubbles: true }));
    queryButton(host, "Send")!.click();
    await vi.advanceTimersByTimeAsync(0);
    expect(queryButton(host, "Checking delivery")?.disabled).toBe(true);
    expect(goal.value).toBe("hi");
    expect(tools.observeInitial).not.toHaveBeenCalled();
    receiptAvailable = true;
    await vi.advanceTimersByTimeAsync(1_500);
    expect(tools.recoverSubmission).toHaveBeenCalledWith(expect.objectContaining({ sessionId: SESSION_ID, signal: expect.any(AbortSignal) }));
    expect(tools.observeInitial).toHaveBeenCalledWith(expect.objectContaining({ sessionId: SESSION_ID, turnId: turn.turnId }));
    expect(tools.observeInitial.mock.calls.map(([request]) => request.afterRevision)).toEqual([0, 1]);
    const panel = host.querySelector<HTMLElement>(".agentic-tool-consent")!;
    expect(panel.hidden).toBe(false);
    expect(panel.querySelector("pre")?.textContent).toBe(review.rendering);
    expect(goal.value).toBe("");
    expect(queryButton(host, "Checking delivery")).toBeUndefined();
    expect(tools.decideInitial).not.toHaveBeenCalled();
    expect(tools.submit).toHaveBeenCalledOnce();
    expect(operations.submitAgentSessionTurn).not.toHaveBeenCalled();
    const recoveredCount = tools.recoverSubmission.mock.calls.length;
    await vi.advanceTimersByTimeAsync(3_000);
    expect(tools.recoverSubmission).toHaveBeenCalledTimes(recoveredCount);
    expect(tools.observeInitial.mock.calls.map(([request]) => request.afterRevision)).toEqual([0, 1]);
  });

  test.each(["queued", "failed"] as const)("displays the canonical %s turn while exact receipt recovery for unknown function-tool acceptance is still pending", async (state) => {
    const tools = functionToolOperations();
    tools.submit.mockRejectedValue(new ApiClientError("Acceptance response lost", "network"));
    const turn = functionToolSessionTurn(state);
    const receipt = deferred<{ turn: AgentSessionTurn; duplicate: boolean } | null>();
    let receiptAdopted = false;
    tools.recoverSubmission.mockImplementation(async () => {
      const recovered = await receipt.promise;
      receiptAdopted = true;
      return recovered;
    });
    // The real bridge will not attach queue custody while this submission's
    // owner is still recovering its exact acceptance receipt.
    tools.recoverQueuedTurn.mockImplementation(async () => receiptAdopted ? "attached" : "pending");
    const review = toolReview("receipt-after-canonical-turn");
    tools.observeInitial.mockResolvedValueOnce({
      revision: 1, state: "prepared", jobId: null, runId: null,
      toolPresenterReady: false, review,
    });
    let visible = emptySession();
    const getAgentSession = vi.fn<NonNullable<AgenticViewOperations["getAgentSession"]>>(async () => visible);
    const streamAgentSession = vi.fn<NonNullable<AgenticViewOperations["streamAgentSession"]>>(async ({ onSnapshot }) => {
      onSnapshot(visible);
    });
    vi.useFakeTimers();
    const pending = renderAgentic({ functionTools: tools, getAgentSession, streamAgentSession,
      sequentialCatalog: { defaultPresetId: CONVERSATION_TOOL_PROFILE.presetId, presets: [] } });
    await vi.advanceTimersByTimeAsync(250);
    const { host } = await pending;
    const goal = host.querySelector<HTMLTextAreaElement>(".agentic-field--goal textarea")!;
    goal.value = "hi";
    goal.dispatchEvent(new Event("input", { bubbles: true }));
    queryButton(host, "Send")!.click();
    await vi.advanceTimersByTimeAsync(0);
    expect(tools.recoverSubmission).toHaveBeenCalledOnce();
    visible = sessionWithTurn(emptySession(), turn);
    await vi.advanceTimersByTimeAsync(1_500);
    expect(getAgentSession.mock.calls.length).toBeGreaterThan(2);
    expect(host.textContent).toContain("1 exchange");
    expect(host.querySelectorAll(`[data-turn-id="${turn.turnId}"]`).length).toBeGreaterThan(0);
    expect(goal.value).toBe("hi");
    expect(queryButton(host, "Checking delivery")?.disabled).toBe(true);
    expect(tools.observeInitial).not.toHaveBeenCalled();
    receipt.resolve({ turn, duplicate: true });
    await vi.advanceTimersByTimeAsync(750);
    expect(goal.value).toBe("");
    expect(queryButton(host, "Checking delivery")).toBeUndefined();
    if (state === "queued") {
      const panel = host.querySelector<HTMLElement>(".agentic-tool-consent")!;
      expect(panel.hidden).toBe(false);
      expect(panel.querySelector("pre")?.textContent).toBe(review.rendering);
      expect(tools.observeInitial.mock.calls.map(([request]) => request.afterRevision)).toEqual([0, 1]);
    } else {
      expect(host.textContent).toContain("Core couldn’t start the Agent, and the cause has not been established.");
      expect(queryButton(host, "Review profile")).toBeDefined();
      expect(goal.disabled).toBe(false);
      expect(queryButton(host, "Send")).toBeDefined();
      expect(tools.observeInitial).not.toHaveBeenCalled();
    }
    expect(tools.recoverSubmission).toHaveBeenCalledOnce();
    expect(tools.decideInitial).not.toHaveBeenCalled();
    expect(tools.submit).toHaveBeenCalledOnce();
  });

  test("retains an exact receipt for unknown function-tool acceptance when it arrives after the recovery read deadline", async () => {
    const tools = functionToolOperations();
    tools.submit.mockRejectedValue(new ApiClientError("Acceptance response lost", "network"));
    const turn = functionToolSessionTurn("queued");
    const receipt = deferred<{ turn: AgentSessionTurn; duplicate: boolean } | null>();
    tools.recoverSubmission.mockResolvedValue(null)
      .mockResolvedValueOnce(null)
      .mockImplementationOnce(() => receipt.promise);
    const review = toolReview("receipt-after-read-deadline");
    tools.observeInitial.mockResolvedValueOnce({
      revision: 1, state: "prepared", jobId: null, runId: null,
      toolPresenterReady: false, review,
    });
    let visible = emptySession();
    const getAgentSession = vi.fn<NonNullable<AgenticViewOperations["getAgentSession"]>>(async () => visible);
    const streamAgentSession = vi.fn<NonNullable<AgenticViewOperations["streamAgentSession"]>>(async ({ onSnapshot, signal }) => {
      onSnapshot(visible);
      if (visible.summary.activeTurnId !== null) await waitForAbort(signal);
    });
    vi.useFakeTimers();
    const pending = renderAgentic({ functionTools: tools, getAgentSession, streamAgentSession,
      sequentialCatalog: { defaultPresetId: CONVERSATION_TOOL_PROFILE.presetId, presets: [] } });
    await vi.advanceTimersByTimeAsync(250);
    const { host } = await pending;
    const goal = host.querySelector<HTMLTextAreaElement>(".agentic-field--goal textarea")!;
    goal.value = "hi";
    goal.dispatchEvent(new Event("input", { bubbles: true }));
    queryButton(host, "Send")!.click();
    await vi.advanceTimersByTimeAsync(750);
    expect(tools.recoverSubmission).toHaveBeenCalledTimes(2);
    const signal = tools.recoverSubmission.mock.calls[1]![0].signal!;
    expect(signal.aborted).toBe(false);
    await vi.advanceTimersByTimeAsync(8_000);
    expect(signal.aborted).toBe(true);
    expect(goal.value).toBe("hi");
    expect(tools.observeInitial).not.toHaveBeenCalled();
    visible = sessionWithTurn(emptySession(), turn);
    receipt.resolve({ turn, duplicate: true });
    await vi.advanceTimersByTimeAsync(750);
    const panel = host.querySelector<HTMLElement>(".agentic-tool-consent")!;
    expect(panel.hidden).toBe(false);
    expect(panel.querySelector("pre")?.textContent).toBe(review.rendering);
    expect(tools.observeInitial.mock.calls.map(([request]) => request.afterRevision)).toEqual([0, 1]);
    expect(tools.observeInitial).toHaveBeenCalledWith(expect.objectContaining({ sessionId: SESSION_ID, turnId: turn.turnId }));
    expect(goal.value).toBe("");
    expect(queryButton(host, "Checking delivery")).toBeUndefined();
    await vi.advanceTimersByTimeAsync(3_000);
    expect(tools.recoverSubmission).toHaveBeenCalledTimes(2);
    expect(tools.observeInitial.mock.calls.map(([request]) => request.afterRevision)).toEqual([0, 1]);
    expect(tools.decideInitial).not.toHaveBeenCalled();
    expect(tools.submit).toHaveBeenCalledOnce();
  });

  test.each([
    { failedReads: 0, queuedReceipt: false },
    { failedReads: 2, queuedReceipt: false },
    { failedReads: 0, queuedReceipt: true },
  ])("reconciles unknown function-tool acceptance after an empty closing stream (failed reads: $failedReads, queued receipt: $queuedReceipt)", async ({ failedReads, queuedReceipt }) => {
    const profile = CONVERSATION_TOOL_PROFILE;
    const failedTurn = functionToolSessionTurn("failed");
    const terminal = sessionWithTurn(emptySession(), failedTurn);
    let visible = emptySession();
    let readCount = 0;
    const getAgentSession = vi.fn<NonNullable<AgenticViewOperations["getAgentSession"]>>(async () => {
      readCount += 1;
      if (readCount <= 3) return emptySession();
      if (readCount <= 3 + failedReads) throw new ApiClientError("Temporarily unavailable", "network");
      visible = terminal;
      return visible;
    });
    const streamAgentSession = vi.fn<NonNullable<AgenticViewOperations["streamAgentSession"]>>(async ({ onSnapshot }) => {
      onSnapshot(visible);
    });
    const tools = functionToolOperations();
    tools.submit.mockRejectedValue(new ApiClientError("Acceptance response lost", "network"));
    tools.recoverSubmission.mockImplementation(async () =>
      visible.summary.latestTurnId === failedTurn.turnId
        ? { turn: queuedReceipt ? functionToolSessionTurn("queued") : failedTurn, duplicate: true }
        : null);
    vi.useFakeTimers();
    const pending = renderAgentic({ functionTools: tools, getAgentSession, streamAgentSession,
      sequentialCatalog: { defaultPresetId: profile.presetId, presets: [] } });
    await vi.advanceTimersByTimeAsync(250);
    const { host } = await pending;
    const goal = host.querySelector<HTMLTextAreaElement>(".agentic-field--goal textarea")!;
    goal.value = "hi";
    goal.dispatchEvent(new Event("input", { bubbles: true }));
    queryButton(host, "Send")!.click();
    await vi.advanceTimersByTimeAsync(0);
    expect(tools.submit).toHaveBeenCalledOnce();
    expect(streamAgentSession).toHaveBeenCalled();
    expect(getAgentSession).toHaveBeenCalledTimes(2);
    expect(queryButton(host, "Checking delivery")?.disabled).toBe(true);
    await vi.advanceTimersByTimeAsync(4_500);
    expect(host.textContent).toContain("Core couldn’t start the Agent, and the cause has not been established.");
    expect(queryButton(host, "Review profile")).toBeDefined();
    expect(host.textContent).toContain("1 exchange");
    expect(host.querySelectorAll(`[data-turn-id="${failedTurn.turnId}"]`).length).toBeGreaterThan(0);
    expect(goal.disabled).toBe(false);
    expect(goal.value).toBe("");
    expect(queryButton(host, "Checking delivery")).toBeUndefined();
    expect(queryButton(host, "Send")).toBeDefined();
    expect(host.textContent).not.toContain("no new turn is yet visible");
    expect(tools.submit).toHaveBeenCalledOnce();
    expect(tools.recoverSubmission).toHaveBeenCalled();
    expect(tools.observeInitial).not.toHaveBeenCalled();
    const settledReadCount = getAgentSession.mock.calls.length;
    const settledStreamCount = streamAgentSession.mock.calls.length;
    const settledRecoveryCount = tools.recoverSubmission.mock.calls.length;
    await vi.advanceTimersByTimeAsync(3_000);
    expect(getAgentSession).toHaveBeenCalledTimes(settledReadCount);
    expect(streamAgentSession).toHaveBeenCalledTimes(settledStreamCount);
    expect(tools.recoverSubmission).toHaveBeenCalledTimes(settledRecoveryCount);
    expect(tools.submit).toHaveBeenCalledOnce();
  });

  test("stops unknown function-tool acceptance recovery polls when the view is disposed", async () => {
    const tools = functionToolOperations();
    tools.submit.mockRejectedValue(new ApiClientError("Acceptance response lost", "network"));
    const getAgentSession = vi.fn<NonNullable<AgenticViewOperations["getAgentSession"]>>()
      .mockResolvedValue(emptySession());
    const streamAgentSession = vi.fn<NonNullable<AgenticViewOperations["streamAgentSession"]>>(async ({ onSnapshot }) => {
      onSnapshot(emptySession());
    });
    vi.useFakeTimers();
    const pending = renderAgentic({ functionTools: tools, getAgentSession, streamAgentSession,
      sequentialCatalog: { defaultPresetId: CONVERSATION_TOOL_PROFILE.presetId, presets: [] } });
    await vi.advanceTimersByTimeAsync(250);
    const { host } = await pending;
    const goal = host.querySelector<HTMLTextAreaElement>(".agentic-field--goal textarea")!;
    goal.value = "hi";
    goal.dispatchEvent(new Event("input", { bubbles: true }));
    queryButton(host, "Send")!.click();
    await vi.advanceTimersByTimeAsync(1_500);
    expect(getAgentSession.mock.calls.length).toBeGreaterThan(2);
    expect(queryButton(host, "Checking delivery")?.disabled).toBe(true);
    expect(tools.recoverSubmission).toHaveBeenCalled();
    await disposeRenderedAgenticViews();
    const stoppedReadCount = getAgentSession.mock.calls.length;
    const stoppedStreamCount = streamAgentSession.mock.calls.length;
    const stoppedRecoveryCount = tools.recoverSubmission.mock.calls.length;
    await vi.advanceTimersByTimeAsync(5_000);
    expect(getAgentSession).toHaveBeenCalledTimes(stoppedReadCount);
    expect(streamAgentSession).toHaveBeenCalledTimes(stoppedStreamCount);
    expect(tools.recoverSubmission).toHaveBeenCalledTimes(stoppedRecoveryCount);
    expect(tools.submit).toHaveBeenCalledOnce();
  });

  test("aborts unknown function-tool acceptance recovery on disposal and ignores a late queued receipt", async () => {
    const tools = functionToolOperations();
    tools.submit.mockRejectedValue(new ApiClientError("Acceptance response lost", "network"));
    const turn = functionToolSessionTurn("queued");
    const receipt = deferred<{ turn: AgentSessionTurn; duplicate: boolean } | null>();
    tools.recoverSubmission.mockImplementation(() => receipt.promise);
    const getAgentSession = vi.fn<NonNullable<AgenticViewOperations["getAgentSession"]>>()
      .mockResolvedValue(emptySession());
    const streamAgentSession = vi.fn<NonNullable<AgenticViewOperations["streamAgentSession"]>>(async ({ onSnapshot }) => {
      onSnapshot(emptySession());
    });
    vi.useFakeTimers();
    const pending = renderAgentic({ functionTools: tools, getAgentSession, streamAgentSession,
      sequentialCatalog: { defaultPresetId: CONVERSATION_TOOL_PROFILE.presetId, presets: [] } });
    await vi.advanceTimersByTimeAsync(250);
    const { host } = await pending;
    const goal = host.querySelector<HTMLTextAreaElement>(".agentic-field--goal textarea")!;
    goal.value = "hi";
    goal.dispatchEvent(new Event("input", { bubbles: true }));
    queryButton(host, "Send")!.click();
    await vi.advanceTimersByTimeAsync(0);
    expect(tools.recoverSubmission).toHaveBeenCalledOnce();
    const signal = tools.recoverSubmission.mock.calls[0]![0].signal!;
    expect(signal.aborted).toBe(false);
    const disposing = disposeRenderedAgenticViews();
    await vi.advanceTimersByTimeAsync(0);
    expect(signal.aborted).toBe(true);
    receipt.resolve({ turn, duplicate: true });
    await disposing;
    await vi.advanceTimersByTimeAsync(3_000);
    expect(tools.recoverSubmission).toHaveBeenCalledOnce();
    expect(tools.observeInitial).not.toHaveBeenCalled();
    expect(tools.decideInitial).not.toHaveBeenCalled();
    expect(tools.submit).toHaveBeenCalledOnce();
  });
});
