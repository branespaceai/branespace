import type { ManagedContext } from "../../../contracts/onboarding/managedContexts";
type FileReference = { artifact_id: string; version_id: string };

/** Transfer references only. Neither material, filenames nor authority are persisted. */
export function artifactJournal(context: ManagedContext, storage: Storage = localStorage) {
  const uuid = /^[a-f0-9]{8}-(?:[a-f0-9]{4}-){3}[a-f0-9]{12}$/;
  const identities = [context.local_principal_id, context.context_id, context.configuration.store_id, context.configuration.history_id];
  if (identities.some(value => !uuid.test(value))) throw new Error("Invalid workspace.");
  const prefix = `branespace.managed.artifact-imports.v1:${identities.join(":")}:`;
  function parse(id: string, raw: string): FileReference | null {
    if (!uuid.test(id) || raw.length > 512) throw new Error("Invalid file reference.");
    const value = JSON.parse(raw);
    if (!value || typeof value !== "object" || Object.keys(value).sort().join() !== "artifact_id,operation_id,version_id" || value.operation_id !== id) throw new Error("Invalid file reference.");
    if (value.artifact_id === null && value.version_id === null) return null;
    if (typeof value.artifact_id !== "string" || !uuid.test(value.artifact_id) || typeof value.version_id !== "string" || !uuid.test(value.version_id)) throw new Error("Invalid file reference.");
    return { artifact_id: value.artifact_id, version_id: value.version_id };
  }
  function read(): readonly string[] {
    const result: string[] = [];
    for (let index = 0; index < storage.length; index++) {
      const key = storage.key(index); if (!key?.startsWith(prefix)) continue;
      const value = storage.getItem(key); if (value === null) continue;
      const id = key.slice(prefix.length); parse(id, value);
      if (result.length >= 32) throw new Error("File transfer tracking unavailable.");
      result.push(id);
    }
    return result;
  }
  return {
    read,
    matchesKey: (key: string | null) => key === null || key.startsWith(prefix),
    retain(id: string) {
      if (!uuid.test(id) || read().length >= 32 || storage.getItem(prefix + id) !== null) throw new Error("File transfer tracking unavailable.");
      const raw = JSON.stringify({ operation_id: id, artifact_id: null, version_id: null });
      storage.setItem(prefix + id, raw);
      if (storage.getItem(prefix + id) !== raw) throw new Error("File transfer tracking unavailable.");
    },
    reference(id: string) {
      const raw = storage.getItem(prefix + id); return raw === null ? null : parse(id, raw);
    },
    confirm(id: string, reference: FileReference) {
      const old = storage.getItem(prefix + id);
      if (old === null) throw new Error("File transfer tracking changed.");
      const previous = parse(id, old);
      const raw = JSON.stringify({ operation_id: id, artifact_id: reference.artifact_id, version_id: reference.version_id });
      parse(id, raw);
      if (previous && (previous.artifact_id !== reference.artifact_id || previous.version_id !== reference.version_id)) throw new Error("File transfer reference changed.");
      storage.setItem(prefix + id, raw);
      if (storage.getItem(prefix + id) !== raw) throw new Error("File transfer tracking unavailable.");
    },
    forget(id: string) {
      const raw = storage.getItem(prefix + id);
      if (raw === null || !parse(id, raw)) throw new Error("File transfer tracking changed.");
      storage.removeItem(prefix + id);
    },
  };
}
