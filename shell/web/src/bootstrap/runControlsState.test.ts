// @vitest-environment node
import { afterEach, describe, expect, test, vi } from "vitest";
import { RunControlsMutationError, type ComputerDelegationPolicySnapshot, type ResponseConstructionSelectionSnapshot, type RunControlsOperations } from "../contracts/agents/runRequestControls";
import { createRunControlsState } from "./runControlsState";
import { createRunControlsOperations } from "../bridge/agents/runControlsClient";
import type { TrustedRouteClient } from "../bridge/transport/trustedRouteClient";
import { createPolicySnapshot, createPolicySchema } from "../../test-support/computerDelegationPolicy";
import { createAgentPolicySnapshot } from "../../test-support/agentRunPolicy";

const savedPolicy = (revision: number | null = 1, allowance = 4): ComputerDelegationPolicySnapshot => createPolicySnapshot(revision, {
  maximum_computer_allowance: allowance, maximum_delegation_lifetime_seconds: 600 });
const savedSelection = (revision: number | null = 2, operatorProviderIds: readonly string[] | null = ["fixture.filter"]): ResponseConstructionSelectionSnapshot => ({ revision, operatorProviderIds });
const combined = (policy = savedPolicy(), selection = savedSelection()) => ({
  revision: Math.max(policy.revision ?? 0, selection.revision ?? 0) || null,
  policyRevision: policy.revision, selectionRevision: selection.revision,
  controls: { computerAllowance: policy.policy.maximum_computer_allowance,
    delegationLifetimeSeconds: policy.policy.maximum_delegation_lifetime_seconds, responseOperators: selection.operatorProviderIds },
});
const policyRequest = { expectedRevision: 1, policy: savedPolicy(3, 8).policy };
const selectionRequest = { expectedRevision: 2, operatorProviderIds: ["fixture.other", "fixture.other"] };
const live: ReturnType<typeof createRunControlsState>[] = [];
afterEach(() => { for (const state of live.splice(0)) state.dispose(); vi.useRealTimers(); vi.restoreAllMocks(); });
function deferred<T>() { let resolve!: (value: T) => void; let reject!: (error: unknown) => void;
  return { promise: new Promise<T>((yes, no) => { resolve = yes; reject = no; }), resolve, reject }; }
function authority(policy = savedPolicy(), selection = savedSelection()) {
  return {
    inspectPolicy: vi.fn<RunControlsOperations["inspectPolicy"]>(async () => policy),
    replacePolicy: vi.fn<RunControlsOperations["replacePolicy"]>(async () => savedPolicy(3, 8)),
    inspectAgentPolicy: vi.fn<RunControlsOperations["inspectAgentPolicy"]>(async () => createAgentPolicySnapshot()),
    replaceAgentPolicy: vi.fn<RunControlsOperations["replaceAgentPolicy"]>(async request => createAgentPolicySnapshot(20, request.policy as { maximum_model_rounds: number })),
    inspectSelection: vi.fn<RunControlsOperations["inspectSelection"]>(async () => selection),
    replaceSelection: vi.fn<RunControlsOperations["replaceSelection"]>(async () => savedSelection(4, selectionRequest.operatorProviderIds)),
  };
}
function setup(commands = authority()) {
  const state = createRunControlsState(); live.push(state); state.setAuthority(commands);
  return { state, commands };
}

describe("independent policy and response-selection projections", () => {
  test("does not invent controls when authority or either resource is absent", async () => {
    const state = createRunControlsState(); live.push(state);
    expect(state.source.getSnapshot()).toBeUndefined();
    await expect(state.source.refresh()).rejects.toThrow("unavailable");
    const commands = authority(); commands.inspectSelection.mockRejectedValue(new Error("unavailable"));
    state.setAuthority(commands);
    await expect(state.source.refresh()).rejects.toThrow("unavailable");
    await expect(state.operations.inspectPolicy()).resolves.toEqual(savedPolicy());
    expect(state.source.getSnapshot()).toBeUndefined();
  });

  test("agent policy loads lazily and does not alter captured computer controls", async () => {
    const { state, commands } = setup(); await state.source.refresh();
    expect(commands.inspectAgentPolicy).not.toHaveBeenCalled();
    const captured = state.source.getSnapshot(); const changed = vi.fn(); state.source.subscribe(changed);
    const snapshot = await state.operations.inspectAgentPolicy();
    expect(snapshot).toEqual(createAgentPolicySnapshot());
    expect(Object.isFrozen(snapshot.policySchema.properties.maximum_model_rounds)).toBe(true);
    const pending = deferred<ComputerDelegationPolicySnapshot>(); commands.replaceAgentPolicy.mockReturnValueOnce(pending.promise);
    const writing = state.operations.replaceAgentPolicy({ expectedRevision: 19, policy: { maximum_model_rounds: 120 } });
    expect(state.source.getSnapshot()).toBe(captured);
    pending.resolve(createAgentPolicySnapshot(20, { maximum_model_rounds: 120 })); await writing;
    expect(state.source.getSnapshot()).toBe(captured); expect(changed).not.toHaveBeenCalled();
    expect(commands.replacePolicy).not.toHaveBeenCalled(); expect(commands.replaceSelection).not.toHaveBeenCalled();
  });

  test("agent-policy uncertainty needs its own read and survives unrelated successful writes", async () => {
    const { state, commands } = setup(); await state.source.refresh();
    commands.replaceAgentPolicy.mockRejectedValueOnce(new RunControlsMutationError("outcome_unknown"));
    const request = { expectedRevision: 19, policy: { maximum_model_rounds: 100 } };
    await expect(state.operations.replaceAgentPolicy(request)).rejects.toMatchObject({ state: "outcome_unknown" });
    await state.operations.inspectPolicy(); await state.operations.replacePolicy(policyRequest);
    await expect(state.operations.replaceAgentPolicy(request)).rejects.toMatchObject({ state: "outcome_unknown" });
    await state.operations.inspectAgentPolicy();
    await expect(state.operations.replaceAgentPolicy(request)).resolves.toMatchObject({ policy: request.policy });
    expect(commands.replaceAgentPolicy).toHaveBeenCalledTimes(2);
  });

  test("coalesces resource reads, isolates subscriber cancellation and owns immutable copies", async () => {
    const pending = deferred<ResponseConstructionSelectionSnapshot>(); const commands = authority();
    commands.inspectSelection.mockReturnValueOnce(pending.promise);
    const { state } = setup(commands); const abort = new AbortController();
    const first = state.source.refresh({ signal: abort.signal }); const check = expect(first).rejects.toMatchObject({ name: "AbortError" });
    const second = state.source.refresh(); abort.abort(); await check;
    const original = savedSelection(); pending.resolve(original);
    const result = await second;
    expect(commands.inspectPolicy).toHaveBeenCalledTimes(1); expect(commands.inspectSelection).toHaveBeenCalledTimes(1);
    expect(commands.inspectSelection.mock.calls[0]![0]!.signal!.aborted).toBe(false);
    (original.operatorProviderIds as string[]).push("changed");
    expect(state.source.getSnapshot()).toEqual(combined()); expect(result).toEqual(combined());
    expect(Object.isFrozen(result.controls)).toBe(true); expect(Object.isFrozen(result.controls.responseOperators)).toBe(true);
  });

  test.each([null, [], ["fixture.second", "fixture.first", "fixture.second"]])("preserves response selection semantics: %j", async (operators) => {
    const { state } = setup(authority(savedPolicy(null), savedSelection(null, operators)));
    await expect(state.source.refresh()).resolves.toEqual(combined(savedPolicy(null), savedSelection(null, operators)));
  });

  test("a policy write invalidates combined controls and supersedes an older policy read", async () => {
    const { state, commands } = setup(); await state.source.refresh();
    const old = deferred<ComputerDelegationPolicySnapshot>(); commands.inspectPolicy.mockReturnValueOnce(old.promise);
    const read = state.operations.inspectPolicy(); const readCheck = expect(read).rejects.toThrow(); await Promise.resolve();
    const pending = deferred<ComputerDelegationPolicySnapshot>(); commands.replacePolicy.mockReturnValueOnce(pending.promise);
    const saving = state.operations.replacePolicy(policyRequest);
    expect(state.source.getSnapshot()).toBeUndefined();
    await expect(state.source.refresh()).rejects.toThrow("being saved");
    await expect(state.operations.replacePolicy(policyRequest)).rejects.toMatchObject({ state: "unavailable" });
    await expect(state.operations.inspectSelection()).resolves.toEqual(savedSelection());
    expect(commands.inspectPolicy).toHaveBeenCalledTimes(2); expect(commands.replacePolicy).toHaveBeenCalledTimes(1);
    pending.resolve(savedPolicy(3, 8)); await expect(saving).resolves.toEqual(savedPolicy(3, 8));
    old.resolve(savedPolicy()); await readCheck;
    expect(state.source.getSnapshot()).toEqual(combined(savedPolicy(3, 8)));
  });

  test("selection writes use their own revision and immediately invalidate combined controls", async () => {
    const { state, commands } = setup(); await state.source.refresh();
    const pending = deferred<ResponseConstructionSelectionSnapshot>(); commands.replaceSelection.mockReturnValueOnce(pending.promise);
    const saving = state.operations.replaceSelection(selectionRequest);
    expect(state.source.getSnapshot()).toBeUndefined();
    await expect(state.operations.inspectPolicy()).resolves.toEqual(savedPolicy());
    pending.resolve(savedSelection(4, selectionRequest.operatorProviderIds)); await saving;
    expect(state.source.getSnapshot()).toEqual(combined(savedPolicy(), savedSelection(4, selectionRequest.operatorProviderIds)));
    expect(commands.replaceSelection.mock.calls[0]![0].expectedRevision).toBe(2);
  });

  test("retains both canonical revisions and notifies even if the values change back", async () => {
    const { state, commands } = setup(); await state.source.refresh(); const changes = vi.fn(); state.source.subscribe(changes);
    commands.inspectPolicy.mockResolvedValue(savedPolicy(3, 8)); await state.source.refresh();
    commands.inspectPolicy.mockResolvedValue(savedPolicy(4, 4)); await state.source.refresh();
    expect(state.source.getSnapshot()).toEqual(combined(savedPolicy(4, 4)));
    commands.inspectSelection.mockResolvedValue(savedSelection(5, [])); await state.source.refresh();
    commands.inspectSelection.mockResolvedValue(savedSelection(6)); await state.source.refresh();
    expect(state.source.getSnapshot()).toEqual(combined(savedPolicy(4, 4), savedSelection(6)));
    expect(changes).toHaveBeenCalledTimes(4);
  });

  test("a read timeout releases its owner and never publishes an ignored late reply", async () => {
    vi.useFakeTimers(); const pending = deferred<ComputerDelegationPolicySnapshot>(); const commands = authority();
    commands.inspectPolicy.mockReturnValueOnce(pending.promise);
    const { state } = setup(commands); const read = state.source.refresh(); const check = expect(read).rejects.toThrow();
    await vi.advanceTimersByTimeAsync(15_000); await check;
    expect(state.source.getSnapshot()).toBeUndefined();
    commands.inspectPolicy.mockResolvedValue(savedPolicy(3, 12));
    await expect(state.source.refresh()).resolves.toEqual(combined(savedPolicy(3, 12)));
    pending.resolve(savedPolicy()); await Promise.resolve();
    expect(state.source.getSnapshot()).toEqual(combined(savedPolicy(3, 12)));
  });

  test("uncertain policy writes require a policy read; selection remains independently editable", async () => {
    vi.useFakeTimers(); const { state, commands } = setup(); await state.source.refresh();
    const pending = deferred<ComputerDelegationPolicySnapshot>(); commands.replacePolicy.mockReturnValueOnce(pending.promise);
    const write = state.operations.replacePolicy(policyRequest); const check = expect(write).rejects.toMatchObject({ state: "outcome_unknown" });
    await vi.advanceTimersByTimeAsync(15_000); await check;
    expect(state.source.getSnapshot()).toBeUndefined();
    await expect(state.operations.replacePolicy(policyRequest)).rejects.toMatchObject({ state: "outcome_unknown" });
    await state.operations.inspectSelection(); await state.operations.replaceSelection(selectionRequest);
    await expect(state.operations.replacePolicy(policyRequest)).rejects.toMatchObject({ state: "outcome_unknown" });
    commands.inspectPolicy.mockRejectedValueOnce(new Error("unavailable"));
    await expect(state.source.refresh()).rejects.toThrow();
    await expect(state.operations.replacePolicy(policyRequest)).rejects.toMatchObject({ state: "outcome_unknown" });
    commands.inspectPolicy.mockResolvedValue(savedPolicy(5, 12));
    await state.source.refresh(); pending.resolve(savedPolicy(3, 8)); await Promise.resolve();
    expect(state.source.getSnapshot()).toEqual(combined(savedPolicy(5, 12)));
    commands.replacePolicy.mockResolvedValue(savedPolicy(6, 8));
    await expect(state.operations.replacePolicy({ ...policyRequest, expectedRevision: 5 })).resolves.toEqual(savedPolicy(6, 8));
    expect(commands.replacePolicy).toHaveBeenCalledTimes(2);
  });

  test("composed client and state reconcile after transport ignores a save timeout", async () => {
    vi.useFakeTimers(); const owner = {};
    const policyWire = (revision: number, allowance: number) => ({ schema_id: "computer.delegation.policy.v1", revision,
      capability_name: "computer.execute", authority_profile_id: "computer.execute.policy.run_delegated.v1", policy_schema: createPolicySchema(),
      policy: { maximum_computer_allowance: allowance, maximum_delegation_lifetime_seconds: 600 } });
    const selectionWire = { schema_id: "response.construction.selection.v1", revision: 2, operator_provider_ids: ["fixture.filter"] };
    const client = { get: vi.fn(async (path: string) => path.includes("computer-delegation") ? policyWire(1, 4) : selectionWire),
      put: vi.fn(async () => new Promise(() => {})) };
    const operations = createRunControlsOperations(client as unknown as TrustedRouteClient, () => owner);
    const state = createRunControlsState(); live.push(state); state.setAuthority(operations); await state.source.refresh();
    const saving = state.operations.replacePolicy(policyRequest); const check = expect(saving).rejects.toMatchObject({ state: "outcome_unknown" });
    await vi.advanceTimersByTimeAsync(15_000); await check;
    client.get.mockImplementation(async (path) => path.includes("computer-delegation") ? policyWire(3, 8) : selectionWire);
    await expect(state.source.refresh()).resolves.toEqual(combined(savedPolicy(3, 8)));
    expect(client.put).toHaveBeenCalledTimes(1); expect(client.get).toHaveBeenCalledTimes(4);
  });

  test("authority replacement aborts old reads and cannot combine different authorities", async () => {
    const old = deferred<ComputerDelegationPolicySnapshot>(); const first = authority(); first.inspectPolicy.mockReturnValueOnce(old.promise);
    const { state } = setup(first); const reading = state.source.refresh(); const check = expect(reading).rejects.toThrow(); await Promise.resolve();
    const second = authority(savedPolicy(5, 16), savedSelection(6, [])); state.setAuthority(second);
    expect(first.inspectPolicy.mock.calls[0]![0]!.signal!.aborted).toBe(true);
    expect(state.source.getSnapshot()).toBeUndefined();
    await expect(state.source.refresh()).resolves.toEqual(combined(savedPolicy(5, 16), savedSelection(6, [])));
    old.resolve(savedPolicy()); await check;
    expect(state.source.getSnapshot()).toEqual(combined(savedPolicy(5, 16), savedSelection(6, [])));
  });

  test("authority replacement during write fences acknowledgement and queues new reads", async () => {
    const { state, commands } = setup(); await state.source.refresh();
    const old = deferred<ComputerDelegationPolicySnapshot>(); commands.replacePolicy.mockReturnValueOnce(old.promise);
    const write = state.operations.replacePolicy(policyRequest); const check = expect(write).rejects.toMatchObject({ state: "outcome_unknown" });
    const second = authority(savedPolicy(5, 16)); const fresh = deferred<ComputerDelegationPolicySnapshot>();
    second.inspectPolicy.mockReturnValueOnce(fresh.promise); state.setAuthority(second);
    expect(state.source.getSnapshot()).toBeUndefined();
    await expect(state.source.refresh()).rejects.toThrow("being saved"); await check;
    const reading = state.source.refresh(); fresh.resolve(savedPolicy(5, 16));
    await expect(reading).resolves.toEqual(combined(savedPolicy(5, 16)));
    expect(second.inspectPolicy).toHaveBeenCalledTimes(1);
    old.resolve(savedPolicy(3, 8)); await Promise.resolve();
    expect(state.source.getSnapshot()).toEqual(combined(savedPolicy(5, 16)));
  });

  test("captures operator lists before awaiting and preserves known CAS errors", async () => {
    const { state, commands } = setup(); await state.source.refresh();
    const input = { ...selectionRequest, operatorProviderIds: ["original"] };
    const pending = deferred<ResponseConstructionSelectionSnapshot>(); commands.replaceSelection.mockReturnValueOnce(pending.promise);
    const write = state.operations.replaceSelection(input); input.operatorProviderIds.push("changed");
    expect(commands.replaceSelection.mock.calls[0]![0].operatorProviderIds).toEqual(["original"]);
    pending.reject(new RunControlsMutationError("conflict"));
    await expect(write).rejects.toMatchObject({ state: "conflict" }); expect(state.source.getSnapshot()).toBeUndefined();
    await state.source.refresh(); await expect(state.operations.replaceSelection(selectionRequest)).resolves.toEqual(savedSelection(4, selectionRequest.operatorProviderIds));
  });

  test("pre-dispatch cancellation keeps saved projections and performs no update", async () => {
    const { state, commands } = setup(); await state.source.refresh(); const abort = new AbortController(); abort.abort();
    await expect(state.operations.replacePolicy({ ...policyRequest, signal: abort.signal })).rejects.toMatchObject({ state: "refused" });
    await expect(state.operations.replaceSelection({ ...selectionRequest, signal: abort.signal })).rejects.toMatchObject({ state: "refused" });
    expect(state.source.getSnapshot()).toEqual(combined()); expect(commands.replacePolicy).not.toHaveBeenCalled(); expect(commands.replaceSelection).not.toHaveBeenCalled();
  });

  test("broken subscribers cannot prevent a save, notifications or disposal", async () => {
    const { state } = setup(); await state.source.refresh(); const listener = vi.fn();
    state.source.subscribe(() => { throw new Error("view failed"); }); const subscription = state.source.subscribe(listener);
    await expect(state.operations.replacePolicy(policyRequest)).resolves.toEqual(savedPolicy(3, 8));
    expect(listener).toHaveBeenCalledTimes(2); subscription.dispose(); state.dispose();
    expect(state.source.getSnapshot()).toBeUndefined(); await expect(state.source.refresh()).rejects.toThrow();
    await expect(state.operations.replacePolicy(policyRequest)).rejects.toMatchObject({ state: "unavailable" });
    expect(listener).toHaveBeenCalledTimes(2);
  });

  test("dispose aborts pending writes and permanently prevents publication", async () => {
    const { state, commands } = setup(); await state.source.refresh();
    const pending = deferred<ResponseConstructionSelectionSnapshot>(); commands.replaceSelection.mockReturnValueOnce(pending.promise);
    const write = state.operations.replaceSelection(selectionRequest); const check = expect(write).rejects.toMatchObject({ state: "outcome_unknown" });
    state.dispose(); await check;
    expect(commands.replaceSelection.mock.calls[0]![0].signal!.aborted).toBe(true);
    pending.resolve(savedSelection(4)); await Promise.resolve(); const other = authority(); state.setAuthority(other);
    expect(state.source.getSnapshot()).toBeUndefined(); expect(other.inspectPolicy).not.toHaveBeenCalled(); expect(other.inspectSelection).not.toHaveBeenCalled();
  });
});


test("state owns immutable policy schema snapshots independently of caller mutation", async () => {
  const original = createPolicySnapshot(7);
  const commands = authority(original); const { state } = setup(commands);
  const saved = await state.operations.inspectPolicy();
  expect(saved.policySchema).toEqual(original.policySchema);
  expect(Object.isFrozen(saved.policySchema)).toBe(true);
  expect(Object.isFrozen(saved.policySchema.properties)).toBe(true);
  expect(Object.isFrozen(saved.policySchema.properties.maximum_computer_allowance)).toBe(true);
  expect(Object.isFrozen(saved.policySchema.required)).toBe(true);
  original.policySchema.title = "Changed later";
  original.policySchema.properties.maximum_computer_allowance.minimum = 2;
  original.policySchema.required.push("late_field"); original.policy.maximum_computer_allowance = 1;
  expect(saved.policySchema.title).toBe("Computer delegation");
  expect(saved.policySchema.properties.maximum_computer_allowance?.minimum).toBe(1);
  expect(saved.policySchema.properties.maximum_computer_allowance).not.toHaveProperty("maximum");
  expect(saved.policySchema.required).not.toContain("late_field");
  expect(saved.policy.maximum_computer_allowance).toBe(8);
});

test("state captures arbitrary policy request values before awaiting a mutation", async () => {
  const { state, commands } = setup(); await state.source.refresh();
  const pending = deferred<ComputerDelegationPolicySnapshot>(); commands.replacePolicy.mockReturnValueOnce(pending.promise);
  const input = { expectedRevision: 1, policy: { maximum_computer_allowance: 6, maximum_delegation_lifetime_seconds: 1200, extra_allowance: 50 } };
  const saving = state.operations.replacePolicy(input);
  input.policy.maximum_computer_allowance = 1; input.policy.extra_allowance = 1;
  const sent = commands.replacePolicy.mock.calls[0]![0];
  expect(sent.policy).toEqual({ maximum_computer_allowance: 6, maximum_delegation_lifetime_seconds: 1200, extra_allowance: 50 });
  expect(Object.isFrozen(sent.policy)).toBe(true);
  const acknowledged = createPolicySnapshot(3, { ...sent.policy });
  pending.resolve(acknowledged); await saving;
  acknowledged.policy.maximum_computer_allowance = 1;
  expect(state.source.getSnapshot()?.controls.computerAllowance).toBe(6);
});
