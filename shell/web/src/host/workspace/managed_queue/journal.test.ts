import { beforeEach, expect, test } from "vitest";
import { queueCustodyJournal, queueJournal } from "./journal";
const id = (n: number) => `00000000-0000-0000-0000-${String(n).padStart(12, "0")}`;
beforeEach(() => localStorage.clear());
test("keeps only exact identifiers with independent conversation and tab keys", () => {
  const a = queueJournal(id(1), id(2), id(3)), b = queueJournal(id(1), id(2), id(3)), other = queueJournal(id(1), id(2), id(4));
  a.retain(id(5)); b.retain(id(6)); other.retain(id(7));
  expect(a.read()).toEqual([id(5), id(6)]); a.forget(id(5)); expect(b.read()).toEqual([id(6)]); expect(other.read()).toEqual([id(7)]);
  expect([...Array(localStorage.length)].map((_, i) => localStorage.getItem(localStorage.key(i)!))).toEqual([id(6), id(7)]);
});
test("fails closed on corruption and finite capacity without discarding prior work", () => {
  const journal = queueJournal(id(1), id(2), id(3));
  for (let i = 10; i < 26; i++) journal.retain(id(i));
  expect(() => journal.retain(id(26))).toThrow(); expect(journal.read()).toHaveLength(16);
  localStorage.setItem(localStorage.key(0)!, "private text"); expect(() => journal.read()).toThrow();
});
test("removal custody is separate from enqueue tracking and cannot be repointed", () => {
  const intent = queueJournal(id(1), id(2), id(3)), custody = queueCustodyJournal(id(1), id(2), id(3));
  intent.retain(id(5)); custody.retain(id(5), id(6)); intent.forget(id(5));
  expect(custody.read()).toEqual([{ input_id: id(5), operation_id: id(6) }]);
  expect(() => custody.retain(id(5), id(7))).toThrow(); expect(() => custody.forget(id(5), id(7))).toThrow();
  custody.forget(id(5), id(6)); expect(custody.read()).toEqual([]);
});
