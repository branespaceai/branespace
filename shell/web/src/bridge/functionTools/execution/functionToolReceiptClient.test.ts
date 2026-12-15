// @vitest-environment node
import { expect, test, vi } from "vitest";
import { TEXT_FUNCTION_TOOLS, CONTEXTUAL_FUNCTION_TOOLS, OPTIONAL_CONTEXT_FUNCTION_TOOLS, INSTRUCTION_CONTEXT_FUNCTION_TOOLS } from "../../../contracts/functionTools/functionTools";
import {
  receiptId,
  receiptPage,
  receiptPageResponse,
  receiptTurn,
} from "../../../../test-support/functionToolReceipts";
import { createFunctionToolReceiptOperations } from "./functionToolReceiptClient";
import type { TrustedRouteClient } from "../../transport/trustedRouteClient";

function fixture() {
  const get = vi
    .fn<TrustedRouteClient["get"]>()
    .mockResolvedValue(receiptPageResponse());
  const mutation = vi.fn(() => {
    throw new Error("A receipt read attempted a mutation");
  });
  const client: TrustedRouteClient = {
    get,
    post: mutation,
    put: mutation,
    delete: mutation,
    postBinary: mutation,
    postWithoutBody: mutation,
  };
  return {
    get,
    mutation,
    operations: createFunctionToolReceiptOperations(client),
  };
}
const query = { sessionId: receiptTurn.sessionId, turnId: receiptTurn.turnId };

test.each([TEXT_FUNCTION_TOOLS, CONTEXTUAL_FUNCTION_TOOLS, OPTIONAL_CONTEXT_FUNCTION_TOOLS, INSTRUCTION_CONTEXT_FUNCTION_TOOLS])(
  "reads only metadata for %s and distinguishes unknown from failed", async (executionProfile) => {
  const f = fixture();
  f.get.mockResolvedValueOnce({ ...receiptPageResponse(), execution_profile: executionProfile });
  expect(await f.operations.getTurnReceipts(query)).toEqual({ ...receiptPage, executionProfile });
  expect(f.get).toHaveBeenCalledWith(
    `/api/v1/agent-sessions/${query.sessionId}/turns/${query.turnId}/tool-receipts?after_sequence=0&page_limit=32`,
    { signal: undefined, maxResponseBytes: 262_144 },
  );
  const unknown = {
    ...receiptPageResponse(),
    state: "outcome_unknown",
    run_classification: "outcome_unknown",
    items: [],
    known_attempt_count: 0,
    known_unsuccessful_count: 0,
    completed_with_tool_limitations: false,
  };
  f.get.mockResolvedValueOnce(unknown);
  const result = await f.operations.getTurnReceipts(query);
  expect(result.runClassification).toBe("outcome_unknown");
  expect(result.knownUnsuccessfulCount).toBe(0);
  expect(result.items).toEqual([]);
  const rejected = receiptPageResponse();
  Object.assign(rejected.items[0]!, {
    move_id: null,
    settled_at: null,
    rejected_at: rejected.items[0]!.observed_at,
    stage: "proposal",
  });
  f.get.mockResolvedValueOnce(rejected);
  expect(
    (await f.operations.getTurnReceipts(query)).items[0]?.rejectedAt,
  ).not.toBeNull();
  expect(f.mutation).not.toHaveBeenCalled();
});

test("accepts a whole-second settlement in the reservation event's second", async () => {
  const f = fixture();
  const page = receiptPageResponse();
  const row = page.items[0]!;
  row.observed_at = "2026-09-08T10:01:00.694Z";
  row.settled_at = "2026-09-08T10:01:00Z";
  f.get.mockResolvedValueOnce(page);
  expect((await f.operations.getTurnReceipts(query)).items[0]).toMatchObject({
    observedAt: row.observed_at, settledAt: row.settled_at,
  });
});

test("rejects foreign, unbounded, impossible and secret-bearing receipt projections", async () => {
  const f = fixture();
  const base = receiptPageResponse();
  const row = base.items[0]!;
  const observed = { ...row, observed_at: "2026-09-08T10:01:00.694001Z" };
  const invalid = [
    { ...base, turn_id: receiptId(40) },
    { ...base, session_id: receiptId(40) },
    { ...base, raw_result: "private" },
    { ...base, items: [{ ...row, arguments: "private" }] },
    { ...base, items: [{ ...row, settlement: "outcome_unknown" }] },
    { ...base, items: [{ ...row, settled_at: null }] },
    { ...base, items: [{ ...row, settled_at: "2026-09-08T10:00:59Z" }] },
    { ...base, items: [{ ...observed, settled_at: "2026-09-08T10:01:00.694Z" }] },
    { ...base, items: [{ ...observed, move_id: null, settled_at: null, rejected_at: "2026-09-08T10:01:00Z" }] },
    { ...base, known_unsuccessful_count: 0 },
    { ...base, completed_with_tool_limitations: false },
    { ...base, items: [row, row] },
    { ...base, next_after_sequence: 1 },
    { ...base, execution_profile: "legacy.profile" },
    { ...base, run_id: null },
    { ...base, items: Array.from({ length: 33 }, () => row) },
  ];
  for (const value of invalid) {
    f.get.mockResolvedValueOnce(value);
    await expect(f.operations.getTurnReceipts(query)).rejects.toThrow();
  }
  await expect(
    f.operations.getTurnReceipts({ ...query, afterSequence: 81 }),
  ).rejects.toThrow();
});

test("invalid queries never dispatch and an unavailable read is never retried", async () => {
  const f = fixture();
  for (const invalid of [
    { pageLimit: 65 },
    { pageLimit: 0 },
    { pageLimit: 1.5 },
    { afterSequence: -1 },
    { afterSequence: Number.MAX_SAFE_INTEGER + 1 },
    { turnId: "../other" },
  ]) {
    await expect(
      f.operations.getTurnReceipts({ ...query, ...invalid }),
    ).rejects.toThrow();
  }
  expect(f.get).not.toHaveBeenCalled();
  f.get.mockRejectedValueOnce(new Error("unavailable"));
  await expect(f.operations.getTurnReceipts(query)).rejects.toThrow(
    "unavailable",
  );
  expect(f.get).toHaveBeenCalledTimes(1);
});

test("native activity is bounded metadata and unknown outcomes cannot become success", async () => {
  const f = fixture();
  const native = { kind: "web_search", succeeded: 1, unsuccessful: 0, unresolved: 0 };
  f.get.mockResolvedValueOnce({ ...receiptPageResponse(), native_tool_activity: [native] });
  expect((await f.operations.getTurnReceipts(query)).nativeToolActivity).toEqual([native]);
  const base = { ...receiptPageResponse(), state: "outcome_unknown", run_classification: "outcome_unknown",
    completed_with_tool_limitations: false };
  const pending = { ...native, succeeded: 0, unresolved: 1 };
  f.get.mockResolvedValueOnce({ ...base, native_tool_activity: [pending] });
  expect((await f.operations.getTurnReceipts(query)).nativeToolActivity).toEqual([pending]);
  for (const invalid of [
    { ...base, native_tool_activity: [{ ...native, kind: "model_inference" }] },
    { ...base, native_tool_activity: [{ ...native, arguments: "private" }] },
    { ...base, native_tool_activity: [native, native] },
    { ...base, native_tool_activity: Array(5).fill(native) },
    { ...base, native_tool_activity: [{ ...native, succeeded: -1 }] },
    { ...base, native_tool_activity: [{ ...native, succeeded: 0 }] },
    { ...base, native_tool_activity: [{ ...native, succeeded: 1.5 }] },
    { ...base, native_tool_activity: [{ ...native, succeeded: Number.MAX_SAFE_INTEGER }] },
    { ...base, native_tool_activity: [{ ...pending, unresolved: 2 }] },
    { ...base, native_tool_activity: [pending, { ...pending, kind: "image_generation" }] },
    { ...receiptPageResponse(), native_tool_activity: [pending] },
    { ...receiptPageResponse(), native_tool_activity: [{ ...native, unsuccessful: 1 }] },
  ]) {
    f.get.mockResolvedValueOnce(invalid);
    await expect(f.operations.getTurnReceipts(query)).rejects.toThrow();
  }
  expect(f.mutation).not.toHaveBeenCalled();
});
