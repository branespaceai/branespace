/** Browser bookkeeping only. These identifiers never authorize execution. */
export type ManagedAction = "create" | "rename" | "archive" | "restore" | "delete" | "send";
export interface ManagedOperationRecord {
  readonly operation_id: string;
  readonly context_id: string;
  readonly conversation_id: string | null;
  readonly action: ManagedAction;
}
const UUID = /^[a-f0-9]{8}-(?:[a-f0-9]{4}-){3}[a-f0-9]{12}$/;
const ACTIONS = ["create", "rename", "archive", "restore", "delete", "send"];
const MAX_RECORDS = 32;

export function managedOperationJournal(principalId: string, contextId: string, storage: Storage = localStorage) {
  if (!UUID.test(principalId) || !UUID.test(contextId)) throw new Error("Invalid workspace identity.");
  const prefix = `branespace.managed.operations.v1:${principalId}:${contextId}:`;
  function validate(row: unknown): ManagedOperationRecord {
    if (!row || typeof row !== "object" || Object.keys(row).sort().join() !== "action,context_id,conversation_id,operation_id") throw new Error("Operation tracking is unavailable.");
    const value = row as ManagedOperationRecord;
    if (typeof value.operation_id !== "string" || !UUID.test(value.operation_id) || value.context_id !== contextId ||
      (value.conversation_id !== null && (typeof value.conversation_id !== "string" || !UUID.test(value.conversation_id))) ||
      !ACTIONS.includes(value.action) || (value.action === "create") !== (value.conversation_id === null)) throw new Error("Operation tracking is unavailable.");
    return value;
  }
  function read(): readonly ManagedOperationRecord[] {
    const rows: ManagedOperationRecord[] = [];
    for (let index = 0; index < storage.length; index++) {
      const key = storage.key(index); if (!key?.startsWith(prefix)) continue;
      const raw = storage.getItem(key); if (raw === null) continue;
      if (raw.length > 1024 || rows.length >= MAX_RECORDS) throw new Error("Operation tracking is unavailable.");
      const row = validate(JSON.parse(raw));
      if (key !== prefix + row.operation_id) throw new Error("Operation tracking is unavailable.");
      rows.push(row);
    }
    return rows;
  }
  return {
    read,
    matchesKey: (key: string | null) => key === null || key.startsWith(prefix),
    retain(record: ManagedOperationRecord) {
      const rows = read();
      if (rows.length >= MAX_RECORDS || rows.some(row => row.operation_id === record.operation_id)) {
        throw new Error("Review retained operations before starting more work.");
      }
      const key = prefix + record.operation_id;
      const value = JSON.stringify(validate(record));
      // Each operation owns a distinct key. Concurrent tabs cannot overwrite
      // each other's unresolved identifier with a whole-list update.
      storage.setItem(key, value);
      // Do not dispatch if the browser could not retain this exact identifier.
      if (storage.getItem(key) !== value) throw new Error("Operation tracking is unavailable.");
    },
    forget(operationId: string) {
      if (!UUID.test(operationId)) throw new Error("Invalid operation identity.");
      storage.removeItem(prefix + operationId);
    },
    forgetExact(record: ManagedOperationRecord) {
      const value = JSON.stringify(validate(record));
      const key = prefix + record.operation_id;
      if (storage.getItem(key) !== value) throw new Error("Operation tracking changed.");
      storage.removeItem(key);
    },
  };
}
