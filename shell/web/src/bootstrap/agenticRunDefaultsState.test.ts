import { afterEach, describe, expect, test, vi } from "vitest";
import { AgenticRunDefaultsMutationError, type AgenticRunDefaultsOperations, type AgenticRunDefaultsSnapshot } from "../contracts/agents/agenticRunDefaults";
import { createAgenticRunDefaultsState } from "./agenticRunDefaultsState";
import { createAgenticRunDefaultsOperations } from "../bridge/agents/agenticRunDefaultsClient";
import type { TrustedRouteClient } from "../bridge/transport/trustedRouteClient";

const saved = (revision = 1, allowance = 4): AgenticRunDefaultsSnapshot => ({ revision,
  defaults: { computerAllowance: allowance, delegationLifetimeSeconds: 600, responseOperators: ["fixture.filter"] } });
const request = { expectedRevision: 1, defaults: saved(2, 8).defaults };
const live: ReturnType<typeof createAgenticRunDefaultsState>[] = [];
afterEach(() => { for (const state of live.splice(0)) state.dispose(); vi.useRealTimers(); vi.restoreAllMocks(); });
function deferred<T>() { let resolve!: (value: T) => void; let reject!: (error: unknown) => void;
  return { promise: new Promise<T>((yes, no) => { resolve = yes; reject = no; }), resolve, reject }; }
function authority(value = saved()) {
  return { inspectAgenticRunDefaults: vi.fn<AgenticRunDefaultsOperations["inspectAgenticRunDefaults"]>(async () => value),
    replaceAgenticRunDefaults: vi.fn<AgenticRunDefaultsOperations["replaceAgenticRunDefaults"]>(async () => saved(2, 8)) };
}
function setup(commands = authority()) {
  const state = createAgenticRunDefaultsState(); live.push(state); state.setAuthority(commands);
  return { state, commands };
}

describe("shared Agentic run-defaults projection", () => {
  test("coalesces initial reads, isolates a subscriber cancellation and owns immutable copies", async () => {
    const pending = deferred<AgenticRunDefaultsSnapshot>(); const commands = authority();
    commands.inspectAgenticRunDefaults.mockReturnValueOnce(pending.promise);
    const { state } = setup(commands); const abort = new AbortController();
    const first = state.source.refresh({ signal: abort.signal }); const check = expect(first).rejects.toMatchObject({ name: "AbortError" });
    const second = state.operations.inspectAgenticRunDefaults(); abort.abort(); await check;
    const original = saved(); pending.resolve(original);
    const result = await second;
    expect(commands.inspectAgenticRunDefaults).toHaveBeenCalledTimes(1);
    expect(commands.inspectAgenticRunDefaults.mock.calls[0]![0]!.signal!.aborted).toBe(false);
    (original.defaults.responseOperators as string[]).push("changed");
    expect(state.source.getSnapshot()).toEqual(saved()); expect(result).toEqual(saved());
    expect(Object.isFrozen(result.defaults.responseOperators)).toBe(true);
  });

  test("write excludes refresh and supersedes an older read even if it ignores abort", async () => {
    const { state, commands } = setup(); await state.source.refresh();
    const old = deferred<AgenticRunDefaultsSnapshot>(); commands.inspectAgenticRunDefaults.mockReturnValueOnce(old.promise);
    const read = state.source.refresh(); const readCheck = expect(read).rejects.toThrow();
    await Promise.resolve();
    const write = deferred<AgenticRunDefaultsSnapshot>(); commands.replaceAgenticRunDefaults.mockReturnValueOnce(write.promise);
    const saving = state.operations.replaceAgenticRunDefaults(request);
    expect(state.source.getSnapshot()).toBeUndefined();
    await expect(state.source.refresh()).rejects.toThrow("being saved");
    await expect(state.operations.replaceAgenticRunDefaults(request)).rejects.toMatchObject({ state: "unavailable" });
    expect(commands.inspectAgenticRunDefaults).toHaveBeenCalledTimes(2);
    expect(commands.replaceAgenticRunDefaults).toHaveBeenCalledTimes(1);
    write.resolve(saved(2, 8)); await expect(saving).resolves.toEqual(saved(2, 8));
    old.resolve(saved()); await readCheck;
    expect(state.source.getSnapshot()).toEqual(saved(2, 8));
  });

  test("a read timeout releases its owner and never publishes an ignored late reply", async () => {
    vi.useFakeTimers(); const pending = deferred<AgenticRunDefaultsSnapshot>(); const commands = authority();
    commands.inspectAgenticRunDefaults.mockReturnValueOnce(pending.promise);
    const { state } = setup(commands); const read = state.source.refresh(); const check = expect(read).rejects.toThrow();
    await vi.advanceTimersByTimeAsync(15_000); await check;
    expect(state.source.getSnapshot()).toBeUndefined();
    commands.inspectAgenticRunDefaults.mockResolvedValue(saved(3, 12));
    await expect(state.source.refresh()).resolves.toEqual(saved(3, 12));
    pending.resolve(saved()); await Promise.resolve();
    expect(state.source.getSnapshot()).toEqual(saved(3, 12));
  });

  test("an ignored write timeout stays unknown until a fresh authoritative read and cannot publish late", async () => {
    vi.useFakeTimers(); const { state, commands } = setup(); await state.source.refresh();
    const pending = deferred<AgenticRunDefaultsSnapshot>(); commands.replaceAgenticRunDefaults.mockReturnValueOnce(pending.promise);
    const write = state.operations.replaceAgenticRunDefaults(request); const check = expect(write).rejects.toMatchObject({ state: "outcome_unknown" });
    await vi.advanceTimersByTimeAsync(15_000); await check;
    expect(state.source.getSnapshot()).toBeUndefined();
    await expect(state.operations.replaceAgenticRunDefaults(request)).rejects.toMatchObject({ state: "outcome_unknown" });
    commands.inspectAgenticRunDefaults.mockRejectedValueOnce(new Error("unavailable"));
    await expect(state.source.refresh()).rejects.toThrow();
    await expect(state.operations.replaceAgenticRunDefaults(request)).rejects.toMatchObject({ state: "outcome_unknown" });
    commands.inspectAgenticRunDefaults.mockResolvedValue(saved(3, 12));
    await state.source.refresh(); pending.resolve(saved(2, 8)); await Promise.resolve();
    expect(state.source.getSnapshot()).toEqual(saved(3, 12));
    commands.replaceAgenticRunDefaults.mockResolvedValue(saved(4, 8));
    await expect(state.operations.replaceAgenticRunDefaults({ ...request, expectedRevision: 3 })).resolves.toEqual(saved(4, 8));
    expect(commands.replaceAgenticRunDefaults).toHaveBeenCalledTimes(2);
  });

  test("the composed client and state can reread after a transport ignores the save timeout", async () => {
    vi.useFakeTimers(); const owner = {};
    const wire = (revision: number, allowance: number) => ({ schema_id: "agent.run.defaults.v1", revision,
      defaults: { computer_allowance: allowance, delegation_lifetime_seconds: 600, response_operators: ["fixture.filter"] } });
    const client = { get: vi.fn(async () => wire(1, 4)), put: vi.fn(async () => new Promise(() => {})) };
    const operations = createAgenticRunDefaultsOperations(client as unknown as TrustedRouteClient, () => owner);
    const state = createAgenticRunDefaultsState(); live.push(state); state.setAuthority(operations);
    await state.source.refresh();
    const saving = state.operations.replaceAgenticRunDefaults(request);
    const check = expect(saving).rejects.toMatchObject({ state: "outcome_unknown" });
    await vi.advanceTimersByTimeAsync(15_000); await check;
    client.get.mockResolvedValue(wire(2, 8));
    await expect(state.source.refresh()).resolves.toEqual(saved(2, 8));
    expect(client.put).toHaveBeenCalledTimes(1); expect(client.get).toHaveBeenCalledTimes(2);
  });

  test("authority replacement aborts old reads and only publishes the new authority's snapshot", async () => {
    const old = deferred<AgenticRunDefaultsSnapshot>(); const first = authority(); first.inspectAgenticRunDefaults.mockReturnValueOnce(old.promise);
    const { state } = setup(first); const reading = state.source.refresh(); const check = expect(reading).rejects.toThrow();
    await Promise.resolve();
    const second = authority(saved(5, 16)); state.setAuthority(second);
    expect(first.inspectAgenticRunDefaults.mock.calls[0]![0]!.signal!.aborted).toBe(true);
    await expect(state.source.refresh()).resolves.toEqual(saved(5, 16));
    old.resolve(saved()); await check;
    expect(state.source.getSnapshot()).toEqual(saved(5, 16));
  });

  test("authority replacement during a write fences the old acknowledgement and queues one new read", async () => {
    const { state, commands } = setup(); await state.source.refresh();
    const old = deferred<AgenticRunDefaultsSnapshot>(); commands.replaceAgenticRunDefaults.mockReturnValueOnce(old.promise);
    const write = state.operations.replaceAgenticRunDefaults(request); const check = expect(write).rejects.toMatchObject({ state: "outcome_unknown" });
    const second = authority(saved(5, 16)); const fresh = deferred<AgenticRunDefaultsSnapshot>();
    second.inspectAgenticRunDefaults.mockReturnValueOnce(fresh.promise); state.setAuthority(second);
    expect(state.source.getSnapshot()).toBeUndefined();
    await expect(state.source.refresh()).rejects.toThrow("being saved");
    await check;
    const reading = state.source.refresh(); fresh.resolve(saved(5, 16));
    await expect(reading).resolves.toEqual(saved(5, 16));
    expect(second.inspectAgenticRunDefaults).toHaveBeenCalledTimes(1);
    old.resolve(saved(2, 8)); await Promise.resolve();
    expect(state.source.getSnapshot()).toEqual(saved(5, 16));
  });

  test("captures a write's operator list before awaiting and preserves known CAS errors", async () => {
    const { state, commands } = setup(); await state.source.refresh();
    const input = { ...request, defaults: { ...request.defaults, responseOperators: ["original"] } };
    const pending = deferred<AgenticRunDefaultsSnapshot>(); commands.replaceAgenticRunDefaults.mockReturnValueOnce(pending.promise);
    const write = state.operations.replaceAgenticRunDefaults(input); input.defaults.responseOperators.push("changed");
    expect(commands.replaceAgenticRunDefaults.mock.calls[0]![0].defaults.responseOperators).toEqual(["original"]);
    pending.reject(new AgenticRunDefaultsMutationError("conflict"));
    await expect(write).rejects.toMatchObject({ state: "conflict" }); expect(state.source.getSnapshot()).toBeUndefined();
    await state.source.refresh(); await expect(state.operations.replaceAgenticRunDefaults(request)).resolves.toEqual(saved(2, 8));
  });

  test("cancellation before a write keeps the saved projection and performs no update", async () => {
    const { state, commands } = setup(); await state.source.refresh();
    const abort = new AbortController(); abort.abort();
    await expect(state.operations.replaceAgenticRunDefaults({ ...request, signal: abort.signal })).rejects.toMatchObject({ state: "refused" });
    expect(state.source.getSnapshot()).toEqual(saved()); expect(commands.replaceAgenticRunDefaults).not.toHaveBeenCalled();
  });

  test("a broken subscriber cannot prevent a save, other notifications or disposal", async () => {
    const { state } = setup(); await state.source.refresh();
    const listener = vi.fn(); state.source.subscribe(() => { throw new Error("view failed"); });
    const subscription = state.source.subscribe(listener);
    await expect(state.operations.replaceAgenticRunDefaults(request)).resolves.toEqual(saved(2, 8));
    expect(listener).toHaveBeenCalledTimes(2); subscription.dispose(); state.dispose();
    expect(state.source.getSnapshot()).toBeUndefined();
    await expect(state.source.refresh()).rejects.toThrow();
    await expect(state.operations.replaceAgenticRunDefaults(request)).rejects.toMatchObject({ state: "unavailable" });
    expect(listener).toHaveBeenCalledTimes(2);
  });

  test("dispose aborts a pending write and permanently prevents publication", async () => {
    const { state, commands } = setup(); await state.source.refresh();
    const pending = deferred<AgenticRunDefaultsSnapshot>(); commands.replaceAgenticRunDefaults.mockReturnValueOnce(pending.promise);
    const write = state.operations.replaceAgenticRunDefaults(request); const check = expect(write).rejects.toMatchObject({ state: "outcome_unknown" });
    state.dispose(); await check;
    expect(commands.replaceAgenticRunDefaults.mock.calls[0]![0].signal!.aborted).toBe(true);
    pending.resolve(saved(2, 8)); await Promise.resolve();
    const other = authority(); state.setAuthority(other);
    expect(state.source.getSnapshot()).toBeUndefined(); expect(other.inspectAgenticRunDefaults).not.toHaveBeenCalled();
  });
});
