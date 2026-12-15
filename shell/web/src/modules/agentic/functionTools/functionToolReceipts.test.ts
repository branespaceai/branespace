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
import { renderSessionMessage, updateToolFailureMessage } from "../sessions/messages";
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
  const controls = new FunctionToolReceiptControls(operations, updateToolFailureMessage);
  mounted.push(controls);
  controls.setActive(true);
  return { operations, controls };
}
const settle = async () => {
  for (let i = 0; i < 8; i++) await Promise.resolve();
};

test.each(["outcome_unknown", "unresolved", "different_revision", "mixed_result"] as const)(
  "%s native activity cannot establish a failed capability for a profile switch", async scenario => {
    const { controls, operations } = fixture();
    const turn = { ...receiptTurn, state: "failed" as const, reasonCode: "function_tool_run_failed" };
    operations.getTurnReceipts.mockResolvedValue({
      ...receiptPage, state: "failed", revision: scenario === "different_revision" ? turn.revision + 1 : turn.revision,
      runClassification: scenario === "outcome_unknown" ? "outcome_unknown" : "failed",
      nativeToolActivity: [{ kind: "image_generation", unsuccessful: 1,
        succeeded: scenario === "mixed_result" ? 1 : 0, unresolved: scenario === "unresolved" ? 1 : 0 }],
    });
    controls.reconcile(receiptSession([turn]));
    await settle();
    expect(controls.activityFor(turn)?.failedNativeTools).toEqual([]);
  });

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
  expect(header.textContent).not.toContain("Review tool activity");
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
  const label = state === "running" ? "Web search · 1 in progress" : "Web search · 1 unconfirmed";
  expect(summary.dataset.attention).toBe(String(state === "outcome_unknown"));
  expect(summary.textContent).not.toContain("succeeded");
  expect(root.querySelector("li")?.textContent).toBe(label);
  expect(summary.textContent).toBe(label);
});

test.each(["failed", "cancelled", "outcome_unknown", "cancellation_requested"] as const)(
  "image progress after web search is not an approval and clears on %s", async state => {
  const { controls, operations } = fixture();
  const turn = { ...receiptTurn, state: "running" as const };
  operations.getTurnReceipts.mockResolvedValue({ ...receiptPage, state: "running", runClassification: "running",
    knownAttemptCount: 0, knownUnsuccessfulCount: 0, completedWithToolLimitations: false, items: [],
    nativeToolActivity: [
      { kind: "web_search", succeeded: 1, unsuccessful: 0, unresolved: 0 },
      { kind: "image_generation", succeeded: 0, unsuccessful: 0, unresolved: 1 },
    ],
  });
  controls.reconcile(receiptSession([turn]));
  await settle();
  const { root, summary } = controls.activityFor(turn)!;
  expect(summary.textContent).toBe("Tools · 1 succeeded · 1 in progress");
  expect(summary.dataset.attention).toBe("false");
  expect(root.textContent).toContain("Image generation · 1 in progress");
  expect(root.textContent).not.toContain("confirmation");
  operations.getTurnReceipts.mockRejectedValueOnce(new Error("offline"));
  controls.setActive(false);
  controls.reconcile(receiptSession([{ ...turn, state, revision: turn.revision + 1 }]));
  expect(root.textContent).toContain("Image generation · 1 unconfirmed");
  controls.setActive(true);
  await settle();
  expect(summary.textContent).toBe("Tools · refresh needed");
  expect(root.textContent).not.toContain("in progress");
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

test("a past uncertain turn shows the tool that succeeded before the answer stopped", async () => {
  const { controls, operations } = fixture();
  const turn = { ...receiptTurn, state: "outcome_unknown" as const, outputTextBlocks: [], outputMessageId: null,
    reasonCode: "function_tool_run_outcome_unknown", reason: "The function-tool turn outcome could not be proven." };
  const docs = { ...receiptPage.items[0]!, displayName: "Docs Search", settlement: "succeeded" as const,
    effectCertainty: "confirmed" as const, stage: "response" as const, reasonCode: null,
    nextAction: "none" as const };
  operations.getTurnReceipts.mockResolvedValue({ ...receiptPage, state: turn.state, runClassification: turn.state,
    items: [docs], knownUnsuccessfulCount: 0, completedWithToolLimitations: false });
  const elements = buildWorkspace("uncertain-tool-turn");
  document.body.append(elements.root);
  const view = receiptSession([turn]);
  controls.reconcile(view);
  renderAgentSession(elements, view, undefined, undefined, undefined, undefined,
    undefined, undefined, item => controls.activityFor(item));
  await settle();
  const { root, summary } = controls.activityFor(turn)!;
  expect(summary.textContent).toBe("Docs Search · succeeded");
  expect(summary.dataset.attention).toBe("false");
  const disclosure = root.closest("details")!;
  const header = disclosure.querySelector("summary")!;
  expect(disclosure.open).toBe(false);
  expect(header.textContent).toContain("Outcome unknown");
  expect(elements.history.querySelector(".agentic-notice__message")?.textContent).toContain("Review tool activity");
  expect(elements.history.textContent).not.toContain("could not be proven");
  expect(root.querySelectorAll("li")).toHaveLength(1);
  const review = header.querySelector<HTMLElement>(".agentic-live-activity__review")!;
  expect(review?.textContent).toBe("Review tool activity");
  review.click();
  expect(disclosure.open).toBe(true);
  header.click();
  expect(disclosure.open).toBe(false);
  expect(operations.getTurnReceipts).toHaveBeenCalledOnce();
  expect(operations.submit).not.toHaveBeenCalled();
});

test("an uncertain turn distinguishes a named dispatch from saving the final answer", () => {
  const turn = {
    ...receiptTurn, state: "outcome_unknown" as const, outputTextBlocks: [], outputMessageId: null,
    reasonCode: "function_tool_run_outcome_unknown",
    reason: "Branespace tried to call “Spec Lookup” but couldn’t confirm the result. Review tool activity before trying again.",
  };
  const message = renderSessionMessage(turn, "assistant");
  expect(message.textContent).toContain(turn.reason);
  expect(message.querySelector("summary")?.textContent).not.toContain("Review tool activity");
  const publication = renderSessionMessage({
    ...turn, reasonCode: "function_tool_turn_publication_unknown",
    reason: "The function-tool turn outcome could not be proven.",
  }, "assistant");
  expect(publication.textContent).toContain("couldn’t confirm that the final answer was saved");
  expect(publication.textContent).not.toContain("Spec Lookup");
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
  expect(root.textContent).toContain("No tool result has been confirmed");
  operations.getTurnReceipts.mockResolvedValueOnce({
    ...receiptPage,
    revision: 1,
  });
  root.querySelector("button")!.click();
  await settle();
  expect(root.textContent).toContain("last verified tool activity");
  expect(root.querySelectorAll("li")).toHaveLength(0);
});

test.each([
  ["proposal", "approval_expired", "The approval expired before this tool ran."],
  ["proposal", "approval_denied", "You declined this tool request."],
  ["authorization", "approval_expired", "The approval expired before this tool ran."],
  ["authorization", "approval_denied", "You declined this tool request."],
] as const)("explains a confirmed %s tool refusal (%s)", async (stage, reasonCode, explanation) => {
  const { controls, operations } = fixture();
  operations.getTurnReceipts.mockResolvedValueOnce({ ...receiptPage,
    items: [{ ...receiptPage.items[0]!, reasonCode, stage, effectCertainty: "no_effect", nextAction: "review_tool_settings" }] });
  controls.reconcile(receiptSession());
  await settle();
  const { root } = controls.activityFor(receiptTurn)!;
  expect(root.textContent).toContain(explanation);
  expect(root.textContent).not.toContain("Profiles and Connections");
  if (reasonCode === "approval_expired") expect(root.textContent).toContain("approve the tool in this conversation");
  expect(operations.decideOperation).not.toHaveBeenCalled();
});

test("explains a proven local dispatch storage refusal without suggesting connection repair", async () => {
  const { controls, operations } = fixture();
  operations.getTurnReceipts.mockResolvedValueOnce({ ...receiptPage, items: [{ ...receiptPage.items[0]!,
    stage: "dispatch", reasonCode: "local_storage_busy_before_dispatch", effectCertainty: "no_effect",
    nextAction: "inspect_run" }] });
  controls.reconcile(receiptSession());
  await settle();
  const { root } = controls.activityFor(receiptTurn)!;
  expect(root.textContent).toContain("Local storage was busy before Core could send the approved request");
  expect(root.textContent).toContain("This tool call did not run");
  expect(root.textContent).not.toContain("Profiles and Connections");
  expect(operations.decideOperation).not.toHaveBeenCalled();
});

test.each([
  [3, "Tools · 2 succeeded · 3 approvals expired"],
  [4, "Tools · 2 succeeded · 4 unsuccessful"],
])("summarizes expiry only when it accounts for all %i known failures", async (failures, expected) => {
  const { controls, operations } = fixture();
  const items = [1, 2, 3].map(index => ({ ...receiptPage.items[0]!, sequence: index,
    attemptId: receiptId(index), reasonCode: "approval_expired", stage: "proposal" as const }));
  operations.getTurnReceipts.mockResolvedValueOnce({ ...receiptPage,
    knownAttemptCount: failures, knownUnsuccessfulCount: failures, items,
    nativeToolActivity: [{ kind: "web_search", succeeded: 2, unsuccessful: 0, unresolved: 0 }],
  });
  controls.reconcile(receiptSession());
  await settle();
  expect(controls.activityFor(receiptTurn)!.summary.textContent).toBe(expected);
});

test.each(["expired", "unknown", "mixed", "unresolved", "different_revision", "other_failure", "provider", "model"] as const)(
  "updates the terminal notice only for verified expired tool approvals (%s)", async scenario => {
    const { controls, operations } = fixture();
    const turn = { ...receiptTurn, state: "failed" as const, outputTextBlocks: [], outputMessageId: null,
      providerFailureCode: scenario === "provider" ? "provider_unavailable" as const : null,
      reasonCode: scenario === "model" ? "model_inference_failed" : "function_tool_run_failed",
      reason: scenario === "model" ? "The model request failed." : scenario === "other_failure"
        ? "The Run failed while reading its selected Memory." : "The function-tool Run failed." };
    const expired = { ...receiptPage.items[0]!, reasonCode: "approval_expired", stage: "authorization" as const };
    const success = { ...expired, attemptId: receiptId(17), sequence: 82, displayName: "Search",
      settlement: "succeeded" as const, stage: "response" as const, reasonCode: null, effectCertainty: "confirmed" as const };
    operations.getTurnReceipts.mockResolvedValueOnce({ ...receiptPage, state: turn.state,
      revision: scenario === "different_revision" ? turn.revision + 1 : turn.revision,
      runClassification: scenario === "unknown" ? "outcome_unknown" : "failed", completedWithToolLimitations: false,
      knownAttemptCount: 3, items: [expired, success, { ...success, sequence: 83, attemptId: receiptId(18) }],
      nativeToolActivity: [{ kind: "web_search", succeeded: Number(scenario !== "mixed"),
        unsuccessful: Number(scenario === "mixed"), unresolved: Number(scenario === "unresolved") }] });
    if (scenario === "provider") controls.reconcile(receiptSession([{ ...turn, providerFailureCode: null }]));
    controls.reconcile(receiptSession([turn]));
    const card = renderSessionMessage(turn, "assistant", undefined, undefined, undefined, undefined,
      undefined, undefined, controls.activityFor(turn));
    const notice = card.querySelector(".agentic-notice__message")!;
    const original = notice.textContent;
    await settle();
    if (scenario === "expired") {
      expect(notice.textContent).toContain("Approval expired for one tool call, so that call didn’t run.");
      expect(notice.textContent).toContain("3 other tool calls succeeded");
      expect(notice.textContent).toContain("unfinished work");
      expect(card.querySelectorAll('li[data-settlement="succeeded"]')).toHaveLength(2);
    } else if (scenario === "provider") {
      expect(operations.getTurnReceipts).toHaveBeenCalledTimes(1);
      expect(notice.textContent).toMatch(/^The model provider was unavailable.*Approval expired.*3 other tool calls succeeded/);
    } else if (scenario === "model") expect(notice.textContent).toContain(turn.reason);
    else if (scenario === "mixed") expect(notice.textContent).toContain("couldn’t complete web search");
    else expect(notice.textContent).toBe(original);
    expect(operations.decideOperation).not.toHaveBeenCalled();
    expect(operations.submit).not.toHaveBeenCalled();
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
  expect(root.textContent).toContain("You declined this tool request.");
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
