import { createWorkspaceFixture } from "../interactionFixtures/workspace.test.fixture";
import { describe, test, vi, expect } from "vitest";
import { OPTIONAL_CONTEXT_FUNCTION_TOOLS, TEXT_FUNCTION_TOOLS } from "../../../contracts/functionTools/functionTools";
import { completedSessionTurn, completedSubmission, functionToolSessionTurn, sessionWithTurn, emptySession, SESSION_ID } from "../interactionFixtures/sessions.test.fixture";
import type { AgenticModuleBindings } from "../workspace/module";
import { deferred, queryButton, selectComposerProfile, waitForElement, waitFor } from "../interactionFixtures/browser.test.fixture";
import { renderSessionMessage } from "./messages";
import { parseTurn } from "../../../bridge/agents/agentSessionProjections";
import { sessionTurnResponse } from "../../../bridge/agents/agenticClient.test.fixture";
import type { AgentSessionTurn } from "../../../contracts/agents/agentic";
import { functionToolOperations, CONVERSATION_TOOL_PROFILE } from "../../../../test-support/functionToolConversation";
import { defaultSequentialCatalog, SEQUENTIAL_PRESET_ID } from "../interactionFixtures/profiles.test.fixture";
describe("Agentic workspace interaction boundary", () => {
  const { renderAgentic, disposeRenderedAgenticViews } = createWorkspaceFixture();

  test.each([
    "computer_operation_approval_expired", "computer_resource_unavailable", "function_tool_run_failed",
    "function_tool_initial_storage_busy", "function_tool_initial_unavailable",
    "function_tool_initial_catalog_expired", "function_tool_initial_authority_unconfirmed",
  ])(
    "restores a stopped prompt for editing without replaying it (%s)", async reasonCode => {
      const turn = { ...functionToolSessionTurn("failed"), reasonCode,
        submittedTextBlocks: ["Please list the files.", "Use the Desktop."] };
      const tools = functionToolOperations();
      const { host, operations } = await renderAgentic({
        functionTools: tools, durableSession: sessionWithTurn(emptySession(), turn),
      });
      const goal = host.querySelector<HTMLTextAreaElement>("textarea")!;
      const reuse = queryButton(host, "Use prompt again")!;
      const status = reuse.parentElement!.querySelector('[role="status"]')!;
      goal.value = "My current draft";
      goal.dispatchEvent(new Event("input", { bubbles: true }));
      reuse.click();
      expect(goal.value).toBe("My current draft");
      expect(status.textContent).toContain("clear your current draft");
      goal.value = "";
      reuse.click();
      expect(goal.value).toBe("Please list the files.\n\nUse the Desktop.");
      expect(document.activeElement).toBe(goal);
      expect(status.textContent).toContain("Prompt copied");
      expect(tools.submit).not.toHaveBeenCalled();
      expect(tools.decideOperation).not.toHaveBeenCalled();
      expect(operations.submitAgentSessionTurn).not.toHaveBeenCalled();
    },
  );

  test("explains a recorded context limit when reopening a failed tool turn", () => {
    const failed = { ...functionToolSessionTurn("failed"), reasonCode: "function_tool_run_failed",
      reason: "The function-tool Run failed." };
    const render = (phase: string, reason?: string) => renderSessionMessage({ ...failed,
      contextCompaction: { timestamp: "2026-10-25T10:00:00Z", progress: { operation_id: "context", phase,
        ...(reason ? { reason } : {}) } },
    }, "assistant").querySelector(".agentic-notice__message")?.textContent;
    expect(render("failed", "protected_context_exceeds_budget")).toContain("next model request exceeded this profile’s context limit");
    expect(render("failed", "storage_busy")).toContain("This request stopped before it finished");
    expect(render("completed")).toContain("This request stopped before it finished");
  });

  test("shows context limit guidance only for this turn’s recorded model failure", () => {
    const terminal = "2026-08-22T10:00:03Z";
    const wire = { ...sessionTurnResponse(), state: "failed", updated_at: terminal, terminal_at: terminal,
      reason_code: "model_inference_failed", reason: "private diagnostic: protected_context_exceeds_budget" };
    const context = { timestamp: "2026-08-22T10:00:02Z",
      progress: { operation_id: "context", phase: "failed", reason: "protected_context_exceeds_budget" } };
    const failed = { ...wire, context_compaction: context };
    const notice = (response: unknown) => renderSessionMessage(parseTurn(response, wire.session_id), "assistant")
      .querySelector(".agentic-notice__message")?.textContent;
    const explanation = notice(failed);
    expect(explanation).toContain("context limit");
    expect(explanation).toContain("completed steps");
    expect(explanation).toContain("larger context window");
    expect(explanation).toContain("lighter profile");
    expect(explanation).not.toContain("private diagnostic");
    expect(notice({ ...failed, provider_failure_code: "timeout" })).toContain("request deadline");
    expect(notice({ ...failed, reason_code: "computer_operation_approval_expired" })).toContain("approval expired");
    for (const progress of [{ ...context.progress, reason: "storage_busy" }, { ...context.progress, phase: "completed" }]) {
      expect(notice({ ...wire, context_compaction: { ...context, progress } })).toContain("The model request failed.");
    }
    expect(notice({ ...wire, turn_id: "another-turn" })).toContain("The model request failed.");
  });

  test("describes an internal pre-Run storage failure without profile repair or replay", async () => {
    const failed = { ...functionToolSessionTurn("failed"),
      reasonCode: "function_tool_initial_storage_check_failed", reason: "private database diagnostic" };
    const tools = functionToolOperations();
    const open = vi.fn<NonNullable<AgenticModuleBindings["onOpenFunctionToolProfileDetails"]>>();
    const { host, operations } = await renderAgentic({ functionTools: tools,
      durableSession: sessionWithTurn(emptySession(), failed), onOpenFunctionToolProfileDetails: open });
    const message = host.querySelector('.agentic-session-message--assistant')!;
    expect(message.textContent).toContain("an internal startup storage check failed");
    expect(message.textContent).toContain("No Agent Run was created");
    expect(message.textContent).toContain("it was not retried");
    expect(message.textContent).not.toContain("private database diagnostic");
    expect(message.querySelector('[data-message-action="review-profile"]')).toBeNull();
    expect(message.textContent).not.toContain("Review permissions");
    expect(open).not.toHaveBeenCalled();
    expect(tools.submit).not.toHaveBeenCalled();
    expect(tools.decideInitial).not.toHaveBeenCalled();
    expect(tools.refreshFunctionToolCatalogs).not.toHaveBeenCalled();
    expect(operations.submitAgentSessionTurn).not.toHaveBeenCalled();
  });

  test.each([
    ["function_tool_initial_unavailable", "Review profile", "Core couldn’t start the Agent, and the cause has not been established."],
    ["function_tool_context_permission_required", "Review permissions", "This earlier attempt did not start because it needed model or conversation-context permission."],
  ])("reviews the failed turn's exact profile for %s without sending again", async (reasonCode, label, message) => {
    const failed = { ...functionToolSessionTurn("failed"), reasonCode };
    const tools = functionToolOperations();
    const review = deferred<"closed" | "cancelled">();
    const open = vi.fn<NonNullable<AgenticModuleBindings["onOpenFunctionToolProfileDetails"]>>(() => review.promise);
    const { host, operations } = await renderAgentic({
      functionTools: tools,
      durableSession: sessionWithTurn(emptySession(), failed),
      sequentialCatalog: { ...defaultSequentialCatalog(), defaultPresetId: CONVERSATION_TOOL_PROFILE.presetId },
      onOpenFunctionToolProfileDetails: open,
    });
    expect(host.textContent).toContain(message);
    expect(host.querySelector(".agentic-history")?.textContent).not.toContain("Review its Profile and permissions");
    expect(open).not.toHaveBeenCalled();
    selectComposerProfile(host, SEQUENTIAL_PRESET_ID);
    await waitFor(() => !host.querySelector(".agentic-form")?.hasAttribute("aria-busy"));
    const goal = host.querySelector<HTMLTextAreaElement>("textarea")!;
    goal.value = "Keep this new draft.";
    goal.dispatchEvent(new Event("input", { bubbles: true }));
    const action = queryButton(host, label)!;
    action.click();
    action.click();
    expect(open).toHaveBeenCalledExactlyOnceWith({
      presetId: failed.selection.presetId,
      expectedRevision: failed.selection.presetRevision,
      computerAllowance: 16,
      delegationLifetimeSeconds: 1800,
    });
    expect(action.disabled).toBe(true);
    review.resolve("closed");
    await waitFor(() => !action.disabled);
    expect(host.querySelector<HTMLButtonElement>(".agentic-profile-trigger")?.value).toBe(SEQUENTIAL_PRESET_ID);
    expect(goal.value).toBe("Keep this new draft.");
    if (reasonCode === "function_tool_context_permission_required") {
      expect(host.textContent).toContain("send your message again to start a new attempt");
      expect(host.textContent).toContain("This notice remains a record of the earlier failure.");
    }
    expect(tools.submit).not.toHaveBeenCalled();
    expect(tools.decideInitial).not.toHaveBeenCalled();
    expect(tools.refreshFunctionToolCatalogs).not.toHaveBeenCalled();
    expect(operations.submitAgentSessionTurn).not.toHaveBeenCalled();
    expect(operations.grantModelOnlyRunAuthority).not.toHaveBeenCalled();
  });


  test("opens file setup for the exact text-only destination from a completed reply", async () => {
    const turn = { ...functionToolSessionTurn("failed"), state: "completed" as const, reasonCode: "completed",
      executionProfile: TEXT_FUNCTION_TOOLS, outputTextBlocks: ["I can see the filename."],
    };
    const tools = functionToolOperations();
    const open = vi.fn<NonNullable<AgenticModuleBindings["onOpenFunctionToolProfileDetails"]>>().mockResolvedValue("closed");
    const { host, operations } = await renderAgentic({
      durableSession: sessionWithTurn(emptySession(), turn), functionTools: tools, onOpenFunctionToolProfileDetails: open,
    });
    const activity = host.querySelector<HTMLDetailsElement>("details.agentic-live-activity")!;
    expect(activity.open).toBe(false);
    activity.open = true;
    const setup = activity.querySelector<HTMLButtonElement>('[data-message-action="setup-file-input"]')!;
    expect(setup.textContent).toBe("Set up file inspection");
    const hint = setup.parentElement?.querySelector("p")?.textContent;
    expect(hint).toContain("Save this profile with Text and files");
    expect(setup.getAttribute("aria-description")).toBe(hint);
    setup.click();
    await waitFor(() => open.mock.calls.length === 1);
    expect(open).toHaveBeenCalledWith(expect.objectContaining({ mode: "file-input", presetId: turn.selection.presetId,
      expectedRevision: turn.selection.presetRevision }));
    expect(tools.submit).not.toHaveBeenCalled();
    expect(operations.submitAgentSessionTurn).not.toHaveBeenCalled();
    expect(renderSessionMessage({ ...turn, executionProfile: OPTIONAL_CONTEXT_FUNCTION_TOOLS }, "assistant",
      undefined, undefined, undefined, undefined, undefined, undefined, undefined, true).textContent).not.toContain("Set up file inspection");
    expect(renderSessionMessage(turn, "assistant").textContent).not.toContain("Set up file inspection");
  });

  test("renders minimal messages and exposes exact copy and response-fork actions", async () => {
    const response = [
      "## Result\n\n- durable\n- inspectable\n\nInline math: \\(E = mc^2\\)",
      "\\[\n\\begin{pmatrix}1 & 2 \\\\ 3 & 4\\end{pmatrix}\n\\]",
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
      expect(assistant.querySelectorAll("mtr")).toHaveLength(2);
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

    const completedView = sessionWithTurn(emptySession(), {
      ...completed,
      outputTextBlocks: ["real model output\n\n\\[\n\\boxed{x=5}\n\\]"],
    });
    const reopened = await renderAgentic({ durableSession: completedView });

    await waitFor(() => reopened.host.textContent?.includes("real model output"));
    expect(
      reopened.host.querySelector(".agentic-session-status")?.textContent,
    ).toBe("");
    expect(reopened.host.textContent).toContain("Finish this while the browser is closed.");
    expect(reopened.host.textContent).toContain("completed");
    expect(reopened.host.querySelector(".katex-display annotation")?.textContent?.trim())
      .toBe(String.raw`\boxed{x=5}`);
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
    expect(marker?.querySelector(".agentic-session-turn-state__label")).toBeNull();
    expect(marker?.querySelector(".agentic-session-turn-state__value")?.textContent).toBe(
      ({ queued: "Queued", running: "Working…", cancellation_requested: "Stopping…",
        cancelled: "Stopped", completed: "Worked for 1s", failed: "Failed",
        outcome_unknown: "Outcome unknown" })[state],
    );
    expect(marker?.textContent).not.toContain(turn.reason);
  });
  test.each([
    ["2026-08-22T10:01:01Z", "2026-08-22T10:01:01.500Z", "Worked for <1s"],
    ["2026-08-22T10:01:01Z", "2026-08-22T10:02:06Z", "Worked for 1m 5s"],
    ["2026-08-22T10:01:01Z", "2026-08-22T11:01:01Z", "Worked for 1h"],
    [null, "2026-08-22T10:01:02Z", "View activity"],
    ["invalid", "2026-08-22T10:01:02Z", "View activity"],
    ["2026-08-22T10:01:03Z", "2026-08-22T10:01:02Z", "View activity"],
  ])("uses recorded execution timestamps (%s → %s)", (startedAt, terminalAt, label) => {
    const turn = { ...completedSessionTurn(["Hi"], completedSubmission()), startedAt, terminalAt };
    const message = renderSessionMessage(turn, "assistant");
    const activity = message.querySelector<HTMLDetailsElement>("details")!;
    expect(activity.open).toBe(false);
    expect(activity.querySelector("summary")?.textContent).toBe(label);
    expect(activity.textContent).toContain("No detailed activity is available");
    expect(message.querySelector(".agentic-session-message__model")?.textContent).toBe(turn.selection.modelId);
    expect(message.querySelector("footer time")?.getAttribute("datetime")).toBe(terminalAt ?? turn.updatedAt);
    expect(message.querySelector("button")?.classList.contains("br-button")).toBe(false);
  });

  test("opens the retained job activity from the duration summary", () => {
    const turn = completedSessionTurn(["Hi"], completedSubmission());
    const message = renderSessionMessage(turn, "assistant", {
      outputText: "",
      items: [{ timestamp: turn.startedAt!, kind: "status", sourceClass: "core", toolName: null, text: "Execution started." }],
    });
    const activity = message.querySelector<HTMLDetailsElement>("details")!;
    document.body.append(message);
    try {
      activity.querySelector("summary")!.click();
      expect(activity.open).toBe(true);
      expect(activity.querySelector(".agentic-session-activity")?.textContent).toContain("Execution started.");
      expect(activity.querySelector(".agentic-session-activity__time")?.getAttribute("datetime")).toBe(turn.startedAt);
      activity.querySelector("summary")!.click();
      expect(activity.open).toBe(false);
    } finally { message.remove(); }
  });

});
