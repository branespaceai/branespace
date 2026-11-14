import { afterEach, expect, test, vi } from "vitest";
import type { OperationalFailureOperations, OperationalStatusSnapshot } from "../../bridge/operational/types";
import { attentionCount, completePageIndex, currentAttentionIndex, dismissalKey, readAttentionIndex,
  readDismissedWarnings, saveDismissedWarnings } from "./attention";

const historyId = "a".repeat(64);
const page = (ids: readonly [string, number][], total = ids.length, nextCursor: string | null = null): OperationalStatusSnapshot => ({
  mode: total ? "alternate" : "normal", unresolvedCount: total, observedAt: "2026-11-11T12:00:00Z",
  failures: ids.map(([id, revision]) => ({ id, revision } as OperationalStatusSnapshot["failures"][number])),
  nextCursor, projection: { historyId, revision: 1 },
});
afterEach(() => { localStorage.clear(); vi.restoreAllMocks(); });

test("counts only current dismissed revisions and never subtracts resolved identities", () => {
  const current = page([["changed", 2], ["hidden", 1], ["new", 1]]);
  const dismissed = new Map([["changed", 1], ["hidden", 1], ["resolved", 9]]);
  expect(attentionCount(current, dismissed, completePageIndex(current))).toBe(2);
  expect(currentAttentionIndex(completePageIndex(current), current)).toBe(true);
  expect(currentAttentionIndex(completePageIndex(current), { ...current, projection: { historyId, revision: 2 } })).toBe(false);
  expect(currentAttentionIndex(completePageIndex(current), { ...current, projection: { historyId: "b".repeat(64), revision: 1 } })).toBe(false);
});

test("stores only exact opaque revisions under the connected history", () => {
  expect(saveDismissedWarnings(historyId, new Map([["warning", 2]]))).toBe(true);
  expect(readDismissedWarnings(historyId)).toEqual(new Map([["warning", 2]]));
  expect(readDismissedWarnings("b".repeat(64)).size).toBe(0);
  expect(saveDismissedWarnings(historyId, new Map())).toBe(true);
  expect(localStorage.getItem(dismissalKey(historyId))).toBeNull();
});

test.each(["{", "null", "{}", '[["id",0]]', '[["id",1],["id",2]]', '[["id",1,"extra"]]'])(
  "corrupt dismissal preference does not hide warnings: %s", value => {
    localStorage.setItem(dismissalKey(historyId), value);
    expect(readDismissedWarnings(historyId).size).toBe(0);
  });

test("blocked browser persistence is explicit and never becomes a backend mutation", () => {
  vi.spyOn(Storage.prototype, "setItem").mockImplementation(() => { throw new Error("blocked"); });
  expect(saveDismissedWarnings(historyId, new Map([["id", 1]]))).toBe(false);
});

test("reads only missing pages once and rejects a revision change between pages", async () => {
  const first = page([["a", 1]], 2, "second"), second = page([["b", 1]], 2);
  const readOperationalStatus = vi.fn().mockResolvedValue(second);
  const operations = { readOperationalStatus } as unknown as OperationalFailureOperations;
  const signal = new AbortController().signal;
  const index = await readAttentionIndex(operations, first, undefined, signal);
  expect([...index.revisions]).toEqual([["a", 1], ["b", 1]]);
  expect(readOperationalStatus).toHaveBeenCalledExactlyOnceWith("second", signal);
  readOperationalStatus.mockResolvedValue({ ...second, projection: { historyId, revision: 2 } });
  await expect(readAttentionIndex(operations, first, undefined, signal)).rejects.toThrow("changed");
});

test("rejects repeated, incomplete and aborted page reads", async () => {
  const first = page([["a", 1]], 2, "second"), readOperationalStatus = vi.fn().mockResolvedValue(first);
  const operations = { readOperationalStatus } as unknown as OperationalFailureOperations;
  const controller = new AbortController();
  await expect(readAttentionIndex(operations, first, undefined, controller.signal)).rejects.toThrow("Repeated");
  await expect(readAttentionIndex(operations, page([["a", 1]], 2), undefined, controller.signal)).rejects.toThrow("incomplete");
  readOperationalStatus.mockClear(); controller.abort();
  await expect(readAttentionIndex(operations, first, undefined, controller.signal)).rejects.toMatchObject({ name: "AbortError" });
  expect(readOperationalStatus).not.toHaveBeenCalled();
});
