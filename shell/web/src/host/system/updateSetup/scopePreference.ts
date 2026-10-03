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
