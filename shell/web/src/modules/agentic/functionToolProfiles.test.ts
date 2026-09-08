import { afterEach, expect, test, vi } from "vitest";
import type { FunctionToolGrantReview } from "../../contracts/functionToolGrants";
import {
  CONVERSATION_TOOL_PROFILE,
  functionToolOperations,
} from "../../../test-support/functionToolConversation";
import { ACTIVE_GRANT_REVIEW } from "../../../test-support/functionToolGrants";
import { FunctionToolProfileControls } from "./functionToolProfiles";
import { buildWorkspace } from "./view";

const mounted: FunctionToolProfileControls[] = [];
afterEach(() => {
  mounted.splice(0).forEach((item) => item.dispose());
  document.body.replaceChildren();
  vi.useRealTimers();
});

test("background permission refresh preserves collapsed details while explicit refresh reveals an error", async () => {
  vi.useFakeTimers();
  const operations = functionToolOperations();
  const elements = buildWorkspace("quiet-permissions");
  const controls = new FunctionToolProfileControls(
    operations,
    elements,
    vi.fn(),
  );
  mounted.push(controls);
  await controls.select(CONVERSATION_TOOL_PROFILE);
  elements.runDetails.open = false;
  operations.inspectFunctionToolGrants.mockRejectedValue(
    new Error("catalog expired"),
  );
  await vi.advanceTimersByTimeAsync(60_000);
  expect(operations.inspectFunctionToolGrants).toHaveBeenCalledTimes(2);
  expect(controls.ready).toBe(false);
  expect(elements.runDetails.open).toBe(false);
  expect(elements.runDetailsSummary.textContent).toBe(
    "Tool permissions unavailable",
  );
  await controls.refresh();
  expect(elements.runDetails.open).toBe(true);
});

test("coalesces rapid limit changes and waits for the previous read to settle", async () => {
  const operations = functionToolOperations();
  let resolve!: (review: FunctionToolGrantReview) => void;
  operations.inspectFunctionToolGrants.mockReturnValueOnce(
    new Promise((done) => {
      resolve = done;
    }),
  );
  operations.inspectFunctionToolGrants.mockResolvedValue({
    ...ACTIVE_GRANT_REVIEW,
    computerAllowance: 8,
    delegationLifetimeSeconds: 600,
  });
  const elements = buildWorkspace("limits");
  document.body.append(elements.root);
  const controls = new FunctionToolProfileControls(
    operations,
    elements,
    vi.fn(),
  );
  mounted.push(controls);
  const selecting = controls.select(CONVERSATION_TOOL_PROFILE);
  const inputs = controls.root.querySelectorAll("input");
  inputs[0]!.value = "8";
  inputs[0]!.dispatchEvent(new Event("change"));
  inputs[1]!.value = "600";
  inputs[1]!.dispatchEvent(new Event("change"));
  expect(operations.inspectFunctionToolGrants).toHaveBeenCalledTimes(1);
  expect(
    operations.inspectFunctionToolGrants.mock.calls[0]![0].signal?.aborted,
  ).toBe(false);
  expect(controls.ready).toBe(false);
  resolve(ACTIVE_GRANT_REVIEW);
  await selecting;
  expect(operations.inspectFunctionToolGrants).toHaveBeenCalledTimes(2);
  expect(operations.inspectFunctionToolGrants).toHaveBeenLastCalledWith(
    expect.objectContaining({
      computerAllowance: 8,
      delegationLifetimeSeconds: 600,
    }),
  );
  expect(controls.ready).toBe(true);
});
