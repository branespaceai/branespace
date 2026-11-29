import { webcrypto } from "node:crypto";
import { afterEach, beforeEach, expect, test, vi } from "vitest";
import { FUNCTION_TOOL_FAMILY } from "../../../contracts/functionTools/functionTools";
import { acceptedReceipt, acceptedSubmission, APPROVAL, coordinates, deferred, fixture, GENERATION,
  id, initialResponse, meta, NOW, PRESET, recoveryFixture, REVISION, ROOT, SESSION, TURN } from "./functionToolRunClient.test.fixture";

const INPUT = id(70), ROUTER = "preset_" + "4".repeat(32);
const cleanup: (() => void)[] = [];
beforeEach(() => { vi.useFakeTimers(); vi.setSystemTime(new Date(NOW)); vi.stubGlobal("crypto", webcrypto); });
afterEach(() => { cleanup.splice(0).forEach(close => close()); vi.useRealTimers(); vi.unstubAllGlobals(); });

function queue(routed = false): any {
  return { control: { session_id: SESSION }, steering_turn_id: null, items: [{ input_id: INPUT, session_id: SESSION,
    mode: "queue", state: "running", turn_id: TURN, command: {
      ...(routed ? { router_profile_id: ROUTER } : { preset_id: PRESET }), expected_revision: REVISION,
      computer_allowance: 1, delegation_lifetime_seconds: 600, goal: [{ type: "text", text: "Use the selected tool." }],
    } }] };
}
function route(): any {
  return { schema_id: "conversation.routing_submission.v1", schema_version: 1, attempt_id: id(71), session_id: SESSION,
    router_profile_id: ROUTER, router_profile_revision: REVISION, revision: 5, state: "submitted", reason_code: null,
    selected_target: { alias: "agent", family: FUNCTION_TOOL_FAMILY, preset_id: PRESET, preset_revision: REVISION },
    router_invocation_id: id(72), classifier_invocation_id: null, submission: acceptedSubmission() };
}

test.each([false, true])("queued handoff reaches signed tool approval without resubmission (routed=%s)", async routed => {
  const f = await fixture(); cleanup.push(() => f.session.invalidate());
  f.setQueueResponse(async () => queue(routed));
  f.setReceiptResponse(async () => acceptedReceipt());
  f.setRoutingResponse(async () => route());
  f.running();
  await expect(f.ops.observeInitial(coordinates)).rejects.toThrow("unavailable");
  expect(await f.ops.recoverQueuedTurn!(coordinates)).toBe("attached");
  expect((await f.ops.observeInitial(coordinates)).toolPresenterReady).toBe(true);
  expect((await f.ops.observeOperation(coordinates)).review?.reviewId).toBe(APPROVAL);
  const receipt = f.requests.find(r => r.url.pathname.endsWith("/submission"))!;
  expect(receipt.headers.get("Idempotency-Key")).toBe(`pending-input-${INPUT}`);
  expect(receipt.headers.get("Branespace-Presenter-Session-Id")).toBe(ROOT);
  expect(f.requests.filter(r => r.method !== "GET").map(r => r.url.pathname)).toEqual([
    expect.stringMatching(/function-tool-operation-approval\/presenter-session$/),
  ]);
  const before = f.requests.length;
  expect(await f.ops.recoverQueuedTurn!(coordinates)).toBe("attached");
  expect(f.requests).toHaveLength(before);
  await expect(f.other.recoverQueuedTurn!(coordinates)).rejects.toThrow("unavailable");
  expect(f.requests).toHaveLength(before);
  expect(await f.ops.decideOperation({ ...coordinates, reviewId: APPROVAL, decision: "approve" })).toBe("approved");
  const decisions = f.requests.filter(r => r.url.pathname.endsWith(`/${APPROVAL}/approve`));
  expect(decisions).toHaveLength(1);
  expect(decisions[0]!.body.presenter_proof.mac).toMatch(/^hmac-sha256:[0-9a-f]{64}$/);
  expect(f.requests.some(r => r.method === "POST" && /\/(function-tool-turns|routing-turns)$/.test(r.url.pathname))).toBe(false);
});

test("routing adoption works before the queue has copied the accepted turn ID", async () => {
  const f = await fixture(); cleanup.push(() => f.session.invalidate());
  const value = queue(true); value.items[0].turn_id = null; value.items[0].state = "dispatching";
  f.setQueueResponse(async () => value); f.setRoutingResponse(async () => route());
  expect(await f.ops.recoverQueuedTurn!(coordinates)).toBe("attached");
  expect((await f.ops.observeInitial(coordinates)).review).not.toBeNull();
});

test("pending receipts remain non-actionable and may be read again without a new submission", async () => {
  const f = await fixture(); cleanup.push(() => f.session.invalidate());
  f.setQueueResponse(async () => queue());
  expect(await f.ops.recoverQueuedTurn!(coordinates)).toBe("pending");
  await expect(f.ops.observeInitial(coordinates)).rejects.toThrow("unavailable");
  f.setReceiptResponse(async () => acceptedReceipt());
  expect(await f.ops.recoverQueuedTurn!(coordinates)).toBe("attached");
  expect(f.requests.every(r => r.method === "GET")).toBe(true);
});

test.each(["empty", "other turn", "steering", "held"])("a %s queue supplies no approval handoff for this turn", async kind => {
  const f = await fixture(); cleanup.push(() => f.session.invalidate());
  const value = queue();
  if (kind === "empty") value.items = [];
  if (kind === "other turn") value.items[0].turn_id = id(98);
  if (kind === "steering") value.items[0].mode = "steer";
  if (kind === "held") value.items[0].state = "held";
  f.setQueueResponse(async () => value);
  expect(await f.ops.recoverQueuedTurn!(coordinates)).toBe("unattached");
  await expect(f.ops.observeInitial(coordinates)).rejects.toThrow("unavailable");
  expect(f.requests.some(r => r.url.pathname.endsWith("/submission"))).toBe(false);
  expect(f.requests.every(r => r.method === "GET")).toBe(true);
});

test.each(["foreign session", "foreign item", "invalid mode", "invalid state", "invalid turn", "ambiguous", "unbounded", "wrong profile", "wrong revision", "wrong receipt turn"])(
  "rejects %s instead of granting approval custody", async fault => {
    const f = await fixture(); cleanup.push(() => f.session.invalidate());
    const value = queue(), receipt = acceptedReceipt();
    if (fault === "foreign session") value.control.session_id = id(98);
    if (fault === "foreign item") value.items[0].session_id = id(98);
    if (fault === "invalid mode") delete value.items[0].mode;
    if (fault === "invalid state") value.items[0].state = "unknown";
    if (fault === "invalid turn") value.items[0].turn_id = "invalid";
    if (fault === "ambiguous") value.items.push(structuredClone(value.items[0]));
    if (fault === "unbounded") value.items = Array(17).fill(value.items[0]);
    if (fault === "wrong profile") receipt.submission.turn.selection.preset_id = ROUTER;
    if (fault === "wrong revision") receipt.submission.turn.selection.preset_revision = "rev_" + "5".repeat(32);
    if (fault === "wrong receipt turn") receipt.submission.turn.turn_id = id(98);
    f.setQueueResponse(async () => value); f.setReceiptResponse(async () => receipt);
    await expect(f.ops.recoverQueuedTurn!(coordinates)).rejects.toThrow();
    await expect(f.ops.observeInitial(coordinates)).rejects.toThrow("unavailable");
    expect(f.requests.every(r => r.method === "GET")).toBe(true);
  });

test.each(["router", "revision", "destination", "ordinary target"])("rejects changed routed %s", async fault => {
  const f = await fixture(); cleanup.push(() => f.session.invalidate());
  const receipt = route();
  if (fault === "router") receipt.router_profile_id = PRESET;
  if (fault === "revision") receipt.router_profile_revision = "rev_" + "5".repeat(32);
  if (fault === "destination") receipt.selected_target.preset_id = ROUTER;
  if (fault === "ordinary target") receipt.selected_target.family = "agent.run.composition_preset.model_only.v1";
  f.setQueueResponse(async () => queue(true)); f.setRoutingResponse(async () => receipt);
  await expect(f.ops.recoverQueuedTurn!(coordinates)).rejects.toThrow();
  await expect(f.ops.observeInitial(coordinates)).rejects.toThrow("unavailable");
  expect(f.requests.every(r => r.method === "GET")).toBe(true);
});

test("the initial challenge must match captured controls, not current defaults", async () => {
  const f = await fixture(); cleanup.push(() => f.session.invalidate());
  const value = queue(); value.items[0].command.computer_allowance = 2;
  f.setQueueResponse(async () => value); f.setReceiptResponse(async () => acceptedReceipt());
  expect(await f.ops.recoverQueuedTurn!(coordinates)).toBe("attached");
  await expect(f.ops.observeInitial(coordinates)).rejects.toThrow();
  await expect(f.ops.observeOperation(coordinates)).rejects.toThrow();
  expect(f.requests.every(r => r.method === "GET")).toBe(true);
});

test.each(["queue", "receipt"])("late %s response cannot restore cleared, changed, or aborted custody", async stage => {
  for (const change of ["view", "host", "parent", "generation", "abort"] as const) {
    const f = recoveryFixture(); cleanup.push(() => f.host.clear());
    const gate = deferred<unknown>(), abort = new AbortController();
    f.client.get.mockImplementation(async path => path.endsWith("/inputs")
      ? stage === "queue" ? gate.promise : queue()
      : stage === "receipt" ? gate.promise : acceptedReceipt());
    const pending = f.ops.recoverQueuedTurn!({ ...coordinates, signal: abort.signal });
    for (let i = 0; i < 8; i++) await Promise.resolve();
    if (change === "view") f.ops.clear();
    if (change === "host") f.host.clear();
    if (change === "parent") f.current.mockReturnValue({ metadata: { ...meta, presenterSessionId: id(99) }, generation: GENERATION });
    if (change === "generation") f.current.mockReturnValue({ metadata: meta, generation: id(99) });
    if (change === "abort") abort.abort();
    const rejected = expect(pending).rejects.toThrow();
    gate.resolve(stage === "queue" ? queue() : acceptedReceipt()); await rejected;
    await expect(f.ops.observeInitial(coordinates)).rejects.toThrow("unavailable");
    expect(f.client.post).not.toHaveBeenCalled();
  }
});

test("four views recover concurrently without mixing session, turn, or receipt identities", async () => {
  const f = recoveryFixture(); cleanup.push(() => f.host.clear());
  const views = Array.from({ length: 4 }, (_, i) => ({ sessionId: id(100 + i), turnId: id(110 + i), inputId: id(120 + i),
    ops: f.host.bindView({ moduleId: "agentic", viewId: `view-${i}` }) }));
  f.client.get.mockImplementation(async (path, options) => {
    const view = views.find(v => path.includes(v.sessionId))!;
    if (path.endsWith("/inputs")) {
      const value = queue(); value.control.session_id = view.sessionId;
      Object.assign(value.items[0], { session_id: view.sessionId, turn_id: view.turnId, input_id: view.inputId }); return value;
    }
    if (path.endsWith("/submission")) {
      expect(options?.headers?.["Idempotency-Key"]).toBe(`pending-input-${view.inputId}`);
      const receipt = acceptedReceipt(); Object.assign(receipt.submission.turn, { session_id: view.sessionId, turn_id: view.turnId }); return receipt;
    }
    return { ...initialResponse(), state: "running", session_id: view.sessionId, turn_id: view.turnId,
      job_id: null, run_id: null, tool_presenter_ready: false, prepare_result: null, rendering: null };
  });
  expect(await Promise.all(views.map(view => view.ops.recoverQueuedTurn!(view)))).toEqual(Array(4).fill("attached"));
  await Promise.all(views.map(view => view.ops.observeInitial(view)));
  for (let i = 0; i < views.length; i++)
    await expect(views[i]!.ops.recoverQueuedTurn!(views[(i + 1) % 4]!)).rejects.toThrow("unavailable");
  expect(f.client.post).not.toHaveBeenCalled();
});

test("an aborted handoff cannot block the next turn or clear its in-flight attachment", async () => {
  const f = recoveryFixture(); cleanup.push(() => f.host.clear());
  const oldQueue = deferred<unknown>(), nextQueue = deferred<unknown>(), abort = new AbortController();
  let reads = 0;
  const next = { ...coordinates, turnId: id(98) };
  f.client.get.mockImplementation(async path => {
    if (path.endsWith("/inputs")) return ++reads === 1 ? oldQueue.promise : nextQueue.promise;
    const receipt = acceptedReceipt(); receipt.submission.turn.turn_id = next.turnId; return receipt;
  });
  const old = f.ops.recoverQueuedTurn!({ ...coordinates, signal: abort.signal });
  const rejected = expect(old).rejects.toThrow("unavailable");
  abort.abort();
  const recovered = f.ops.recoverQueuedTurn!(next);
  const attached = expect(recovered).resolves.toBe("attached");
  oldQueue.resolve(queue()); await rejected;
  // Old cleanup must not unlock another attachment while the new one is pending.
  await expect(f.ops.recoverQueuedTurn!(next)).rejects.toThrow("unavailable");
  expect(reads).toBe(2);
  const value = queue(); value.items[0].turn_id = next.turnId; nextQueue.resolve(value);
  await attached;
  await expect(f.ops.observeInitial(coordinates)).rejects.toThrow("unavailable");
  expect(await f.ops.recoverQueuedTurn!(next)).toBe("attached");
  expect(f.client.post).not.toHaveBeenCalled();
});
