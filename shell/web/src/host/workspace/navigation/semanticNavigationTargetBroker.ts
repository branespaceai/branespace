import type { Disposable } from "../../../composition/contracts";
import type { SpatialSemanticNavigationTarget } from "../../../contracts/relevance/spatial";

export type SemanticNavigationTargetListener = (
  target: SpatialSemanticNavigationTarget,
) => void | Promise<void>;

/**
 * Ephemeral host-to-view delivery for an exact semantic navigation target.
 *
 * A target may arrive before a newly created view has mounted, so the broker
 * retains at most one pending target per view until that view subscribes. It
 * owns no transcript or navigation truth; Core is reread by the receiving
 * Agentic view before the host can acknowledge that the exact DOM target was
 * focused.
 */
export class SemanticNavigationTargetBroker {
  readonly #listeners = new Map<string, SemanticNavigationTargetListener>();
  readonly #pending = new Map<string, SpatialSemanticNavigationTarget>();
  #disposed = false;

  subscribe(
    viewId: string,
    listener: SemanticNavigationTargetListener,
  ): Disposable {
    if (this.#disposed) return { dispose() { } };
    this.#listeners.set(viewId, listener);
    const pending = this.#pending.get(viewId);
    if (pending !== undefined) {
      this.#pending.delete(viewId);
      queueMicrotask(() => this.deliver(viewId, listener, pending));
    }
    return {
      dispose: () => {
        if (this.#listeners.get(viewId) === listener) {
          this.#listeners.delete(viewId);
        }
        this.#pending.delete(viewId);
      },
    };
  }

  publish(viewId: string, target: SpatialSemanticNavigationTarget): void {
    if (this.#disposed) return;
    const listener = this.#listeners.get(viewId);
    if (listener === undefined) {
      this.#pending.set(viewId, target);
      return;
    }
    this.deliver(viewId, listener, target);
  }

  dispose(): void {
    this.#disposed = true;
    this.#listeners.clear();
    this.#pending.clear();
  }

  private deliver(
    viewId: string,
    listener: SemanticNavigationTargetListener,
    target: SpatialSemanticNavigationTarget,
  ): void {
    if (this.#disposed || this.#listeners.get(viewId) !== listener) return;
    try {
      void Promise.resolve(listener(target)).catch(() => undefined);
    } catch {
      // Exact navigation remains unacknowledged; the host's bounded observer
      // will settle false without inventing success.
    }
  }
}
