import { afterEach, expect, test, vi } from "vitest";
import {
  receiptId,
  receiptPage,
  receiptSession,
  receiptTurn,
} from "../../../../test-support/functionToolReceipts";
import {
  functionToolOperations,
  untilAborted,
} from "../../../../test-support/functionToolConversation";
import { FunctionToolReceiptControls } from "./functionToolReceipts";
import { renderAgentSession } from "../sessions/presentation";
import { buildWorkspace } from "../workspace/view";
import { INSTRUCTION_CONTEXT_FUNCTION_TOOLS, TEXT_FUNCTION_TOOLS, UNIFIED_FUNCTION_TOOLS } from "../../../contracts/functionTools/functionTools";

const mounted: FunctionToolReceiptControls[] = [];
afterEach(() => {
  mounted.splice(0).forEach((item) => item.dispose());
  document.body.replaceChildren();
  vi.useRealTimers();
});
function fixture() {
  const operations = functionToolOperations();
  operations.getTurnReceipts.mockResolvedValue(receiptPage);
  const controls = new FunctionToolReceiptControls(operations);
  mounted.push(controls);
  controls.setActive(true);
  return { operations, controls };
}
const settle = async () => {
  for (let i = 0; i < 8; i++) await Promise.resolve();
};

test.each(["queued", "running"] as const)("defers receipts for a %s turn until Run binding", async state => {
  vi.useFakeTimers();
  const { controls, operations } = fixture();
  const preparing = { ...receiptTurn, state, revision: 2, jobId: null, runId: null,
    agentRunInvocationId: null, terminalAt: null };
  controls.reconcile(receiptSession([preparing]));
  await vi.advanceTimersByTimeAsync(5_000);
  controls.setActive(false);
  controls.setActive(true);
  await vi.advanceTimersByTimeAsync(5_000);
  expect(operations.getTurnReceipts).not.toHaveBeenCalled();
  const { root, summary } = controls.activityFor(preparing)!;
  expect(root.hidden).toBe(true);
  expect(summary.hidden).toBe(true);
  operations.getTurnReceipts.mockResolvedValue({ ...receiptPage, state: "running",
    runClassification: "running", completedWithToolLimitations: false });
  controls.reconcile(receiptSession([{ ...receiptTurn, state: "running" }]));
  await settle();
  expect(operations.getTurnReceipts).toHaveBeenCalledOnce();
  expect(root.hidden).toBe(false);
});

test.each(["failed", "outcome_unknown", "cancellation_requested"] as const)(
  "keeps receipt recovery for an unbound %s turn", async state => {
    const { controls, operations } = fixture();
    operations.getTurnReceipts.mockImplementation(({ signal }) => untilAborted(signal));
    controls.reconcile(receiptSession([{ ...receiptTurn, state, jobId: null, runId: null,
      agentRunInvocationId: null }]));
    await settle();
    expect(operations.getTurnReceipts).toHaveBeenCalledOnce();
  },
);

test("a reloaded search-only turn shows its verified search instead of zero tools", async () => {
  const { controls, operations } = fixture();
  const turn = { ...receiptTurn, executionProfile: UNIFIED_FUNCTION_TOOLS };
  operations.getTurnReceipts.mockResolvedValue({
    ...receiptPage,
    executionProfile: turn.executionProfile,
    knownAttemptCount: 0, knownUnsuccessfulCount: 0,
    completedWithToolLimitations: false, items: [],
    nativeToolActivity: [{ kind: "web_search", succeeded: 1, unsuccessful: 0, unresolved: 0 }],
  });
  const elements = buildWorkspace("native-receipts");
  document.body.append(elements.root);
  const view = receiptSession([turn]);
  controls.reconcile(view);
  renderAgentSession(elements, view, undefined, undefined, undefined, undefined,
    undefined, undefined, (item) => controls.activityFor(item));
  await settle();
  const { root, summary } = controls.activityFor(turn)!;
  expect(root.hidden).toBe(false);
  const disclosure = root.closest<HTMLDetailsElement>(".agentic-live-activity")!;
  expect(disclosure.open).toBe(false);
  expect(disclosure.querySelector("summary")?.contains(summary)).toBe(true);
  expect(disclosure.querySelectorAll("details")).toHaveLength(0);
  expect(elements.history.querySelectorAll("details")).toHaveLength(1);
  expect(disclosure.querySelector("summary button")).toBeNull();
  expect(summary.textContent).toBe("Web search · 1 succeeded");
  expect(root.querySelector("li")?.textContent).toBe("Web search · 1 succeeded");
  expect(root.textContent).not.toContain("0 settled");
  expect(operations.submit).not.toHaveBeenCalled();
});

test("a computer-only turn identifies the commands that completed", async () => {
  const { controls, operations } = fixture();
  operations.getTurnReceipts.mockResolvedValue({
    ...receiptPage, knownAttemptCount: 0, knownUnsuccessfulCount: 0,
    completedWithToolLimitations: false, items: [],
    nativeToolActivity: [{ kind: "computer_execution", succeeded: 2, unsuccessful: 0, unresolved: 0 }],
  });
  controls.reconcile(receiptSession());
  await settle();
  const { root, summary } = controls.activityFor(receiptTurn)!;
  expect(summary.textContent).toBe("Computer actions · 2 completed");
  expect(root.querySelector("li")?.textContent).toBe("Computer actions · 2 completed");
  expect(operations.submit).not.toHaveBeenCalled();
});

test("combines native operations and tool receipts without confusing counts or pagination", async () => {
  const { controls, operations } = fixture();
  const page = { ...receiptPage, knownAttemptCount: 2, knownUnsuccessfulCount: 2,
    nextAfterSequence: 81, nativeToolActivity: [
      { kind: "web_search" as const, succeeded: 2, unsuccessful: 0, unresolved: 0 },
      { kind: "image_generation" as const, succeeded: 1, unsuccessful: 0, unresolved: 0 },
      { kind: "computer_execution" as const, succeeded: 3, unsuccessful: 0, unresolved: 0 },
      { kind: "computer_artifact_acquisition" as const, succeeded: 1, unsuccessful: 0, unresolved: 0 },
    ] };
  operations.getTurnReceipts.mockResolvedValue(page);
  controls.reconcile(receiptSession());
  await settle();
  const { root, summary } = controls.activityFor(receiptTurn)!;
  expect(summary.textContent).toBe("Tools · 7 succeeded · 2 unsuccessful");
  expect(root.querySelectorAll("li")).toHaveLength(5);
  expect(root.textContent).toContain("Image generation · 1 succeeded");
  expect(root.textContent).toContain("Computer actions · 3 completed");
  expect(root.textContent).toContain("File access · 1 succeeded");
  operations.getTurnReceipts.mockResolvedValueOnce({ ...page, items: [], nextAfterSequence: null });
  root.querySelectorAll("button")[2]!.click();
  await settle();
  expect(operations.getTurnReceipts).toHaveBeenLastCalledWith(expect.objectContaining({ afterSequence: 81 }));
  expect(summary.textContent).toBe("Tools · 7 succeeded · 2 unsuccessful");
});

test("tool refresh updates the shared time and token header without replacing or opening it", async () => {
  const { controls, operations } = fixture();
  const turn = { ...receiptTurn,
    tokenUsage: { inputTokens: 1000, outputTokens: 250, totalTokens: 1250,
      modelCalls: 3, reportedCalls: 3, unreportedCalls: 0 },
  };
  const elements = buildWorkspace("shared-turn-header");
  document.body.append(elements.root);
  const view = receiptSession([turn]);
  controls.reconcile(view);
  renderAgentSession(elements, view, undefined, undefined, undefined, undefined,
    undefined, undefined, item => controls.activityFor(item));
  const { root, summary } = controls.activityFor(turn)!;
  const disclosure = root.closest<HTMLDetailsElement>("details")!;
  const header = disclosure.querySelector("summary")!;
  expect(header.textContent).toContain("Tools · loading");
  await settle();
  expect(header.textContent).toContain("Worked for");
  expect(header.textContent).toContain("1,250 tokens");
  expect(header.textContent).toContain("Tools · 1 unsuccessful");
  expect(summary.dataset.attention).toBe("true");
  expect(disclosure.querySelector(".agentic-session-activity__usage")?.textContent).toContain("Input: 1,000");
  expect(disclosure.open).toBe(false);
  header.focus();
  operations.getTurnReceipts.mockRejectedValueOnce(new Error("unavailable"));
  root.querySelector("button")!.click();
  await settle();
  expect(header.textContent).toContain("Tools · refresh needed");
  expect(root.textContent).toContain("last verified tool activity");
  expect(root.textContent).toContain("binding_drifted");
  expect(disclosure.open).toBe(false);
  expect(document.activeElement).toBe(header);
  controls.dispose();
  expect(header.querySelector(".agentic-tool-receipts__summary")).toBeNull();
  expect(disclosure.querySelector(".agentic-tool-receipts")).toBeNull();
  expect(operations.submit).not.toHaveBeenCalled();
});

test.each(["running", "outcome_unknown"] as const)("native %s work is never counted as succeeded", async state => {
  const { controls, operations } = fixture();
  const turn = { ...receiptTurn, state };
  operations.getTurnReceipts.mockResolvedValue({ ...receiptPage, state, runClassification: state,
    knownAttemptCount: 0, knownUnsuccessfulCount: 0, completedWithToolLimitations: false, items: [],
    nativeToolActivity: [{ kind: "web_search", succeeded: 0, unsuccessful: 0, unresolved: 1 }],
  });
  controls.reconcile(receiptSession([turn]));
  await settle();
  const { root, summary } = controls.activityFor(turn)!;
  expect(root.hidden).toBe(false);
  expect(root.textContent).toContain("Web search · 1 awaiting confirmation");
  expect(summary.textContent).not.toContain("succeeded");
  expect(root.querySelector("li")?.textContent).toBe("Web search · 1 awaiting confirmation");
  if (state === "outcome_unknown") expect(summary.textContent).toContain("outcome uncertain");
});

test("empty completed activity stays quiet, but a failed refresh stays visible", async () => {
  const { controls, operations } = fixture();
  operations.getTurnReceipts.mockResolvedValue({ ...receiptPage, items: [],
    knownAttemptCount: 0, knownUnsuccessfulCount: 0, completedWithToolLimitations: false });
  controls.reconcile(receiptSession());
  await settle();
  const { root, summary } = controls.activityFor(receiptTurn)!;
  expect(root.hidden).toBe(true);
  expect(summary.hidden).toBe(true);
  operations.getTurnReceipts.mockRejectedValueOnce(new Error("unavailable"));
  root.querySelector("button")!.click();
  await settle();
  expect(root.hidden).toBe(false);
  expect(summary.hidden).toBe(false);
  expect(summary.dataset.attention).toBe("true");
  expect(summary.textContent).toBe("Tools · refresh needed");
});

test("a failed native operation stays visible as unsuccessful", async () => {
  const { controls, operations } = fixture();
  const turn = { ...receiptTurn, state: "failed" as const };
  operations.getTurnReceipts.mockResolvedValue({ ...receiptPage, state: "failed", runClassification: "failed",
    knownAttemptCount: 0, knownUnsuccessfulCount: 0, completedWithToolLimitations: false, items: [],
    nativeToolActivity: [{ kind: "web_search", succeeded: 0, unsuccessful: 1, unresolved: 0 }],
  });
  controls.reconcile(receiptSession([turn]));
  await settle();
  const { root, summary } = controls.activityFor(turn)!;
  expect(root.hidden).toBe(false);
  expect(summary.textContent).toBe("Web search · 1 unsuccessful");
  expect(root.querySelector("li")?.textContent).toBe("Web search · 1 unsuccessful");
});

test("empty tool activity does not hide or replace the focused main disclosure", async () => {
  const { controls, operations } = fixture();
  operations.getTurnReceipts.mockResolvedValue({ ...receiptPage, items: [],
    knownAttemptCount: 0, knownUnsuccessfulCount: 0, completedWithToolLimitations: false });
  controls.reconcile(receiptSession());
  const elements = buildWorkspace("empty-tools");
  document.body.append(elements.root);
  renderAgentSession(elements, receiptSession(), undefined, undefined, undefined, undefined,
    undefined, undefined, (turn) => controls.activityFor(turn));
  const { root, summary } = controls.activityFor(receiptTurn)!;
  const header = root.closest("details")!.querySelector("summary")!;
  header.focus();
  await settle();
  expect(root.hidden).toBe(true);
  expect(summary.hidden).toBe(true);
  expect(document.activeElement).toBe(header);
  expect(summary.textContent).toBe("Tools");
});

test("a stale native count cannot erase a verified search", async () => {
  const { controls, operations } = fixture();
  operations.getTurnReceipts.mockResolvedValueOnce({ ...receiptPage,
    nativeToolActivity: [{ kind: "web_search", succeeded: 1, unsuccessful: 0, unresolved: 0 }] });
  controls.reconcile(receiptSession());
  await settle();
  const { root } = controls.activityFor(receiptTurn)!;
  root.querySelector("button")!.click();
  await settle();
  expect(root.textContent).toContain("last verified tool activity");
  expect(root.textContent).toContain("Web search · 1 succeeded");
});

test.each([TEXT_FUNCTION_TOOLS, INSTRUCTION_CONTEXT_FUNCTION_TOOLS])("reload of %s renders durable limitations without a saved Profile, preserves focus and never offers execution", async executionProfile => {
  const { controls, operations } = fixture();
  operations.getTurnReceipts.mockResolvedValue({ ...receiptPage, executionProfile });
  const elements = buildWorkspace("receipts");
  document.body.append(elements.root);
  const view = receiptSession([{ ...receiptTurn, executionProfile }]);
  controls.reconcile(view);
  const disclosureState = new Map<string, { open: boolean }>();
  const render = () =>
    renderAgentSession(
      elements,
      view,
      undefined,
      undefined,
      undefined,
      undefined,
      disclosureState,
      (turnId, open) => disclosureState.set(turnId, { open }),
      (turn) => controls.activityFor(turn),
    );
  render();
  await settle();
  const { root, summary } = controls.activityFor(view.turns[0]!)!;
  expect(summary.textContent).toBe(
    "Tools · 1 unsuccessful",
  );
  expect(root.textContent).toContain(
    "response completed with tool limitations",
  );
  expect(root.textContent).toContain("binding_drifted");
  expect(root.textContent).toContain("No effect");
  expect(root.querySelector("script")).toBeNull();
  const disclosure = root.closest<HTMLDetailsElement>(".agentic-live-activity")!;
  disclosure.open = true;
  disclosure.dispatchEvent(new Event("toggle"));
  const refresh = root.querySelector("button")!;
  refresh.focus();
  render();
  expect(document.activeElement).toBe(refresh);
  expect(root.closest<HTMLDetailsElement>(".agentic-live-activity")!.open).toBe(true);
  expect(operations.listFunctionToolProfiles).not.toHaveBeenCalled();
  expect(operations.observeOperation).not.toHaveBeenCalled();
  expect(operations.submit).not.toHaveBeenCalled();
  expect(
    [...root.querySelectorAll("button")].map((item) => item.textContent),
  ).toEqual([
    "Refresh tool activity",
    "First tool activity page",
    "More tool activity",
  ]);
});

test("unknown effects have no invented failed receipt and stale reads do not replace verified activity", async () => {
  const { controls, operations } = fixture();
  const turn = { ...receiptTurn, state: "outcome_unknown" as const };
  operations.getTurnReceipts.mockResolvedValueOnce({
    ...receiptPage,
    state: "outcome_unknown",
    runClassification: "outcome_unknown",
    items: [],
    knownAttemptCount: 0,
    knownUnsuccessfulCount: 0,
    completedWithToolLimitations: false,
  });
  controls.reconcile(receiptSession([turn]));
  await settle();
  const { root, summary } = controls.activityFor(turn)!;
  expect(summary.textContent).toContain(
    "outcome uncertain",
  );
  expect(root.querySelectorAll("li")).toHaveLength(0);
  expect(root.textContent).toContain("no settled receipt");
  operations.getTurnReceipts.mockResolvedValueOnce({
    ...receiptPage,
    revision: 1,
  });
  root.querySelector("button")!.click();
  await settle();
  expect(root.textContent).toContain("last verified tool activity");
  expect(root.querySelectorAll("li")).toHaveLength(0);
});

test("pages stay bounded and refreshing reads status without retrying the recorded effect", async () => {
  const { controls, operations } = fixture();
  operations.getTurnReceipts.mockResolvedValueOnce({
    ...receiptPage,
    knownAttemptCount: 2,
    knownUnsuccessfulCount: 2,
    nextAfterSequence: 81,
  });
  controls.reconcile(receiptSession());
  await settle();
  const { root } = controls.activityFor(receiptTurn)!;
  const more = root.querySelectorAll("button")[2]!;
  operations.getTurnReceipts.mockResolvedValueOnce({
    ...receiptPage,
    knownAttemptCount: 2,
    knownUnsuccessfulCount: 2,
    items: [
      {
        ...receiptPage.items[0]!,
        sequence: 90,
        attemptId: receiptId(21),
        reasonCode: "approval_denied",
        stage: "authorization",
      },
    ],
  });
  more.click();
  await settle();
  expect(operations.getTurnReceipts).toHaveBeenLastCalledWith(
    expect.objectContaining({ afterSequence: 81, pageLimit: 32 }),
  );
  expect(root.querySelectorAll("li")).toHaveLength(1);
  expect(root.textContent).toContain("approval_denied");
  expect(root.textContent).not.toContain("binding_drifted");
  expect(more.hidden).toBe(true);
  expect(root.querySelectorAll("button")[1]!.hidden).toBe(false);
  expect(operations.decideOperation).not.toHaveBeenCalled();
});

test("bounds concurrent reads, ignores removed turns and stops polling inactive views", async () => {
  vi.useFakeTimers();
  const { controls, operations } = fixture();
  operations.getTurnReceipts.mockImplementation(({ signal }) =>
    untilAborted(signal),
  );
  const turns = [20, 21, 22].map((n) => ({
    ...receiptTurn,
    turnId: receiptId(n),
    state: "running" as const,
  }));
  controls.reconcile(receiptSession(turns));
  expect(operations.getTurnReceipts).toHaveBeenCalledTimes(2);
  controls.setActive(false);
  controls.reconcile(receiptSession([receiptTurn]));
  await settle();
  expect(controls.activityFor(turns[0]!)).toBeUndefined();
  expect(operations.getTurnReceipts).toHaveBeenCalledTimes(2);
  operations.getTurnReceipts.mockResolvedValue(receiptPage);
  controls.setActive(true);
  await settle();
  expect(operations.getTurnReceipts).toHaveBeenCalledTimes(3);
  await vi.advanceTimersByTimeAsync(10_000);
  expect(operations.getTurnReceipts).toHaveBeenCalledTimes(3);
});
