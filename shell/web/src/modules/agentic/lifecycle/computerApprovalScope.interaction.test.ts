import { describe, expect, test, vi } from "vitest";
import type { AgenticViewOperations, AgentSessionTurn } from "../../../contracts/agents/agentic";
import { flushMicrotasks, queryButton, waitFor, waitForElement } from "../interactionFixtures/browser.test.fixture";
import {
  completedSessionTurn, completedSubmission, emptySession, pendingComputerOperationApproval, sessionWithTurn,
} from "../interactionFixtures/sessions.test.fixture";
import { createWorkspaceFixture } from "../interactionFixtures/workspace.test.fixture";

describe("Request-scoped computer approval", () => {
  const { renderAgentic, disposeRenderedAgenticViews } = createWorkspaceFixture();

  const standard = "agent.run.sequential.conversation_tools_trusted_host.v4";
  const contextual = "agent.run.sequential.conversation_contextual_tools_trusted_host.v5";

  test.each([standard, contextual] as const)("reads a running %s review by its active turn before Run linkage", async executionProfile => {
    vi.useFakeTimers();
    try {
      const turn: AgentSessionTurn = { ...completedSessionTurn(["Review working directory."], completedSubmission()),
        executionProfile, state: "running", agentRunInvocationId: null, runId: null, jobId: null,
        moveId: null, terminalAt: null, outputMessageId: null, outputTextBlocks: [] };
      const get = vi.fn<NonNullable<AgenticViewOperations["getAgentSessionComputerOperationApproval"]>>()
        .mockRejectedValueOnce(new TypeError("transient read")).mockResolvedValue(pendingComputerOperationApproval());
      const decide = vi.fn();
      const options = { awaitReady: false, durableSession: sessionWithTurn(emptySession(), turn),
        getAgentSessionComputerOperationApproval: get, decideAgentSessionComputerOperation: decide };
      const { host } = await renderAgentic(options);
      await flushMicrotasks();
      await vi.advanceTimersByTimeAsync(0);
      expect(get).toHaveBeenCalledTimes(1);
      expect(host.querySelector<HTMLElement>(".agentic-operation-approval")?.hidden).toBe(true);
      await vi.advanceTimersByTimeAsync(1_000);
      expect(get).toHaveBeenCalledTimes(2);
      expect(host.querySelector<HTMLElement>(".agentic-operation-approval")?.hidden).toBe(false);

      await disposeRenderedAgenticViews();
      const reopened = await renderAgentic(options);
      await flushMicrotasks();
      await vi.advanceTimersByTimeAsync(0);
      expect(get).toHaveBeenCalledTimes(3);
      for (const [request] of get.mock.calls) {
        expect(request).toMatchObject({ sessionId: turn.sessionId, turnId: turn.turnId });
      }
      expect(reopened.host.querySelector<HTMLElement>(".agentic-operation-approval")?.hidden).toBe(false);
      expect(decide).not.toHaveBeenCalled();
    } finally { vi.useRealTimers(); }
  });

  test("idle, queued and unbound function-tool turns do not start approval polling", async () => {
    vi.useFakeTimers();
    try {
      const turn = completedSessionTurn(["Review."], completedSubmission());
      const pending: AgentSessionTurn = { ...turn, state: "queued", executionProfile: standard,
        agentRunInvocationId: null, jobId: null, runId: null, moveId: null, terminalAt: null, outputMessageId: null, outputTextBlocks: [] };
      const functionTool: AgentSessionTurn = { ...pending, state: "running",
        executionProfile: "agent.run.sequential.conversation_function_tools_trusted_host.v1" };
      const get = vi.fn();
      for (const view of [emptySession(), sessionWithTurn(emptySession(), pending), sessionWithTurn(emptySession(), functionTool)]) {
        const { host } = await renderAgentic({ awaitReady: false, durableSession: view, getAgentSessionComputerOperationApproval: get });
        await flushMicrotasks();
        await vi.advanceTimersByTimeAsync(2_000);
        expect(get).not.toHaveBeenCalled();
        expect(host.querySelector<HTMLElement>(".agentic-operation-approval")?.hidden).toBe(true);
        await disposeRenderedAgenticViews();
      }
    } finally { vi.useRealTimers(); }
  });

  test.each([
    { folder: undefined, label: "Allow for this request", explanation: "same arguments and working directory" },
    { folder: "/example/photos", label: "Allow all for this request", explanation: "Edits and sending a file to the model each require separate approval" },
  ])("signs the scope shown by $label only after a click", async ({ folder, label, explanation }) => {
    const turn = { ...completedSessionTurn(["List a directory."], completedSubmission()),
      state: "running" as const, outputMessageId: null, outputTextBlocks: [], terminalAt: null };
    const pending = pendingComputerOperationApproval();
    if (pending.state !== "pending") throw Error("Missing fixture command.");
    const decide = vi.fn<NonNullable<AgenticViewOperations["decideAgentSessionComputerOperation"]>>(
      async ({ approvalId }) => ({ approvalId, state: "approved" }),
    );
    const { host } = await renderAgentic({
      durableSession: sessionWithTurn(emptySession(), turn),
      getAgentSessionComputerOperationApproval: vi.fn(async () => ({
        ...pending, operation: { ...pending.operation, canRememberForRequest: true as const, folderForRequest: folder },
      })),
      decideAgentSessionComputerOperation: decide,
    });
    const panel = await waitForElement<HTMLElement>(host, ".agentic-operation-approval:not([hidden])");
    const button = queryButton(panel, label)!;
    expect(button.hidden).toBe(false);
    expect(queryButton(panel, "Approval details")?.getAttribute("aria-expanded")).toBe("false");
    expect(panel.textContent).toContain(explanation);
    if (folder) {
      expect(panel.querySelector("dt")?.textContent).toBe("Folder");
      expect(panel.querySelector("dd")?.textContent).toBe(folder);
    }
    expect(decide).not.toHaveBeenCalled();
    button.click();
    button.click();
    await waitFor(() => decide.mock.calls.length === 1);
    expect(decide).toHaveBeenCalledExactlyOnceWith(expect.objectContaining({
      approvalId: pending.operation.approvalId, turnId: turn.turnId, decision: "approve",
      ...(folder ? { allowFolderForRequest: true } : { rememberForRequest: true }),
    }));
  });
});
