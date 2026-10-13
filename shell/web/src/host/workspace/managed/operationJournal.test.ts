import { afterEach, describe, expect, test } from "vitest";
import { managedOperationJournal, type ManagedOperationRecord } from "./operationJournal";
import { humanAttemptJournal } from "./humanAttemptJournal";
const id = "10000000-0000-0000-0000-000000000001";
const record: ManagedOperationRecord = { operation_id: id, context_id: id, conversation_id: id, action: "send" };
afterEach(() => localStorage.clear());
describe("content-free operation bookkeeping", () => {
  test("roundtrips only closed identifiers across a new reader and refuses duplicate dispatch identity", () => {
    managedOperationJournal(id, id).retain(record);
    expect(managedOperationJournal(id, id).read()).toEqual([record]);
    expect(() => managedOperationJournal(id, id).retain(record)).toThrow();
    managedOperationJournal(id, id).forget(id); expect(managedOperationJournal(id, id).read()).toEqual([]);
  });
  test("rejects corrupt or content-bearing persisted rows without repairing away unresolved records", () => {
    const journal = managedOperationJournal(id, id); journal.retain(record);
    const key = localStorage.key(0)!; localStorage.setItem(key, JSON.stringify([{ ...record, prompt: "Never accepted" }]));
    expect(() => journal.read()).toThrow(); expect(() => journal.retain({ ...record, operation_id: "20000000-0000-0000-0000-000000000002" })).toThrow();
    expect(localStorage.getItem(key)).toContain("Never accepted");
  });
  test("an unavailable browser store cannot claim retention", () => {
    const storage = { getItem: () => null, setItem: () => undefined } as unknown as Storage;
    expect(() => managedOperationJournal(id, id, storage).retain(record)).toThrow();
  });
  test("exact retirement refuses a changed record and preserves it for inspection", () => {
    const journal = managedOperationJournal(id, id); journal.retain(record);
    localStorage.setItem(localStorage.key(0)!, JSON.stringify({ ...record, action: "rename" }));
    expect(() => journal.forgetExact(record)).toThrow(); expect(journal.read()).toEqual([{ ...record, action: "rename" }]);
  });
  test("interleaved tab writes cannot replace another operation's retained identity", () => {
    const first = managedOperationJournal(id, id); const second = managedOperationJournal(id, id);
    first.retain(record); second.retain({ ...record, operation_id: "20000000-0000-0000-0000-000000000002" });
    first.forget(id);
    expect(second.read()).toEqual([{ ...record, operation_id: "20000000-0000-0000-0000-000000000002" }]);
  });
  test("human recovery stores only bounded attempt/context identities and rejects corrupt extra fields", () => {
    const journal = humanAttemptJournal(id, id); journal.retain(id);
    expect(humanAttemptJournal(id, id).read()).toEqual([id]);
    expect(JSON.parse(localStorage.getItem(localStorage.key(0)!)!)).toEqual({ attempt_id: id, context_id: id });
    localStorage.setItem(localStorage.key(0)!, JSON.stringify({ attempt_id: id, context_id: id, session: "Rejected" }));
    expect(() => journal.read()).toThrow();
  });
});
