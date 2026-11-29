import { afterEach, expect, test, vi } from "vitest";
import type { ComputerArtifactConsentReview, ComputerArtifactObservation, FunctionToolConversationOperations, FunctionToolDecisionState } from "../../../contracts/functionTools/functionToolRuns";
import { functionToolOperations, untilAborted } from "../../../../test-support/functionToolConversation";
import { emptySessionFor, functionToolSessionTurn, sessionWithTurn } from "../interactionFixtures/sessions.test.fixture";
import { buildWorkspace } from "../workspace/view";
import { ComputerArtifactApprovalControls } from "./computerArtifactApproval";
import { FunctionToolRunControls } from "./functionToolControls";

const disposals: (() => void)[] = [];
afterEach(() => { disposals.splice(0).forEach(dispose => dispose()); document.body.replaceChildren(); vi.useRealTimers(); });
function deferred<T>() {
  let resolve!: (value: T) => void;
  const promise = new Promise<T>(done => { resolve = done; });
  return { promise, resolve };
}
function review(stage: "read" | "disclose", reviewId = stage): ComputerArtifactConsentReview {
  return { stage, reviewId, fingerprint: "a".repeat(16), expiresAt: new Date(Date.now() + 60_000).toISOString(),
    rendering: stage === "read" ? 'Exact computer fixture\nPath /tmp/local-file.txt\n<script>literal only</script>' : 'Immutable version fixture\nSize 12 bytes\nDestination model fixture' };
}
function pending(stage: "read" | "disclose", revision = 1): ComputerArtifactObservation {
  return { state: "pending", revision, review: review(stage) };
}
function fixture(integrated = false) {
  const operations = {
    ...functionToolOperations(),
    observeComputerArtifact: vi.fn<NonNullable<FunctionToolConversationOperations["observeComputerArtifact"]>>(({ signal }) => untilAborted(signal)),
    decideComputerArtifact: vi.fn<NonNullable<FunctionToolConversationOperations["decideComputerArtifact"]>>().mockResolvedValue("approved"),
  };
  const elements = buildWorkspace("artifact-approval");
  document.body.append(elements.root);
  const attention = vi.fn();
  const controls = integrated ? new FunctionToolRunControls(operations, "session", elements, attention)
    : new ComputerArtifactApprovalControls(operations, "session", elements, attention);
  disposals.push(() => { controls.dispose(); });
  controls.setActive(true);
  const root = elements.operationApprovalDock.querySelector<HTMLElement>(".agentic-artifact-approval")!;
  const button = (label: string) => [...root.querySelectorAll("button")].find(item => item.textContent === label)!;
  return { operations, controls, root, attention, button };
}

test.each(["first lookup", "Refresh click", "Refresh lookup"] as const)(
  "the submitting view's receipt delivers the file review during %s", async phase => {
    const { controls, operations, root, button } = fixture(true);
    if (!(controls instanceof FunctionToolRunControls)) throw new Error("Expected Run controls");
    if (phase !== "first lookup") {
      operations.recoverQueuedTurn.mockRejectedValueOnce(new Error("No matching queued input"));
    }
    const lookup = deferred<void>();
    operations.recoverQueuedTurn.mockImplementationOnce(async () => {
      await lookup.promise;
      throw new Error("No matching queued input");
    });
    operations.observeInitial.mockResolvedValueOnce({
      revision: 2, state: "running", jobId: "job", runId: "run", toolPresenterReady: true, review: null,
    });
    operations.observeComputerArtifact.mockResolvedValueOnce(pending("read"));
    const turn = {
      ...functionToolSessionTurn("queued"), turnId: "turn", jobId: "job", runId: "run", state: "running" as const,
    };
    controls.reconcile(sessionWithTurn(emptySessionFor("session"), turn));
    expect(operations.recoverQueuedTurn).toHaveBeenCalledOnce();
    if (phase !== "first lookup") {
      await vi.waitFor(() => expect(controls.root.textContent).toContain("Approval status unavailable"));
      const refresh = [...controls.root.querySelectorAll("button")].find(item => item.textContent === "Refresh status")!;
      refresh.click();
      if (phase === "Refresh lookup") {
        await vi.waitFor(() => expect(operations.recoverQueuedTurn).toHaveBeenCalledTimes(2));
      }
    }
    controls.start(turn.turnId);
    // The earlier lookup can settle after the exact direct or routed submission receipt.
    lookup.resolve();
    await vi.waitFor(() => expect(root.hidden).toBe(false));
    expect(button("Read file once").hidden).toBe(false);
    expect(operations.recoverQueuedTurn).toHaveBeenCalledTimes(phase === "Refresh lookup" ? 2 : 1);
    expect(operations.observeInitial).toHaveBeenCalledOnce();
    expect(operations.decideComputerArtifact).not.toHaveBeenCalled();
  },
);

test("read then disclosure each require their own explicit click and preserve literal complete review", async () => {
  const f = fixture();
  const next = deferred<ComputerArtifactObservation>();
  f.operations.observeComputerArtifact.mockResolvedValueOnce(pending("read")).mockReturnValueOnce(next.promise);
  f.controls.start("turn");
  await vi.waitFor(() => expect(f.root.hidden).toBe(false));
  expect(f.root.querySelector(".ui-alert")).not.toBeNull();
  expect(f.root.textContent).toContain("Read this file?");
  expect(f.root.querySelector("pre")?.textContent).toBe(review("read").rendering);
  expect(f.root.querySelector("script")).toBeNull();
  expect(f.operations.decideComputerArtifact).not.toHaveBeenCalled();
  f.button("Read file once").click(); f.button("Read file once").click();
  expect(f.operations.decideComputerArtifact).toHaveBeenCalledTimes(1);
  await vi.waitFor(() => expect(f.root.hidden).toBe(true));
  next.resolve(pending("disclose", 3));
  await vi.waitFor(() => expect(f.root.textContent).toContain("Send this file to the model?"));
  expect(f.root.hidden).toBe(false);
  expect(f.operations.decideComputerArtifact).toHaveBeenCalledTimes(1);
  expect(f.root.textContent).not.toContain("Remember");
  f.button("Deny").click();
  expect(f.operations.decideComputerArtifact).toHaveBeenLastCalledWith(expect.objectContaining({ reviewId: "disclose", decision: "deny", sessionId: "session", turnId: "turn" }));
  expect(f.operations.decideOperation).not.toHaveBeenCalled();
});

test("a late read decision response cannot hide or unlock a later disclosure review", async () => {
  const f = fixture();
  const next = deferred<ComputerArtifactObservation>(), readDecision = deferred<FunctionToolDecisionState>();
  f.operations.observeComputerArtifact.mockResolvedValueOnce(pending("read")).mockReturnValueOnce(next.promise);
  f.operations.decideComputerArtifact.mockReturnValueOnce(readDecision.promise);
  f.controls.start("turn");
  await vi.waitFor(() => expect(f.root.hidden).toBe(false));
  f.button("Read file once").click();
  next.resolve(pending("disclose", 3));
  await vi.waitFor(() => expect(f.root.textContent).toContain("Send this file to the model?"));
  readDecision.resolve("outcome_unknown");
  await Promise.resolve(); await Promise.resolve();
  expect(f.root.hidden).toBe(false);
  expect(f.button("Send file once").disabled).toBe(false);
  expect(f.root.textContent).not.toContain("could not be confirmed");
});

test("a slow file decision stays submitted and a pending receipt follows the live observation", async () => {
  vi.useFakeTimers();
  const timeout = vi.spyOn(AbortSignal, "timeout").mockImplementation(ms => {
    const controller = new AbortController();
    setTimeout(() => controller.abort(), ms);
    return controller.signal;
  });
  try {
    const f = fixture(), receipt = deferred<FunctionToolDecisionState>(), next = deferred<ComputerArtifactObservation>();
    f.operations.observeComputerArtifact.mockResolvedValueOnce(pending("read")).mockReturnValueOnce(next.promise);
    f.operations.decideComputerArtifact.mockReturnValueOnce(receipt.promise);
    f.controls.start("turn");
    await vi.advanceTimersByTimeAsync(0);
    f.button("Read file once").click();
    await vi.advanceTimersByTimeAsync(20_000);
    expect(f.operations.decideComputerArtifact.mock.calls[0]![0].signal!.aborted).toBe(false);
    receipt.resolve("pending");
    await vi.advanceTimersByTimeAsync(0);
    expect(f.root.textContent).toContain("Waiting for confirmation");
    expect(f.button("Refresh status").hidden).toBe(true);
    f.button("Read file once").click();
    next.resolve(pending("disclose", 2));
    await vi.advanceTimersByTimeAsync(0);
    expect(f.button("Send file once").disabled).toBe(false);
    expect(f.operations.decideComputerArtifact).toHaveBeenCalledTimes(1);
  } finally { timeout.mockRestore(); }
});

test("a late pending receipt cannot reopen a file decision already confirmed by Core", async () => {
  const f = fixture(), receipt = deferred<FunctionToolDecisionState>(), next = deferred<ComputerArtifactObservation>();
  f.operations.observeComputerArtifact.mockResolvedValueOnce(pending("read")).mockReturnValueOnce(next.promise);
  f.operations.decideComputerArtifact.mockReturnValueOnce(receipt.promise);
  f.controls.start("turn");
  await vi.waitFor(() => expect(f.root.hidden).toBe(false));
  f.button("Read file once").click();
  next.resolve({ state: "approved", revision: 2, review: null });
  await vi.waitFor(() => expect(f.root.hidden).toBe(true));
  receipt.resolve("pending");
  await Promise.resolve();
  expect(f.root.hidden).toBe(true);
  expect(f.operations.decideComputerArtifact).toHaveBeenCalledTimes(1);
});

test("a closed observer and a late pending receipt offer a read-only status check", async () => {
  vi.useFakeTimers();
  const f = fixture(), receipt = deferred<FunctionToolDecisionState>(), next = deferred<ComputerArtifactObservation>();
  f.operations.observeComputerArtifact.mockResolvedValueOnce(pending("read")).mockReturnValueOnce(next.promise);
  f.operations.decideComputerArtifact.mockReturnValueOnce(receipt.promise);
  f.controls.start("turn");
  await vi.advanceTimersByTimeAsync(0);
  f.button("Read file once").click();
  next.resolve({ state: "closed", revision: 2, review: null });
  await vi.advanceTimersByTimeAsync(0);
  receipt.resolve("pending");
  await vi.advanceTimersByTimeAsync(0);
  expect(f.button("Refresh status").hidden).toBe(false);
  expect(f.root.textContent).toContain("check its outcome");
  expect(f.operations.observeComputerArtifact).toHaveBeenCalledTimes(2);
  expect(f.operations.decideComputerArtifact).toHaveBeenCalledTimes(1);
});

test("lost acknowledgement has a read-only recovery action and never repeats a decision", async () => {
  const f = fixture();
  f.operations.observeComputerArtifact.mockResolvedValueOnce(pending("read"));
  f.operations.decideComputerArtifact.mockRejectedValueOnce(new Error("receipt lost"));
  f.controls.start("turn");
  await vi.waitFor(() => expect(f.root.hidden).toBe(false));
  f.button("Read file once").click();
  await vi.waitFor(() => expect(f.root.textContent).toContain("will not be sent again"));
  expect(f.button("Read file once").hidden).toBe(true);
  f.button("Read file once").click();
  f.button("Refresh status").click();
  await vi.waitFor(() => expect(f.operations.observeComputerArtifact).toHaveBeenCalledTimes(3));
  expect(f.operations.decideComputerArtifact).toHaveBeenCalledTimes(1);
});

test.each(["read", "disclose"] as const)("explicit refresh restores the unchanged %s review without waiting for a new revision", async stage => {
  vi.useFakeTimers();
  const f = fixture(), current = pending(stage, 7);
  f.operations.observeComputerArtifact.mockResolvedValueOnce(current)
    .mockRejectedValueOnce(new Error("storage read unavailable"))
    .mockImplementation(options => options.waitMilliseconds === 0
      ? Promise.resolve(current) : untilAborted(options.signal));
  f.controls.start("turn");
  await vi.advanceTimersByTimeAsync(0);
  expect(f.root.textContent).toContain("status could not be confirmed");
  f.button("Refresh status").click();
  await vi.advanceTimersByTimeAsync(0);
  expect(f.operations.observeComputerArtifact.mock.calls[2]![0]).toMatchObject({ afterRevision: 7, waitMilliseconds: 0 });
  expect(f.root.textContent).toContain(stage === "read" ? "Read this file?" : "Send this file to the model?");
  expect(f.root.querySelector(".agentic-operation-approval__copy")?.textContent).toContain("Respond by ");
  expect(f.button("Approval details").getAttribute("aria-expanded")).toBe("false");
  expect(f.root.querySelector<HTMLElement>(".br-collapsible__content")?.hidden).toBe(true);
  f.button("Approval details").click();
  await vi.advanceTimersByTimeAsync(0);
  expect(f.root.textContent).toContain(`Fingerprint ${current.review!.fingerprint} · Expires ${current.review!.expiresAt}`);
  expect(f.button(stage === "read" ? "Read file once" : "Send file once").disabled).toBe(false);
  expect(f.operations.observeComputerArtifact.mock.calls[3]![0]).toMatchObject({ afterRevision: 7, waitMilliseconds: 20_000 });
  expect(f.operations.decideComputerArtifact).not.toHaveBeenCalled();
});

test("inactive view cannot approve and disposal ignores a late observation", async () => {
  const f = fixture();
  const next = deferred<ComputerArtifactObservation>();
  f.operations.observeComputerArtifact.mockResolvedValueOnce(pending("read")).mockReturnValueOnce(next.promise);
  f.controls.start("turn");
  await vi.waitFor(() => expect(f.root.hidden).toBe(false));
  f.controls.setActive(false);
  f.button("Read file once").click();
  expect(f.operations.decideComputerArtifact).not.toHaveBeenCalled();
  f.controls.dispose();
  next.resolve(pending("disclose", 3));
  await Promise.resolve(); await Promise.resolve();
  expect(f.root.isConnected).toBe(false);
});

test("expired reviews remove decision controls without granting either stage", async () => {
  const f = fixture();
  f.operations.observeComputerArtifact.mockResolvedValueOnce({ ...pending("read"), review: { ...review("read"), expiresAt: new Date(Date.now() - 1).toISOString() } });
  f.controls.start("turn");
  await vi.waitFor(() => expect(f.root.textContent).toContain("approval expired"));
  f.button("Read file once").click();
  expect(f.operations.decideComputerArtifact).not.toHaveBeenCalled();
});

test("owned function-tool Run starts file observation and idle tool updates preserve its attention", async () => {
  const f = fixture(true);
  const toolUpdate = deferred<{ state: "idle"; revision: number; review: null }>();
  f.operations.observeInitial.mockResolvedValueOnce({ state: "running", revision: 1, jobId: "job", runId: "run", toolPresenterReady: true, review: null });
  f.operations.observeOperation.mockReturnValueOnce(toolUpdate.promise);
  f.operations.observeComputerArtifact.mockResolvedValueOnce(pending("read"));
  f.controls.start("turn");
  await vi.waitFor(() => expect(f.root.hidden).toBe(false));
  toolUpdate.resolve({ state: "idle", revision: 1, review: null });
  await Promise.resolve(); await Promise.resolve();
  expect(f.attention).toHaveBeenLastCalledWith(true);
  expect(f.root.hidden).toBe(false);
});


test("observer failure during a decision keeps recovery reachable after its acknowledgment", async () => {
  const f = fixture();
  let fail!: (error: unknown) => void;
  const readDecision = deferred<FunctionToolDecisionState>();
  f.operations.observeComputerArtifact.mockResolvedValueOnce(pending("read"))
    .mockReturnValueOnce(new Promise((_resolve, reject) => { fail = reject; }));
  f.operations.decideComputerArtifact.mockReturnValueOnce(readDecision.promise);
  f.controls.start("turn");
  await vi.waitFor(() => expect(f.root.hidden).toBe(false));
  f.button("Read file once").click();
  fail(new Error("read transport failed"));
  await vi.waitFor(() => expect(f.root.textContent).toContain("status could not be confirmed"));
  readDecision.resolve("approved");
  await vi.waitFor(() => expect(f.root.textContent).toContain("Your decision was received"));
  expect(f.button("Refresh status").disabled).toBe(false);
  expect(f.root.hidden).toBe(false);
  expect(f.operations.decideComputerArtifact).toHaveBeenCalledTimes(1);
});


test("an owned Run without acquisition support stays quiet on content-free absence", async () => {
  const f = fixture();
  f.operations.observeComputerArtifact.mockResolvedValueOnce({ state: "idle", revision: 0, review: null });
  f.controls.start("turn");
  await Promise.resolve(); await Promise.resolve();
  expect(f.operations.observeComputerArtifact).toHaveBeenCalledTimes(1);
  await vi.waitFor(() => expect(f.operations.observeComputerArtifact).toHaveBeenCalledTimes(2), { timeout: 2_000 });
  expect(f.root.hidden).toBe(true);
  expect(f.operations.decideComputerArtifact).not.toHaveBeenCalled();
  expect(f.attention).not.toHaveBeenCalledWith(true);
});

test("a transient background read failure cannot invent a file approval request", async () => {
  vi.useFakeTimers();
  const f = fixture();
  f.operations.observeComputerArtifact.mockRejectedValueOnce(new Error("temporary read failure"))
    .mockResolvedValueOnce({ state: "closed", revision: 1, review: null });
  f.controls.start("turn");
  await vi.advanceTimersByTimeAsync(0);
  expect(f.root.hidden).toBe(true);
  await vi.advanceTimersByTimeAsync(1_000);
  expect(f.operations.observeComputerArtifact).toHaveBeenCalledTimes(2);
  expect(f.root.hidden).toBe(true);
  expect(f.attention).not.toHaveBeenCalledWith(true);
  expect(f.operations.decideComputerArtifact).not.toHaveBeenCalled();
});

test("a persistent background read failure exposes recovery after bounded confirmation", async () => {
  vi.useFakeTimers();
  const f = fixture();
  f.operations.observeComputerArtifact.mockRejectedValue(new Error("read unavailable"));
  f.controls.start("turn");
  await vi.advanceTimersByTimeAsync(4_999);
  expect(f.root.hidden).toBe(true);
  await vi.advanceTimersByTimeAsync(1);
  expect(f.root.hidden).toBe(false);
  expect(f.root.textContent).toContain("status could not be confirmed");
  expect(f.button("Refresh status").hidden).toBe(false);
  expect(f.operations.observeComputerArtifact).toHaveBeenCalledTimes(6);
  expect(f.attention).not.toHaveBeenCalledWith(true);
  await vi.advanceTimersByTimeAsync(10_000);
  expect(f.operations.observeComputerArtifact).toHaveBeenCalledTimes(6);
  expect(f.operations.decideComputerArtifact).not.toHaveBeenCalled();
});

test("read recovery presents a genuine request immediately and stops on disposal", async () => {
  vi.useFakeTimers();
  const f = fixture();
  f.operations.observeComputerArtifact.mockRejectedValueOnce(new Error("temporary read failure"))
    .mockResolvedValueOnce(pending("read"));
  f.controls.start("turn");
  await vi.advanceTimersByTimeAsync(1_000);
  expect(f.root.textContent).toContain("Read this file?");
  expect(f.button("Read file once").disabled).toBe(false);
  expect(f.attention).toHaveBeenLastCalledWith(true);
  f.controls.dispose();
  const count = f.operations.observeComputerArtifact.mock.calls.length;
  await vi.advanceTimersByTimeAsync(10_000);
  expect(f.operations.observeComputerArtifact).toHaveBeenCalledTimes(count);
  expect(f.operations.decideComputerArtifact).not.toHaveBeenCalled();
});

test("background file reviews release their holding read without cancelling a submitted decision", async () => {
  vi.useFakeTimers();
  const f = fixture();
  const decision = deferred<FunctionToolDecisionState>();
  f.operations.observeComputerArtifact.mockResolvedValueOnce(pending("read"))
    .mockImplementation(options => options.waitMilliseconds === 0
      ? Promise.resolve(pending("read")) : untilAborted(options.signal));
  f.operations.decideComputerArtifact.mockReturnValueOnce(decision.promise);
  f.controls.start("turn");
  await vi.advanceTimersByTimeAsync(0);
  expect(f.root.hidden).toBe(false);
  f.button("Read file once").click();
  const held = f.operations.observeComputerArtifact.mock.calls.at(-1)![0].signal!;
  f.controls.setActive(false);
  expect(held.aborted).toBe(true);
  expect(f.operations.decideComputerArtifact.mock.calls[0]![0].signal!.aborted).toBe(false);
  await vi.advanceTimersByTimeAsync(0);
  expect(f.operations.observeComputerArtifact).toHaveBeenCalledTimes(3);
  expect(f.operations.observeComputerArtifact.mock.calls.at(-1)![0].waitMilliseconds).toBe(0);
  await vi.advanceTimersByTimeAsync(4_999);
  expect(f.operations.observeComputerArtifact).toHaveBeenCalledTimes(3);
  decision.resolve("outcome_unknown");
  await vi.advanceTimersByTimeAsync(0);
  expect(f.root.textContent).toContain("will not be sent again");
  f.controls.setActive(true);
  await vi.advanceTimersByTimeAsync(0);
  expect(f.operations.decideComputerArtifact).toHaveBeenCalledTimes(1);
});
