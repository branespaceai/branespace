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
    undefined, undefined, (item) => controls.elementFor(item));
  await settle();
  const root = elements.history.querySelector<HTMLDetailsElement>(".agentic-tool-receipts")!;
  expect(root.hidden).toBe(false);
  expect(root.querySelector("summary")?.textContent).toBe("Tool activity · 1 succeeded");
  expect(root.querySelector("li")?.textContent).toBe("Web search · 1 succeeded");
  expect(root.textContent).not.toContain("0 settled");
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
  const root = controls.elementFor(receiptTurn)!;
  expect(root.querySelector("summary")?.textContent).toBe("Tool activity · 7 succeeded · 2 unsuccessful");
  expect(root.querySelectorAll("li")).toHaveLength(5);
  expect(root.textContent).toContain("Image generation · 1 succeeded");
  expect(root.textContent).toContain("Computer actions · 3 succeeded");
  expect(root.textContent).toContain("File access · 1 succeeded");
  operations.getTurnReceipts.mockResolvedValueOnce({ ...page, items: [], nextAfterSequence: null });
  root.querySelectorAll("button")[2]!.click();
  await settle();
  expect(operations.getTurnReceipts).toHaveBeenLastCalledWith(expect.objectContaining({ afterSequence: 81 }));
  expect(root.querySelector("summary")?.textContent).toBe("Tool activity · 7 succeeded · 2 unsuccessful");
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
  const root = controls.elementFor(turn)!;
  expect(root.hidden).toBe(false);
  expect(root.textContent).toContain("Web search · 1 awaiting confirmation");
  expect(root.querySelector("summary")?.textContent).not.toContain("succeeded");
  expect(root.querySelector("li")?.textContent).toBe("Web search · 1 awaiting confirmation");
  if (state === "outcome_unknown") expect(root.querySelector("summary")?.textContent).toContain("outcome uncertain");
});

test("empty completed activity stays quiet, but a failed refresh stays visible", async () => {
  const { controls, operations } = fixture();
  operations.getTurnReceipts.mockResolvedValue({ ...receiptPage, items: [],
    knownAttemptCount: 0, knownUnsuccessfulCount: 0, completedWithToolLimitations: false });
  controls.reconcile(receiptSession());
  await settle();
  const root = controls.elementFor(receiptTurn)!;
  expect(root.hidden).toBe(true);
  operations.getTurnReceipts.mockRejectedValueOnce(new Error("unavailable"));
  root.querySelector("button")!.click();
  await settle();
  expect(root.hidden).toBe(false);
  expect(root.querySelector("summary")?.textContent).toBe("Tool activity · refresh needed");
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
  const root = controls.elementFor(turn)!;
  expect(root.hidden).toBe(false);
  expect(root.querySelector("summary")?.textContent).toBe("Tool activity · 1 unsuccessful");
  expect(root.querySelector("li")?.textContent).toBe("Web search · 1 unsuccessful");
});

test("an empty activity result does not hide the focused disclosure", async () => {
  const { controls, operations } = fixture();
  operations.getTurnReceipts.mockResolvedValue({ ...receiptPage, items: [],
    knownAttemptCount: 0, knownUnsuccessfulCount: 0, completedWithToolLimitations: false });
  controls.reconcile(receiptSession());
  const root = controls.elementFor(receiptTurn)!;
  document.body.append(root);
  const summary = root.querySelector("summary")!;
  summary.focus();
  await settle();
  expect(root.hidden).toBe(false);
  expect(document.activeElement).toBe(summary);
  expect(summary.textContent).toBe("Tool activity");
});

test("a stale native count cannot erase a verified search", async () => {
  const { controls, operations } = fixture();
  operations.getTurnReceipts.mockResolvedValueOnce({ ...receiptPage,
    nativeToolActivity: [{ kind: "web_search", succeeded: 1, unsuccessful: 0, unresolved: 0 }] });
  controls.reconcile(receiptSession());
  await settle();
  const root = controls.elementFor(receiptTurn)!;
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
  const render = () =>
    renderAgentSession(
      elements,
      view,
      undefined,
      undefined,
      undefined,
      undefined,
      undefined,
      undefined,
      (turn) => controls.elementFor(turn),
    );
  render();
  await settle();
  const root = elements.history.querySelector<HTMLDetailsElement>(
    ".agentic-tool-receipts",
  )!;
  expect(root.querySelector("summary")?.textContent).toBe(
    "Tool activity · 1 unsuccessful",
  );
  expect(root.textContent).toContain(
    "response completed with tool limitations",
  );
  expect(root.textContent).toContain("binding_drifted");
  expect(root.textContent).toContain("No effect");
  expect(root.querySelector("script")).toBeNull();
  root.open = true;
  const summary = root.querySelector("summary")!;
  summary.focus();
  render();
  expect(document.activeElement).toBe(summary);
  expect(root.open).toBe(true);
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
  const root = controls.elementFor(turn)!;
  expect(root.querySelector("summary")?.textContent).toContain(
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
  const root = controls.elementFor(receiptTurn)!;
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
  expect(controls.elementFor(turns[0]!)).toBeUndefined();
  expect(operations.getTurnReceipts).toHaveBeenCalledTimes(2);
  operations.getTurnReceipts.mockResolvedValue(receiptPage);
  controls.setActive(true);
  await settle();
  expect(operations.getTurnReceipts).toHaveBeenCalledTimes(3);
  await vi.advanceTimersByTimeAsync(10_000);
  expect(operations.getTurnReceipts).toHaveBeenCalledTimes(3);
});
