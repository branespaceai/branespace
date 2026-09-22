import { createRoot, createSignal } from "solid-js";
import { afterEach, describe, expect, test, vi } from "vitest";
import { GRANT_PROFILE, GRANT_REVIEW } from "../../../test-support/functionToolGrants";
import { PRESET_ID, REVISION, UUID, wire } from "../../../test-support/functionTools";
import { parseFunctionToolGrantReview } from "../../bridge/functionTools/authority/functionToolGrantResponses";
import type {
  RunRequestControlsSnapshot,
  RunRequestControlsSource,
} from "../../contracts/agents/runRequestControls";
import {
  FunctionToolCatalogReadinessError,
  FunctionToolGrantMutationError,
  type FunctionToolGrantOperations,
  type FunctionToolGrantReview,
} from "../../contracts/functionTools/functionToolGrants";
import { createFunctionToolGrantController } from "./functionToolGrantController";

const disposers: (() => void)[] = [];
afterEach(() => {
  disposers.splice(0).forEach((dispose) => dispose());
  vi.useRealTimers();
  vi.restoreAllMocks();
});
const saved = (revision = 1, allowance = 4): RunRequestControlsSnapshot => ({
  revision, policyRevision: revision, selectionRevision: null,
  controls: {
    computerAllowance: allowance,
    delegationLifetimeSeconds: 600,
    responseOperators: null,
  },
});
function deferred<T>() {
  let resolve!: (value: T) => void;
  let reject!: (reason: unknown) => void;
  return {
    promise: new Promise<T>((yes, no) => { resolve = yes; reject = no; }),
    resolve,
    reject,
  };
}
async function flush() {
  for (let i = 0; i < 8; i += 1) await Promise.resolve();
}
function sourceFixture() {
  let snapshot: RunRequestControlsSnapshot | undefined = saved();
  const listeners = new Set<() => void>();
  const publish = (next: RunRequestControlsSnapshot | undefined) => {
    snapshot = next;
    for (const listener of listeners) listener();
  };
  const source = {
    getSnapshot: () => snapshot,
    refresh: vi.fn<RunRequestControlsSource["refresh"]>(async () => {
      if (!snapshot) throw new Error("Defaults unavailable");
      return snapshot;
    }),
    subscribe: vi.fn((listener: () => void) => {
      listeners.add(listener);
      return { dispose: () => listeners.delete(listener) };
    }),
  };
  return { source, publish, listeners };
}
function reviewed(changes: Partial<FunctionToolGrantReview> = {}): FunctionToolGrantReview {
  return { ...GRANT_REVIEW, computerAllowance: 4, delegationLifetimeSeconds: 600, ...changes };
}
function renewed(changes: Partial<FunctionToolGrantReview> = {}): FunctionToolGrantReview {
  return reviewed({
    grantRequirementsSnapshotId: UUID("c"),
    expiresInSeconds: 45,
    requirements: GRANT_REVIEW.requirements.map((item, index) => ({
      ...item, requirementId: UUID(String(index + 5)),
    })),
    ...changes,
  });
}
function fixture(defaults = sourceFixture(), omitSource = false) {
  const operations = {
    refreshFunctionToolCatalogs: vi.fn<FunctionToolGrantOperations["refreshFunctionToolCatalogs"]>().mockResolvedValue(undefined),
    inspectFunctionToolGrants: vi.fn<FunctionToolGrantOperations["inspectFunctionToolGrants"]>().mockResolvedValue(reviewed()),
    authorizeFunctionToolGrants: vi.fn<FunctionToolGrantOperations["authorizeFunctionToolGrants"]>().mockResolvedValue({
      presetId: PRESET_ID, presetRevision: REVISION, operation: "authorize_all", duplicate: false,
    }),
    revokeFunctionToolGrant: vi.fn<FunctionToolGrantOperations["revokeFunctionToolGrant"]>().mockResolvedValue({
      presetId: PRESET_ID, presetRevision: REVISION, operation: "revoke", duplicate: false,
    }),
    listRememberedToolConsents: vi.fn().mockResolvedValue({ approvals: [], nextCursor: null }),
    revokeRememberedToolConsent: vi.fn(),
  };
  const busy = vi.fn();
  let dispose!: () => void;
  const root = createRoot((cleanup) => {
    dispose = cleanup;
    const [profile, setProfile] = createSignal(GRANT_PROFILE);
    const [current, setOperations] = createSignal<FunctionToolGrantOperations | undefined>(operations);
    const [source, setSource] = createSignal<RunRequestControlsSource | undefined>(omitSource ? undefined : defaults.source);
    const controller = createFunctionToolGrantController({
      get profile() { return profile(); },
      get operations() { return current(); },
      get runControls() { return source(); },
      onBusyChange: busy,
    });
    return { controller, setProfile, setOperations, setSource };
  });
  disposers.push(dispose);
  return { ...root, operations, busy, dispose, defaults };
}
async function expire(controller: ReturnType<typeof createFunctionToolGrantController>) {
  await controller.inspect();
  await vi.advanceTimersByTimeAsync(60_000);
  expect(controller.expired()).toBe(true);
}

describe("Profile grant controller saved defaults and renewal", () => {
  test("uses configured limits above the former hard ceilings for permission review", async () => {
    const defaults = sourceFixture();
    const limits = { computerAllowance: 42, delegationLifetimeSeconds: 7200 };
    defaults.publish({ ...saved(), controls: { ...saved().controls, ...limits } });
    const { controller, operations } = fixture(defaults);
    operations.inspectFunctionToolGrants.mockResolvedValue(reviewed(limits));
    await controller.inspect();
    expect(controller.validPolicy()).toBe(true);
    expect(controller.review()).toMatchObject(limits);
    expect(operations.inspectFunctionToolGrants).toHaveBeenCalledWith(expect.objectContaining(limits));
    expect(operations.authorizeFunctionToolGrants).not.toHaveBeenCalled();
  });
  test("reads saved values before tool preparation without implicit fallback or background discovery", async () => {
    const { controller, defaults, operations } = fixture();
    expect(operations.refreshFunctionToolCatalogs).not.toHaveBeenCalled();
    const pending = deferred<RunRequestControlsSnapshot>();
    defaults.source.refresh.mockReturnValueOnce(pending.promise);
    const inspecting = controller.inspect();
    expect(controller.checkingControls()).toBe(true);
    expect(operations.refreshFunctionToolCatalogs).not.toHaveBeenCalled();
    pending.resolve(saved());
    await inspecting;
    expect(operations.inspectFunctionToolGrants).toHaveBeenCalledWith(expect.objectContaining({
      presetId: PRESET_ID, expectedRevision: REVISION,
      computerAllowance: 4, delegationLifetimeSeconds: 600,
    }));
    expect(controller.allowance()).toBe(4);
    expect(controller.lifetime()).toBe(600);
    expect(controller.review()).toEqual(reviewed());
    expect(operations.authorizeFunctionToolGrants).not.toHaveBeenCalled();
  });

  test("missing defaults remain retryable, while a missing source cannot invent a policy", async () => {
    const defaults = sourceFixture();
    defaults.publish(undefined);
    const { controller, operations } = fixture(defaults);
    await controller.inspect();
    expect(defaults.source.refresh).toHaveBeenCalledOnce();
    expect(controller.validPolicy()).toBe(false);
    expect(controller.review()).toBeUndefined();
    expect(operations.refreshFunctionToolCatalogs).not.toHaveBeenCalled();
    defaults.source.refresh.mockImplementationOnce(async () => {
      defaults.publish(saved());
      return saved();
    });
    await controller.inspect();
    expect(controller.review()).toEqual(reviewed());
    const absent = fixture(sourceFixture(), true);
    await absent.controller.inspect();
    expect(absent.controller.validPolicy()).toBe(false);
    expect(absent.operations.inspectFunctionToolGrants).not.toHaveBeenCalled();
  });

  test.each([
    ["revision", saved(2)],
    ["policy revision", { ...saved(), policyRevision: 2 }],
    ["selection revision", { ...saved(), selectionRevision: 2 }],
    ["allowance", saved(1, 8)],
    ["response filters", { ...saved(), controls: { ...saved().controls, responseOperators: [] } }],
    ["unavailable", undefined],
  ] as const)("a published %s change invalidates the old review without starting work", async (_name, next) => {
    const { controller, defaults, operations } = fixture();
    await controller.inspect();
    defaults.publish(next);
    await flush();
    expect(controller.review()).toBeUndefined();
    expect(controller.writable()).toBe(false);
    expect(operations.refreshFunctionToolCatalogs).toHaveBeenCalledOnce();
    expect(operations.authorizeFunctionToolGrants).not.toHaveBeenCalled();
  });

  test("one expired authorize click refreshes defaults, catalog and exact review before one fresh-snapshot POST", async () => {
    vi.useFakeTimers();
    const { controller, defaults, operations, busy } = fixture();
    await expire(controller);
    expect(controller.writable()).toBe(true);
    expect(controller.revocable()).toBe(false);
    const fresh = renewed();
    operations.inspectFunctionToolGrants.mockResolvedValueOnce(fresh);
    const pending = deferred<RunRequestControlsSnapshot>();
    defaults.source.refresh.mockReturnValueOnce(pending.promise);
    const authorizing = controller.authorize();
    await controller.authorize();
    expect(busy).toHaveBeenLastCalledWith(true);
    expect(operations.refreshFunctionToolCatalogs).toHaveBeenCalledOnce();
    expect(operations.authorizeFunctionToolGrants).not.toHaveBeenCalled();
    pending.resolve(saved());
    await authorizing;
    expect(operations.refreshFunctionToolCatalogs).toHaveBeenCalledTimes(2);
    expect(operations.authorizeFunctionToolGrants).toHaveBeenCalledOnce();
    expect(operations.authorizeFunctionToolGrants).toHaveBeenCalledWith(expect.objectContaining({
      presetId: PRESET_ID, expectedPresetRevision: REVISION,
      snapshotId: fresh.grantRequirementsSnapshotId,
    }));
    expect(busy).toHaveBeenLastCalledWith(false);
  });

  test("a still-fresh authorization refreshes defaults, catalog and review before posting the fresh snapshot", async () => {
    const { controller, defaults, operations } = fixture();
    await controller.inspect();
    const pending = deferred<RunRequestControlsSnapshot>();
    defaults.source.refresh.mockReturnValueOnce(pending.promise);
    const fresh = renewed();
    operations.inspectFunctionToolGrants.mockResolvedValueOnce(fresh);
    const authorizing = controller.authorize();
    expect(operations.authorizeFunctionToolGrants).not.toHaveBeenCalled();
    pending.resolve(saved());
    await authorizing;
    expect(defaults.source.refresh).toHaveBeenCalledTimes(2);
    expect(operations.refreshFunctionToolCatalogs).toHaveBeenCalledTimes(2);
    expect(operations.inspectFunctionToolGrants).toHaveBeenCalledTimes(2);
    expect(operations.authorizeFunctionToolGrants).toHaveBeenCalledOnce();
    expect(operations.authorizeFunctionToolGrants.mock.calls[0]![0].snapshotId).toBe(fresh.grantRequirementsSnapshotId);
  });

  test("a review expiring during defaults refresh is replaced before POST", async () => {
    vi.useFakeTimers();
    const { controller, defaults, operations } = fixture();
    await controller.inspect();
    const pending = deferred<RunRequestControlsSnapshot>();
    defaults.source.refresh.mockReturnValueOnce(pending.promise);
    const fresh = renewed();
    operations.inspectFunctionToolGrants.mockResolvedValueOnce(fresh);
    const authorizing = controller.authorize();
    await vi.advanceTimersByTimeAsync(60_000);
    expect(operations.authorizeFunctionToolGrants).not.toHaveBeenCalled();
    pending.resolve(saved());
    await authorizing;
    expect(operations.refreshFunctionToolCatalogs).toHaveBeenCalledTimes(2);
    expect(operations.authorizeFunctionToolGrants.mock.calls[0]![0].snapshotId).toBe(fresh.grantRequirementsSnapshotId);
  });

  test("a replacement grant GET that consumes its own TTL cannot authorize", async () => {
    vi.useFakeTimers();
    const { controller, operations } = fixture();
    await expire(controller);
    const pending = deferred<FunctionToolGrantReview>();
    operations.inspectFunctionToolGrants.mockReturnValueOnce(pending.promise);
    const authorizing = controller.authorize();
    await flush();
    await vi.advanceTimersByTimeAsync(45_000);
    pending.resolve(renewed());
    await authorizing;
    expect(controller.expired()).toBe(true);
    expect(operations.authorizeFunctionToolGrants).not.toHaveBeenCalled();
    expect(controller.writable()).toBe(true);
  });

  test.each([saved(2), saved(2, 8)])("defaults discovered changed during authorize require a new displayed review and second click: %j", async (next) => {
    const { controller, defaults, operations } = fixture();
    await controller.inspect();
    defaults.source.refresh.mockImplementationOnce(async () => {
      defaults.publish(next);
      return next;
    });
    const fresh = renewed({ computerAllowance: next.controls.computerAllowance });
    operations.inspectFunctionToolGrants.mockResolvedValue(fresh);
    await controller.authorize();
    expect(operations.authorizeFunctionToolGrants).not.toHaveBeenCalled();
    expect(controller.review()).toEqual(fresh);
    await controller.authorize();
    expect(operations.authorizeFunctionToolGrants).toHaveBeenCalledOnce();
    expect(operations.authorizeFunctionToolGrants.mock.calls[0]![0].snapshotId).toBe(fresh.grantRequirementsSnapshotId);
  });

  const typedRequirements = GRANT_REVIEW.requirements.map((item, i) => i < 2 ? item : {
    ...item, effectClass: "read_only", dataEgressClass: "none",
    grant: i === 2 ? item.grant : { ...item.grant, capabilityName: "document.read",
      riskClass: "low" as const, authorityScopeSchemaId: "agent.tool.read.authority_scope.v1" },
  });
  const typedReview = reviewed({ requirements: typedRequirements });
  const activeLeafReview = reviewed({ requirements: GRANT_REVIEW.requirements.map((item, i) => i !== 3 ? item : {
    ...item, grantStatus: "active", grantRevision: 3,
  }) });
  const changedTargets: [string, Partial<FunctionToolGrantReview>, FunctionToolGrantReview?][] = [
    ["binding", { bindingDigest: `sha256:${"f".repeat(64)}` }],
    ["presenter", { presenterSessionId: UUID("d") }],
    ["computer resource", { computerResourceReference: UUID("e") }],
    ["computer label", { computerDisplayLabel: "Another computer" }],
    ["destination", { requirements: GRANT_REVIEW.requirements.map((item, i) => i < 2 ? item : { ...item, destination: "https://mcp.example/changed" }) }],
    ["effectClass", { requirements: typedRequirements }],
    ["dataEgressClass", { requirements: GRANT_REVIEW.requirements.map((item, i) => i >= 2 ? item : { ...item, dataEgressClass: "external_provider" }) }],
    ["operationApprovalClass", { requirements: typedRequirements.map((item, i) => i < 2 ? item : { ...item, operationApprovalClass: "run_delegated" }) }, typedReview],
    ["authenticationClass", { requirements: GRANT_REVIEW.requirements.map((item, i) => i < 2 ? item : { ...item, authenticationClass: "oauth_bearer" }) }],
    ["grantStatus", { requirements: activeLeafReview.requirements.map((item, i) => i !== 3 ? item : { ...item, grantStatus: "revoked" }) }, activeLeafReview],
    ["grantRevision", { requirements: activeLeafReview.requirements.map((item, i) => i !== 3 ? item : { ...item, grantRevision: 17 }) }, activeLeafReview],
    ["capabilityName", { requirements: typedRequirements.map((item, i) => i !== 3 ? item : { ...item, grant: { ...item.grant, capabilityName: "notes.read" } }) }, typedReview],
    ["riskClass", { requirements: typedRequirements.map((item, i) => i !== 3 ? item : { ...item, grant: { ...item.grant, riskClass: "high" } }) }, typedReview],
    ["authorityScopeSchemaId", { requirements: typedRequirements }],
    ["authorityScopeDigest", { requirements: GRANT_REVIEW.requirements.map((item, i) => i !== 3 ? item : { ...item, grant: { ...item.grant, authorityScopeDigest: `sha256:${"e".repeat(64)}` } }) }],
  ];
  test.each(changedTargets)("an expired review with changed %s is displayed and requires a second click", async (_name, change, baseline = reviewed()) => {
    vi.useFakeTimers();
    const { controller, operations } = fixture();
    expect(parseFunctionToolGrantReview(wire(baseline))).toEqual(baseline);
    operations.inspectFunctionToolGrants.mockResolvedValueOnce(baseline);
    await expire(controller);
    const fresh = renewed({ requirements: baseline.requirements, ...change });
    expect(parseFunctionToolGrantReview(wire(fresh))).toEqual(fresh);
    operations.inspectFunctionToolGrants.mockResolvedValue(fresh);
    await controller.authorize();
    expect(operations.authorizeFunctionToolGrants).not.toHaveBeenCalled();
    expect(controller.review()).toEqual(fresh);
    await controller.authorize();
    expect(operations.authorizeFunctionToolGrants).toHaveBeenCalledOnce();
  });

  test.each([
    ["preset", { presetId: `preset_${"f".repeat(32)}` }],
    ["revision", { presetRevision: `rev_${"f".repeat(32)}` }],
    ["selection", { computerSelectionId: `sha256:${"f".repeat(64)}` }],
    ["allowance", { computerAllowance: 8 }],
    ["lifetime", { delegationLifetimeSeconds: 1200 }],
    ["order", { requirements: [...GRANT_REVIEW.requirements].reverse() }],
    ["caller", { requirements: GRANT_REVIEW.requirements.map((item) => ({ ...item, grant: { ...item.grant, callerPluginId: "another.agent" } })) }],
    ["tool binding", { requirements: GRANT_REVIEW.requirements.map((item, i) => i !== 3 ? item : { ...item, toolBindingId: UUID("f") }) }],
  ] satisfies [string, Partial<FunctionToolGrantReview>][])("a refreshed review for a different %s is rejected without authorization", async (_name, change) => {
    vi.useFakeTimers();
    const { controller, operations } = fixture();
    await expire(controller);
    operations.inspectFunctionToolGrants.mockResolvedValueOnce(renewed(change));
    await controller.authorize();
    expect(controller.review()).toBeUndefined();
    expect(operations.authorizeFunctionToolGrants).not.toHaveBeenCalled();
  });

  test("a renewed set already active needs no mutation", async () => {
    vi.useFakeTimers();
    const { controller, operations } = fixture();
    await expire(controller);
    const fresh = renewed({ requirements: GRANT_REVIEW.requirements.map((item) => ({
      ...item, grantStatus: "active", grantRevision: 9,
    })) });
    operations.inspectFunctionToolGrants.mockResolvedValue(fresh);
    await controller.authorize();
    expect(operations.authorizeFunctionToolGrants).not.toHaveBeenCalled();
    expect(controller.notice()?.severity).toBe("info");
  });

  test("expired revocation never renews or mutates the old requirement", async () => {
    vi.useFakeTimers();
    const { controller, defaults, operations } = fixture();
    operations.inspectFunctionToolGrants.mockResolvedValue(reviewed({
      requirements: GRANT_REVIEW.requirements.map((item) => ({ ...item, grantStatus: "active", grantRevision: 3 })),
    }));
    await expire(controller);
    await controller.revoke(controller.review()!.requirements[3]);
    expect(defaults.source.refresh).toHaveBeenCalledOnce();
    expect(operations.refreshFunctionToolCatalogs).toHaveBeenCalledOnce();
    expect(operations.revokeFunctionToolGrant).not.toHaveBeenCalled();
  });

  test.each(["profile", "operations", "source", "defaults"] as const)("%s change aborts catalog preparation and fences its ignored late reply", async (change) => {
    const { controller, defaults, operations, setProfile, setOperations, setSource } = fixture();
    const pending = deferred<void>();
    operations.refreshFunctionToolCatalogs.mockReturnValueOnce(pending.promise);
    const inspecting = controller.inspect();
    await flush();
    const signal = operations.refreshFunctionToolCatalogs.mock.calls[0]![0].signal!;
    if (change === "profile") setProfile({ ...GRANT_PROFILE, displayName: "Changed profile" });
    if (change === "operations") setOperations({ ...operations });
    if (change === "source") setSource(sourceFixture().source);
    if (change === "defaults") defaults.publish(saved(2));
    await flush();
    expect(signal.aborted).toBe(true);
    pending.resolve();
    await inspecting;
    expect(controller.review()).toBeUndefined();
    expect(operations.inspectFunctionToolGrants).not.toHaveBeenCalled();
    expect(operations.authorizeFunctionToolGrants).not.toHaveBeenCalled();
  });

  test("defaults changes during grant GET discard its old reply without replacement work", async () => {
    const { controller, defaults, operations } = fixture();
    const pending = deferred<FunctionToolGrantReview>();
    operations.inspectFunctionToolGrants.mockReturnValueOnce(pending.promise);
    const inspecting = controller.inspect();
    await flush();
    const signal = operations.inspectFunctionToolGrants.mock.calls[0]![0].signal!;
    defaults.publish(saved(2, 8));
    await flush();
    expect(signal.aborted).toBe(true);
    pending.resolve(reviewed());
    await inspecting;
    expect(controller.review()).toBeUndefined();
    expect(operations.refreshFunctionToolCatalogs).toHaveBeenCalledOnce();
  });

  test("unknown mutation requires a separate read and never replays its command", async () => {
    const { controller, operations } = fixture();
    await controller.inspect();
    operations.authorizeFunctionToolGrants.mockRejectedValueOnce(new FunctionToolGrantMutationError("outcome_unknown"));
    await controller.authorize();
    expect(controller.writable()).toBe(false);
    expect(controller.notice()?.text).toContain("not been retried");
    await controller.authorize();
    expect(operations.authorizeFunctionToolGrants).toHaveBeenCalledOnce();
    await controller.inspect();
    expect(controller.writable()).toBe(true);
    expect(operations.authorizeFunctionToolGrants).toHaveBeenCalledOnce();
  });

  test("a policy change and changeback cannot restore a pending consent review", async () => {
    const { controller, defaults, operations } = fixture();
    const pending = deferred<FunctionToolGrantReview>();
    operations.inspectFunctionToolGrants.mockReturnValueOnce(pending.promise);
    const inspecting = controller.inspect();
    await flush();
    defaults.publish(saved(2, 8));
    defaults.publish(saved(3, 4));
    pending.resolve(reviewed());
    await inspecting;
    expect(controller.allowance()).toBe(4);
    expect(controller.review()).toBeUndefined();
    expect(controller.writable()).toBe(false);
    await controller.authorize();
    expect(operations.authorizeFunctionToolGrants).not.toHaveBeenCalled();
  });

  test("unknown catalog result never reaches a grant GET or POST and has no timer retry", async () => {
    vi.useFakeTimers();
    const { controller, operations } = fixture();
    await expire(controller);
    operations.refreshFunctionToolCatalogs.mockRejectedValueOnce(new FunctionToolCatalogReadinessError("outcome_unknown"));
    await controller.authorize();
    await vi.advanceTimersByTimeAsync(120_000);
    expect(controller.notice()?.text).toContain("tool refresh result is unknown");
    expect(operations.refreshFunctionToolCatalogs).toHaveBeenCalledTimes(2);
    expect(operations.inspectFunctionToolGrants).toHaveBeenCalledOnce();
    expect(operations.authorizeFunctionToolGrants).not.toHaveBeenCalled();
  });

  test.each(["defaults", "authority", "timeout"] as const)("%s invalidation during POST leaves its outcome unknown and cannot replay", async (change) => {
    vi.useFakeTimers();
    const { controller, defaults, operations, setOperations } = fixture();
    await controller.inspect();
    const pending = deferred<Awaited<ReturnType<FunctionToolGrantOperations["authorizeFunctionToolGrants"]>>>();
    operations.authorizeFunctionToolGrants.mockReturnValueOnce(pending.promise);
    const authorizing = controller.authorize();
    await flush();
    const signal = operations.authorizeFunctionToolGrants.mock.calls[0]![0].signal!;
    if (change === "defaults") defaults.publish(saved(2));
    if (change === "authority") setOperations({ ...operations });
    if (change === "timeout") await vi.advanceTimersByTimeAsync(60_000);
    await flush();
    expect(signal.aborted).toBe(true);
    pending.resolve({ presetId: PRESET_ID, presetRevision: REVISION, operation: "authorize_all", duplicate: false });
    await authorizing;
    expect(controller.notice()?.text).toContain("not been retried");
    await controller.authorize();
    expect(operations.authorizeFunctionToolGrants).toHaveBeenCalledOnce();
  });

  test("an authorization receipt arriving after twenty seconds succeeds without a fifteen-second abort", async () => {
    vi.useFakeTimers();
    const { controller, operations } = fixture();
    await controller.inspect();
    const pending = deferred<Awaited<ReturnType<FunctionToolGrantOperations["authorizeFunctionToolGrants"]>>>();
    operations.authorizeFunctionToolGrants.mockReturnValueOnce(pending.promise);
    const authorizing = controller.authorize();
    await flush();
    const signal = operations.authorizeFunctionToolGrants.mock.calls[0]![0].signal!;
    await vi.advanceTimersByTimeAsync(15_000);
    expect(signal.aborted).toBe(false);
    await vi.advanceTimersByTimeAsync(5_000);
    pending.resolve({ presetId: PRESET_ID, presetRevision: REVISION, operation: "authorize_all", duplicate: false });
    await authorizing;
    expect(controller.notice()?.severity).toBe("info");
    expect(signal.aborted).toBe(false);
    expect(operations.authorizeFunctionToolGrants).toHaveBeenCalledOnce();
  });

  test("revocation retains its fifteen-second receipt limit and an unknown outcome is not replayed", async () => {
    vi.useFakeTimers();
    const { controller, operations } = fixture();
    operations.inspectFunctionToolGrants.mockResolvedValue(reviewed({ requirements:
      GRANT_REVIEW.requirements.map((item) => ({ ...item, grantStatus: "active", grantRevision: 3 })),
    }));
    await controller.inspect();
    const requirement = controller.review()!.requirements[3]!;
    const pending = deferred<Awaited<ReturnType<FunctionToolGrantOperations["revokeFunctionToolGrant"]>>>();
    operations.revokeFunctionToolGrant.mockReturnValueOnce(pending.promise);
    const revoking = controller.revoke(requirement);
    const signal = operations.revokeFunctionToolGrant.mock.calls[0]![0].signal!;
    await vi.advanceTimersByTimeAsync(15_000);
    expect(signal.aborted).toBe(true);
    pending.resolve({ presetId: PRESET_ID, presetRevision: REVISION, operation: "revoke", duplicate: false });
    await revoking;
    expect(controller.notice()?.text).toContain("not been retried");
    await controller.revoke(requirement);
    expect(operations.revokeFunctionToolGrant).toHaveBeenCalledOnce();
  });

  test("disposal aborts pending reads and unsubscribes without publishing a late review", async () => {
    const { controller, defaults, operations, dispose, busy } = fixture();
    const pending = deferred<FunctionToolGrantReview>();
    operations.inspectFunctionToolGrants.mockReturnValueOnce(pending.promise);
    const inspecting = controller.inspect();
    await flush();
    const signal = operations.inspectFunctionToolGrants.mock.calls[0]![0].signal!;
    dispose();
    expect(signal.aborted).toBe(true);
    expect(defaults.listeners.size).toBe(0);
    pending.resolve(reviewed());
    await inspecting;
    expect(controller.review()).toBeUndefined();
    expect(busy).toHaveBeenLastCalledWith(false);
  });
});
