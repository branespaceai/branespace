import { createWorkspaceFixture } from "../interactionFixtures/workspace.test.fixture";
import { describe, test, vi, expect } from "vitest";
import { completedSessionTurn, completedSubmission, sessionWithTurn, emptySession, SESSION_ID } from "../interactionFixtures/sessions.test.fixture";
import type { AgenticModuleBindings } from "../workspace/module";
import { waitForElement, waitFor } from "../interactionFixtures/browser.test.fixture";
import type { AgentSessionTurn } from "../../../contracts/agents/agentic";
describe("Agentic workspace interaction boundary", () => {
  const { renderAgentic, disposeRenderedAgenticViews } = createWorkspaceFixture();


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

  test("gives every conversation action a shared keyboard-accessible tooltip", async () => {
    const baseTurn = completedSessionTurn(["Create a PDF."], completedSubmission());
    const artifact = {
      position: 1,
      sessionId: SESSION_ID,
      turnId: baseTurn.turnId,
      artifactId: `brane_${"5".repeat(32)}`,
      versionId: `brane_${"6".repeat(32)}`,
      contentObjectId: "3".repeat(64),
      displayName: "result.pdf",
      mediaType: "application/pdf",
      contentSizeBytes: 4,
    } as const;
    const { host } = await renderAgentic({
      durableSession: sessionWithTurn(emptySession(), {
        ...baseTurn,
        outputArtifacts: [artifact],
      }),
    });
    const actions = Array.from(
      host.querySelectorAll<HTMLButtonElement>(
        ".agentic-history button",
      ),
    );
    expect(actions.length).toBeGreaterThanOrEqual(5);
    for (const action of actions) {
      const label = action.dataset.uiTooltip;
      expect(label).toBeTruthy();
      expect(action.title).toBe("");
      action.focus();
      await new Promise((resolve) => window.setTimeout(resolve, 0));
      expect(action.getAttribute("aria-describedby")).toBeTruthy();
      const tooltip = document.body.querySelector<HTMLElement>(
        '.ui-tooltip[aria-hidden="false"]',
      );
      expect(tooltip?.textContent).toBe(label);
      document.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape" }));
    }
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
});
