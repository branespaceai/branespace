/** Refresh recovery identifiers only; no session, token or grant is persisted. */
const UUID = /^[a-f0-9]{8}-(?:[a-f0-9]{4}-){3}[a-f0-9]{12}$/;
export function humanAttemptJournal(principalId: string, contextId: string, storage: Storage = localStorage) {
  if (!UUID.test(principalId) || !UUID.test(contextId)) throw new Error("Invalid context.");
  const prefix = `branespace.managed.signin.v1:${principalId}:${contextId}:`;
  function read(): readonly string[] {
    const result: string[] = [];
    for (let index = 0; index < storage.length; index++) {
      const key = storage.key(index); if (!key?.startsWith(prefix)) continue;
      const raw = storage.getItem(key); if (raw === null) continue;
      if (raw.length > 256 || result.length >= 8) throw new Error("Sign-in tracking unavailable.");
      const value = JSON.parse(raw);
      if (!value || typeof value !== "object" || Object.keys(value).sort().join() !== "attempt_id,context_id" ||
        typeof value.attempt_id !== "string" || !UUID.test(value.attempt_id) || value.context_id !== contextId || key !== prefix + value.attempt_id) {
        throw new Error("Sign-in tracking unavailable.");
      }
      result.push(value.attempt_id);
    }
    return result;
  }
  return { read,
    retain(attemptId: string) {
      if (!UUID.test(attemptId) || read().length >= 8) throw new Error("Sign-in tracking unavailable.");
      const value = JSON.stringify({ attempt_id: attemptId, context_id: contextId });
      storage.setItem(prefix + attemptId, value);
      if (storage.getItem(prefix + attemptId) !== value) throw new Error("Sign-in tracking unavailable.");
    },
    forget(attemptId: string) { if (!UUID.test(attemptId)) throw new Error("Invalid attempt."); storage.removeItem(prefix + attemptId); },
  };
}
