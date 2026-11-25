import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { createWorkspaceFixture } from "../interactionFixtures/workspace.test.fixture";
import { describe, test, vi, expect } from "vitest";
import { CONVERSATION_TOOL_PROFILE, functionToolOperations } from "../../../../test-support/functionToolConversation";
import { CONTEXTUAL_FUNCTION_TOOLS, OPTIONAL_CONTEXT_FUNCTION_TOOLS } from "../../../contracts/functionTools/functionTools";
import type { AgentSessionTurn, AgenticViewOperations, AgentSessionView } from "../../../contracts/agents/agentic";
import { completedSessionTurn, completedSubmission, sessionWithTurn, emptySession, pendingComputerOperationApproval, SESSION_ID } from "../interactionFixtures/sessions.test.fixture";
import { waitForElement, queryButton, waitFor, deferred, waitForAbort, flushMicrotasks } from "../interactionFixtures/browser.test.fixture";
import type { AgenticModuleBindings } from "../workspace/module";
describe("Agentic workspace interaction boundary", () => {
  const { renderAgentic } = createWorkspaceFixture();

  test("keeps full long-operation review scrollable separately from its decision controls", async () => {
    const command = "inspect this complete passage; ".repeat(1_000);
    const pending = pendingComputerOperationApproval();
    const operation = { state: "pending" as const, operation: { ...pending.operation!, arguments: [command] } };
    const turn: AgentSessionTurn = {
      ...completedSessionTurn(["Review a long computer operation."], completedSubmission()),
      state: "running", outputMessageId: null, outputTextBlocks: [], terminalAt: null,
    };
    const decide = vi.fn();
    const { host } = await renderAgentic({
      durableSession: sessionWithTurn(emptySession(), turn),
      getAgentSessionComputerOperationApproval: vi.fn(async () => operation),
      decideAgentSessionComputerOperation: decide,
    });
    const panel = await waitForElement<HTMLElement>(host, ".agentic-operation-approval:not([hidden])");
    host.classList.add("product-shell");
    const style = document.createElement("style");
    // jsdom needs each production file without its single outer CSS layer.
    style.textContent = ["agentic-base.css", "agentic-stage.css"].map(file =>
      readFileSync(resolve("src/modules/agentic/workspace", file), "utf8")
        .replace("@layer br.layout {", "").replace(/}\s*$/, "")
    ).join("\n");
    host.append(style);
    const body = panel.querySelector<HTMLElement>(".ui-approval__body")!;
    const actions = panel.querySelector<HTMLElement>(".ui-approval__actions")!;
    expect(getComputedStyle(panel.parentElement!).display).toBe("flex");
    expect(getComputedStyle(panel.parentElement!).flexShrink).toBe("0");
    expect(getComputedStyle(host.querySelector(".agentic-layout")!).overflowY).toBe("auto");
    expect(getComputedStyle(panel).minHeight).toBe("0px");
    expect(getComputedStyle(panel.querySelector(".ui-alert")!).alignItems).toBe("stretch");
    expect(getComputedStyle(body).overflowY).toBe("auto");
    expect(getComputedStyle(body).minHeight).toBe("0px");
    expect(getComputedStyle(actions).flexShrink).toBe("0");
    expect(body.contains(actions)).toBe(false);
    expect(body.querySelector("code")?.textContent).toContain(JSON.stringify(command));
    expect(body.querySelector<HTMLElement>("[aria-label='Exact computer operation details']")?.tabIndex).toBe(0);
    expect(queryButton(actions, "Approve once")?.disabled).toBe(false);
    expect(queryButton(actions, "Deny")?.disabled).toBe(false);
    expect(decide).not.toHaveBeenCalled();
  });


  test("remembers a reviewed command only after its visible request action is chosen", async () => {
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
        ...pending, operation: { ...pending.operation, canRememberForRequest: true as const },
      })),
      decideAgentSessionComputerOperation: decide,
    });
    const panel = await waitForElement<HTMLElement>(host, ".agentic-operation-approval:not([hidden])");
    const button = queryButton(panel, "Allow for this request")!;
    expect(button.hidden).toBe(false);
    expect(queryButton(panel, "Approval details")?.getAttribute("aria-expanded")).toBe("false");
    expect(panel.textContent).toContain("same arguments and working directory");
    expect(decide).not.toHaveBeenCalled();
    button.click();
    button.click();
    await waitFor(() => decide.mock.calls.length === 1);
    expect(decide).toHaveBeenCalledExactlyOnceWith(expect.objectContaining({
      approvalId: pending.operation.approvalId, turnId: turn.turnId, decision: "approve", rememberForRequest: true,
    }));
  });

  test("keeps the approval dock visible when another approval controller is hidden", async () => {
    const runningTurn: AgentSessionTurn = {
      ...completedSessionTurn(["Review one computer operation."], completedSubmission()),
      state: "running", outputMessageId: null, outputTextBlocks: [], terminalAt: null,
    };
    const { host } = await renderAgentic({
      functionTools: functionToolOperations(),
      durableSession: sessionWithTurn(emptySession(), runningTurn),
      getAgentSessionComputerOperationApproval: vi.fn(async () => pendingComputerOperationApproval()),
    });
    const panel = await waitForElement<HTMLElement>(host, ".agentic-operation-approval:not([hidden])");
    const dock = panel.parentElement!;
    expect(dock.querySelector(".agentic-tool-consent[hidden]")).not.toBeNull();
    // jsdom does not cascade CSS layers. Keep production rules intact while
    // unwrapping the file's single outer layer for this visibility regression.
    const style = document.createElement("style");
    style.textContent = readFileSync(resolve("src/modules/agentic/workspace/agentic-base.css"), "utf8")
      .replace("@layer br.layout {", "").replace(/}\s*$/, "");
    host.append(style);
    expect(getComputedStyle(dock).display).not.toBe("none");
    const tool = dock.querySelector<HTMLElement>(".agentic-tool-consent")!;
    panel.hidden = true;
    expect(getComputedStyle(dock).display).toBe("none");
    tool.hidden = false;
    expect(getComputedStyle(dock).display).not.toBe("none");
    tool.hidden = true;
    expect(getComputedStyle(dock).display).toBe("none");
  });

  test.each([
    undefined, CONVERSATION_TOOL_PROFILE.executionProfile, CONTEXTUAL_FUNCTION_TOOLS,
    OPTIONAL_CONTEXT_FUNCTION_TOOLS,
  ].flatMap(executionProfile =>
    (["approve", "deny"] as const).map(decision => ({ executionProfile, decision })),
  ))("presents one model-planned computer command and sends $decision once for $executionProfile",
    async ({ executionProfile, decision }) => {
    const runningTurn: AgentSessionTurn = {
      ...completedSessionTurn(["Print the finished summary."], completedSubmission()),
      state: "running",
      executionProfile,
      outputMessageId: null,
      outputTextBlocks: [],
      reasonCode: "dispatch_started",
      reason: "Core started durable turn execution.",
      terminalAt: null,
    };
    const runningSession = sessionWithTurn(emptySession(), runningTurn);
    const getApproval = vi
      .fn<
        NonNullable<
          AgenticViewOperations["getAgentSessionComputerOperationApproval"]
        >
      >()
      .mockResolvedValueOnce(pendingComputerOperationApproval())
      .mockResolvedValue({ state: "none", operation: null });
    const decide = vi.fn<
      NonNullable<AgenticViewOperations["decideAgentSessionComputerOperation"]>
    >(async ({ approvalId }) => ({
      approvalId, state: decision === "approve" ? "approved" : "denied",
    }));
    const tools = functionToolOperations();
    const { host } = await renderAgentic({
      functionTools: tools,
      durableSession: runningSession,
      getAgentSessionComputerOperationApproval: getApproval,
      decideAgentSessionComputerOperation: decide,
    });

    const panel = await waitForElement<HTMLElement>(
      host,
      ".agentic-operation-approval-dock > .agentic-operation-approval:not([hidden])",
    );
    expect(host.querySelector(".agentic-session-status")?.textContent)
      .toBe("Waiting for approval.");
    expect(panel.closest(".agentic-reader")).toBeNull();
    expect(panel.parentElement?.classList).toContain(
      "agentic-operation-approval-dock",
    );
    expect(panel.closest("form")).toBeNull();
    expect(panel.getAttribute("role")).toBe("region");
    expect(panel.querySelector(".br-notice.ui-alert--warning")).not.toBeNull();
    expect(panel.parentElement?.parentElement).toBe(host.querySelector(".agentic-composer")?.parentElement);
    expect(panel.parentElement!.compareDocumentPosition(host.querySelector(".agentic-composer")!) & Node.DOCUMENT_POSITION_FOLLOWING).not.toBe(0);
    expect(panel.getAttribute("aria-live")).toBe("polite");
    expect(panel.getAttribute("aria-atomic")).toBe("true");
    expect(panel.getAttribute("aria-labelledby")).toBeTruthy();
    expect(panel.getAttribute("aria-describedby")).toBeTruthy();
    expect(panel.tabIndex).toBe(-1);
    expect(document.activeElement).toBe(panel);
    expect(panel.textContent).toContain("Allow this computer operation?");
    expect(panel.textContent).toContain(
      '"/usr/bin/env" "lp" "-d" "HP30138B534DD6" "summary.pdf"',
    );
    expect(panel.textContent).toContain("approval applies once");
    const facts = panel.querySelector<HTMLElement>(
      ".agentic-operation-approval__facts",
    );
    expect(facts?.tabIndex).toBe(0);
    expect(facts?.getAttribute("aria-label")).toBe(
      "Exact computer operation details",
    );
    const details = queryButton(panel, "Approval details");
    expect(details?.getAttribute("aria-expanded")).toBe("false");
    details?.click();
    await waitFor(() => details?.getAttribute("aria-expanded") === "true");
    expect(panel.textContent).toContain("Approval fingerprint");
    expect(decide).not.toHaveBeenCalled();

    const approve = queryButton(panel, "Approve once");
    expect(approve).not.toBe(document.activeElement);
    expect(approve?.dataset.variant).toBe("primary");
    expect(queryButton(panel, "Deny")?.dataset.variant).toBe("secondary");
    expect(approve?.classList.contains("ui-action--primary")).toBe(true);
    expect(queryButton(panel, "Deny")?.classList.contains("ui-action")).toBe(true);
    const choice = decision === "approve" ? approve : queryButton(panel, "Deny");
    choice?.click();
    choice?.click();
    await waitFor(() => decide.mock.calls.length === 1);
    expect(decide).toHaveBeenCalledWith({
      sessionId: SESSION_ID,
      turnId: runningTurn.turnId,
      approvalId: "7aaaaaaa-0000-4000-8000-000000000007",
      decision,
      signal: expect.any(AbortSignal),
    });
    await waitFor(() => panel.hidden === true);
    expect(document.activeElement).toBe(
      host.querySelector(".agentic-history"),
    );
    expect(decide).toHaveBeenCalledOnce();
    expect(tools.decideOperation).not.toHaveBeenCalled();
    expect(host.textContent).toContain(decision === "approve"
      ? "Approved once. The agent is continuing" : "Operation denied.");
  });

  test("keeps an arriving approval above full spatial mode without adding it to spatial content", async () => {
    const runningTurn: AgentSessionTurn = {
      ...completedSessionTurn(["Use the computer."], completedSubmission()),
      state: "running",
      outputMessageId: null,
      outputTextBlocks: [],
      reasonCode: "dispatch_started",
      reason: "Core started durable turn execution.",
      terminalAt: null,
    };
    const approval = deferred<
      Awaited<
        ReturnType<
          NonNullable<
            AgenticViewOperations["getAgentSessionComputerOperationApproval"]
          >
        >
      >
    >();
    const { host, getSpatialSurface } = await renderAgentic({
      durableSession: sessionWithTurn(emptySession(), runningTurn),
      getAgentSessionComputerOperationApproval: vi.fn(() => approval.promise),
    });
    const surface = getSpatialSurface();
    const spatialRoot = document.createElement("div");
    spatialRoot.className = "spatial-enhancement spatial-enhancement--full";
    host.querySelector(".agentic-spatial-outlet")?.append(spatialRoot);
    surface.readerRoot.hidden = true;
    surface.readerRoot.inert = true;
    surface.readerRoot.setAttribute("aria-hidden", "true");
    surface.composerRoot.hidden = true;
    surface.composerRoot.inert = true;
    surface.composerRoot.setAttribute("aria-hidden", "true");

    approval.resolve(pendingComputerOperationApproval());

    const panel = await waitForElement<HTMLElement>(
      host,
      ".agentic-operation-approval-dock > .agentic-operation-approval:not([hidden])",
    );
    expect(spatialRoot.classList).toContain("spatial-enhancement--full");
    expect(surface.readerRoot.hidden).toBe(true);
    expect(surface.readerRoot.inert).toBe(true);
    expect(surface.composerRoot.hidden).toBe(true);
    expect(surface.composerRoot.inert).toBe(true);
    expect(panel.closest(".agentic-reader, .agentic-composer")).toBeNull();
    expect(surface.getItems().every((item) => item.element !== panel)).toBe(true);
    expect(panel.hidden).toBe(false);
    expect(document.activeElement).toBe(panel);
  });

  test.each([
    undefined, CONVERSATION_TOOL_PROFILE.executionProfile, CONTEXTUAL_FUNCTION_TOOLS,
    OPTIONAL_CONTEXT_FUNCTION_TOOLS,
  ])("keeps native approval while inactive and clears it at terminal state for %s",
    async executionProfile => {
    const runningTurn: AgentSessionTurn = {
      ...completedSessionTurn(["Use the computer."], completedSubmission()),
      state: "running",
      executionProfile,
      outputMessageId: null,
      outputTextBlocks: [],
      reasonCode: "dispatch_started",
      reason: "Core started durable turn execution.",
      terminalAt: null,
    };
    const approval = deferred<
      Awaited<
        ReturnType<
          NonNullable<
            AgenticViewOperations["getAgentSessionComputerOperationApproval"]
          >
        >
      >
    >();
    const attention = vi.fn<
      NonNullable<
        AgenticModuleBindings["onComputerOperationApprovalAttentionChange"]
      >
    >();
    const getApproval = vi.fn(() => approval.promise);
    let publishSnapshot: ((snapshot: AgentSessionView) => void) | undefined;
    let streamSignal: AbortSignal | undefined;
    const streamAgentSession = vi.fn<
      NonNullable<AgenticViewOperations["streamAgentSession"]>
    >(async ({ onSnapshot, signal }) => {
      publishSnapshot = onSnapshot;
      streamSignal = signal;
      await waitForAbort(signal);
    });
    let currentSession = sessionWithTurn(emptySession(), runningTurn);
    const { host, controller } = await renderAgentic({
      functionTools: functionToolOperations(),
      durableSession: currentSession,
      getAgentSession: vi.fn(async () => currentSession),
      getAgentSessionComputerOperationApproval: getApproval,
      streamAgentSession,
      onComputerOperationApprovalAttentionChange: attention,
    });
    await waitFor(() => getApproval.mock.calls.length === 1);
    await waitFor(() => publishSnapshot !== undefined);
    await controller.deactivate?.();
    expect(streamSignal?.aborted).toBe(true);

    approval.resolve(pendingComputerOperationApproval());
    await waitFor(() => attention.mock.calls.some(([, pending]) => pending));

    const panel = host.querySelector<HTMLElement>(
      ".agentic-operation-approval:not([hidden])",
    );
    expect(host.querySelector(".agentic-workspace")?.getAttribute("aria-hidden"))
      .toBe("true");
    expect(panel).not.toBeNull();
    expect(document.activeElement).not.toBe(panel);
    expect(attention).toHaveBeenCalledWith(
      "2aaaaaaa-0000-0000-8000-000000000002",
      true,
    );

    await controller.activate?.();
    await waitFor(() => document.activeElement === panel);
    await waitFor(() => streamAgentSession.mock.calls.length === 2);
    expect(panel?.textContent).toContain("Allow this computer operation?");

    publishSnapshot?.(sessionWithTurn(emptySession(), runningTurn));
    expect(host.querySelector(".agentic-session-status")?.textContent)
      .toBe("Waiting for approval.");
    vi.useFakeTimers();
    await controller.deactivate?.();
    const terminalTurn = {
      ...completedSessionTurn(["Use the computer."], completedSubmission()),
      executionProfile,
    };
    currentSession = sessionWithTurn(emptySession(), terminalTurn);
    publishSnapshot?.(currentSession);
    // Closing the projection stream cannot invent terminal truth. Its late
    // callback is fenced; the existing bounded read recovers the canonical end.
    expect(panel?.hidden).toBe(false);
    await vi.advanceTimersByTimeAsync(5_000);
    expect(attention.mock.calls.some(([, pending]) => pending === false)).toBe(true);
    expect(panel?.hidden).toBe(true);
    const approvalPollCount = getApproval.mock.calls.length;
    await vi.advanceTimersByTimeAsync(550);
    expect(getApproval).toHaveBeenCalledTimes(approvalPollCount);
  });

  test("does not mutate or reannounce an unchanged pending approval on every poll", async () => {
    vi.useFakeTimers();
    try {
      const runningTurn: AgentSessionTurn = {
        ...completedSessionTurn(["Use the computer."], completedSubmission()),
        state: "running",
        outputMessageId: null,
        outputTextBlocks: [],
        reasonCode: "dispatch_started",
        reason: "Core started durable turn execution.",
        terminalAt: null,
      };
      const operation = pendingComputerOperationApproval();
      let approvalResult: Awaited<
        ReturnType<
          NonNullable<
            AgenticViewOperations["getAgentSessionComputerOperationApproval"]
          >
        >
      > = operation;
      const getApproval = vi.fn(async () => approvalResult);
      const { host } = await renderAgentic({
        awaitReady: false,
        durableSession: sessionWithTurn(emptySession(), runningTurn),
        getAgentSessionComputerOperationApproval: getApproval,
      });
      await flushMicrotasks();
      await vi.advanceTimersByTimeAsync(0);
      await flushMicrotasks();
      const panel = host.querySelector<HTMLElement>(
        ".agentic-operation-approval:not([hidden])",
      );
      expect(panel).not.toBeNull();
      expect(getApproval).toHaveBeenCalledTimes(1);
      const mutations: MutationRecord[] = [];
      const observer = new MutationObserver((records) => mutations.push(...records));
      observer.observe(panel!, {
        attributes: true,
        characterData: true,
        childList: true,
        subtree: true,
      });

      await vi.advanceTimersByTimeAsync(500);
      await flushMicrotasks();

      expect(getApproval).toHaveBeenCalledTimes(2);
      expect(mutations).toHaveLength(0);
      expect(document.activeElement).toBe(panel);

      approvalResult = { state: "outcome_unknown", operation: null };
      await vi.advanceTimersByTimeAsync(500);
      await flushMicrotasks();
      expect(panel?.textContent).toContain(
        "Core cannot currently prove the approval state",
      );
      expect(mutations.length).toBeGreaterThan(0);
      mutations.length = 0;

      await vi.advanceTimersByTimeAsync(500);
      await flushMicrotasks();
      expect(mutations).toHaveLength(0);
      observer.disconnect();
    } finally {
      vi.useRealTimers();
    }
  });

  test("a late aborted poll cannot re-enable an in-flight exact decision", async () => {
    vi.useFakeTimers();
    try {
      const turn: AgentSessionTurn = {
        ...completedSessionTurn(["Use the computer."], completedSubmission()),
        state: "running", outputMessageId: null, outputTextBlocks: [], terminalAt: null,
      };
      const late = deferred<ReturnType<typeof pendingComputerOperationApproval>>();
      const decision = deferred<{ approvalId: string; state: "approved" }>();
      const get = vi.fn<NonNullable<AgenticViewOperations["getAgentSessionComputerOperationApproval"]>>()
        .mockResolvedValueOnce(pendingComputerOperationApproval())
        .mockImplementationOnce(() => late.promise)
        .mockResolvedValue({ state: "none", operation: null });
      const decide = vi.fn(() => decision.promise);
      const { host } = await renderAgentic({
        awaitReady: false, durableSession: sessionWithTurn(emptySession(), turn),
        getAgentSessionComputerOperationApproval: get, decideAgentSessionComputerOperation: decide,
      });
      await flushMicrotasks();
      await vi.advanceTimersByTimeAsync(0);
      await flushMicrotasks();
      const panel = host.querySelector<HTMLElement>(".agentic-operation-approval")!;
      await vi.advanceTimersByTimeAsync(500);
      expect(get).toHaveBeenCalledTimes(2);
      const approve = queryButton(panel, "Approve once")!;
      approve.click();
      await flushMicrotasks();
      expect(decide).toHaveBeenCalledOnce();
      late.resolve(pendingComputerOperationApproval());
      await flushMicrotasks();
      expect(approve.disabled).toBe(true);
      expect(queryButton(panel, "Deny")?.disabled).toBe(true);
      expect(panel.textContent).toContain("Approving this operation once");
      approve.click();
      expect(decide).toHaveBeenCalledOnce();
      decision.resolve({ approvalId: pendingComputerOperationApproval().operation!.approvalId, state: "approved" });
      await flushMicrotasks();
      expect(panel.hidden).toBe(true);
    } finally {
      vi.useRealTimers();
    }
  });

  test.each(["unavailable", "query_error"] as const)("bounds unconfirmed %s reads despite repeated snapshots and recovers to normal polling", async (issue) => {
    vi.useFakeTimers();
    try {
      const runningTurn: AgentSessionTurn = {
        ...completedSessionTurn(["Use the computer."], completedSubmission()),
        state: "running",
        outputMessageId: null,
        outputTextBlocks: [],
        reasonCode: "dispatch_started",
        reason: "Core started durable turn execution.",
        terminalAt: null,
      };
      let approvalResult: Awaited<
        ReturnType<
          NonNullable<
            AgenticViewOperations["getAgentSessionComputerOperationApproval"]
          >
        >
      > = { state: "unavailable", operation: null };
      const getApproval = vi.fn(async () => {
        if (issue === "query_error" && approvalResult.state === "unavailable") {
          throw new TypeError("req_private_detail");
        }
        return approvalResult;
      });
      const decide = vi.fn<
        NonNullable<AgenticViewOperations["decideAgentSessionComputerOperation"]>
      >();
      const attention = vi.fn<
        NonNullable<
          AgenticModuleBindings["onComputerOperationApprovalAttentionChange"]
        >
      >();
      const view = sessionWithTurn(emptySession(), runningTurn);
      let publish!: (view: AgentSessionView) => void;
      const { host } = await renderAgentic({
        awaitReady: false,
        durableSession: view,
        streamAgentSession: async ({ onSnapshot, signal }) => { publish = onSnapshot; await waitForAbort(signal); },
        getAgentSessionComputerOperationApproval: getApproval,
        decideAgentSessionComputerOperation: decide,
        onComputerOperationApprovalAttentionChange: attention,
      });
      await flushMicrotasks();
      await vi.advanceTimersByTimeAsync(0);
      await flushMicrotasks();

      expect(host.querySelector<HTMLElement>(".agentic-operation-approval")?.hidden).toBe(true);
      expect(attention.mock.calls.some(([, pending]) => pending)).toBe(false);
      for (let elapsed = 0; elapsed < 30_000; elapsed += 500) {
        publish(view);
        await vi.advanceTimersByTimeAsync(500);
      }
      expect(getApproval).toHaveBeenCalledTimes(8);
      const panel = host.querySelector<HTMLElement>(
        ".agentic-operation-approval",
      );
      expect(panel?.hidden).toBe(true);
      expect(panel?.textContent).not.toContain("req_private_detail");
      expect(document.activeElement).not.toBe(panel);
      expect(attention.mock.calls.some(([, pending]) => pending)).toBe(false);
      expect(decide).not.toHaveBeenCalled();

      const readsBeforeRecovery = getApproval.mock.calls.length;
      approvalResult = pendingComputerOperationApproval();
      await vi.advanceTimersByTimeAsync(5_000);
      await flushMicrotasks();

      expect(getApproval.mock.calls.length).toBeGreaterThan(readsBeforeRecovery);
      expect(panel?.textContent).toContain("Allow this computer operation?");
      expect(panel?.textContent).toContain('"/usr/bin/env"');
      expect(panel?.querySelector<HTMLElement>(
        ".agentic-operation-approval__facts",
      )?.hidden)
        .toBe(false);
      expect(panel?.querySelector<HTMLElement>(
        ".agentic-operation-approval__actions",
      )?.hidden)
        .toBe(false);
      expect(queryButton(panel!, "Approve once")?.disabled).toBe(false);
      expect(queryButton(panel!, "Deny")?.disabled).toBe(false);
      expect(attention.mock.calls.filter(([, pending]) => pending)).toHaveLength(1);
      const confirmedReads = getApproval.mock.calls.length;
      await vi.advanceTimersByTimeAsync(500);
      expect(getApproval).toHaveBeenCalledTimes(confirmedReads + 1);
    } finally {
      vi.useRealTimers();
    }
  });

  test.each(["unavailable", "query_error"] as const)("keeps a transient %s quiet and clears on none", async (issue) => {
    vi.useFakeTimers();
    try {
      const runningTurn: AgentSessionTurn = {
        ...completedSessionTurn(["Use the computer."], completedSubmission()),
        state: "running",
        outputMessageId: null,
        outputTextBlocks: [],
        reasonCode: "dispatch_started",
        reason: "Core started durable turn execution.",
        terminalAt: null,
      };
      const getApproval = vi
        .fn<
          NonNullable<
            AgenticViewOperations["getAgentSessionComputerOperationApproval"]
          >
        >()
        .mockImplementationOnce(async () => {
          if (issue === "query_error") throw new TypeError("approval transport req_private_detail failed");
          return { state: "unavailable", operation: null };
        })
        .mockResolvedValue({ state: "none", operation: null });
      const attention = vi.fn<
        NonNullable<
          AgenticModuleBindings["onComputerOperationApprovalAttentionChange"]
        >
      >();
      const { host } = await renderAgentic({
        awaitReady: false,
        durableSession: sessionWithTurn(emptySession(), runningTurn),
        getAgentSessionComputerOperationApproval: getApproval,
        onComputerOperationApprovalAttentionChange: attention,
      });
      await flushMicrotasks();
      await vi.advanceTimersByTimeAsync(0);
      await flushMicrotasks();

      const panel = host.querySelector<HTMLElement>(".agentic-operation-approval")!;
      expect(panel.hidden).toBe(true);
      expect(panel.textContent).not.toContain("req_private_detail");
      expect(attention.mock.calls.some(([, pending]) => pending)).toBe(false);

      await vi.advanceTimersByTimeAsync(1_000);
      await flushMicrotasks();

      expect(getApproval).toHaveBeenCalledTimes(2);
      expect(host.querySelector<HTMLElement>(".agentic-operation-approval")?.hidden)
        .toBe(true);
      await vi.advanceTimersByTimeAsync(5_000);
      expect(panel.hidden).toBe(true);
      expect(attention.mock.calls.some(([, pending]) => pending)).toBe(false);
    } finally {
      vi.useRealTimers();
    }
  });

  test("keeps a stalled discovery read quiet, then immediately presents the recovered approval", async () => {
    vi.useFakeTimers();
    try {
      const turn = { ...completedSessionTurn(["Work"], completedSubmission()),
        state: "running" as const, outputMessageId: null, outputTextBlocks: [], terminalAt: null };
      const late = deferred<ReturnType<typeof pendingComputerOperationApproval>>();
      const get = vi.fn().mockRejectedValueOnce(new TypeError("transport"))
        .mockImplementationOnce(() => late.promise).mockResolvedValue(pendingComputerOperationApproval());
      const decide = vi.fn();
      const { host } = await renderAgentic({ awaitReady: false,
        durableSession: sessionWithTurn(emptySession(), turn),
        getAgentSessionComputerOperationApproval: get, decideAgentSessionComputerOperation: decide });
      await flushMicrotasks();
      await vi.advanceTimersByTimeAsync(0);
      const panel = host.querySelector<HTMLElement>(".agentic-operation-approval")!;
      await vi.advanceTimersByTimeAsync(4_999);
      expect(panel.hidden).toBe(true);
      await vi.advanceTimersByTimeAsync(1);
      expect(get).toHaveBeenCalledTimes(2);
      expect(panel.hidden).toBe(true);
      late.resolve(pendingComputerOperationApproval());
      await flushMicrotasks();
      expect(panel.textContent).toContain("Allow this computer operation?");
      expect(queryButton(panel, "Approve once")?.disabled).toBe(false);
      expect(decide).not.toHaveBeenCalled();
    } finally { vi.useRealTimers(); }
  });

  test.each(["pending", "outcome_unknown"] as const)("does not delay %s, and fences a subsequent failed read", async (state) => {
    vi.useFakeTimers();
    try {
      const turn = { ...completedSessionTurn(["Work"], completedSubmission()),
        state: "running" as const, outputMessageId: null, outputTextBlocks: [], terminalAt: null };
      const get = vi.fn().mockResolvedValueOnce(state === "pending"
        ? pendingComputerOperationApproval() : { state, operation: null })
        .mockRejectedValueOnce(new TypeError("transport"))
        .mockResolvedValue({ state: "unavailable", operation: null });
      const decide = vi.fn();
      const { host } = await renderAgentic({ awaitReady: false,
        durableSession: sessionWithTurn(emptySession(), turn),
        getAgentSessionComputerOperationApproval: get, decideAgentSessionComputerOperation: decide });
      await flushMicrotasks();
      await vi.advanceTimersByTimeAsync(0);
      const panel = host.querySelector<HTMLElement>(".agentic-operation-approval")!;
      expect(panel.hidden).toBe(false);
      expect(queryButton(panel, "Approve once")?.disabled).toBe(state !== "pending");
      await vi.advanceTimersByTimeAsync(state === "pending" ? 500 : 1_000);
      expect(panel.hidden).toBe(false);
      expect(queryButton(panel, "Approve once")?.disabled).toBe(true);
      expect(queryButton(panel, "Deny")?.disabled).toBe(true);
      expect(panel.textContent).toContain(state === "pending"
        ? "Computer-operation approval unavailable" : "Core cannot currently prove the approval state");
      await vi.advanceTimersByTimeAsync(state === "pending" ? 1_000 : 2_000);
      expect(get).toHaveBeenCalledTimes(3);
      if (state === "outcome_unknown") {
        expect(panel.textContent).toContain("Core cannot currently prove the approval state");
        expect(panel.textContent).not.toContain("No decision was submitted");
      }
      expect(decide).not.toHaveBeenCalled();
    } finally { vi.useRealTimers(); }
  });

  test("keeps intermittent discovery failures quiet instead of accumulating approval attention", async () => {
    vi.useFakeTimers();
    try {
      const turn = { ...completedSessionTurn(["Work"], completedSubmission()),
        state: "running" as const, outputMessageId: null, outputTextBlocks: [], terminalAt: null };
      let state: "unavailable" | "none" = "unavailable";
      const { host } = await renderAgentic({ awaitReady: false,
        durableSession: sessionWithTurn(emptySession(), turn),
        getAgentSessionComputerOperationApproval: vi.fn(async () => ({ state, operation: null })) });
      await flushMicrotasks();
      await vi.advanceTimersByTimeAsync(0);
      const panel = host.querySelector<HTMLElement>(".agentic-operation-approval")!;
      await vi.advanceTimersByTimeAsync(4_000);
      state = "none";
      await vi.advanceTimersByTimeAsync(4_000);
      state = "unavailable";
      await vi.advanceTimersByTimeAsync(4_999);
      expect(panel.hidden).toBe(true);
      await vi.advanceTimersByTimeAsync(1_000);
      expect(panel.hidden).toBe(true);
    } finally { vi.useRealTimers(); }
  });

  test.each(["pending", "outcome_unknown"] as const)("offers read-only recovery for known %s without replaying a decision", async (state) => {
    vi.useFakeTimers();
    try {
      const turn = { ...completedSessionTurn(["Work"], completedSubmission()),
        state: "running" as const, outputMessageId: null, outputTextBlocks: [], terminalAt: null };
      const late = deferred<{ state: "outcome_unknown"; operation: null }>();
      const recovered = deferred<ReturnType<typeof pendingComputerOperationApproval>>();
      const get = vi.fn().mockResolvedValueOnce(state === "pending"
        ? pendingComputerOperationApproval() : { state, operation: null })
        .mockRejectedValueOnce(new TypeError("private transport detail"))
        .mockImplementationOnce(() => late.promise)
        .mockImplementationOnce(() => recovered.promise);
      const decide = vi.fn();
      const cancel = vi.fn();
      const attention = vi.fn();
      const { host } = await renderAgentic({ awaitReady: false,
        durableSession: sessionWithTurn(emptySession(), turn),
        getAgentSessionComputerOperationApproval: get, decideAgentSessionComputerOperation: decide,
        cancelAgentSessionTurn: cancel, onComputerOperationApprovalAttentionChange: attention });
      await flushMicrotasks();
      await vi.advanceTimersByTimeAsync(state === "pending" ? 1_500 : 3_000);
      const panel = host.querySelector<HTMLElement>(".agentic-operation-approval")!;
      const check = queryButton(panel, "Check approval")!;
      expect(panel.hidden).toBe(false);
      expect(check.hidden).toBe(false);
      expect(panel.textContent).not.toContain("private transport detail");
      expect(panel.textContent).toContain("use Stop in the composer to request cancellation");
      expect(panel.textContent).toContain("Stopping does not undo effects that may already have occurred");
      expect(queryButton(panel, "Approve once")?.disabled).toBe(true);
      expect(queryButton(panel, "Deny")?.disabled).toBe(true);
      expect(attention.mock.calls.at(-1)?.[1]).not.toBe(true);
      expect(get).toHaveBeenCalledTimes(3);
      check.click(); check.click();
      expect(get).toHaveBeenCalledTimes(4);
      expect(get.mock.calls[2]?.[0].signal.aborted).toBe(true);
      expect(check.disabled).toBe(true);
      recovered.resolve(pendingComputerOperationApproval());
      await flushMicrotasks();
      late.resolve({ state: "outcome_unknown", operation: null });
      await flushMicrotasks();
      expect(panel.textContent).toContain("Allow this computer operation?");
      expect(check.hidden).toBe(true);
      expect(queryButton(panel, "Approve once")?.disabled).toBe(false);
      expect(queryButton(panel, "Deny")?.hidden).toBe(false);
      expect(attention.mock.calls.at(-1)?.[1]).toBe(true);
      expect(decide).not.toHaveBeenCalled();
      expect(cancel).not.toHaveBeenCalled();
    } finally { vi.useRealTimers(); }
  });

  test.each(["outcome_unknown", "transport"] as const)("keeps a %s decision visible across failed reads without replay", async (outcome) => {
    vi.useFakeTimers();
    try {
      const turn = { ...completedSessionTurn(["Work"], completedSubmission()),
        state: "running" as const, outputMessageId: null, outputTextBlocks: [], terminalAt: null };
      const get = vi.fn().mockResolvedValueOnce(pendingComputerOperationApproval())
        .mockRejectedValue(new TypeError("read unavailable"));
      const decide = vi.fn(async () => {
        if (outcome === "transport") throw new TypeError("decision transport");
        return { state: "outcome_unknown" as const, approvalId: pendingComputerOperationApproval().operation!.approvalId };
      });
      const { host } = await renderAgentic({ awaitReady: false,
        durableSession: sessionWithTurn(emptySession(), turn),
        getAgentSessionComputerOperationApproval: get, decideAgentSessionComputerOperation: decide });
      await flushMicrotasks();
      await vi.advanceTimersByTimeAsync(0);
      const panel = host.querySelector<HTMLElement>(".agentic-operation-approval")!;
      queryButton(panel, "Approve once")!.click();
      await flushMicrotasks();
      expect(panel.textContent).toContain("Computer-operation approval state unknown");
      await vi.advanceTimersByTimeAsync(6_000);
      expect(panel.hidden).toBe(false);
      expect(panel.textContent).not.toContain("No decision was submitted");
      expect(queryButton(panel, "Approve once")?.disabled).toBe(true);
      expect(decide).toHaveBeenCalledOnce();
    } finally { vi.useRealTimers(); }
  });

  test.each(["terminal", "dispose"] as const)("does not create late discovery attention after %s", async (end) => {
    vi.useFakeTimers();
    try {
      const turn = { ...completedSessionTurn(["Work"], completedSubmission()),
        state: "running" as const, outputMessageId: null, outputTextBlocks: [], terminalAt: null };
      let publish: ((view: AgentSessionView) => void) | undefined;
      const attention = vi.fn();
      const { host, controller } = await renderAgentic({ awaitReady: false,
        durableSession: sessionWithTurn(emptySession(), turn),
        streamAgentSession: async ({ onSnapshot, signal }) => { publish = onSnapshot; await waitForAbort(signal); },
        getAgentSessionComputerOperationApproval: vi.fn(async () => ({ state: "unavailable" as const, operation: null })),
        onComputerOperationApprovalAttentionChange: attention });
      await flushMicrotasks();
      await vi.advanceTimersByTimeAsync(4_000);
      const panel = host.querySelector<HTMLElement>(".agentic-operation-approval")!;
      if (end === "dispose") await controller.dispose();
      else publish!(sessionWithTurn(emptySession(), completedSessionTurn(["Work"], completedSubmission())));
      await flushMicrotasks();
      await vi.advanceTimersByTimeAsync(6_000);
      expect(panel.hidden).toBe(true);
      expect(attention.mock.calls.some(([, pending]) => pending)).toBe(false);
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

  test("retries a failed inactive session fence and stops approval polling at terminal truth", async () => {
    vi.useFakeTimers();
    try {
      const runningTurn: AgentSessionTurn = {
        ...completedSessionTurn(["Use the computer."], completedSubmission()),
        state: "running",
        outputMessageId: null,
        outputTextBlocks: [],
        reasonCode: "dispatch_started",
        reason: "Core started durable turn execution.",
        terminalAt: null,
      };
      const runningSession = sessionWithTurn(emptySession(), runningTurn);
      const terminalSession = sessionWithTurn(
        emptySession(),
        completedSessionTurn(["Use the computer."], completedSubmission()),
      );
      const getAgentSession = vi
        .fn<NonNullable<AgenticViewOperations["getAgentSession"]>>()
        .mockResolvedValueOnce(runningSession)
        .mockRejectedValueOnce(new TypeError("session fence unavailable"))
        .mockResolvedValue(terminalSession);
      const getApproval = vi.fn(async () => pendingComputerOperationApproval());
      const attention = vi.fn<
        NonNullable<
          AgenticModuleBindings["onComputerOperationApprovalAttentionChange"]
        >
      >();
      const { host, controller } = await renderAgentic({
        awaitReady: false,
        durableSession: runningSession,
        getAgentSession,
        getAgentSessionComputerOperationApproval: getApproval,
        onComputerOperationApprovalAttentionChange: attention,
      });
      await flushMicrotasks();
      await vi.advanceTimersByTimeAsync(0);
      await flushMicrotasks();
      expect(getAgentSession).toHaveBeenCalledTimes(1);
      expect(getApproval).toHaveBeenCalledTimes(1);
      expect(host.querySelector<HTMLElement>(
        ".agentic-operation-approval:not([hidden])",
      )).not.toBeNull();

      await controller.deactivate?.();
      await vi.advanceTimersByTimeAsync(5_000);
      await flushMicrotasks();
      expect(getAgentSession).toHaveBeenCalledTimes(2);

      await vi.advanceTimersByTimeAsync(5_000);
      await flushMicrotasks();
      expect(getAgentSession).toHaveBeenCalledTimes(3);
      expect(attention.mock.calls.at(-1)).toEqual([
        "2aaaaaaa-0000-0000-8000-000000000002",
        false,
      ]);
      expect(host.querySelector<HTMLElement>(".agentic-operation-approval")?.hidden)
        .toBe(true);
      const approvalPollCount = getApproval.mock.calls.length;

      await vi.advanceTimersByTimeAsync(1_000);
      await flushMicrotasks();
      expect(getApproval).toHaveBeenCalledTimes(approvalPollCount);
    } finally {
      vi.useRealTimers();
    }
  });

  test("terminal turn truth fences a stale active summary and late approval query", async () => {
    vi.useFakeTimers();
    try {
      const runningTurn: AgentSessionTurn = {
        ...completedSessionTurn(
          ["Use the conversation context."],
          completedSubmission(),
        ),
        state: "running",
        outputMessageId: null,
        outputTextBlocks: [],
        reasonCode: "dispatch_started",
        reason: "Core started durable turn execution.",
        terminalAt: null,
      };
      const runningSession = sessionWithTurn(emptySession(), runningTurn);
      const failedTurn: AgentSessionTurn = {
        ...runningTurn,
        state: "failed",
        revision: 5,
        agentRunInvocationId: null,
        jobId: null,
        runId: null,
        moveId: null,
        reasonCode: "conversation_context_unavailable",
        reason: "The bounded conversation context is unavailable.",
        latestEventSequence: 43,
        updatedAt: "2026-08-22T10:01:03.000Z",
        startedAt: null,
        terminalAt: "2026-08-22T10:01:03.000Z",
      };
      const terminalTurnWithStaleSummary: AgentSessionView = {
        ...runningSession,
        summary: runningSession.summary,
        turns: [failedTurn],
      };
      const lateApproval = deferred<
        Awaited<
          ReturnType<
            NonNullable<
              AgenticViewOperations["getAgentSessionComputerOperationApproval"]
            >
          >
        >
      >();
      const getApproval = vi
        .fn<
          NonNullable<
            AgenticViewOperations["getAgentSessionComputerOperationApproval"]
          >
        >()
        .mockResolvedValueOnce({ state: "outcome_unknown", operation: null })
        .mockImplementationOnce(() => lateApproval.promise);
      const attention = vi.fn<
        NonNullable<
          AgenticModuleBindings["onComputerOperationApprovalAttentionChange"]
        >
      >();
      let publishSnapshot: ((snapshot: AgentSessionView) => void) | undefined;
      const streamAgentSession = vi.fn<
        NonNullable<AgenticViewOperations["streamAgentSession"]>
      >(async ({ onSnapshot, signal }) => {
        publishSnapshot = onSnapshot;
        await waitForAbort(signal);
      });
      const { host } = await renderAgentic({
        awaitReady: false,
        durableSession: runningSession,
        getAgentSessionComputerOperationApproval: getApproval,
        streamAgentSession,
        onComputerOperationApprovalAttentionChange: attention,
      });
      await flushMicrotasks();
      await vi.advanceTimersByTimeAsync(0);
      await flushMicrotasks();

      const panel = host.querySelector<HTMLElement>(
        ".agentic-operation-approval:not([hidden])",
      );
      expect(panel?.textContent).toContain(
        "Computer-operation approval state unknown",
      );
      expect(attention.mock.calls.at(-1)?.[1]).not.toBe(true);
      expect(publishSnapshot).toBeDefined();

      await vi.advanceTimersByTimeAsync(1_000);
      await flushMicrotasks();
      expect(getApproval).toHaveBeenCalledTimes(2);

      publishSnapshot?.(terminalTurnWithStaleSummary);
      await flushMicrotasks();

      expect(host.textContent).toContain(
        "This attempt stopped before the agent ran",
      );
      expect(host.textContent).toContain("granting permission does not rerun it");
      expect(panel?.hidden).toBe(true);
      expect(attention.mock.calls.at(-1)?.[1]).not.toBe(true);

      lateApproval.reject(new TypeError("late approval query failed"));
      await flushMicrotasks();
      expect(panel?.hidden).toBe(true);
      expect(attention.mock.calls.at(-1)?.[1]).not.toBe(true);

      await vi.advanceTimersByTimeAsync(1_000);
      await flushMicrotasks();
      expect(getApproval).toHaveBeenCalledTimes(2);
    } finally {
      vi.useRealTimers();
    }
  });
});
