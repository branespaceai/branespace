import { expect, test, vi } from "vitest";
import type { PendingInputSnapshot } from "../../../contracts/agents/pendingInputs";
import { createWorkspaceFixture } from "../interactionFixtures/workspace.test.fixture";
import { waitFor } from "../interactionFixtures/browser.test.fixture";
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
