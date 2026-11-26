import { describe, expect, test, vi } from "vitest";
import type { AgenticViewOperations } from "../../../contracts/agents/agentic";
import { queryButton, waitFor, waitForElement } from "../interactionFixtures/browser.test.fixture";
import {
  completedSessionTurn, completedSubmission, emptySession, pendingComputerOperationApproval, sessionWithTurn,
} from "../interactionFixtures/sessions.test.fixture";
import { createWorkspaceFixture } from "../interactionFixtures/workspace.test.fixture";

describe("Request-scoped computer approval", () => {
  const { renderAgentic } = createWorkspaceFixture();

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
