// A browser-local picker preference, never a saved Profile or permission grant.
export const COMPOSER_PROFILE_STORAGE_KEY = "branespace.shell.composer-profile.v1";

export function savedComposerProfile(): string | undefined {
  try {
    const value = window.localStorage.getItem(COMPOSER_PROFILE_STORAGE_KEY);
    return value && value.length <= 512 && value.trim() === value ? value : undefined;
  } catch { return undefined; }
}

export function saveComposerProfile(value: string): void {
  try { window.localStorage.setItem(COMPOSER_PROFILE_STORAGE_KEY, value); }
  catch { /* The current selection still works when browser storage is unavailable. */ }
}
