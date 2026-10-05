import type { PluginToolResultOffer } from "../../contracts/plugins/pluginViews";

const PREFIX = "branespace.tool-result-manual.v1:";
type ResultIdentity = Pick<PluginToolResultOffer, "conversationId" | "resultId">;

/** Only a negative presentation preference persists, never data or a view grant. */
export class AutomaticViewPreference {
  readonly #unsaved = new Map<string, boolean>();

  private key(result: ResultIdentity): string {
    return PREFIX + JSON.stringify([result.conversationId, result.resultId]);
  }

  enabled(result: ResultIdentity): boolean {
    const key = this.key(result);
    const unsaved = this.#unsaved.get(key);
    if (unsaved !== undefined) return unsaved;
    try { return window.localStorage.getItem(key) === null; }
    catch { return false; }
  }

  setEnabled(result: ResultIdentity, enabled: boolean): boolean {
    const key = this.key(result);
    try {
      if (enabled) window.localStorage.removeItem(key);
      else window.localStorage.setItem(key, "manual");
      this.#unsaved.delete(key);
      return true;
    } catch {
      this.#unsaved.set(key, enabled);
      return false;
    }
  }

  affected(event: StorageEvent): boolean {
    return event.key === null || event.key.startsWith(PREFIX);
  }
}
