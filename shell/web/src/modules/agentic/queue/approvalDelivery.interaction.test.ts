import { ApiClientError } from "../../../bridge/transport/apiClient";
import { expect, onTestFinished, test, vi } from "vitest";
import type { PendingInputSnapshot } from "../../../contracts/agents/pendingInputs";
import { createWorkspaceFixture } from "../interactionFixtures/workspace.test.fixture";
import { deferred, queryButton, waitFor } from "../interactionFixtures/browser.test.fixture";
import { emptySession, emptySessionFor, functionToolSessionTurn, sessionWithTurn } from "../interactionFixtures/sessions.test.fixture";
import { functionToolOperations, toolReview } from "../../../../test-support/functionToolConversation";
import { FunctionToolRunControls } from "../functionTools/functionToolControls";
import { buildWorkspace } from "../workspace/view";

const { renderAgentic } = createWorkspaceFixture();
test.each([false, true])("a queued function-tool turn must deliver its review (background=%s)", async inactive => {
  let canonical = emptySession();
  let snapshot: PendingInputSnapshot = { revision: 1, paused: false, steeringTurnId: null,
    items: [{ inputId: "queued-input", revision: 1, mode: "queue", state: "pending", text: "List domains", turnId: null, reason: null }] };
  const tools = functionToolOperations();
  tools.observeInitial.mockResolvedValueOnce({ state: "running", revision: 1, jobId: "job", runId: "run", toolPresenterReady: true, review: null });
  tools.observeOperation.mockResolvedValueOnce({ state: "pending", revision: 1, review: toolReview("cloudflare-review") });
  const attention = vi.fn();
  const { host, controller } = await renderAgentic({ getAgentSession: async () => canonical,
    functionTools: tools, onComputerOperationApprovalAttentionChange: attention,
    pendingInputs: { read: async () => snapshot, enqueue: async () => snapshot, edit: async () => snapshot, control: async () => snapshot } });
  await waitFor(() => host.querySelector('.agentic-queue__preview')?.textContent === "List domains");
  if (inactive) await controller.deactivate?.();
  try {
    const turn = { ...functionToolSessionTurn("queued"), state: "running" as const, revision: 2,
      jobId: "job", runId: "run", submittedTextBlocks: ["List domains"] };
    canonical = sessionWithTurn(canonical, turn);
    snapshot = { ...snapshot, items: snapshot.items.map(item => ({ ...item, revision: 2, state: "running", turnId: turn.turnId })) };
    await new Promise(resolve => setTimeout(resolve, 2_200));
    expect(host.querySelector('.agentic-session-message--user')?.textContent).toContain("List domains");
    expect(tools.observeInitial).toHaveBeenCalled();
    expect(tools.recoverQueuedTurn).toHaveBeenCalledWith(expect.objectContaining({ turnId: turn.turnId }));
    expect(tools.observeOperation).toHaveBeenCalled();
    expect(attention.mock.calls.some(([, waiting]) => waiting)).toBe(true);
    const state = () => host.querySelector(".agentic-session-turn-state--running .agentic-session-turn-state__value")?.textContent;
    expect(state()).toBe("Waiting for approval");
    const panel = host.querySelector(".agentic-tool-consent")!;
    queryButton(panel, "Allow once")!.click();
    if (inactive) expect(tools.decideOperation).not.toHaveBeenCalled();
    else {
      await waitFor(() => state() === "Working…");
      expect(tools.decideOperation).toHaveBeenCalledOnce();
    }
  } finally { await controller.dispose(); }
});

test("four simultaneous queued turns expose separate reviews and background attention", async () => {
  const views = Array.from({ length: 4 }, (_, index) => {
    const sessionId = `session-${index}`, turnId = `turn-${index}`, reviewId = `review-${index}`;
    const operations = functionToolOperations(), attention = vi.fn(), elements = buildWorkspace(`view-${index}`);
    document.body.append(elements.root);
    const controls = new FunctionToolRunControls(operations, sessionId, elements, attention);
    operations.observeInitial.mockResolvedValueOnce({ state: "running", revision: 1, jobId: `job-${index}`,
      runId: `run-${index}`, toolPresenterReady: true, review: null });
    operations.observeOperation.mockResolvedValueOnce({ state: "pending", revision: 1, review: toolReview(reviewId) });
    controls.setActive(index === 3);
    const snapshot = sessionWithTurn(emptySessionFor(sessionId), { ...functionToolSessionTurn("queued"), sessionId, turnId });
    return { sessionId, turnId, reviewId, operations, attention, controls, snapshot };
  });
  try {
    views.forEach(view => view.controls.reconcile(view.snapshot));
    await waitFor(() => views.every(view => view.attention.mock.calls.some(([pending]) => pending)));
    for (const view of views) {
      expect(view.operations.recoverQueuedTurn).toHaveBeenCalledTimes(1);
      expect(view.controls.root.textContent).toContain("Exact Core request");
      expect(view.operations.decideOperation).not.toHaveBeenCalled();
      // Repeated snapshots and a delayed direct receipt cannot restart observation.
      view.controls.reconcile(view.snapshot); view.controls.start(view.turnId);
      expect(view.operations.recoverQueuedTurn).toHaveBeenCalledTimes(1);
      view.controls.setActive(true);
      [...view.controls.root.querySelectorAll("button")].find(b => b.textContent === "Allow once")!.click();
      await waitFor(() => view.operations.decideOperation.mock.calls.length === 1);
      expect(view.operations.decideOperation).toHaveBeenCalledWith(expect.objectContaining({
        sessionId: view.sessionId, turnId: view.turnId, reviewId: view.reviewId, decision: "approve",
      }));
    }
  } finally { views.forEach(view => view.controls.dispose()); }
});

test("a late handoff cannot attach its approval to the next queued turn", async () => {
  const operations = functionToolOperations(), attention = vi.fn(), elements = buildWorkspace("late-handoff");
  document.body.append(elements.root);
  const controls = new FunctionToolRunControls(operations, "session", elements, attention);
  let resolve!: (value: "attached") => void;
  operations.recoverQueuedTurn.mockReturnValueOnce(new Promise(done => { resolve = done; }));
  operations.observeInitial.mockResolvedValueOnce({ state: "running", revision: 1,
    jobId: "new-job", runId: "new-run", toolPresenterReady: true, review: null });
  operations.observeOperation.mockResolvedValueOnce({ state: "pending", revision: 1, review: toolReview("new-review") });
  try {
    controls.reconcile(sessionWithTurn(emptySessionFor("session"), { ...functionToolSessionTurn("queued"), turnId: "old-turn" }));
    const oldSignal = operations.recoverQueuedTurn.mock.calls[0]![0].signal!;
    controls.reconcile(sessionWithTurn(emptySessionFor("session"), { ...functionToolSessionTurn("queued"), turnId: "new-turn" }));
    expect(oldSignal.aborted).toBe(true);
    resolve("attached");
    await waitFor(() => attention.mock.calls.some(([pending]) => pending));
    expect(operations.observeInitial.mock.calls.every(([request]) => request.turnId === "new-turn")).toBe(true);
    expect(operations.forgetTurn).toHaveBeenCalledWith({ sessionId: "session", turnId: "old-turn" });
    expect(operations.decideOperation).not.toHaveBeenCalled();
  } finally { controls.dispose(); }
});

function restoredReview() {
  const operations = functionToolOperations();
  const elements = buildWorkspace("restored-review");
  const attention = vi.fn();
  const controls = new FunctionToolRunControls(operations, "session", elements, attention);
  document.body.append(elements.root);
  controls.setActive(true);
  onTestFinished(() => { controls.dispose(); elements.root.remove(); });
  const button = (name: string) => queryButton(controls.root, name)!;
  const initialReview = { revision: 1, state: "prepared" as const, jobId: null, runId: null,
    toolPresenterReady: false, review: toolReview() };
  return { operations, controls, attention, button, initialReview };
}

test("an unattached tab explains review after reload and only rechecks on Refresh", async () => {
  const { operations, controls, attention, button, initialReview } = restoredReview();
  operations.recoverQueuedTurn.mockResolvedValue("unattached");
  controls.start("turn", true);
  const heading = "This tab couldn’t restore tool reviews";
  await vi.waitFor(() => expect(controls.root.querySelector("h3")?.textContent).toBe(heading));
  expect(controls.root.textContent).toContain("Reloading starts a new approval session");
  expect(controls.root.textContent).toContain("Stop");
  expect(controls.root.textContent).toContain("activity");
  expect(controls.root.textContent).toContain("Resume queue");
  expect(button("Approve").hidden).toBe(true);
  expect(button("Deny").hidden).toBe(true);
  expect(attention).not.toHaveBeenCalledWith(true);
  button("Refresh status").click();
  await vi.waitFor(() => expect(operations.recoverQueuedTurn).toHaveBeenCalledTimes(2));
  expect(controls.root.querySelector("h3")?.textContent).toBe(heading);
  expect(operations.observeInitial).not.toHaveBeenCalled();
  expect(operations.decideOperation).not.toHaveBeenCalled();
  expect(operations.submit).not.toHaveBeenCalled();
  // The original view may still receive its own delayed submission receipt.
  operations.observeInitial.mockResolvedValueOnce(initialReview);
  controls.start("turn");
  await vi.waitFor(() => expect(!controls.root.hidden && !button("Approve").disabled).toBe(true));
  expect(operations.decideInitial).not.toHaveBeenCalled();
});

test("one interrupted handoff lookup retries quietly and delivers the current review", async () => {
  const { operations, controls, attention, button, initialReview } = restoredReview();
  const retry = deferred<"attached">();
  operations.recoverQueuedTurn.mockRejectedValueOnce(new ApiClientError("Queue unavailable", "http", 503))
    .mockReturnValueOnce(retry.promise);
  operations.observeInitial.mockResolvedValueOnce(initialReview);
  controls.start("turn", true);
  await vi.waitFor(() => expect(operations.recoverQueuedTurn).toHaveBeenCalledTimes(2));
  expect(controls.root.hidden).toBe(true);
  expect(attention).not.toHaveBeenCalledWith(true);
  expect(operations.observeInitial).not.toHaveBeenCalled();
  retry.resolve("attached");
  await vi.waitFor(() => expect(button("Approve").hidden).toBe(false));
  expect(operations.decideInitial).not.toHaveBeenCalled();
  expect(operations.submit).not.toHaveBeenCalled();
});

test("an expired connection asks for reconnection on the first failed lookup", async () => {
  const { operations, controls, button } = restoredReview();
  operations.recoverQueuedTurn.mockRejectedValue(new ApiClientError("private detail", "http", 401));
  controls.start("turn", true);
  await vi.waitFor(() => expect(controls.root.textContent).toContain("This browser needs to reconnect"));
  expect(operations.recoverQueuedTurn).toHaveBeenCalledTimes(1);
  expect(button("Approve").hidden).toBe(true);
  expect(operations.decideInitial).not.toHaveBeenCalled();
});

test("retiring the view cancels a queued retry before it can read the old turn", async () => {
  const { operations, controls } = restoredReview();
  vi.useFakeTimers();
  try {
    operations.recoverQueuedTurn.mockRejectedValue(new ApiClientError("offline", "network"));
    controls.start("turn", true);
    await vi.advanceTimersByTimeAsync(0);
    expect(controls.root.hidden).toBe(true);
    controls.dispose();
    await vi.runAllTimersAsync();
    expect(operations.recoverQueuedTurn).toHaveBeenCalledTimes(1);
    expect(operations.observeInitial).not.toHaveBeenCalled();
    expect(operations.decideInitial).not.toHaveBeenCalled();
  } finally { vi.useRealTimers(); }
});

test.each(["before", "after"])("a Run binding %s the second failed read does not restart retries", async order => {
  const { operations, controls, attention, button, initialReview } = restoredReview();
  const bound = sessionWithTurn(emptySessionFor("session"), {
    ...functionToolSessionTurn("queued"), sessionId: "session", turnId: "turn", state: "running", jobId: "job", runId: "run",
  });
  operations.recoverQueuedTurn.mockRejectedValue(new ApiClientError("private detail", "network"));
  controls.start("turn", true);
  if (order === "before") controls.reconcile(bound);
  await vi.waitFor(() => expect(controls.root.querySelector("h3")?.textContent).toBe("Couldn’t refresh approval status"));
  controls.reconcile(bound);
  controls.reconcile(bound);
  expect(operations.recoverQueuedTurn).toHaveBeenCalledTimes(2);
  expect(controls.root.textContent).not.toMatch(/private detail|restarting/i);
  expect(attention).not.toHaveBeenCalledWith(true);
  expect(button("Approve").hidden).toBe(true);
  expect(button("Refresh status").hidden).toBe(false);
  operations.recoverQueuedTurn.mockResolvedValueOnce("attached");
  operations.observeInitial.mockResolvedValueOnce(initialReview);
  button("Refresh status").click();
  button("Refresh status").click();
  await vi.waitFor(() => expect(!controls.root.hidden && !button("Approve").hidden).toBe(true));
  expect(operations.recoverQueuedTurn).toHaveBeenCalledTimes(3);
  expect(operations.decideInitial).not.toHaveBeenCalled();
  expect(operations.decideOperation).not.toHaveBeenCalled();
  expect(operations.submit).not.toHaveBeenCalled();
});

test.each(["before", "after"])("a Run binding %s the unattached result can recover a promoted turn", async order => {
  const { operations, controls, button, initialReview } = restoredReview();
  const lookup = deferred<"unattached">();
  const bound = sessionWithTurn(emptySessionFor("session"), {
    ...functionToolSessionTurn("queued"), sessionId: "session", turnId: "turn", state: "running", jobId: "job", runId: "run",
  });
  operations.recoverQueuedTurn.mockReturnValueOnce(lookup.promise).mockResolvedValueOnce("attached");
  operations.observeInitial.mockResolvedValueOnce(initialReview);
  controls.start("turn", true);
  if (order === "before") controls.reconcile(bound);
  lookup.resolve("unattached");
  if (order === "after") {
    await vi.waitFor(() => expect(controls.root.querySelector("h3")?.textContent).toBe("This tab couldn’t restore tool reviews"));
    controls.reconcile(bound);
  }
  await vi.waitFor(() => expect(!controls.root.hidden && !button("Approve").disabled).toBe(true));
  expect(operations.recoverQueuedTurn).toHaveBeenCalledTimes(2);
  await vi.waitFor(() => expect(operations.observeInitial.mock.calls.map(([read]) => read.afterRevision)).toEqual([0, 1]));
  expect(operations.decideInitial).not.toHaveBeenCalled();
});
