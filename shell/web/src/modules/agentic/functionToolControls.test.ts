import { afterEach, expect, test, vi } from "vitest";
import type {
  FunctionToolInitialObservation,
  FunctionToolDecisionState,
} from "../../contracts/functionToolRuns";
import {
  functionToolOperations,
  toolReview,
} from "../../../test-support/functionToolConversation";
import { FunctionToolRunControls } from "./functionToolControls";
import { buildWorkspace } from "./view";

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
      (item) => item.textContent === text,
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
  const promise = new Promise<T>((done) => {
    resolve = done;
  });
  return { promise, resolve };
}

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
