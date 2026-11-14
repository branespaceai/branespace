import { afterEach, expect, test, vi } from "vitest";
import { FunctionToolCatalogReadinessError, FunctionToolProfileToolsChangedError, type FunctionToolGrantReview } from "../../../contracts/functionTools/functionToolGrants";
import type { RunRequestControls } from "../../../contracts/agents/runRequestControls";
import {
  CONVERSATION_TOOL_PROFILE,
  functionToolOperations,
} from "../../../../test-support/functionToolConversation";
import { ACTIVE_GRANT_REVIEW, GRANT_REVIEW } from "../../../../test-support/functionToolGrants";
import { FunctionToolProfileControls } from "./functionToolProfiles";
import { buildWorkspace } from "../workspace/view";

function visibleActions(controls: FunctionToolProfileControls): readonly string[] {
  return [...controls.root.querySelectorAll("button")].filter((button) => !button.hidden).map((button) => button.textContent!);
}

function createProfileControls(...args: ConstructorParameters<typeof FunctionToolProfileControls>): FunctionToolProfileControls {
  const [operations, elements, changed, options] = args;
  return new FunctionToolProfileControls(operations, elements, changed, {
    getRunControls: () => ({ computerAllowance: 16, delegationLifetimeSeconds: 1800, responseOperators: null }),
    ...options,
  });
}

const mounted: FunctionToolProfileControls[] = [];
afterEach(() => {
  mounted.splice(0).forEach((item) => item.dispose());
  document.body.replaceChildren();
  vi.useRealTimers();
  vi.restoreAllMocks();
});

test("known tool change reveals exact tools edit without refresh or losing unrelated uncertainty", async () => {
  const operations = functionToolOperations();
  operations.inspectFunctionToolGrants.mockRejectedValueOnce(new FunctionToolProfileToolsChangedError());
  const elements = buildWorkspace("changed-tools");
  const open = vi.fn(async () => "cancelled" as const);
  const controls = createProfileControls(operations, elements, vi.fn(), { onOpenProfileDetails: open });
  mounted.push(controls);
  await controls.select(CONVERSATION_TOOL_PROFILE);
  expect(elements.runDetailsSummary.textContent).toBe("Profile needs review");
  expect(elements.runDetails.hidden).toBe(false);
  expect(controls.root.textContent).toContain("Tools or their model provider changed. Review and save this profile’s tools before continuing.");
  expect(controls.canPrepareForRun).toBe(false);
  expect(visibleActions(controls)).toEqual(["Review profile tools"]);
  operations.inspectFunctionToolGrants.mockRejectedValueOnce(new FunctionToolCatalogReadinessError("expired"));
  await controls.refresh(false);
  expect(elements.runDetailsSummary.textContent).toBe("Profile needs review");
  expect(controls.canPrepareForRun).toBe(false);
  expect(visibleActions(controls)).toEqual(["Review profile tools"]);
  (controls.root.querySelector(".agentic-function-profile__review") as HTMLButtonElement).click();
  await Promise.resolve();
  expect(open).toHaveBeenCalledExactlyOnceWith({ presetId: CONVERSATION_TOOL_PROFILE.presetId,
    expectedRevision: CONVERSATION_TOOL_PROFILE.revision, computerAllowance: 16,
    delegationLifetimeSeconds: 1800, mode: "tools" });
  await controls.prepareForRun();
  expect(operations.refreshFunctionToolCatalogs).not.toHaveBeenCalled();
  expect(operations.submit).not.toHaveBeenCalled();
  expect(operations.inspectFunctionToolGrants).toHaveBeenCalledTimes(2);

  operations.inspectFunctionToolGrants.mockResolvedValue(ACTIVE_GRANT_REVIEW);
  await controls.select({ ...CONVERSATION_TOOL_PROFILE, revision: "rev_" + "b".repeat(32) });
  operations.refreshFunctionToolCatalogs.mockRejectedValueOnce(new FunctionToolCatalogReadinessError("outcome_unknown"));
  await controls.refreshTools();
  controls.profileToolsChanged();
  expect(controls.root.textContent).toContain("earlier tool refresh result is still unknown");
  expect(visibleActions(controls)).toEqual(["Review profile tools", "Check saved state"]);
});

test("idle expiry makes no requests or warning changes while explicit refresh can reveal an error", async () => {
  vi.useFakeTimers();
  const operations = functionToolOperations();
  const elements = buildWorkspace("quiet-permissions");
  const controls = createProfileControls(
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
  await vi.advanceTimersByTimeAsync(600_000);
  expect(operations.inspectFunctionToolGrants).toHaveBeenCalledTimes(1);
  expect(controls.ready).toBe(false);
  expect(controls.canPrepareForRun).toBe(true);
  expect(elements.runDetails.open).toBe(false);
  expect(elements.runDetails.hidden).toBe(true);
  expect(controls.requiresAttention).toBe(false);
  await controls.refresh();
  expect(elements.runDetails.open).toBe(true);
  expect(elements.runDetailsSummary.textContent).toBe("Tool access needs attention");
  expect(elements.runDetails.classList.contains("agentic-run-details--tool-ready")).toBe(false);
  expect(operations.refreshFunctionToolCatalogs).not.toHaveBeenCalled();
});

test.each([1, 5])("a slow review with %s seconds remaining expires quietly and Send relies on Core admission", async (remaining) => {
  vi.useFakeTimers();
  let clock = 0;
  vi.spyOn(performance, "now").mockImplementation(() => clock);
  const operations = functionToolOperations();
  let finish!: (review: FunctionToolGrantReview) => void;
  operations.inspectFunctionToolGrants.mockReturnValueOnce(new Promise((resolve) => { finish = resolve; }));
  const elements = buildWorkspace("short-review");
  const controls = createProfileControls(operations, elements, vi.fn());
  mounted.push(controls);
  const selecting = controls.select(CONVERSATION_TOOL_PROFILE);
  clock = (60 - remaining) * 1000;
  await vi.advanceTimersByTimeAsync(clock);
  finish(ACTIVE_GRANT_REVIEW);
  await selecting;
  expect(controls.ready).toBe(true);
  expect(elements.runDetails.hidden).toBe(true);
  expect(controls.requiresAttention).toBe(false);
  expect(elements.runDetails.open).toBe(false);
  expect(elements.runDetails.hidden).toBe(true);
  clock += 600_000;
  await vi.advanceTimersByTimeAsync(600_000);
  expect(operations.inspectFunctionToolGrants).toHaveBeenCalledOnce();
  expect(operations.refreshFunctionToolCatalogs).not.toHaveBeenCalled();
  expect(controls.ready).toBe(false);
  expect(controls.canPrepareForRun).toBe(true);
  expect(elements.runDetails.hidden).toBe(true);
  expect(controls.requiresAttention).toBe(false);
  expect(elements.runDetails.open).toBe(false);
  await expect(controls.prepareForRun()).resolves.toMatchObject({ presetId: CONVERSATION_TOOL_PROFILE.presetId });
  expect(operations.refreshFunctionToolCatalogs).toHaveBeenCalledOnce();
  expect(operations.inspectFunctionToolGrants).toHaveBeenCalledOnce();
  expect(controls.ready).toBe(false);
});

test("successful explicit review removes the previous warning and all permission controls", async () => {
  const operations = functionToolOperations();
  const elements = buildWorkspace("quiet-success");
  const controls = createProfileControls(operations, elements, vi.fn(), { onOpenProfileDetails: vi.fn() });
  mounted.push(controls);
  await controls.select(CONVERSATION_TOOL_PROFILE);
  operations.inspectFunctionToolGrants.mockRejectedValueOnce(new Error("Fixture read unavailable"));
  await controls.refreshTools();
  expect(elements.runDetails.open).toBe(true);
  expect(elements.runDetailsSummary.textContent).toBe("Tool access needs attention");
  await controls.refreshTools();
  expect(elements.runDetails.open).toBe(false);
  expect(elements.runDetails.hidden).toBe(true);
  expect(controls.requiresAttention).toBe(false);
  expect(controls.root.querySelector("[role=status]")!.textContent).toBe("");
  expect(controls.root.textContent).not.toContain("could not be checked");
  expect(visibleActions(controls)).toEqual([]);
  expect(elements.runDetails.hidden).toBe(true);
});

test("explicit failure and unavailable settings expose only their relevant recovery actions", async () => {
  const operations = functionToolOperations();
  operations.inspectFunctionToolGrants.mockRejectedValueOnce(new Error("unavailable"));
  const elements = buildWorkspace("permission-recovery");
  document.body.append(elements.root);
  let defaults: RunRequestControls | undefined = { computerAllowance: 8, delegationLifetimeSeconds: 600, responseOperators: null };
  const openDetails = vi.fn().mockResolvedValue("cancelled"), openSettings = vi.fn();
  const controls = createProfileControls(operations, elements, vi.fn(), {
    getRunControls: () => defaults, onOpenProfileDetails: openDetails, onOpenRunControls: openSettings,
  });
  mounted.push(controls);
  await controls.select(CONVERSATION_TOOL_PROFILE);
  expect(controls.ready).toBe(false);
  expect(elements.runDetails.hidden).toBe(true);
  expect(controls.requiresAttention).toBe(false);
  expect(visibleActions(controls)).toEqual([]);
  operations.inspectFunctionToolGrants.mockRejectedValueOnce(new Error("unavailable"));
  await controls.refreshTools();
  expect(elements.runDetails.hidden).toBe(false);
  expect(elements.runDetails.open).toBe(true);
  expect(controls.requiresAttention).toBe(true);
  expect(visibleActions(controls)).toEqual(["Review permissions", "Try again"]);
  const buttons = [...controls.root.querySelectorAll("button")];
  buttons.find((button) => button.textContent === "Review permissions")!.click();
  expect(openDetails).toHaveBeenCalledExactlyOnceWith({ presetId: CONVERSATION_TOOL_PROFILE.presetId,
    expectedRevision: CONVERSATION_TOOL_PROFILE.revision, computerAllowance: 8, delegationLifetimeSeconds: 600 });
  defaults = undefined;
  await controls.runControlsChanged();
  expect(visibleActions(controls)).toEqual(["Run controls"]);
  expect(elements.runDetailsSummary.textContent).toBe("Run controls unavailable");
  buttons.find((button) => button.textContent === "Run controls")!.click();
  expect(openSettings).toHaveBeenCalledOnce();
  defaults = { computerAllowance: 8, delegationLifetimeSeconds: 600, responseOperators: null };
  operations.inspectFunctionToolGrants.mockResolvedValue({ ...ACTIVE_GRANT_REVIEW,
    computerAllowance: 8, delegationLifetimeSeconds: 600 });
  await controls.runControlsChanged();
  expect(controls.ready).toBe(true);
  expect(elements.runDetails.hidden).toBe(true);
  await controls.select(undefined);
  expect(elements.authorityHeading.parentElement!.hidden).toBe(false);
  expect(elements.authorityGuidance.hidden).toBe(false);
});

test.each(["unavailable", "stale active"])("passive %s permissions stay neutral and Send leaves grant checks to Core admission", async (state) => {
  const operations = functionToolOperations();
  if (state === "unavailable") operations.inspectFunctionToolGrants.mockRejectedValueOnce(new Error("Fixture stale catalog"));
  else operations.inspectFunctionToolGrants.mockResolvedValueOnce({ ...ACTIVE_GRANT_REVIEW, expiresInSeconds: 0 });
  const elements = buildWorkspace("deferred-permissions");
  const controls = createProfileControls(operations, elements, vi.fn());
  mounted.push(controls);
  await controls.select(CONVERSATION_TOOL_PROFILE);
  expect(controls.ready).toBe(false);
  expect(controls.canPrepareForRun).toBe(true);
  expect(elements.runDetails.hidden).toBe(true);
  expect(controls.requiresAttention).toBe(false);
  expect(elements.runDetails.open).toBe(false);
  expect(elements.runDetails.hidden).toBe(true);
  expect(visibleActions(controls)).toEqual([]);
  expect(controls.root.textContent).not.toContain("No permission action needed");
  expect(operations.refreshFunctionToolCatalogs).not.toHaveBeenCalled();
  await expect(controls.prepareForRun()).resolves.toMatchObject({ presetId: CONVERSATION_TOOL_PROFILE.presetId });
  expect(operations.refreshFunctionToolCatalogs).toHaveBeenCalledOnce();
  expect(operations.inspectFunctionToolGrants).toHaveBeenCalledOnce();
  expect(controls.ready).toBe(false);
});

test("a passive failure preserves required read inputs and edits update the deferred state locally", async () => {
  const operations = functionToolOperations();
  operations.inspectFunctionToolGrants.mockResolvedValue({ ...ACTIVE_GRANT_REVIEW,
    requirements: ACTIVE_GRANT_REVIEW.requirements.map((item) => item.toolBindingId === null ? item : { ...item, operationApprovalClass: "run_delegated" }) });
  const elements = buildWorkspace("deferred-inputs");
  const controls = createProfileControls(operations, elements, vi.fn());
  mounted.push(controls);
  await controls.select(CONVERSATION_TOOL_PROFILE);
  const input = controls.root.querySelector("textarea")!;
  operations.inspectFunctionToolGrants.mockRejectedValueOnce(new Error("Fixture expired catalog"));
  await controls.refresh(false);
  expect(elements.runDetailsSummary.textContent).toBe("Tool inputs needed");
  expect(elements.runDetails.open).toBe(true);
  expect(controls.root.querySelector("textarea")).toBe(input);
  input.value = '[{"document_id":"selected"}]';
  input.dispatchEvent(new Event("input", { bubbles: true }));
  expect(elements.runDetailsSummary.textContent).toBe("Tool inputs");
  expect(elements.runDetails.hidden).toBe(false);
  expect(controls.requiresAttention).toBe(true);
  expect(visibleActions(controls)).toEqual([]);
  expect(controls.ready).toBe(false);
  expect(controls.canPrepareForRun).toBe(true);
  expect(operations.inspectFunctionToolGrants).toHaveBeenCalledTimes(2);
  expect(operations.refreshFunctionToolCatalogs).not.toHaveBeenCalled();
});

test.each(["profile", "same defaults"])("fresh missing grants remain actionable during a passive %s recheck and its failure", async (change) => {
  const operations = functionToolOperations();
  operations.inspectFunctionToolGrants.mockResolvedValueOnce(GRANT_REVIEW);
  const elements = buildWorkspace("known-missing");
  const controls = createProfileControls(operations, elements, vi.fn(), { onOpenProfileDetails: vi.fn() });
  mounted.push(controls);
  await controls.select(CONVERSATION_TOOL_PROFILE);
  let fail!: (error: Error) => void;
  operations.inspectFunctionToolGrants.mockReturnValueOnce(new Promise((_, reject) => { fail = reject; }));
  const refreshing = change === "profile" ? controls.select(CONVERSATION_TOOL_PROFILE) : controls.runControlsChanged();
  expect(controls.canPrepareForRun).toBe(false);
  expect(controls.requiresAttention).toBe(true);
  expect(elements.runDetails.hidden).toBe(false);
  expect(visibleActions(controls)).toEqual(["Review permissions"]);
  fail(new Error("Fixture unavailable"));
  await refreshing;
  expect(elements.runDetailsSummary.textContent).toBe("Tool permissions need review");
  expect(controls.root.textContent).toContain("4 permissions need review");
  expect(controls.canPrepareForRun).toBe(false);
  expect(elements.runDetails.open).toBe(true);
  expect(elements.runDetails.hidden).toBe(false);
  expect(controls.requiresAttention).toBe(true);
});

test.each(["unavailable", "outcome_unknown", "authorization_required", "oauth_recovery_required"] as const)("an explicit %s failure survives failed and expired checks", async (state) => {
  const operations = functionToolOperations();
  const elements = buildWorkspace("explicit-failure");
  const controls = createProfileControls(operations, elements, vi.fn(), {
    onOpenProfileDetails: vi.fn(), onOpenRunControls: vi.fn(),
  });
  mounted.push(controls);
  await controls.select(CONVERSATION_TOOL_PROFILE);
  const error = new FunctionToolCatalogReadinessError(state);
  operations.refreshFunctionToolCatalogs.mockRejectedValueOnce(error);
  await expect(controls.prepareForRun()).resolves.toBeUndefined();
  const expectedActions = ["Review permissions", state === "outcome_unknown" ? "Check saved state" : "Try again"];
  expect(controls.root.querySelector("[role=status]")!.textContent).toBe(error.message);
  expect(visibleActions(controls)).toEqual(expectedActions);
  operations.inspectFunctionToolGrants.mockRejectedValueOnce(new Error("Fixture read unavailable"));
  await controls.refresh(false);
  expect(controls.root.querySelector("[role=status]")!.textContent).toBe(error.message);
  for (const revealDetails of [false, true]) {
    operations.inspectFunctionToolGrants.mockRejectedValueOnce(new FunctionToolCatalogReadinessError("expired"));
    await controls.refresh(revealDetails);
    expect(controls.root.querySelector("[role=status]")!.textContent).toBe(error.message);
    expect(visibleActions(controls)).toEqual(expectedActions);
  }
  let finish!: (review: FunctionToolGrantReview) => void;
  operations.inspectFunctionToolGrants.mockReturnValueOnce(new Promise((resolve) => { finish = resolve; }));
  const refreshing = controls.refresh(false);
  expect(controls.requiresAttention).toBe(true);
  expect(elements.runDetails.hidden).toBe(false);
  expect(controls.root.querySelector("[role=status]")!.textContent).toBe(error.message);
  finish({ ...ACTIVE_GRANT_REVIEW, expiresInSeconds: 0 });
  await refreshing;
  expect(controls.requiresAttention).toBe(true);
  expect(controls.root.querySelector("[role=status]")!.textContent).toBe(error.message);
  expect(visibleActions(controls)).toEqual(expectedActions);
  expect(operations.refreshFunctionToolCatalogs).toHaveBeenCalledOnce();
  await expect(controls.prepareForRun()).resolves.toMatchObject({ presetId: CONVERSATION_TOOL_PROFILE.presetId });
  expect(controls.requiresAttention).toBe(false);
  expect(elements.runDetails.hidden).toBe(true);
  expect(visibleActions(controls)).toEqual([]);
  expect(operations.refreshFunctionToolCatalogs).toHaveBeenCalledTimes(2);
});

test.each([
  { unknown: false, missing: false }, { unknown: false, missing: true },
  { unknown: true, missing: false }, { unknown: true, missing: true },
])("closing permission review reconciles known failure but preserves unknown=$unknown with missing=$missing", async ({ unknown, missing }) => {
  const operations = functionToolOperations();
  const elements = buildWorkspace("review-failure-recovery");
  let close!: (outcome: "closed" | "cancelled") => void;
  const controls = createProfileControls(operations, elements, vi.fn(), {
    onOpenProfileDetails: () => new Promise((resolve) => { close = resolve; }),
  });
  mounted.push(controls);
  await controls.select(CONVERSATION_TOOL_PROFILE);
  vi.spyOn(performance, "now").mockReturnValue(performance.now() + 60_000);
  if (unknown) operations.refreshFunctionToolCatalogs.mockRejectedValueOnce(new FunctionToolCatalogReadinessError("outcome_unknown"));
  else operations.refreshFunctionToolCatalogs.mockRejectedValueOnce(new FunctionToolCatalogReadinessError("unavailable"));
  await expect(controls.prepareForRun()).resolves.toBeUndefined();
  const failureMessage = controls.root.querySelector("[role=status]")!.textContent;
  expect(elements.runDetailsSummary.textContent).toBe("Tool access needs attention");
  const reads = operations.inspectFunctionToolGrants.mock.calls.length;
  const checks = operations.refreshFunctionToolCatalogs.mock.calls.length;
  operations.inspectFunctionToolGrants.mockResolvedValueOnce(missing ? GRANT_REVIEW : ACTIVE_GRANT_REVIEW);
  [...controls.root.querySelectorAll("button")].find((button) => button.textContent === "Review permissions")!.click();
  close("closed");
  await vi.waitFor(() => expect(operations.inspectFunctionToolGrants).toHaveBeenCalledTimes(reads + 1));
  expect(operations.refreshFunctionToolCatalogs).toHaveBeenCalledTimes(checks);
  expect(controls.requiresAttention).toBe(unknown || missing);
  expect(elements.runDetails.hidden).toBe(!unknown && !missing);
  if (unknown) {
    expect(controls.root.querySelector("[role=status]")!.textContent).toBe(failureMessage);
    expect(visibleActions(controls)).toEqual(["Review permissions", "Check saved state"]);
  } else {
    expect(controls.root.querySelector("[role=status]")!.textContent).not.toBe(failureMessage);
    expect(visibleActions(controls)).toEqual(missing ? ["Review permissions"] : []);
    expect(controls.canPrepareForRun).toBe(!missing);
  }
});

test("an unavailable profile stays visible with only its direct review action", async () => {
  const operations = functionToolOperations();
  const elements = buildWorkspace("unavailable-profile");
  const controls = createProfileControls(operations, elements, vi.fn(), {
    onOpenProfileDetails: vi.fn(), onOpenRunControls: vi.fn(),
  });
  mounted.push(controls);
  await controls.select({ ...CONVERSATION_TOOL_PROFILE, availability: "unavailable", availabilityReason: "The saved model is unavailable." });
  expect(controls.requiresAttention).toBe(true);
  expect(elements.runDetails.hidden).toBe(false);
  expect(elements.runDetailsSummary.textContent).toBe("Profile unavailable");
  expect(visibleActions(controls)).toEqual(["Review permissions"]);
  expect(operations.inspectFunctionToolGrants).not.toHaveBeenCalled();
  expect(operations.refreshFunctionToolCatalogs).not.toHaveBeenCalled();
});

test("Send discovering required read arguments exposes only their editor and leaves the message unprepared", async () => {
  const operations = functionToolOperations();
  operations.inspectFunctionToolGrants.mockRejectedValueOnce(new Error("Fixture passive read unavailable"));
  const elements = buildWorkspace("preflight-inputs");
  const controls = createProfileControls(operations, elements, vi.fn(), {
    onOpenProfileDetails: vi.fn(), onOpenRunControls: vi.fn(),
  });
  mounted.push(controls);
  await controls.select({ ...CONVERSATION_TOOL_PROFILE, functionToolBindings: CONVERSATION_TOOL_PROFILE.functionToolBindings.map((tool) => ({ ...tool, sourceClass: "typed_capability", effectClass: "read_only" })) });
  expect(controls.canPrepareForRun).toBe(true);
  expect(elements.runDetails.hidden).toBe(true);
  operations.inspectFunctionToolGrants.mockResolvedValue({ ...ACTIVE_GRANT_REVIEW,
    requirements: ACTIVE_GRANT_REVIEW.requirements.map((item) => item.toolBindingId === null ? item
      : { ...item, operationApprovalClass: "run_delegated" as const }) });
  await expect(controls.prepareForRun()).resolves.toBeUndefined();
  expect(controls.canPrepareForRun).toBe(false);
  expect(controls.requiresAttention).toBe(true);
  expect(elements.runDetails.hidden).toBe(false);
  expect(elements.runDetailsSummary.textContent).toBe("Tool inputs needed");
  expect(visibleActions(controls)).toEqual([]);
  const input = controls.root.querySelector("textarea")!;
  input.value = '[{"document_id":"selected"}]';
  input.dispatchEvent(new Event("input", { bubbles: true }));
  expect(elements.runDetailsSummary.textContent).toBe("Tool inputs");
  expect(elements.runDetails.hidden).toBe(false);
  await expect(controls.prepareForRun()).resolves.toMatchObject({ readRequests: [{ arguments: [{ document_id: "selected" }] }] });
  expect(controls.root.querySelector("textarea")).toBe(input);
  expect(elements.runDetails.hidden).toBe(false);
  expect(visibleActions(controls)).toEqual([]);
});

test("closing profile details refreshes only the originating unchanged view once without catalog discovery", async () => {
  const operations = functionToolOperations();
  operations.inspectFunctionToolGrants.mockResolvedValueOnce(GRANT_REVIEW);
  let close!: (outcome: "closed" | "cancelled") => void;
  const open = vi.fn(() => new Promise<"closed" | "cancelled">((resolve) => { close = resolve; }));
  const elements = buildWorkspace("details-owner");
  const controls = createProfileControls(operations, elements, vi.fn(), { onOpenProfileDetails: open });
  const otherChanged = vi.fn();
  const other = createProfileControls(operations, buildWorkspace("other-view"), otherChanged);
  mounted.push(controls, other);
  await controls.select(CONVERSATION_TOOL_PROFILE);
  await other.select(CONVERSATION_TOOL_PROFILE);
  const otherUpdates = otherChanged.mock.calls.length;
  [...controls.root.querySelectorAll("button")].find((button) => button.textContent === "Review permissions")!.click();
  expect(operations.inspectFunctionToolGrants).toHaveBeenCalledTimes(2);
  close("closed");
  await vi.waitFor(() => expect(operations.inspectFunctionToolGrants).toHaveBeenCalledTimes(3));
  expect(otherChanged).toHaveBeenCalledTimes(otherUpdates);
  expect(operations.refreshFunctionToolCatalogs).not.toHaveBeenCalled();
  close("closed");
  await Promise.resolve();
  expect(operations.inspectFunctionToolGrants).toHaveBeenCalledTimes(3);
});

test("a pending permission read settling inside profile details does not suppress the close refresh", async () => {
  const operations = functionToolOperations();
  operations.inspectFunctionToolGrants.mockResolvedValueOnce(GRANT_REVIEW);
  let finish!: (review: FunctionToolGrantReview) => void;
  let close!: (outcome: "closed" | "cancelled") => void;
  const controls = createProfileControls(operations, buildWorkspace("pending-read-details"), vi.fn(), {
    onOpenProfileDetails: () => new Promise((resolve) => { close = resolve; }),
  });
  mounted.push(controls);
  await controls.select(CONVERSATION_TOOL_PROFILE);
  operations.inspectFunctionToolGrants.mockReturnValueOnce(new Promise((resolve) => { finish = resolve; }));
  const selecting = controls.refresh(false);
  expect(visibleActions(controls)).toEqual(["Review permissions"]);
  [...controls.root.querySelectorAll("button")].find((button) => button.textContent === "Review permissions")!.click();
  const delegatedReview = { ...ACTIVE_GRANT_REVIEW,
    requirements: ACTIVE_GRANT_REVIEW.requirements.map((item) => item.toolBindingId === null ? item
      : { ...item, operationApprovalClass: "run_delegated" as const }) };
  operations.inspectFunctionToolGrants.mockResolvedValue(delegatedReview);
  finish(delegatedReview);
  await selecting;
  expect(controls.selection).toBeUndefined();
  expect(controls.root.querySelector("textarea")).not.toBeNull();
  close("closed");
  await vi.waitFor(() => expect(operations.inspectFunctionToolGrants).toHaveBeenCalledTimes(3));
  expect(operations.refreshFunctionToolCatalogs).not.toHaveBeenCalled();
});

test.each(["cancelled", "rejected", "profile", "defaults", "disposed"])("%s profile details do not refresh a stale or cancelled view", async (state) => {
  const operations = functionToolOperations();
  operations.inspectFunctionToolGrants.mockResolvedValueOnce(GRANT_REVIEW);
  let close!: (outcome: "closed" | "cancelled") => void, reject!: (reason: Error) => void;
  let defaults: RunRequestControls = { computerAllowance: 16, delegationLifetimeSeconds: 1800, responseOperators: null };
  const open = vi.fn(() => new Promise<"closed" | "cancelled">((resolve, fail) => { close = resolve; reject = fail; }));
  const controls = createProfileControls(operations, buildWorkspace("stale-details"), vi.fn(), {
    getRunControls: () => defaults, onOpenProfileDetails: open,
  });
  mounted.push(controls);
  await controls.select(CONVERSATION_TOOL_PROFILE);
  [...controls.root.querySelectorAll("button")].find((button) => button.textContent === "Review permissions")!.click();
  if (state === "profile") await controls.select(undefined);
  if (state === "defaults") {
    defaults = { ...defaults, responseOperators: ["fixture.changed"] };
    await controls.runControlsChanged();
  }
  if (state === "disposed") controls.dispose();
  const reads = operations.inspectFunctionToolGrants.mock.calls.length;
  if (state === "rejected") reject(new Error("Fixture unavailable dialog"));
  else close(state === "cancelled" ? "cancelled" : "closed");
  await Promise.resolve(); await Promise.resolve();
  expect(operations.inspectFunctionToolGrants).toHaveBeenCalledTimes(reads);
  expect(operations.refreshFunctionToolCatalogs).not.toHaveBeenCalled();
});

test("a superseded dialog completion does not refresh before the current dialog closes", async () => {
  const operations = functionToolOperations();
  operations.inspectFunctionToolGrants.mockResolvedValueOnce(GRANT_REVIEW);
  const closes: ((outcome: "closed" | "cancelled") => void)[] = [];
  const controls = createProfileControls(operations, buildWorkspace("superseded-details"), vi.fn(), {
    onOpenProfileDetails: () => new Promise((resolve) => { closes.push(resolve); }),
  });
  mounted.push(controls);
  await controls.select(CONVERSATION_TOOL_PROFILE);
  const open = [...controls.root.querySelectorAll("button")].find((button) => button.textContent === "Review permissions")!;
  open.click(); open.click();
  closes[0]!("closed");
  await Promise.resolve(); await Promise.resolve();
  expect(operations.inspectFunctionToolGrants).toHaveBeenCalledOnce();
  closes[1]!("closed");
  await vi.waitFor(() => expect(operations.inspectFunctionToolGrants).toHaveBeenCalledTimes(2));
  expect(operations.refreshFunctionToolCatalogs).not.toHaveBeenCalled();
});

test.each(["read", "preflight"])("a newer %s fences an older details completion even with the same selection", async (state) => {
  const operations = functionToolOperations();
  operations.inspectFunctionToolGrants.mockResolvedValueOnce(GRANT_REVIEW);
  let close!: (outcome: "closed" | "cancelled") => void;
  const controls = createProfileControls(operations, buildWorkspace("details-epoch"), vi.fn(), {
    onOpenProfileDetails: () => new Promise((resolve) => { close = resolve; }),
  });
  mounted.push(controls);
  await controls.select(CONVERSATION_TOOL_PROFILE);
  [...controls.root.querySelectorAll("button")].find((button) => button.textContent === "Review permissions")!.click();
  let finish!: () => void;
  let preparing: ReturnType<FunctionToolProfileControls["prepareForRun"]> | undefined;
  if (state === "read") await controls.refresh(false);
  else {
    vi.spyOn(performance, "now").mockReturnValue(performance.now() + 60_000);
    operations.refreshFunctionToolCatalogs.mockReturnValueOnce(new Promise<void>((resolve) => { finish = resolve; }));
    preparing = controls.prepareForRun();
  }
  const reads = operations.inspectFunctionToolGrants.mock.calls.length;
  close("closed");
  await Promise.resolve(); await Promise.resolve();
  expect(operations.inspectFunctionToolGrants).toHaveBeenCalledTimes(reads);
  if (preparing) {
    finish();
    await preparing;
    expect(operations.inspectFunctionToolGrants).toHaveBeenCalledTimes(reads);
  }
});

test("Send refreshes an expired catalog without a duplicate grant review or fabricated readiness", async () => {
  vi.useFakeTimers();
  let clock = 0;
  vi.spyOn(performance, "now").mockImplementation(() => clock);
  const operations = functionToolOperations();
  operations.inspectFunctionToolGrants.mockRejectedValueOnce(new FunctionToolCatalogReadinessError("expired"));
  const elements = buildWorkspace("preflight");
  const controls = createProfileControls(operations, elements, vi.fn());
  mounted.push(controls);
  await controls.select(CONVERSATION_TOOL_PROFILE);
  expect(controls.ready).toBe(false);
  expect(controls.canPrepareForRun).toBe(true);
  let finish!: () => void;
  operations.refreshFunctionToolCatalogs.mockReturnValueOnce(new Promise<void>((resolve) => { finish = resolve; }));
  const preparing = controls.prepareForRun();
  expect(elements.runDetails.hidden).toBe(true);
  expect(controls.requiresAttention).toBe(false);
  expect(controls.canPrepareForRun).toBe(false);
  await expect(controls.prepareForRun()).resolves.toBeUndefined();
  clock = 65_000;
  await vi.advanceTimersByTimeAsync(65_000);
  expect(operations.inspectFunctionToolGrants).toHaveBeenCalledTimes(1);
  finish();
  await expect(preparing).resolves.toMatchObject({ presetId: CONVERSATION_TOOL_PROFILE.presetId, computerAllowance: 16 });
  expect(controls.ready).toBe(false);
  expect(operations.refreshFunctionToolCatalogs).toHaveBeenCalledOnce();
  expect(operations.inspectFunctionToolGrants).toHaveBeenCalledOnce();
  vi.restoreAllMocks();
});

test("Send reuses current active permissions without renewing their original expiry", async () => {
  let clock = 0;
  vi.spyOn(performance, "now").mockImplementation(() => clock);
  const operations = functionToolOperations();
  const controls = createProfileControls(operations, buildWorkspace("reuse-permissions"), vi.fn());
  mounted.push(controls);
  await controls.select(CONVERSATION_TOOL_PROFILE);
  clock = 30_000;
  await expect(controls.prepareForRun()).resolves.toMatchObject({ presetId: CONVERSATION_TOOL_PROFILE.presetId });
  expect(operations.refreshFunctionToolCatalogs).toHaveBeenCalledOnce();
  expect(operations.refreshFunctionToolCatalogs).toHaveBeenLastCalledWith(expect.objectContaining({ reuseRecentReadiness: true }));
  expect(operations.inspectFunctionToolGrants).toHaveBeenCalledOnce();
  expect(controls.ready).toBe(true);
  clock = 60_000;
  expect(controls.ready).toBe(false);
  await expect(controls.prepareForRun()).resolves.toMatchObject({ presetId: CONVERSATION_TOOL_PROFILE.presetId });
  expect(operations.inspectFunctionToolGrants).toHaveBeenCalledOnce();
});

test("expiry during catalog readiness leaves admission to Core without renewing UI readiness", async () => {
  let clock = 0;
  vi.spyOn(performance, "now").mockImplementation(() => clock);
  const operations = functionToolOperations();
  const controls = createProfileControls(operations, buildWorkspace("expiry-during-catalog"), vi.fn());
  mounted.push(controls);
  await controls.select(CONVERSATION_TOOL_PROFILE);
  operations.refreshFunctionToolCatalogs.mockImplementationOnce(async () => { clock = 60_000; });
  operations.inspectFunctionToolGrants.mockResolvedValueOnce(GRANT_REVIEW);
  await expect(controls.prepareForRun()).resolves.toMatchObject({ presetId: CONVERSATION_TOOL_PROFILE.presetId });
  expect(operations.inspectFunctionToolGrants).toHaveBeenCalledOnce();
  expect(controls.ready).toBe(false);
  expect(controls.requiresAttention).toBe(false);
});

test("explicit permission refresh always reads current grants even with a recent active result", async () => {
  const operations = functionToolOperations();
  const controls = createProfileControls(operations, buildWorkspace("force-permission-read"), vi.fn());
  mounted.push(controls);
  await controls.select(CONVERSATION_TOOL_PROFILE);
  operations.inspectFunctionToolGrants.mockResolvedValueOnce(GRANT_REVIEW);
  await controls.refreshTools();
  expect(operations.inspectFunctionToolGrants).toHaveBeenCalledTimes(2);
  expect(operations.refreshFunctionToolCatalogs.mock.lastCall![0].reuseRecentReadiness).toBeUndefined();
  expect(controls.ready).toBe(false);
  expect(controls.requiresAttention).toBe(true);
});

test.each(["profile", "cancel"])("a %s change during Send preflight cannot produce a ready selection", async (change) => {
  const operations = functionToolOperations();
  const controls = createProfileControls(operations, buildWorkspace("cancel-preflight"), vi.fn());
  mounted.push(controls);
  await controls.select(CONVERSATION_TOOL_PROFILE);
  let finish!: () => void;
  operations.refreshFunctionToolCatalogs.mockReturnValueOnce(new Promise<void>((resolve) => { finish = resolve; }));
  const abort = new AbortController();
  const preparing = controls.prepareForRun(abort.signal);
  if (change === "profile") await controls.select(undefined);
  else abort.abort();
  expect(operations.refreshFunctionToolCatalogs.mock.calls[0]![0].signal?.aborted).toBe(true);
  finish();
  await expect(preparing).resolves.toBeUndefined();
  expect(operations.inspectFunctionToolGrants).toHaveBeenCalledTimes(1);
  expect(controls.ready).toBe(false);
});

test("a replacement profile gets one read after cancelling a preflight that ignores abort", async () => {
  const operations = functionToolOperations();
  const elements = buildWorkspace("replacement-preflight");
  const controls = createProfileControls(operations, elements, vi.fn());
  mounted.push(controls);
  await controls.select(CONVERSATION_TOOL_PROFILE);
  let finish!: () => void;
  operations.refreshFunctionToolCatalogs.mockReturnValueOnce(new Promise<void>((resolve) => { finish = resolve; }));
  const preparing = controls.prepareForRun();
  const replacement = { ...CONVERSATION_TOOL_PROFILE, revision: `rev_${"e".repeat(32)}` };
  operations.inspectFunctionToolGrants.mockResolvedValue({ ...ACTIVE_GRANT_REVIEW, presetRevision: replacement.revision });
  await controls.select(replacement);
  await expect(preparing).resolves.toBeUndefined();
  await vi.waitFor(() => expect(controls.ready).toBe(true));
  expect(operations.inspectFunctionToolGrants).toHaveBeenCalledTimes(2);
  expect(operations.inspectFunctionToolGrants).toHaveBeenLastCalledWith(expect.objectContaining({ expectedRevision: replacement.revision }));
  finish();
  await Promise.resolve(); await Promise.resolve();
  expect(controls.selection?.presetRevision).toBe(replacement.revision);
  expect(elements.runDetails.hidden).toBe(true);
  expect(controls.requiresAttention).toBe(false);
  expect(operations.refreshFunctionToolCatalogs).toHaveBeenCalledOnce();
});

test("Send shares the pending profile read instead of queueing a duplicate preparation", async () => {
  const operations = functionToolOperations();
  let oldRead!: (review: FunctionToolGrantReview) => void;
  operations.inspectFunctionToolGrants.mockReturnValueOnce(new Promise((resolve) => { oldRead = resolve; }));
  const elements = buildWorkspace("overlap-preflight");
  const controls = createProfileControls(operations, elements, vi.fn());
  mounted.push(controls);
  const selecting = controls.select(CONVERSATION_TOOL_PROFILE);
  const preparing = controls.prepareForRun();
  expect(controls.canPrepareForRun).toBe(false);
  await expect(controls.prepareForRun()).resolves.toBeUndefined();
  expect(operations.inspectFunctionToolGrants).toHaveBeenCalledOnce();
  expect(operations.refreshFunctionToolCatalogs).not.toHaveBeenCalled();
  oldRead(ACTIVE_GRANT_REVIEW);
  await expect(preparing).resolves.toMatchObject({ presetId: CONVERSATION_TOOL_PROFILE.presetId });
  await selecting;
  expect(controls.ready).toBe(true);
  expect(elements.runDetails.hidden).toBe(true);
  expect(controls.requiresAttention).toBe(false);
  expect(operations.inspectFunctionToolGrants).toHaveBeenCalledOnce();
  expect(operations.refreshFunctionToolCatalogs).toHaveBeenCalledOnce();
});

test.each(["cancel", "profile", "missing"])("%s while Send awaits a profile read cannot submit its selection", async (state) => {
  const operations = functionToolOperations();
  let finish!: (review: FunctionToolGrantReview) => void;
  operations.inspectFunctionToolGrants.mockReturnValueOnce(new Promise((resolve) => { finish = resolve; }));
  const controls = createProfileControls(operations, buildWorkspace("pending-selection"), vi.fn());
  mounted.push(controls);
  const selecting = controls.select(CONVERSATION_TOOL_PROFILE);
  const abort = new AbortController();
  const preparing = controls.prepareForRun(abort.signal);
  if (state === "cancel") abort.abort();
  else if (state === "profile") await controls.select(undefined);
  finish(state === "missing" ? GRANT_REVIEW : ACTIVE_GRANT_REVIEW);
  await selecting;
  await expect(preparing).resolves.toBeUndefined();
  expect(operations.refreshFunctionToolCatalogs).not.toHaveBeenCalled();
  expect(operations.inspectFunctionToolGrants).toHaveBeenCalledOnce();
});

test("Send consumes a queued permission recheck without invalidating its pending selection", async () => {
  const operations = functionToolOperations();
  let finish!: (review: FunctionToolGrantReview) => void;
  operations.inspectFunctionToolGrants.mockReturnValueOnce(new Promise((resolve) => { finish = resolve; }));
  const controls = createProfileControls(operations, buildWorkspace("queued-review-send"), vi.fn());
  mounted.push(controls);
  const selecting = controls.select(CONVERSATION_TOOL_PROFILE);
  const refreshing = controls.refresh(false);
  const preparing = controls.prepareForRun();
  finish(ACTIVE_GRANT_REVIEW);
  await selecting;
  await refreshing;
  await expect(preparing).resolves.toMatchObject({ presetId: CONVERSATION_TOOL_PROFILE.presetId });
  expect(operations.refreshFunctionToolCatalogs).toHaveBeenCalledOnce();
  expect(operations.inspectFunctionToolGrants).toHaveBeenCalledOnce();
});

test("Send for a queued replacement profile cannot adopt the older profile's pending permissions", async () => {
  const operations = functionToolOperations();
  let finish!: (review: FunctionToolGrantReview) => void;
  operations.inspectFunctionToolGrants.mockReturnValueOnce(new Promise((resolve) => { finish = resolve; }));
  const controls = createProfileControls(operations, buildWorkspace("queued-replacement-send"), vi.fn());
  mounted.push(controls);
  const first = controls.select(CONVERSATION_TOOL_PROFILE);
  const replacement = { ...CONVERSATION_TOOL_PROFILE, presetId: `preset_${"f".repeat(32)}` };
  const second = controls.select(replacement);
  operations.inspectFunctionToolGrants.mockResolvedValueOnce({ ...ACTIVE_GRANT_REVIEW, presetId: replacement.presetId });
  const preparing = controls.prepareForRun();
  finish(ACTIVE_GRANT_REVIEW);
  await first;
  await second;
  await expect(preparing).resolves.toMatchObject({ presetId: replacement.presetId });
  expect(operations.inspectFunctionToolGrants).toHaveBeenCalledOnce();
  expect(controls.ready).toBe(false); // The older Profile read did not become a grant observation for the replacement.
  expect(operations.refreshFunctionToolCatalogs).toHaveBeenCalledExactlyOnceWith(expect.objectContaining({ presetId: replacement.presetId }));
});

test("keeps a slow shared permission read pending without the old fifteen-second abort", async () => {
  vi.useFakeTimers();
  const operations = functionToolOperations();
  let finish!: (review: FunctionToolGrantReview) => void;
  operations.inspectFunctionToolGrants.mockReturnValueOnce(new Promise((resolve) => { finish = resolve; }));
  const elements = buildWorkspace("slow-permissions");
  const controls = createProfileControls(operations, elements, vi.fn());
  mounted.push(controls);
  const selecting = controls.select(CONVERSATION_TOOL_PROFILE);
  await vi.advanceTimersByTimeAsync(25_000);
  expect(operations.inspectFunctionToolGrants.mock.calls[0]![0].signal?.aborted).toBe(false);
  expect(controls.ready).toBe(false);
  expect(elements.runDetails.hidden).toBe(true);
  expect(controls.requiresAttention).toBe(false);
  finish(ACTIVE_GRANT_REVIEW);
  await selecting;
  expect(controls.ready).toBe(true);
  expect(operations.refreshFunctionToolCatalogs).not.toHaveBeenCalled();
});

test("coalesces saved-default changes and waits for the previous read to settle", async () => {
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
  let defaults: RunRequestControls = { computerAllowance: 16, delegationLifetimeSeconds: 1800, responseOperators: null };
  const controls = createProfileControls(
    operations,
    elements,
    vi.fn(),
    { getRunControls: () => defaults },
  );
  mounted.push(controls);
  const selecting = controls.select(CONVERSATION_TOOL_PROFILE);
  defaults = { ...defaults, computerAllowance: 8 };
  void controls.runControlsChanged();
  defaults = { ...defaults, delegationLifetimeSeconds: 600, responseOperators: ["fixture.filter", "fixture.filter"] };
  void controls.runControlsChanged();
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
  expect(controls.selection?.responseOperators).toEqual(["fixture.filter", "fixture.filter"]);
  expect(operations.refreshFunctionToolCatalogs).not.toHaveBeenCalled();
});

test("prepares with configured computer limits above the former hard ceilings", async () => {
  const operations = functionToolOperations();
  const limits = { computerAllowance: 42, delegationLifetimeSeconds: 7200 };
  operations.inspectFunctionToolGrants.mockResolvedValue({ ...ACTIVE_GRANT_REVIEW, ...limits });
  const controls = createProfileControls(operations, buildWorkspace("configured-limits"), vi.fn(), {
    getRunControls: () => ({ ...limits, responseOperators: null }),
  });
  mounted.push(controls);
  await controls.select(CONVERSATION_TOOL_PROFILE);
  expect(controls.ready).toBe(true);
  await expect(controls.prepareForRun()).resolves.toMatchObject(limits);
  expect(operations.inspectFunctionToolGrants).toHaveBeenCalledWith(expect.objectContaining(limits));
});

test("a missing run controls source cannot invent computer authority limits", async () => {
  const operations = functionToolOperations();
  const controls = new FunctionToolProfileControls(operations, buildWorkspace("missing-controls"), vi.fn());
  mounted.push(controls);
  await controls.select(CONVERSATION_TOOL_PROFILE);
  expect(controls.selection).toBeUndefined();
  expect(controls.ready).toBe(false);
  expect(controls.canPrepareForRun).toBe(false);
  expect(controls.requiresAttention).toBe(true);
  expect(controls.root.textContent).toContain("Run controls are unavailable");
  await expect(controls.prepareForRun()).resolves.toBeUndefined();
  expect(operations.inspectFunctionToolGrants).not.toHaveBeenCalled();
  expect(operations.refreshFunctionToolCatalogs).not.toHaveBeenCalled();
});

test.each([undefined, { computerAllowance: 0, delegationLifetimeSeconds: 1800, responseOperators: null },
  { computerAllowance: 16, delegationLifetimeSeconds: 1800, responseOperators: ["fixture.filter\n"] },
  { computerAllowance: 16, delegationLifetimeSeconds: 1800, responseOperators: ["bad filter"] }])(
  "provided unavailable or invalid saved defaults never silently fall back", async (defaults) => {
    const operations = functionToolOperations();
    const elements = buildWorkspace("unavailable-defaults");
    const controls = createProfileControls(operations, elements, vi.fn(), { getRunControls: () => defaults });
    mounted.push(controls);
    await controls.select(CONVERSATION_TOOL_PROFILE);
    expect(controls.selection).toBeUndefined();
    expect(controls.ready).toBe(false);
    expect(controls.canPrepareForRun).toBe(false);
    expect(controls.root.textContent).toContain("Run controls are unavailable");
    expect(operations.inspectFunctionToolGrants).not.toHaveBeenCalled();
    await expect(controls.prepareForRun()).resolves.toBeUndefined();
    expect(operations.refreshFunctionToolCatalogs).not.toHaveBeenCalled();
  });

test("saved defaults recover from unavailable state and preserve explicit empty filters", async () => {
  const operations = functionToolOperations();
  let defaults: RunRequestControls | undefined;
  const elements = buildWorkspace("recovered-defaults");
  const controls = createProfileControls(operations, elements, vi.fn(), { getRunControls: () => defaults });
  mounted.push(controls);
  await controls.select(CONVERSATION_TOOL_PROFILE);
  defaults = { computerAllowance: 16, delegationLifetimeSeconds: 1800, responseOperators: [] };
  await controls.runControlsChanged();
  expect(controls.ready).toBe(true);
  expect(controls.selection?.responseOperators).toEqual([]);
  await expect(controls.prepareForRun()).resolves.toMatchObject({ responseOperators: [], computerAllowance: 16 });
  expect(controls.root.textContent).not.toContain("unavailable");
  expect(operations.refreshFunctionToolCatalogs).toHaveBeenCalledOnce();
});

test("a defaults A to B to A change fences the old read even when the values match again", async () => {
  const operations = functionToolOperations();
  let first!: (review: FunctionToolGrantReview) => void, second!: (review: FunctionToolGrantReview) => void;
  operations.inspectFunctionToolGrants
    .mockReturnValueOnce(new Promise((resolve) => { first = resolve; }))
    .mockReturnValueOnce(new Promise((resolve) => { second = resolve; }));
  let defaults: RunRequestControls = { computerAllowance: 16, delegationLifetimeSeconds: 1800, responseOperators: null };
  const controls = createProfileControls(operations, buildWorkspace("aba-defaults"), vi.fn(), { getRunControls: () => defaults });
  mounted.push(controls);
  const selecting = controls.select(CONVERSATION_TOOL_PROFILE);
  defaults = { ...defaults, responseOperators: ["fixture.filter"] };
  void controls.runControlsChanged();
  defaults = { ...defaults, responseOperators: null };
  void controls.runControlsChanged();
  first(ACTIVE_GRANT_REVIEW);
  await vi.waitFor(() => expect(operations.inspectFunctionToolGrants).toHaveBeenCalledTimes(2));
  expect(controls.ready).toBe(false);
  second(ACTIVE_GRANT_REVIEW);
  await selecting;
  expect(controls.ready).toBe(true);
  expect(operations.refreshFunctionToolCatalogs).not.toHaveBeenCalled();
});

test("defaults changing during an abort-ignoring preflight cancel its selection and queue one read", async () => {
  const operations = functionToolOperations();
  let defaults: RunRequestControls = { computerAllowance: 16, delegationLifetimeSeconds: 1800, responseOperators: null };
  const elements = buildWorkspace("cancel-defaults-preflight");
  const controls = createProfileControls(operations, elements, vi.fn(), { getRunControls: () => defaults });
  mounted.push(controls);
  await controls.select(CONVERSATION_TOOL_PROFILE);
  let finish!: () => void;
  operations.refreshFunctionToolCatalogs.mockReturnValueOnce(new Promise<void>((resolve) => { finish = resolve; }));
  const preparing = controls.prepareForRun();
  defaults = { ...defaults, responseOperators: ["fixture.filter"] };
  await controls.runControlsChanged();
  await expect(preparing).resolves.toBeUndefined();
  await vi.waitFor(() => expect(controls.ready).toBe(true));
  expect(operations.refreshFunctionToolCatalogs.mock.calls[0]![0].signal?.aborted).toBe(true);
  expect(operations.inspectFunctionToolGrants).toHaveBeenCalledTimes(2);
  finish();
  await Promise.resolve(); await Promise.resolve();
  expect(controls.selection?.responseOperators).toEqual(["fixture.filter"]);
  expect(operations.inspectFunctionToolGrants).toHaveBeenCalledTimes(2);
  expect(operations.refreshFunctionToolCatalogs).toHaveBeenCalledOnce();
});

test("readiness and an in-flight selection cannot adopt a mutated filter array", async () => {
  const operations = functionToolOperations();
  const filters = ["fixture.first"];
  const defaults = { computerAllowance: 16, delegationLifetimeSeconds: 1800, responseOperators: filters };
  const controls = createProfileControls(operations, buildWorkspace("mutable-defaults"), vi.fn(), { getRunControls: () => defaults });
  mounted.push(controls);
  await controls.select(CONVERSATION_TOOL_PROFILE);
  const selected = controls.selection;
  let finish!: () => void;
  operations.refreshFunctionToolCatalogs.mockReturnValueOnce(new Promise<void>((resolve) => { finish = resolve; }));
  const preparing = controls.prepareForRun();
  filters.push("fixture.second");
  finish();
  await expect(preparing).resolves.toBeUndefined();
  expect(selected?.responseOperators).toEqual(["fixture.first"]);
  expect(controls.ready).toBe(false);
  expect(operations.inspectFunctionToolGrants).toHaveBeenCalledTimes(1);
});

test("requires explicit finite read arguments, retains edits on refresh, and bounds calls", async () => {
  const operations = functionToolOperations();
  operations.inspectFunctionToolGrants.mockResolvedValue({
    ...ACTIVE_GRANT_REVIEW,
    requirements: ACTIVE_GRANT_REVIEW.requirements.map((item) => item.toolBindingId === null ? item : { ...item, operationApprovalClass: "run_delegated" }),
  });
  const elements = buildWorkspace("finite-reads");
  const controls = createProfileControls(operations, elements, vi.fn());
  mounted.push(controls);
  await controls.select(CONVERSATION_TOOL_PROFILE);
  expect(controls.ready).toBe(false);
  expect(elements.runDetailsSummary.textContent).toBe("Tool inputs needed");
  expect(elements.runDetails.open).toBe(true);
  expect(elements.runDetails.classList.contains("agentic-run-details--tool-ready")).toBe(false);
  const input = controls.root.querySelector("textarea")!;
  input.value = '[{"document_id":"chosen"}]';
  input.dispatchEvent(new Event("input", { bubbles: true }));
  expect(controls.ready).toBe(true);
  expect(elements.runDetailsSummary.textContent).toBe("Tool inputs");
  expect(elements.runDetails.hidden).toBe(false);
  expect(controls.requiresAttention).toBe(true);
  expect(visibleActions(controls)).toEqual([]);
  expect(elements.runDetails.open).toBe(true);
  expect(operations.inspectFunctionToolGrants).toHaveBeenCalledOnce();
  expect(controls.selection?.readRequests).toEqual([{ bindingId: CONVERSATION_TOOL_PROFILE.functionToolBindings[0]!.bindingId, maximumCallCount: 1, arguments: [{ document_id: "chosen" }] }]);
  await controls.refresh(false);
  expect(controls.root.querySelector("textarea")).toBe(input);
  expect(controls.ready).toBe(true);
  const count = controls.root.querySelector("fieldset input") as HTMLInputElement;
  count.value = "33";
  count.dispatchEvent(new Event("input", { bubbles: true }));
  expect(controls.ready).toBe(false);
  expect(elements.runDetailsSummary.textContent).toBe("Tool inputs needed");
  expect(elements.runDetails.open).toBe(true);
  expect(operations.inspectFunctionToolGrants).toHaveBeenCalledTimes(2);
  expect(operations.refreshFunctionToolCatalogs).not.toHaveBeenCalled();
  await controls.select(undefined);
  expect(controls.root.contains(input)).toBe(false);
});

test("retains Core's grant review for the exact bound profile and forgets it once that evidence is stale", async () => {
  const operations = functionToolOperations();
  const elements = buildWorkspace("retained-review");
  const controls = createProfileControls(operations, elements, vi.fn());
  mounted.push(controls);
  expect(controls.profile).toBeUndefined();
  expect(controls.grantReview).toBeUndefined();
  await controls.select(CONVERSATION_TOOL_PROFILE);
  expect(controls.profile).toBe(CONVERSATION_TOOL_PROFILE);
  expect(controls.grantReview).toBe(ACTIVE_GRANT_REVIEW);
  controls.profileToolsChanged();
  expect(controls.grantReview).toBeUndefined();
  operations.inspectFunctionToolGrants.mockRejectedValueOnce(new Error("unavailable"));
  await controls.select({ ...CONVERSATION_TOOL_PROFILE, revision: "rev_" + "c".repeat(32) });
  expect(controls.grantReview).toBeUndefined();
  await controls.select(CONVERSATION_TOOL_PROFILE);
  expect(controls.grantReview).toBe(ACTIVE_GRANT_REVIEW);
  controls.dispose();
  expect(controls.grantReview).toBeUndefined();
});


test.each(["authorization_required", "outcome_unknown", "catalog_caller_unavailable"] as const)("catalog blocker %s opens only the named setup target", async (state) => {
  const operations = functionToolOperations();
  const target = { sourceId: "source-exact", connectionId: "connection-exact" };
  const open = vi.fn(async () => "cancelled" as const);
  const controls = createProfileControls(operations, buildWorkspace("catalog-setup"), vi.fn(), { onOpenProfileDetails: open });
  mounted.push(controls);
  await controls.select(CONVERSATION_TOOL_PROFILE);
  operations.refreshFunctionToolCatalogs.mockRejectedValueOnce(new FunctionToolCatalogReadinessError(state, undefined, target));
  await controls.refreshTools();
  const setup = state !== "catalog_caller_unavailable";
  expect(visibleActions(controls)[0]).toBe(setup ? "Open connection setup" : "Review permissions");
  expect(visibleActions(controls)[1]).toBe(state === "outcome_unknown" ? "Check saved state" : "Try again");
  (controls.root.querySelector(".agentic-function-profile__review") as HTMLButtonElement).click();
  expect(open).toHaveBeenCalledExactlyOnceWith({ presetId: CONVERSATION_TOOL_PROFILE.presetId,
    expectedRevision: CONVERSATION_TOOL_PROFILE.revision, computerAllowance: 16,
    delegationLifetimeSeconds: 1800, ...(setup ? { catalogTarget: target } : {}) });
  expect(operations.refreshFunctionToolCatalogs).toHaveBeenCalledOnce();
  expect(operations.submit).not.toHaveBeenCalled();
  await controls.select({ ...CONVERSATION_TOOL_PROFILE, revision: "rev_" + "c".repeat(32) });
  expect(visibleActions(controls)).not.toContain("Open connection setup");
});
