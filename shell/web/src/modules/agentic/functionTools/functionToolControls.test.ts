import { afterEach, expect, test, vi } from "vitest";
import type {
  FunctionToolInitialObservation,
  FunctionToolDecisionState,
} from "../../../contracts/functionTools/functionToolRuns";
import {
  functionToolOperations,
  toolReview,
} from "../../../../test-support/functionToolConversation";
import { FunctionToolRunControls } from "./functionToolControls";
import { buildWorkspace } from "../workspace/view";

const mounted: FunctionToolRunControls[] = [];
afterEach(() => {
  mounted.splice(0).forEach((item) => item.dispose());
  document.body.replaceChildren();
});

function render() {
  const operations = functionToolOperations();
  const elements = buildWorkspace("tool-controls");
  document.body.append(elements.root);
  const attention = vi.fn();
  const controls = new FunctionToolRunControls(
    operations,
    "session",
    elements,
    attention,
  );
  controls.setActive(true);
  mounted.push(controls);
  const button = (text: string) =>
    [...controls.root.querySelectorAll("button")].find(
      (item) => item.textContent === text || text === "Approve" && item.textContent === "Allow once",
    )!;
  return { operations, controls, attention, button };
}
function prepared(review = toolReview()): FunctionToolInitialObservation {
  return {
    revision: 1,
    state: "prepared",
    jobId: null,
    runId: null,
    toolPresenterReady: false,
    review,
  };
}
function running(): FunctionToolInitialObservation {
  return {
    revision: 2,
    state: "running",
    jobId: "job",
    runId: "run",
    toolPresenterReady: true,
    review: null,
  };
}
function deferred<T>() {
  let resolve!: (value: T) => void;
  let reject!: (error: unknown) => void;
  const promise = new Promise<T>((done, fail) => {
    resolve = done;
    reject = fail;
  });
  return { promise, resolve, reject };
}

test.each([
  ["Allow once", undefined],
  ["Allow for this conversation", "conversation"],
  ["Remember for this Profile", "profile"],
] as const)("%s sends only the explicitly selected consent scope", async (label, scope) => {
  const { operations, controls, button } = render();
  operations.observeInitial.mockResolvedValueOnce(running());
  operations.observeOperation.mockResolvedValueOnce({ revision: 1, state: "pending", review: { ...toolReview("tool-review"), rememberScopes: ["conversation", "profile"] } });
  controls.start("turn");
  await vi.waitFor(() => expect(button(label).hidden).toBe(false));
  expect(operations.decideOperation).not.toHaveBeenCalled();
  button(label).click(); button(label).click();
  expect(operations.decideOperation).toHaveBeenCalledTimes(1);
  const request = operations.decideOperation.mock.calls[0][0];
  expect(request.decision).toBe("approve");
  expect(request.rememberScope).toBe(scope);
});

test("renders each complete Core request as text and sends exactly one explicit decision", async () => {
  const { operations, controls, button } = render();
  const begun = deferred<FunctionToolInitialObservation>();
  operations.observeInitial
    .mockResolvedValueOnce(prepared())
    .mockReturnValueOnce(begun.promise);
  const review = toolReview("tool-review");
  operations.observeOperation.mockResolvedValueOnce({
    revision: 1,
    state: "pending",
    review,
  });
  const decision = deferred<FunctionToolDecisionState>();
  operations.decideOperation.mockReturnValueOnce(decision.promise);
  controls.start("turn");
  await vi.waitFor(() => expect(controls.root.hidden).toBe(false));
  expect(controls.root.querySelector("script")).toBeNull();
  expect(operations.decideInitial).not.toHaveBeenCalled();
  button("Approve").click();
  await vi.waitFor(() => expect(controls.root.hidden).toBe(true));
  begun.resolve(running());
  await vi.waitFor(() =>
    expect(controls.root.querySelector("h3")?.textContent).toBe(
      "Allow this tool request?",
    ),
  );
  expect(controls.root.querySelector("pre")?.textContent).toBe(
    review.rendering,
  );
  expect(controls.root.textContent).toContain(review.fingerprint);
  button("Deny").click();
  button("Deny").click();
  expect(operations.decideOperation).toHaveBeenCalledTimes(1);
  expect(operations.decideOperation).toHaveBeenCalledWith(
    expect.objectContaining({
      sessionId: "session",
      turnId: "turn",
      reviewId: "tool-review",
      decision: "deny",
    }),
  );
  decision.resolve("outcome_unknown");
  await vi.waitFor(() =>
    expect(controls.root.textContent).toContain("will not be sent again"),
  );
  expect(button("Approve").hidden).toBe(true);
  expect(button("Deny").hidden).toBe(true);
});

test("explicit retirement stops observations, remains distinct from Run cancellation and can be dismissed", async () => {
  const { operations, controls, button } = render();
  operations.observeInitial.mockResolvedValueOnce(running());
  operations.observeOperation.mockResolvedValueOnce({
    revision: 1,
    state: "pending",
    review: toolReview("operation"),
  });
  controls.start("turn");
  await vi.waitFor(() =>
    expect(button("Stop approving tools").hidden).toBe(false),
  );
  const observer = operations.observeOperation.mock.calls[0]![0].signal!;
  button("Stop approving tools").click();
  button("Stop approving tools").click();
  await vi.waitFor(() =>
    expect(controls.root.querySelector("h3")?.textContent).toBe(
      "Tool approvals stopped",
    ),
  );
  expect(observer.aborted).toBe(true);
  expect(operations.retireToolPresenter).toHaveBeenCalledTimes(1);
  expect(operations.retireToolPresenter).toHaveBeenCalledWith(
    expect.objectContaining({ sessionId: "session", turnId: "turn" }),
  );
  expect(controls.root.textContent).toContain(
    "Already dispatched effects may still finish",
  );
  expect(controls.root.textContent).toContain("other Run work can continue");
  expect(operations.decideOperation).not.toHaveBeenCalled();
  const queries = operations.observeInitial.mock.calls.length;
  button("Refresh status").click();
  expect(operations.observeInitial).toHaveBeenCalledTimes(queries);
  button("Return to conversation").click();
  expect(controls.root.hidden).toBe(true);
});

test("uncertain retirement is not retried and does not claim that Core revoked authority", async () => {
  const { operations, controls, button } = render();
  operations.observeInitial.mockResolvedValueOnce(running());
  operations.observeOperation.mockResolvedValueOnce({
    revision: 1,
    state: "pending",
    review: toolReview("operation"),
  });
  operations.retireToolPresenter.mockResolvedValueOnce("outcome_unknown");
  controls.start("turn");
  await vi.waitFor(() =>
    expect(button("Stop approving tools").hidden).toBe(false),
  );
  controls.setActive(false);
  button("Stop approving tools").click();
  expect(operations.retireToolPresenter).not.toHaveBeenCalled();
  controls.setActive(true);
  button("Stop approving tools").click();
  await vi.waitFor(() =>
    expect(controls.root.textContent).toContain(
      "Core’s retirement could not be confirmed",
    ),
  );
  expect(controls.root.querySelector("h3")?.textContent).toBe(
    "Tool approval retirement unconfirmed",
  );
  expect(button("Approve").hidden).toBe(true);
  expect(button("Stop approving tools").hidden).toBe(true);
  button("Stop approving tools").click();
  expect(operations.retireToolPresenter).toHaveBeenCalledTimes(1);
  button("Return to conversation").click();
  expect(controls.root.hidden).toBe(true);
});

test("an uncertain status snapshot does not abort an initial decision awaiting its receipt", async () => {
  const { operations, controls, button } = render();
  const observing = deferred<FunctionToolInitialObservation>();
  const deciding = deferred<FunctionToolDecisionState>();
  operations.observeInitial
    .mockResolvedValueOnce(prepared())
    .mockReturnValueOnce(observing.promise);
  operations.decideInitial.mockReturnValueOnce(deciding.promise);
  controls.start("turn");
  await vi.waitFor(() => expect(controls.root.hidden).toBe(false));
  button("Approve").click();
  const signal = operations.decideInitial.mock.calls[0]![0].signal!;
  observing.resolve({ ...prepared(), state: "outcome_unknown", review: null });
  await vi.waitFor(() =>
    expect(operations.observeInitial.mock.calls.length).toBeGreaterThanOrEqual(
      2,
    ),
  );
  await Promise.resolve();
  expect(signal.aborted).toBe(false);
  deciding.resolve("initialized");
  await vi.waitFor(() => expect(controls.root.hidden).toBe(true));
  expect(operations.decideInitial).toHaveBeenCalledTimes(1);
});

test("a pending initial decision receipt waits for read-only confirmation without displaying an unknown outcome or replaying", async () => {
  const { operations, controls, button } = render();
  const observing = deferred<FunctionToolInitialObservation>();
  const confirmed = deferred<FunctionToolInitialObservation>();
  operations.observeInitial.mockResolvedValueOnce(prepared()).mockReturnValueOnce(observing.promise).mockReturnValueOnce(confirmed.promise);
  operations.decideInitial.mockResolvedValueOnce("pending");
  controls.start("turn");
  await vi.waitFor(() => expect(controls.root.hidden).toBe(false));
  button("Approve").click();
  await vi.waitFor(() => expect(button("Approve").hidden).toBe(true));
  expect(controls.root.textContent).not.toContain("could not be confirmed");
  expect(controls.root.querySelector("h3")?.textContent).toBe("Starting Run");
  expect(controls.root.textContent).toContain("Waiting for confirmation");
  expect(button("Deny").hidden).toBe(true);
  button("Approve").click();
  expect(operations.decideInitial).toHaveBeenCalledTimes(1);
  observing.resolve({ ...prepared(), review: null });
  await vi.waitFor(() => expect(operations.observeInitial).toHaveBeenCalledTimes(3));
  expect(controls.root.querySelector("h3")?.textContent).toBe("Starting Run");
  expect(button("Approve").hidden).toBe(true);
  confirmed.resolve(running());
  await vi.waitFor(() => expect(controls.root.hidden).toBe(true));
  expect(operations.observeOperation).toHaveBeenCalledTimes(1);
  expect(operations.decideInitial).toHaveBeenCalledTimes(1);
});

test("an actual unknown initial decision remains visible and is never submitted twice", async () => {
  const { operations, controls, button } = render();
  operations.observeInitial.mockResolvedValueOnce(prepared());
  operations.decideInitial.mockResolvedValueOnce("outcome_unknown");
  controls.start("turn");
  await vi.waitFor(() => expect(controls.root.hidden).toBe(false));
  button("Approve").click();
  await vi.waitFor(() => expect(controls.root.querySelector("h3")?.textContent).toBe("Approval needs attention"));
  expect(controls.root.textContent).toContain("The decision could not be confirmed. It will not be sent again.");
  expect(button("Approve").hidden).toBe(true);
  button("Approve").click();
  expect(operations.decideInitial).toHaveBeenCalledTimes(1);
});

test("a late pending receipt does not restart the waiting display after canonical running", async () => {
  const { operations, controls, button } = render();
  const observing = deferred<FunctionToolInitialObservation>();
  const deciding = deferred<FunctionToolDecisionState>();
  operations.observeInitial.mockResolvedValueOnce(prepared()).mockReturnValueOnce(observing.promise);
  operations.decideInitial.mockReturnValueOnce(deciding.promise);
  controls.start("turn");
  await vi.waitFor(() => expect(controls.root.hidden).toBe(false));
  button("Approve").click();
  observing.resolve({ ...running(), toolPresenterReady: false });
  await vi.waitFor(() => expect(controls.root.hidden).toBe(true));
  deciding.resolve("pending");
  await Promise.resolve(); await Promise.resolve();
  expect(controls.root.hidden).toBe(true);
  expect(operations.decideInitial).toHaveBeenCalledTimes(1);
});

test.each(["pending", "initialized"] as const)("a late initial %s receipt preserves a failed observer's read-only recovery", async state => {
  const { operations, controls, button } = render();
  const observing = deferred<FunctionToolInitialObservation>();
  const deciding = deferred<FunctionToolDecisionState>();
  operations.observeInitial.mockResolvedValueOnce(prepared()).mockReturnValueOnce(observing.promise);
  operations.decideInitial.mockReturnValueOnce(deciding.promise);
  controls.start("turn");
  await vi.waitFor(() => expect(controls.root.hidden).toBe(false));
  button("Approve").click();
  observing.reject(new Error("Status read timed out."));
  await vi.waitFor(() => expect(controls.root.textContent).toContain("Initial approval status could not be confirmed"));
  deciding.resolve(state);
  await Promise.resolve(); await Promise.resolve();
  expect(controls.root.hidden).toBe(false);
  expect(controls.root.textContent).toContain("Initial approval status could not be confirmed");
  expect(button("Refresh status").hidden).toBe(false);
  operations.observeInitial.mockResolvedValueOnce({ ...running(), toolPresenterReady: false });
  button("Refresh status").click();
  await vi.waitFor(() => expect(controls.root.hidden).toBe(true));
  expect(operations.observeInitial.mock.calls.length).toBeGreaterThanOrEqual(3);
  expect(operations.decideInitial).toHaveBeenCalledTimes(1);
});

test.each(["pending", "initialized", "outcome_unknown"] as const)("the first tool review and its decision survive a late initial %s receipt", async state => {
  const { operations, controls, button } = render();
  const observing = deferred<FunctionToolInitialObservation>();
  const initialDecision = deferred<FunctionToolDecisionState>();
  const toolDecision = deferred<FunctionToolDecisionState>();
  operations.observeInitial.mockResolvedValueOnce(prepared()).mockReturnValueOnce(observing.promise);
  operations.decideInitial.mockReturnValueOnce(initialDecision.promise);
  operations.observeOperation.mockResolvedValueOnce({ revision: 1, state: "pending", review: toolReview("first-tool-review") });
  operations.decideOperation.mockReturnValueOnce(toolDecision.promise);
  controls.start("turn");
  await vi.waitFor(() => expect(controls.root.hidden).toBe(false));
  button("Approve").click();
  observing.resolve(running());
  await vi.waitFor(() => expect(controls.root.querySelector("h3")?.textContent).toBe("Allow this tool request?"));
  expect(operations.observeOperation).toHaveBeenCalledTimes(2);
  button("Approve").click();
  expect(operations.decideOperation).toHaveBeenCalledTimes(1);
  initialDecision.resolve(state);
  await Promise.resolve(); await Promise.resolve();
  expect(controls.root.hidden).toBe(false);
  expect(controls.root.querySelector("h3")?.textContent).toBe("Allow this tool request?");
  expect(button("Approve").disabled).toBe(true);
  button("Approve").click();
  expect(operations.decideOperation).toHaveBeenCalledTimes(1);
  toolDecision.resolve("approved");
  await vi.waitFor(() => expect(controls.root.hidden).toBe(true));
  expect(operations.decideInitial).toHaveBeenCalledTimes(1);
});

test("a late receipt from a replaced turn cannot replace its new approval", async () => {
  const { operations, controls, button } = render();
  operations.observeInitial.mockResolvedValueOnce(prepared());
  const deciding = deferred<FunctionToolDecisionState>();
  operations.decideInitial.mockReturnValueOnce(deciding.promise);
  controls.start("old-turn");
  await vi.waitFor(() => expect(controls.root.hidden).toBe(false));
  button("Approve").click();
  operations.observeInitial.mockResolvedValueOnce(
    prepared(toolReview("new-review")),
  );
  controls.start("new-turn");
  await vi.waitFor(() => expect(button("Approve").disabled).toBe(false));
  deciding.resolve("outcome_unknown");
  await Promise.resolve();
  await Promise.resolve();
  expect(controls.root.hidden).toBe(false);
  expect(controls.root.querySelector("h3")?.textContent).toBe(
    "Allow this Run?",
  );
  expect(controls.root.textContent).not.toContain("will not be sent again");
  button("Approve").click();
  expect(operations.decideInitial).toHaveBeenLastCalledWith(
    expect.objectContaining({ turnId: "new-turn", reviewId: "new-review" }),
  );
});

test("an inactive conversation cannot take focus or submit a tool decision", async () => {
  const { operations, controls, button } = render();
  const other = document.createElement("button");
  document.body.append(other);
  other.focus();
  controls.setActive(false);
  operations.observeInitial.mockResolvedValueOnce(prepared());
  controls.start("turn");
  await vi.waitFor(() => expect(controls.root.hidden).toBe(false));
  expect(document.activeElement).toBe(other);
  button("Approve").click();
  expect(operations.decideInitial).not.toHaveBeenCalled();
  controls.setActive(true);
  expect(document.activeElement).toBe(controls.root);
  button("Deny").click();
  await vi.waitFor(() => expect(controls.root.hidden).toBe(true));
  expect(document.activeElement).not.toBe(controls.root);
});

test("expiry clears the rendered request and prevents a late decision", async () => {
  const { operations, controls, button } = render();
  operations.observeInitial.mockResolvedValueOnce(
    prepared({
      ...toolReview(),
      expiresAt: new Date(Date.now() + 50).toISOString(),
    }),
  );
  controls.start("turn");
  await vi.waitFor(() =>
    expect(controls.root.textContent).toContain("This approval expired"),
  );
  expect(controls.root.querySelector("pre")?.textContent).toBe("");
  expect(button("Approve").hidden).toBe(true);
  button("Approve").click();
  expect(operations.decideInitial).not.toHaveBeenCalled();
});
