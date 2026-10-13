/** Content-free uncertain enqueue identifiers; canonical queue state stays remote. */
export function queueJournal(principal: string, context: string, conversation: string, storage: Storage = localStorage) {
  const uuid = /^[a-f0-9]{8}-(?:[a-f0-9]{4}-){3}[a-f0-9]{12}$/;
  if (![principal, context, conversation].every(value => uuid.test(value))) throw new Error("Invalid queue context.");
  const prefix = `branespace.managed.queue.v1:${principal}:${context}:${conversation}:`;
  function read(): readonly string[] {
    const values: string[] = [];
    for (let i = 0; i < storage.length; i++) {
      const key = storage.key(i); if (!key?.startsWith(prefix)) continue;
      const id = key.slice(prefix.length);
      if (!uuid.test(id) || storage.getItem(key) !== id || values.length >= 16) throw new Error("Queue tracking unavailable.");
      values.push(id);
    }
    return values;
  }
  return { read, matchesKey: (key: string | null) => key === null || key.startsWith(prefix),
    retain(id: string) {
      if (!uuid.test(id) || read().length >= 16 || storage.getItem(prefix + id) !== null) throw new Error("Queue tracking unavailable.");
      storage.setItem(prefix + id, id);
      if (storage.getItem(prefix + id) !== id) throw new Error("Queue tracking unavailable.");
    },
    forget(id: string) {
      if (!uuid.test(id) || storage.getItem(prefix + id) !== id) throw new Error("Queue tracking changed.");
      storage.removeItem(prefix + id);
    },
  };
}

/** Removing intent must not erase the separate origin operation correlation. */
export function queueCustodyJournal(principal: string, context: string, conversation: string, storage: Storage = localStorage) {
  const uuid = /^[a-f0-9]{8}-(?:[a-f0-9]{4}-){3}[a-f0-9]{12}$/;
  if (![principal, context, conversation].every(value => uuid.test(value))) throw new Error("Invalid queue context.");
  const prefix = `branespace.managed.queue-custody.v1:${principal}:${context}:${conversation}:`;
  function read(): readonly { input_id: string; operation_id: string }[] {
    const values: { input_id: string; operation_id: string }[] = [];
    for (let i = 0; i < storage.length; i++) {
      const key = storage.key(i); if (!key?.startsWith(prefix)) continue;
      const id = key.slice(prefix.length), operation = storage.getItem(key);
      if (!uuid.test(id) || !operation || !uuid.test(operation) || values.length >= 32) throw new Error("Queue custody tracking unavailable.");
      values.push({ input_id: id, operation_id: operation });
    }
    return values;
  }
  return { read, matchesKey: (key: string | null) => key === null || key.startsWith(prefix),
    retain(inputId: string, operationId: string) {
      if (!uuid.test(inputId) || !uuid.test(operationId)) throw new Error("Invalid operation correlation.");
      const existing = storage.getItem(prefix + inputId);
      if (existing === operationId) return;
      if (existing !== null || read().length >= 32) throw new Error("Queue custody tracking unavailable.");
      storage.setItem(prefix + inputId, operationId);
      if (storage.getItem(prefix + inputId) !== operationId) throw new Error("Queue custody tracking unavailable.");
    },
    forget(inputId: string, operationId: string) {
      if (!uuid.test(inputId) || !uuid.test(operationId) || storage.getItem(prefix + inputId) !== operationId) throw new Error("Queue custody tracking changed.");
      storage.removeItem(prefix + inputId);
    },
  };
}
