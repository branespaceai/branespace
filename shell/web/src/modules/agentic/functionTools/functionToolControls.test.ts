import { afterEach, expect, test, vi } from "vitest";
import type { FunctionToolDecisionState, FunctionToolInitialObservation } from "../../../contracts/functionTools/functionToolRuns";
import {
  functionToolOperations,
  untilAborted,
  toolReview,
} from "../../../../test-support/functionToolConversation";
import { FunctionToolRunControls } from "./functionToolControls";
import { buildWorkspace } from "../workspace/view";
import { ApiClientError } from "../../../bridge/transport/apiClient";
import { deferred } from "../interactionFixtures/browser.test.fixture";
import { completedSessionTurn, completedSubmission, emptySession, sessionWithTurn } from "../interactionFixtures/sessions.test.fixture";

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
function boundRunView() {
  return sessionWithTurn(emptySession(), {
    ...completedSessionTurn([], completedSubmission()), turnId: "turn", state: "running",
    jobId: "job", runId: "run",
  });
}

test.each(["before", "after"])("Run binding %s an interrupted setup read recovers through fresh observation", async (order) => {
  const { operations, controls, button } = render();
  const read = deferred<FunctionToolInitialObservation>();
  operations.observeInitial.mockReturnValueOnce(read.promise).mockResolvedValueOnce(running());
  operations.observeOperation.mockResolvedValueOnce({ revision: 1, state: "pending", review: toolReview("exact-tool") });
  controls.start("turn");
  if (order === "before") controls.reconcile(boundRunView());
  expect(operations.observeInitial).toHaveBeenCalledTimes(1);
  expect(operations.observeOperation).not.toHaveBeenCalled();
  read.reject(new Error("setup read timed out"));
  if (order === "after") {
    await vi.waitFor(() => expect(controls.root.textContent).toContain("Approval status unavailable"));
    controls.reconcile(boundRunView());
  }
  await vi.waitFor(() => expect(button("Allow once").hidden).toBe(false));
  expect(operations.observeInitial).toHaveBeenCalledTimes(2);
  expect(operations.observeOperation).toHaveBeenCalledTimes(2);
  expect(operations.observeOperation).toHaveBeenLastCalledWith(expect.objectContaining({ afterRevision: 1 }));
  expect(operations.decideInitial).not.toHaveBeenCalled();
  expect(operations.decideOperation).not.toHaveBeenCalled();
});

test("an unsuccessful setup recovery stops after one read despite repeated Run projections", async () => {
  const { operations, controls, button } = render();
  operations.observeInitial.mockRejectedValue(new Error("setup unavailable"));
  controls.start("turn");
  controls.reconcile(boundRunView());
  await vi.waitFor(() => expect(operations.observeInitial).toHaveBeenCalledTimes(2));
  await vi.waitFor(() => expect(controls.root.textContent).toContain("Approval status unavailable"));
  controls.reconcile(boundRunView()); controls.reconcile(boundRunView());
  expect(operations.observeInitial).toHaveBeenCalledTimes(2);
  expect(operations.observeOperation).not.toHaveBeenCalled();
  expect(button("Refresh status").hidden).toBe(false);
  expect(operations.decideInitial).not.toHaveBeenCalled();
});

test("Run binding cannot replay an uncertain initial decision or replace its outcome warning", async () => {
  const { operations, controls, button } = render();
  const read = deferred<FunctionToolInitialObservation>(), decision = deferred<FunctionToolDecisionState>();
  operations.observeInitial.mockResolvedValueOnce(prepared()).mockReturnValueOnce(read.promise);
  operations.decideInitial.mockReturnValueOnce(decision.promise);
  controls.start("turn");
  await vi.waitFor(() => expect(operations.observeInitial).toHaveBeenCalledTimes(2));
  button("Approve").click();
  read.reject(new Error("setup unavailable"));
  await vi.waitFor(() => expect(controls.root.textContent).toContain("Approval status unavailable"));
  controls.reconcile(boundRunView());
  expect(operations.observeInitial).toHaveBeenCalledTimes(2);
  decision.resolve("outcome_unknown");
  await vi.waitFor(() => expect(controls.root.textContent).toContain("will not be sent again"));
  controls.reconcile(boundRunView());
  expect(operations.observeInitial).toHaveBeenCalledTimes(2);
  expect(operations.decideInitial).toHaveBeenCalledTimes(1);
});

test.each([
  new ApiClientError("timeout", "aborted"), new DOMException("timeout", "TimeoutError"),
  new ApiClientError("offline", "network"),
  ...[502, 503, 504].map(status => new ApiClientError("temporary failure", "http", status)),
])("an interrupted setup read (%s) catches up quietly and hands off the next approval", async error => {
  const { operations, controls, attention, button } = render();
  const retry = deferred<FunctionToolInitialObservation>();
  operations.observeInitial.mockRejectedValueOnce(error).mockReturnValueOnce(retry.promise);
  operations.observeOperation.mockResolvedValueOnce({ revision: 1, state: "pending", review: toolReview("current") });
  controls.start("turn");
  await vi.waitFor(() => expect(operations.observeInitial).toHaveBeenCalledTimes(2));
  expect(controls.root.hidden).toBe(true);
  expect(attention).not.toHaveBeenCalledWith(true);
  expect(operations.observeInitial).toHaveBeenLastCalledWith(expect.objectContaining({ waitMilliseconds: 0 }));
  retry.resolve(running());
  await vi.waitFor(() => expect(button("Allow once").hidden).toBe(false));
  expect(operations.decideInitial).not.toHaveBeenCalled();
  expect(operations.decideOperation).not.toHaveBeenCalled();
  expect(operations.submit).not.toHaveBeenCalled();
});

test("Run setup observation ends after verified handoff to tool approval", async () => {
  const { operations, controls, button } = render();
  const nextTool = deferred<Awaited<ReturnType<typeof operations.observeOperation>>>();
  operations.observeInitial.mockResolvedValueOnce(running())
    .mockRejectedValueOnce(new Error("The obsolete setup observer failed."));
  operations.observeOperation.mockReturnValueOnce(nextTool.promise);
  controls.start("turn");
  await vi.waitFor(() => expect(operations.observeOperation).toHaveBeenCalledTimes(1));
  expect(operations.observeInitial).toHaveBeenCalledTimes(1);
  expect(controls.root.hidden).toBe(true);
  nextTool.resolve({ revision: 1, state: "pending", review: toolReview("next-tool") });
  await vi.waitFor(() => expect(button("Allow once").hidden).toBe(false));
  expect(controls.root.textContent).not.toContain("status unavailable");
  expect(operations.decideOperation).not.toHaveBeenCalled();
});

test("Run setup keeps observing until the exact tool presenter is ready", async () => {
  const { operations, controls } = render();
  operations.observeInitial.mockResolvedValueOnce({ ...running(), toolPresenterReady: false })
    .mockResolvedValueOnce({ ...running(), revision: 3 });
  controls.start("turn");
  await vi.waitFor(() => expect(operations.observeOperation).toHaveBeenCalledTimes(1));
  expect(operations.observeInitial).toHaveBeenCalledTimes(2);
  expect(controls.root.hidden).toBe(true);
});

test("a new turn does not inherit the previous Run's completed setup phase", async () => {
  const { operations, controls, button } = render();
  operations.observeInitial.mockResolvedValueOnce(running());
  controls.start("previous-turn");
  await vi.waitFor(() => expect(operations.observeOperation).toHaveBeenCalledTimes(1));
  operations.observeInitial.mockResolvedValueOnce(prepared());
  operations.decideInitial.mockResolvedValueOnce("outcome_unknown");
  controls.start("new-turn");
  await vi.waitFor(() => expect(!controls.root.hidden && !button("Approve").disabled).toBe(true));
  button("Approve").click();
  await vi.waitFor(() => expect(controls.root.textContent).toContain("The decision could not be confirmed"));
  expect(operations.decideInitial).toHaveBeenCalledTimes(1);
});

test("a dropped tool status read recovers the same pending request without another click", async () => {
  const { operations, controls, button } = render();
  const pending = { revision: 1, state: "pending" as const, review: toolReview("waiting") };
  operations.observeInitial.mockResolvedValueOnce(running());
  operations.observeOperation.mockResolvedValueOnce(pending)
    .mockRejectedValueOnce(new ApiClientError("interrupted", "http", 503))
    .mockResolvedValueOnce(pending);
  controls.start("turn");
  await vi.waitFor(() => expect(operations.observeOperation).toHaveBeenCalledTimes(4));
  expect(operations.observeOperation.mock.calls.map(([query]) => query.afterRevision)).toEqual([0, 1, 0, 1]);
  expect(button("Allow once").disabled).toBe(false);
  expect(button("Refresh status").hidden).toBe(true);
  expect(operations.decideOperation).not.toHaveBeenCalled();
});

test("a persistent tool read failure identifies recovery without exposing raw error text", async () => {
  const { operations, controls, button } = render();
  operations.observeInitial.mockResolvedValueOnce(running());
  const error = new ApiClientError("private request contents", "http", 503);
  operations.observeOperation.mockRejectedValueOnce(error).mockRejectedValueOnce(error);
  controls.start("turn");
  await vi.waitFor(() => expect(controls.root.querySelector("h3")?.textContent).toBe("Tool approval check interrupted"));
  expect(controls.root.textContent).toContain("Branespace is unavailable or restarting");
  expect(controls.root.textContent).not.toContain("private request contents");
  expect(button("Refresh status").hidden).toBe(false);
  expect(button("Approve").hidden).toBe(true);
  expect(operations.decideOperation).not.toHaveBeenCalled();
  operations.observeOperation.mockResolvedValueOnce({ revision: 1, state: "pending", review: toolReview("recovered") });
  button("Refresh status").click();
  await vi.waitFor(() => expect(button("Allow once").hidden).toBe(false));
  expect(operations.observeInitial).toHaveBeenCalledTimes(1);
  expect(operations.decideOperation).not.toHaveBeenCalled();
});

test("a failed approval observation offers recovery without claiming a pending decision", async () => {
  const { operations, controls, attention, button } = render();
  operations.observeInitial.mockResolvedValueOnce(running());
  operations.observeOperation.mockRejectedValueOnce(new Error("read unavailable"));
  controls.start("turn");
  await vi.waitFor(() => expect(controls.root.textContent).toContain("status could not be confirmed"));
  expect(controls.root.hidden).toBe(false);
  expect(button("Refresh status").hidden).toBe(false);
  expect(button("Approve").hidden).toBe(true);
  expect(attention).not.toHaveBeenCalledWith(true);
  expect(operations.decideOperation).not.toHaveBeenCalled();
});

test("connection approval shows the host-reviewed tools and signs the broader choice only on click", async () => {
  const { operations, controls, button } = render();
  operations.observeInitial.mockResolvedValueOnce(running());
  operations.observeOperation.mockResolvedValueOnce({ revision: 1, state: "pending", review: {
    ...toolReview("mcp"), rendering: '"search" (read-only)\n"execute" (may make changes)',
    rememberScopes: ["request", "request_connection", "conversation", "profile"],
  } });
  controls.start("turn");
  await vi.waitFor(() => expect(button("Allow all for this request").hidden).toBe(false));
  expect(button("Allow all for this conversation").hidden).toBe(true);
  button("Allow all for this conversation").click();
  expect(controls.root.textContent).toContain('"execute" (may make changes)');
  expect(operations.decideOperation).not.toHaveBeenCalled();
  button("Allow all for this request").click();
  expect(operations.decideOperation).toHaveBeenCalledWith(expect.objectContaining({ rememberScope: "request_connection" }));
});

test.each([
  ["Allow once", undefined],
  ["Allow for this request", "request"],
  ["Allow all for this request", "request_connection"],
  ["Always allow for this conversation", "conversation"],
  ["Allow all for this conversation", "conversation_connection"],
  ["Remember for this Profile", "profile"],
] as const)("%s sends only the explicitly selected consent scope", async (label, scope) => {
  const { operations, controls, button } = render();
  operations.observeInitial.mockResolvedValueOnce(running());
  operations.observeOperation.mockResolvedValueOnce({ revision: 1, state: "pending", review: {
    ...toolReview("tool-review"), rememberScopes: ["request", "request_connection", "conversation", "conversation_connection", "profile"],
  } });
  controls.start("turn");
  await vi.waitFor(() => expect(button("Allow once").hidden).toBe(false));
  expect(button("Approval details").getAttribute("aria-expanded")).toBe("false");
  const notice = controls.root.querySelector(".ui-approval__description")?.textContent;
  expect(notice).toContain("listed tools on this connection");
  expect(notice).toContain("only this tool");
  expect(notice).toContain("across messages here with this Profile");
  expect(notice).toContain("different arguments");
  expect(notice).toContain("changes or deletions");
  if (scope === "profile") {
    expect(button(label).closest(".ui-approval__details")).not.toBeNull();
    button("Approval details").click();
  } else {
    expect(button(label).closest(".ui-approval__actions")).not.toBeNull();
  }
  expect(button(label).closest("[hidden]")).toBeNull();
  expect(operations.decideOperation).not.toHaveBeenCalled();
  button(label).click(); button(label).click();
  expect(operations.decideOperation).toHaveBeenCalledTimes(1);
  const request = operations.decideOperation.mock.calls[0][0];
  expect(request.decision).toBe("approve");
  expect(request.rememberScope).toBe(scope);
});

test("conversation consent explains future writes and exposes only the advertised explicit choice", async () => {
  const { operations, controls, button } = render();
  operations.observeInitial.mockResolvedValueOnce(running());
  operations.observeOperation.mockResolvedValueOnce({ revision: 1, state: "pending", review: {
    ...toolReview("typed-review"), rememberScopes: ["conversation"],
  } });
  controls.start("turn");
  await vi.waitFor(() => expect(button("Always allow for this conversation").hidden).toBe(false));
  expect(button("Allow once").hidden).toBe(false);
  expect(button("Remember for this Profile").hidden).toBe(true);
  expect(button("Allow all for this conversation").hidden).toBe(true);
  expect(button("Allow all for this request").hidden).toBe(true);
  expect(button("Allow for this request").hidden).toBe(true);
  const notice = controls.root.querySelector(".ui-approval__description")?.textContent;
  expect(notice).toContain("this tool and source across messages with this Profile");
  expect(notice).toContain("different arguments");
  expect(notice).toContain("changes or deletions");
  expect(controls.root.textContent).toContain("expand “Remembered approvals”");
  expect(controls.root.textContent).not.toContain("other conversations using this Profile");
  expect(operations.decideOperation).not.toHaveBeenCalled();
  button("Remember for this Profile").click();
  expect(operations.decideOperation).not.toHaveBeenCalled();
  button("Always allow for this conversation").click();
  expect(operations.decideOperation).toHaveBeenCalledExactlyOnceWith(expect.objectContaining({
    reviewId: "typed-review", decision: "approve", rememberScope: "conversation",
  }));
});

test("a queued conversation decision stays in progress without an approval warning or replay", async () => {
  const { operations, controls, attention, button } = render();
  operations.observeInitial.mockResolvedValueOnce(running());
  operations.observeOperation.mockResolvedValueOnce({ revision: 1, state: "pending", review: {
    ...toolReview("typed-review"), rememberScopes: ["conversation"],
  } });
  operations.decideOperation.mockResolvedValueOnce("pending");
  controls.start("turn");
  await vi.waitFor(() => expect(button("Always allow for this conversation").hidden).toBe(false));
  button("Always allow for this conversation").click();
  await vi.waitFor(() => expect(controls.root.textContent).toContain("Waiting for confirmation"));
  expect(controls.root.textContent).not.toContain("could not be confirmed");
  expect(controls.root.textContent).not.toContain("needs attention");
  expect(attention).toHaveBeenLastCalledWith(false);
  expect(button("Always allow for this conversation").hidden).toBe(true);
  button("Always allow for this conversation").click();
  expect(operations.decideOperation).toHaveBeenCalledTimes(1);
});

test("the next exact tool review survives a late reply to the previous decision", async () => {
  const { operations, controls, button } = render();
  const next = deferred<{ state: "pending"; revision: number; review: ReturnType<typeof toolReview> }>();
  const decision = deferred<FunctionToolDecisionState>();
  operations.observeInitial.mockResolvedValueOnce(running());
  operations.observeOperation.mockResolvedValueOnce({ revision: 1, state: "pending", review: toolReview("first") })
    .mockReturnValueOnce(next.promise);
  operations.decideOperation.mockReturnValueOnce(decision.promise);
  controls.start("turn");
  await vi.waitFor(() => expect(button("Allow once").hidden).toBe(false));
  button("Allow once").click();
  next.resolve({ revision: 3, state: "pending", review: { ...toolReview("second"), rendering: "The second exact tool request" } });
  await vi.waitFor(() => expect(controls.root.textContent).toContain("The second exact tool request"));
  decision.resolve("outcome_unknown");
  await Promise.resolve(); await Promise.resolve();
  expect(controls.root.textContent).toContain("The second exact tool request");
  expect(controls.root.textContent).not.toContain("could not be confirmed");
  expect(button("Allow once").disabled).toBe(false);
  button("Allow once").click();
  expect(operations.decideOperation).toHaveBeenCalledTimes(2);
  expect(operations.decideOperation).toHaveBeenLastCalledWith(expect.objectContaining({ reviewId: "second" }));
});

test.each(["approved", "denied"] as const)("an acknowledged %s decision resumes its stopped reader without replay", async (outcome) => {
  const { operations, controls, button } = render();
  const read = deferred<never>(), decision = deferred<FunctionToolDecisionState>();
  const recovered = deferred<Awaited<ReturnType<typeof operations.observeOperation>>>();
  operations.observeInitial.mockResolvedValueOnce(running());
  operations.observeOperation.mockResolvedValueOnce({ revision: 1, state: "pending", review: toolReview("first") })
    .mockReturnValueOnce(read.promise).mockReturnValueOnce(recovered.promise);
  operations.decideOperation.mockReturnValueOnce(decision.promise);
  controls.start("turn");
  await vi.waitFor(() => expect(button("Allow once").hidden).toBe(false));
  button(outcome === "approved" ? "Allow once" : "Deny").click();
  read.reject(new Error("status read lost"));
  await vi.waitFor(() => expect(controls.root.textContent).toContain("status could not be confirmed"));
  decision.resolve(outcome);
  await vi.waitFor(() => expect(operations.observeOperation).toHaveBeenCalledTimes(3));
  expect(operations.observeOperation).toHaveBeenLastCalledWith(expect.objectContaining({ afterRevision: 1, turnId: "turn" }));
  expect(controls.root.hidden).toBe(true);
  recovered.resolve({ revision: 3, state: "pending", review: { ...toolReview("next"), rendering: "Next exact request" } });
  await vi.waitFor(() => expect(controls.root.textContent).toContain("Next exact request"));
  expect(button("Allow once").disabled).toBe(false);
  expect(operations.decideOperation).toHaveBeenCalledTimes(1);
});

test("a failed read after acknowledged approval stops with manual recovery", async () => {
  const { operations, controls, button } = render();
  const read = deferred<never>(), decision = deferred<FunctionToolDecisionState>();
  operations.observeInitial.mockResolvedValueOnce(running());
  operations.observeOperation.mockResolvedValueOnce({ revision: 1, state: "pending", review: toolReview("first") })
    .mockReturnValueOnce(read.promise).mockRejectedValueOnce(new Error("recovery read lost"));
  operations.decideOperation.mockReturnValueOnce(decision.promise);
  controls.start("turn");
  await vi.waitFor(() => expect(button("Allow once").hidden).toBe(false));
  button("Allow once").click();
  read.reject(new Error("status read lost"));
  await vi.waitFor(() => expect(controls.root.textContent).toContain("status could not be confirmed"));
  decision.resolve("approved");
  await vi.waitFor(() => expect(operations.observeOperation).toHaveBeenCalledTimes(3));
  await vi.waitFor(() => expect(controls.root.textContent).toContain("status could not be confirmed"));
  expect(controls.root.hidden).toBe(false);
  expect(button("Refresh status").hidden).toBe(false);
  expect(button("Allow once").hidden).toBe(true);
  expect(operations.decideOperation).toHaveBeenCalledTimes(1);
});

test("an uncertain decision never restarts the stopped reader or resends consent", async () => {
  const { operations, controls, button } = render();
  const read = deferred<never>(), decision = deferred<FunctionToolDecisionState>();
  operations.observeInitial.mockResolvedValueOnce(running());
  operations.observeOperation.mockResolvedValueOnce({ revision: 1, state: "pending", review: toolReview("first") })
    .mockReturnValueOnce(read.promise);
  operations.decideOperation.mockReturnValueOnce(decision.promise);
  controls.start("turn");
  await vi.waitFor(() => expect(button("Allow once").hidden).toBe(false));
  button("Allow once").click();
  read.reject(new Error("status read lost"));
  await vi.waitFor(() => expect(controls.root.textContent).toContain("status could not be confirmed"));
  decision.resolve("outcome_unknown");
  await vi.waitFor(() => expect(controls.root.textContent).toContain("will not be sent again"));
  expect(operations.observeOperation).toHaveBeenCalledTimes(2);
  expect(operations.decideOperation).toHaveBeenCalledTimes(1);
});

test("a request without remembered scopes remains one-time only", async () => {
  const { operations, controls, button } = render();
  operations.observeInitial.mockResolvedValueOnce(running());
  operations.observeOperation.mockResolvedValueOnce({ revision: 1, state: "pending", review: toolReview("once") });
  controls.start("turn");
  await vi.waitFor(() => expect(button("Allow once").hidden).toBe(false));
  expect(button("Always allow for this conversation").hidden).toBe(true);
  expect(button("Remember for this Profile").hidden).toBe(true);
  expect(controls.root.textContent).toContain("Allow once applies only to these exact arguments");
  expect(controls.root.querySelector(".agentic-operation-approval__copy")?.textContent).toContain("Respond by ");
  button("Always allow for this conversation").click();
  expect(operations.decideOperation).not.toHaveBeenCalled();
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
  expect(button("Allow once").dataset.variant).toBe("primary");
  expect(button("Approval details").getAttribute("aria-expanded")).toBe("false");
  expect(controls.root.querySelector<HTMLElement>(".br-collapsible__content")?.hidden).toBe(true);
  button("Approval details").click();
  await vi.waitFor(() => expect(controls.root.textContent).toContain(review.fingerprint));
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

test("a late status read failure preserves an unknown decision and never resubmits it", async () => {
  const { operations, controls, button } = render();
  const read = deferred<FunctionToolInitialObservation>();
  operations.observeInitial.mockResolvedValueOnce(prepared()).mockReturnValueOnce(read.promise);
  operations.decideInitial.mockResolvedValueOnce("outcome_unknown");
  controls.start("turn");
  await vi.waitFor(() => expect(operations.observeInitial).toHaveBeenCalledTimes(2));
  button("Approve").click();
  await vi.waitFor(() => expect(controls.root.querySelector("h3")?.textContent).toBe("Approval status unavailable"));
  read.reject(new ApiClientError("busy", "http", 503));
  await new Promise(resolve => setTimeout(resolve, 0));
  controls.reconcile(boundRunView());
  expect(controls.root.textContent).toContain("The decision could not be confirmed. It will not be sent again.");
  expect(button("Approve").hidden).toBe(true);
  button("Approve").click();
  expect(operations.observeInitial).toHaveBeenCalledTimes(2);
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
  await vi.waitFor(() => expect(controls.root.textContent).toContain("The latest approval status could not be read"));
  deciding.resolve(state);
  await Promise.resolve(); await Promise.resolve();
  expect(controls.root.hidden).toBe(false);
  expect(controls.root.textContent).toContain("The latest approval status could not be read");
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

test("a rejected click refreshes the same review without resending the decision", async () => {
  const { operations, controls, button } = render();
  const pending = { revision: 1, state: "pending" as const, review: toolReview("waiting") };
  operations.observeInitial.mockResolvedValueOnce(running());
  operations.observeOperation.mockResolvedValueOnce(pending);
  operations.decideOperation.mockResolvedValueOnce("rejected");
  controls.start("turn");
  await vi.waitFor(() => expect(operations.observeOperation).toHaveBeenCalledTimes(2));
  operations.observeOperation.mockResolvedValueOnce(pending);
  button("Allow once").click();
  await vi.waitFor(() => expect(operations.observeOperation).toHaveBeenCalledTimes(4));
  expect(operations.decideOperation).toHaveBeenCalledTimes(1);
  expect(button("Refresh status").hidden).toBe(true);
  expect(button("Allow once").disabled).toBe(false);
  button("Allow once").click();
  expect(operations.decideOperation).toHaveBeenCalledTimes(2);
});

test.each(["server first", "local timer first"])("one expired operation does not hide later requests (%s)", async order => {
  vi.useFakeTimers();
  try {
    const { operations, controls, attention, button } = render();
    const expiry = deferred<Awaited<ReturnType<typeof operations.observeOperation>>>();
    operations.observeInitial.mockResolvedValueOnce(running());
    operations.observeOperation.mockResolvedValueOnce({ revision: 1, state: "pending", review: toolReview("old") })
      .mockReturnValueOnce(expiry.promise);
    controls.start("turn");
    await vi.advanceTimersByTimeAsync(0);
    expect(button("Allow once").hidden).toBe(false);
    if (order === "local timer first") await vi.advanceTimersByTimeAsync(60_001);
    operations.observeOperation.mockResolvedValueOnce({ revision: 3, state: "pending", review: {
      ...toolReview("next"), rendering: "Next exact request",
    } });
    expiry.resolve({ revision: 2, state: "expired", review: null });
    await vi.advanceTimersByTimeAsync(0);
    expect(operations.observeOperation).toHaveBeenNthCalledWith(3, expect.objectContaining({ afterRevision: 2 }));
    expect(controls.root.textContent).toContain("Next exact request");
    expect(attention).toHaveBeenLastCalledWith(true);
    expect(operations.decideOperation).not.toHaveBeenCalled();
    button("Allow once").click();
    expect(operations.decideOperation).toHaveBeenCalledExactlyOnceWith(expect.objectContaining({ reviewId: "next" }));
  } finally { vi.useRealTimers(); }
});


test.each(["synchronous", "rejected promise"] as const)("terminal reconciliation tolerates %s cleanup after authority retirement", async (failure) => {
  const { operations, controls, button } = render();
  operations.observeInitial.mockResolvedValueOnce(prepared());
  controls.start("retired-turn");
  await vi.waitFor(() => expect(controls.root.hidden).toBe(false));
  const forgotten = vi.fn();
  Object.defineProperty(operations, "forgetTurn", { value: (options: unknown) => {
    forgotten(options);
    const error = new Error("Function-tool conversation control is unavailable");
    if (failure === "synchronous") throw error;
    return Promise.reject(error);
  } });
  const terminal = { ...completedSessionTurn(["Done"], completedSubmission()), turnId: "retired-turn" };
  controls.reconcile(sessionWithTurn(emptySession(), terminal));
  await new Promise(resolve => setTimeout(resolve, 0));
  expect(controls.owns("retired-turn")).toBe(false);
  expect(controls.root.hidden).toBe(true);
  expect(forgotten).toHaveBeenCalledExactlyOnceWith({ sessionId: "session", turnId: "retired-turn" });
  operations.observeInitial.mockResolvedValueOnce(prepared(toolReview("next-review")));
  controls.start("next-turn");
  await vi.waitFor(() => expect(button("Approve").hidden).toBe(false));
  expect(controls.owns("next-turn")).toBe(true);
  expect(operations.decideInitial).not.toHaveBeenCalled();
});


test("three background Runs release holding reads and pace current approval snapshots", async () => {
  vi.useFakeTimers();
  const flush = async () => { for (let i = 0; i < 12; i++) await Promise.resolve(); };
  try {
    const views = Array.from({ length: 3 }, () => render());
    for (const { operations, controls } of views) {
      operations.observeInitial.mockResolvedValueOnce(running()).mockImplementation(options =>
        options.waitMilliseconds === 0 ? Promise.resolve(running()) : untilAborted(options.signal));
      operations.observeOperation.mockImplementation(options => options.waitMilliseconds === 0
        ? Promise.resolve({ state: "idle", revision: 1, review: null }) : untilAborted(options.signal));
      controls.start("turn");
    }
    await flush();
    const held = views.map(({ operations }) => operations.observeOperation.mock.calls.at(-1)![0].signal!);
    expect(held).toHaveLength(3);
    expect(held.every(signal => !signal.aborted)).toBe(true);
    views.forEach(({ controls }) => controls.setActive(false));
    expect(held.every(signal => signal.aborted)).toBe(true);
    await flush();
    for (const { operations, controls } of views) {
      expect(operations.observeInitial).toHaveBeenCalledTimes(1);
      expect(operations.observeOperation).toHaveBeenCalledTimes(2);
      expect(operations.observeOperation.mock.calls.at(-1)![0].waitMilliseconds).toBe(0);
      expect(controls.root.textContent).not.toContain("status could not be confirmed");
    }
    await vi.advanceTimersByTimeAsync(4_999);
    views.forEach(({ operations }) => expect(operations.observeOperation).toHaveBeenCalledTimes(2));
    await vi.advanceTimersByTimeAsync(1);
    views.forEach(({ operations }) => expect(operations.observeOperation).toHaveBeenCalledTimes(3));
    views[0]!.controls.setActive(true);
    await flush();
    expect(views[0]!.operations.observeOperation.mock.calls.at(-1)![0].waitMilliseconds).toBe(20_000);
    views.forEach(({ operations }) => expect(operations.observeInitial).toHaveBeenCalledTimes(1));
    views.forEach(({ operations }) => expect(operations.decideOperation).not.toHaveBeenCalled());
  } finally { vi.useRealTimers(); }
});

test.each(["initial", "operation"])("returning during a pending %s read refreshes the review before enabling approval", async stage => {
  const { operations, controls, button } = render();
  if (stage === "initial") {
    operations.observeInitial.mockImplementation(({ afterRevision, signal }) =>
      afterRevision ? untilAborted(signal) : Promise.resolve(prepared()));
  } else {
    operations.observeInitial.mockResolvedValueOnce(running());
    operations.observeOperation.mockImplementation(({ afterRevision, signal }) => afterRevision
      ? untilAborted(signal)
      : Promise.resolve({ state: "pending", revision: 1, review: toolReview("waiting") }));
  }
  const read = stage === "initial" ? operations.observeInitial : operations.observeOperation;
  const decide = stage === "initial" ? operations.decideInitial : operations.decideOperation;
  controls.start("turn");
  await vi.waitFor(() => expect(read).toHaveBeenCalledTimes(2));
  controls.setActive(false);
  controls.setActive(true);
  expect(button("Approve").disabled).toBe(true);
  await vi.waitFor(() => expect(button("Approve").disabled).toBe(false));
  expect(read.mock.calls.map(([request]) => request.afterRevision)).toEqual([0, 1, 0, 1]);
  expect(decide).not.toHaveBeenCalled();
  button("Approve").click();
  expect(decide).toHaveBeenCalledTimes(1);
});

test("switching away only cancels observations, never a submitted tool decision", async () => {
  const { operations, controls, button } = render();
  const decision = deferred<FunctionToolDecisionState>();
  operations.observeInitial.mockResolvedValueOnce(running());
  operations.observeOperation.mockResolvedValueOnce({ state: "pending", revision: 1, review: toolReview("decision") });
  operations.decideOperation.mockReturnValueOnce(decision.promise);
  controls.start("turn");
  await vi.waitFor(() => expect(button("Allow once").hidden).toBe(false));
  button("Allow once").click();
  controls.setActive(false);
  expect(operations.decideOperation.mock.calls[0]![0].signal!.aborted).toBe(false);
  decision.resolve("outcome_unknown");
  await vi.waitFor(() => expect(controls.root.textContent).toContain("will not be sent again"));
  controls.setActive(true);
  expect(operations.decideOperation).toHaveBeenCalledTimes(1);
});
