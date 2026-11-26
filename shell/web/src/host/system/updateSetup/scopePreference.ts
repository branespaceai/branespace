/** Disposable browser hint only. No results, revisions, grants or credentials. */
const PREFIX = "branespace.update-setup.scope.v1:";
const MAX_IDS = 64;
const MAX_BYTES = 32_768;
const IDENTIFIER = /^[a-z][a-z0-9_]*(?:\.[a-z][a-z0-9_]*)*$/;

export function updateScopeKey(authorityScope: unknown): string | undefined {
  if (typeof authorityScope !== "string" || !authorityScope.length || authorityScope.length > 512
    || authorityScope.trim() !== authorityScope || /[\u0000-\u001f\u007f]/.test(authorityScope)) return undefined;
  return PREFIX + JSON.stringify([window.location.origin, authorityScope]);
}

export function updatePluginIds(value: unknown): readonly string[] {
  if (!Array.isArray(value) || value.length > MAX_IDS || value.some(id => typeof id !== "string"
    || id.length > 255 || !IDENTIFIER.test(id))) throw new TypeError("Invalid update setup plugin scope.");
  return [...new Set(value as string[])].sort();
}

export function readUpdateScope(key: string | undefined): readonly string[] {
  if (!key) return [];
  try {
    const raw = window.localStorage.getItem(key);
    if (!raw || raw.length > MAX_BYTES) return [];
    const value: unknown = JSON.parse(raw);
    if (!value || typeof value !== "object" || Array.isArray(value)
      || Object.keys(value).length !== 2 || !("version" in value) || value.version !== 1
      || !("pluginIds" in value)) return [];
    return updatePluginIds(value.pluginIds);
  } catch { return []; }
}

export function writeUpdateScope(key: string | undefined, ids: readonly string[]): void {
  if (!key) return;
  try {
    if (ids.length) window.localStorage.setItem(key, JSON.stringify({ version: 1, pluginIds: updatePluginIds(ids) }));
    else window.localStorage.removeItem(key);
  } catch { /* Storage denial does not prevent this window's fresh scoped check. */ }
}

/** A reviewed removal can sever the very dependency used to find its profile. */
export function affectedProfileScope(namespace: () => string | undefined) {
  const memory = new Map<string, Set<string>>();
  const profileId = /^preset_[0-9a-f]{32}$/;
  let storageAvailable = true;
  const prefix = () => `${namespace()}:affected-profile:`;
  function retain(plugin: string, id: string) {
    if (!memory.has(plugin)) memory.set(plugin, new Set());
    memory.get(plugin)!.add(id);
  }
  return {
    ids(plugins: readonly string[]) {
      if (namespace() && storageAvailable) {
        const scope = prefix(), selected = new Set(plugins);
        try {
          const storage = window.localStorage;
          for (let i = 0; i < storage.length; i++) {
            const key = storage.key(i);
            if (!key?.startsWith(scope)) continue;
            const [plugin, id, extra] = key.slice(scope.length).split("/");
            if (extra === undefined && plugin && selected.has(plugin) && id && profileId.test(id)) retain(plugin, id);
          }
        } catch { storageAvailable = false; }
      }
      return [...new Set(plugins.flatMap(plugin => [...(memory.get(plugin) ?? [])]))].sort();
    },
    remember(plugins: readonly string[], id: string) {
      if (!profileId.test(id)) return;
      for (const plugin of plugins) {
        retain(plugin, id);
        try { if (namespace() && storageAvailable) window.localStorage.setItem(`${prefix()}${plugin}/${id}`, "1"); }
        catch { storageAvailable = false; }
      }
    },
    forget(plugins: readonly string[], confirmed: readonly string[]) {
      for (const plugin of plugins) {
        for (const id of confirmed) {
          memory.get(plugin)?.delete(id);
          try { if (namespace() && storageAvailable) window.localStorage.removeItem(`${prefix()}${plugin}/${id}`); }
          catch { storageAvailable = false; }
        }
      }
    },
    reset() { memory.clear(); storageAvailable = true; },
  };
}
