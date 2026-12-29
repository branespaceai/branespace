import { createWorkspaceFixture } from "../interactionFixtures/workspace.test.fixture";
import { describe, test, vi, expect } from "vitest";
import { deferred, waitForElement, waitFor, queryButton, waitForAbort } from "../interactionFixtures/browser.test.fixture";
import type { ModelOnlyAgentRunSubmission, AgenticViewOperations, AgentSessionTurn, AgentSessionView } from "../../../contracts/agents/agentic";
import { completedSubmission, completedSessionTurn, sessionWithTurn, emptySession } from "../interactionFixtures/sessions.test.fixture";
import { ApiClientError } from "../../../bridge/transport/apiClient";
describe("Agentic workspace interaction boundary", () => {
  const { renderAgentic } = createWorkspaceFixture();

  test("an unreviewed Windows shell keeps the selected Agent and draft and offers its exact review before Send", async () => {
    const read = vi.fn<NonNullable<AgenticViewOperations["readComputerShellReview"]>>().mockResolvedValue("review_required");
    const open = vi.fn();
    const { host, operations } = await renderAgentic({ readComputerShellReview: read, onReviewWindowsShell: open });
    const goal = await waitForElement<HTMLTextAreaElement>(host, "textarea");
    goal.value = "Keep the original draft"; goal.dispatchEvent(new Event("input", { bubbles: true }));
    await waitFor(() => !!queryButton(host, "Review Windows PowerShell"));
    expect(queryButton(host, "Chat without commands")).toBeUndefined();
    expect(queryButton(host, "Send")?.disabled).toBe(true);
    queryButton(host, "Review Windows PowerShell")!.click();
    expect(open).toHaveBeenCalledExactlyOnceWith(read.mock.calls[0][0]);
    expect(read.mock.calls[0][0].presetId).toBeTruthy();
    expect(read.mock.calls[0][0].presetRevision).toBeTruthy();
    host.querySelector("form")!.dispatchEvent(new Event("submit", { bubbles: true, cancelable: true }));
    expect(operations.submitAgentSessionTurn).not.toHaveBeenCalled();
    expect(goal.value).toBe("Keep the original draft");
  });

  test("PowerShell revision drift between viewing a selected Agent and Send keeps the draft out of the durable queue", async () => {
    const read = vi.fn<NonNullable<AgenticViewOperations["readComputerShellReview"]>>()
      .mockResolvedValueOnce("selected").mockResolvedValue("review_required");
    const { host, operations } = await renderAgentic({ readComputerShellReview: read });
    const goal = await waitForElement<HTMLTextAreaElement>(host, "textarea");
    goal.value = "Pending local review"; goal.dispatchEvent(new Event("input", { bubbles: true }));
    await waitFor(() => queryButton(host, "Send")?.disabled === false);
    queryButton(host, "Send")!.click();
    await waitFor(() => host.textContent?.includes("This Agent needs a reviewed Windows PowerShell"));
    expect(queryButton(host, "Send")?.disabled).toBe(true);
    expect(read).toHaveBeenCalledTimes(2);
    expect(read.mock.calls[1][0]).toEqual(read.mock.calls[0][0]);
    expect(operations.submitAgentSessionTurn).not.toHaveBeenCalled();
    expect(goal.value).toBe("Pending local review");
  });

  test("a missing run controls source blocks an ordinary autonomous turn without clearing the draft", async () => {
    const openControls = vi.fn();
    const { host, operations } = await renderAgentic({ runControls: undefined, onOpenRunControls: openControls });
    const goal = await waitForElement<HTMLTextAreaElement>(host, "textarea");
    goal.value = "Keep this draft until policy is available.";
    goal.dispatchEvent(new Event("input", { bubbles: true }));
    await waitFor(() => queryButton(host, "Send")?.disabled === false);
    queryButton(host, "Send")!.click();
    await waitFor(() => host.textContent?.includes("Run controls are unavailable. Your message has not been sent."));
    expect(operations.submitAgentSessionTurn).not.toHaveBeenCalled();
    expect(goal.value).toBe("Keep this draft until policy is available.");
    queryButton(host, "Open Run controls")!.click();
    expect(openControls).toHaveBeenCalledOnce();
  });


  test("submits with plain Enter while preserving modified Enter and the centered send icon", async () => {
    const pending = deferred<ModelOnlyAgentRunSubmission>();
    const submitModelOnlyRun = vi
      .fn<AgenticViewOperations["submitModelOnlyRun"]>()
      .mockReturnValue(pending.promise);
    const { host } = await renderAgentic({ submitModelOnlyRun });
    const goal = await waitForElement<HTMLTextAreaElement>(host, "textarea");
    goal.value = "Submit from the keyboard.";
    goal.dispatchEvent(new Event("input", { bubbles: true }));
    await waitFor(() => queryButton(host, "Send")?.disabled === false);

    const send = queryButton(host, "Send");
    const sendIcon = send?.querySelector(".agentic-run-action__icon");
    expect(send?.getAttribute("aria-label")).toBe("Send message");
    expect(sendIcon).not.toBeNull();

    for (const variant of [
      { shiftKey: true },
      { ctrlKey: true },
      { altKey: true },
      { metaKey: true },
      { isComposing: true },
      { keyCode: 229 },
      { repeat: true },
    ] satisfies readonly KeyboardEventInit[]) {
      const event = new KeyboardEvent("keydown", {
        key: "Enter",
        bubbles: true,
        cancelable: true,
        ...variant,
      });
      expect(goal.dispatchEvent(event)).toBe(true);
      expect(event.defaultPrevented).toBe(false);
    }
    expect(submitModelOnlyRun).not.toHaveBeenCalled();
    const matchMedia = window.matchMedia;
    window.matchMedia = () => ({ matches: true, media: "(pointer: coarse)", onchange: null,
      addListener() {}, removeListener() {}, addEventListener() {}, removeEventListener() {}, dispatchEvent: () => true });
    const touchEnter = new KeyboardEvent("keydown", { key: "Enter", bubbles: true, cancelable: true });
    expect(goal.dispatchEvent(touchEnter)).toBe(true);
    expect(submitModelOnlyRun).not.toHaveBeenCalled();
    window.matchMedia = matchMedia;


    const enter = new KeyboardEvent("keydown", {
      key: "Enter",
      bubbles: true,
      cancelable: true,
    });
    expect(goal.dispatchEvent(enter)).toBe(false);
    expect(enter.defaultPrevented).toBe(true);
    await waitFor(() => submitModelOnlyRun.mock.calls.length === 1);
    expect(queryButton(host, "Sending…")?.getAttribute("aria-label")).toBe(
      "Sending…",
    );
    expect(send?.querySelector(".agentic-run-action__icon")).toBe(sendIcon);

    goal.dispatchEvent(
      new KeyboardEvent("keydown", {
        key: "Enter",
        bubbles: true,
        cancelable: true,
      }),
    );
    expect(submitModelOnlyRun).toHaveBeenCalledTimes(1);

    pending.resolve(completedSubmission());
    await waitFor(() => host.textContent?.includes("real model output"));
    expect(queryButton(host, "Send")?.getAttribute("aria-label")).toBe(
      "Send message",
    );
    expect(send?.querySelector(".agentic-run-action__icon")).toBe(sendIcon);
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

    await waitFor(() => host.textContent?.includes("Checking whether your message was received"));
    const locked = queryButton(host, "Checking delivery");
    expect(locked?.disabled).toBe(true);
    host.querySelector("form")?.dispatchEvent(
      new SubmitEvent("submit", { bubbles: true, cancelable: true }),
    );
    await Promise.resolve();
    expect(submitModelOnlyRun).toHaveBeenCalledTimes(1);
  });

  test.each([
    [undefined, "The message could not be prepared locally, so nothing was sent."],
    ["workspace_review_storage_unavailable", "Core could not confirm that your sharing decision was saved."],
    ["workspace_review_unavailable", "The sharing review did not finish."],
    ["workspace_review_cancelled", "Sharing was cancelled."],
    ["workspace_profile_unavailable", "Choose a profile with tool support for this app"],
  ] as const)("keeps the draft editable and reports the pre-dispatch failure (%s)", async (code, notice) => {
    const priorTurn = completedSessionTurn(
      ["Thank you. You did an awesome job."],
      completedSubmission(),
    );
    const submitAgentSessionTurn = vi
      .fn<NonNullable<AgenticViewOperations["submitAgentSessionTurn"]>>()
      .mockRejectedValue(
        new ApiClientError(
          "Agent session goal block is invalid.",
          "invalid_request",
          undefined,
          code,
        ),
      );
    const { host } = await renderAgentic({
      durableSession: sessionWithTurn(emptySession(), priorTurn),
      submitAgentSessionTurn,
    });
    const goal = await waitForElement<HTMLTextAreaElement>(host, "textarea");
    const message = "The C++ is one of the greatest programming languages. ";
    goal.value = message;
    goal.dispatchEvent(new Event("input", { bubbles: true }));
    await waitFor(() => queryButton(host, "Send")?.disabled === false);

    queryButton(host, "Send")?.click();

    await waitFor(() => host.textContent?.includes(notice));
    expect(goal.value).toBe(message);
    expect(goal.disabled).toBe(false);
    expect(queryButton(host, "Send")?.disabled).toBe(false);
    expect(host.textContent).not.toContain("Checking whether your message was received");
    expect(queryButton(host, "Checking delivery")).toBeUndefined();
    expect(
      host.querySelector(".agentic-result-card .agentic-facts")?.textContent,
    ).toBe("");
    expect(submitAgentSessionTurn).toHaveBeenCalledTimes(1);
  });

  test("does not present prior turn identifiers as facts for an uncertain message", async () => {
    const priorTurn = completedSessionTurn(
      ["Thank you. You did an awesome job."],
      completedSubmission(),
    );
    const priorSession = sessionWithTurn(emptySession(), priorTurn);
    const getAgentSession = vi
      .fn<NonNullable<AgenticViewOperations["getAgentSession"]>>()
      .mockResolvedValue(priorSession);
    const submitAgentSessionTurn = vi
      .fn<NonNullable<AgenticViewOperations["submitAgentSessionTurn"]>>()
      .mockRejectedValue(new ApiClientError("lost response", "network"));
    const { host } = await renderAgentic({
      durableSession: priorSession,
      getAgentSession,
      submitAgentSessionTurn,
    });
    const goal = await waitForElement<HTMLTextAreaElement>(host, "textarea");
    goal.value = "Reconcile this message.";
    goal.dispatchEvent(new Event("input", { bubbles: true }));
    await waitFor(() => queryButton(host, "Send")?.disabled === false);

    queryButton(host, "Send")?.click();

    await waitFor(() =>
      host.textContent?.includes(
        "Checking whether your message was received",
      ),
    );
    expect(
      host.querySelector(".agentic-result-card .agentic-notice--warning"),
    ).not.toBeNull();
    expect(getAgentSession.mock.calls.length).toBeGreaterThanOrEqual(2);
    expect(
      host.querySelector(".agentic-result-card .agentic-facts")?.textContent,
    ).toBe("");
    expect(submitAgentSessionTurn).toHaveBeenCalledTimes(1);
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
      recoverAgentSessionTurnSubmission: async () => ({ turn: acceptedTurn, duplicate: true }),
    });

    const goal = await waitForElement<HTMLTextAreaElement>(host, "textarea");
    goal.value = "Keep the accepted message.";
    goal.dispatchEvent(new Event("input", { bubbles: true }));
    await waitFor(() => queryButton(host, "Send")?.disabled === false);
    queryButton(host, "Send")?.click();

    await waitFor(() => host.textContent?.includes("Keep the accepted message."));
    expect(host.textContent).not.toContain("Checking whether your message was received");
    await waitFor(() => goal.value === "");
    expect(submitAgentSessionTurn).toHaveBeenCalledTimes(1);
    expect(getAgentSession.mock.calls.length).toBeGreaterThanOrEqual(2);
  });

  test("keeps a newer terminal stream snapshot after an older reconciliation read fails", async () => {
    const receipt = deferred<{ turn: AgentSessionTurn; duplicate: boolean } | null>();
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
      recoverAgentSessionTurnSubmission: () => receipt.promise,
    });

    const goal = await waitForElement<HTMLTextAreaElement>(host, "textarea");
    goal.value = "Keep the durable terminal result.";
    goal.dispatchEvent(new Event("input", { bubbles: true }));
    await waitFor(() => queryButton(host, "Send")?.disabled === false);
    queryButton(host, "Send")?.click();
    await waitFor(() => getAgentSession.mock.calls.length === 2);
    await waitFor(() => publishSnapshot !== undefined);

    publishSnapshot?.(failedSession);
    receipt.resolve({ turn: failedTurn, duplicate: true });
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
    const receipt = deferred<{ turn: AgentSessionTurn; duplicate: boolean } | null>();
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
      recoverAgentSessionTurnSubmission: () => receipt.promise,
      });

      const goal = await waitForElement<HTMLTextAreaElement>(host, "textarea");
      goal.value = "Recover this durable conversation.";
      goal.dispatchEvent(new Event("input", { bubbles: true }));
      await waitFor(() => queryButton(host, "Send")?.disabled === false);
      queryButton(host, "Send")?.click();
      await waitFor(
        () => queryButton(host, "Checking delivery") !== undefined,
      );
      await waitFor(() => publishSnapshot !== undefined);
      expect(host.textContent).toContain("Reconnecting…");
      const clearCountBeforeSnapshot = clearTimeout.mock.calls.length;

      publishSnapshot?.(sessionWithTurn(emptySession(), failedTurn));
      receipt.resolve({ turn: failedTurn, duplicate: true });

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
      const { host, controller } = await rendered;
      expect(getAgentSession).toHaveBeenCalledTimes(1);
      expect(streamAgentSession).toHaveBeenCalledTimes(1);

      await controller.deactivate?.();
      await controller.activate?.();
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
    const { host, controller } = await renderAgentic({ getAgentSession });
    await waitFor(() => host.textContent?.includes("Already durable."));

    await controller.deactivate?.();
    await controller.activate?.();
    await waitFor(() => host.textContent?.includes("Reconnecting…"));

    expect(host.textContent).toContain("Already durable.");
    expect(host.textContent).not.toContain("Syncing conversation");
    expect(host.textContent).not.toContain("bounded Core query");
  });
});
