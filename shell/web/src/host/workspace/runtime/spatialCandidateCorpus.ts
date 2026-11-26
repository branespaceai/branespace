import type { Disposable } from "../../../composition/contracts";

export type SpatialCandidateCorpusObservation =
  | "changed"
  | "index_changed"
  | "feedback_changed"
  | "unavailable"
  | "recovered";

/**
 * One disposable observation of Core's metadata-only semantic-projection
 * invalidation cursor. It covers relevant canonical session/turn changes and
 * the exact semantic provider lifecycle, while retaining no session identity,
 * title, transcript, provider detail, event type, or event payload. A failed
 * canonical read is itself observable so views cannot continue presenting a
 * retained projection as current indefinitely.
 */
export class SpatialCandidateCorpusMonitor {
  readonly #listeners = new Set<
    (observation: SpatialCandidateCorpusObservation) => void
  >();
  #revision: number | undefined;
  #available: boolean | undefined;

  observeRevision(revision: number, feedbackOnly = false): void {
    requireCorpusRevision(revision);
    const previousRevision = this.#revision;
    const previousAvailability = this.#available;
    if (previousRevision !== undefined && revision < previousRevision) {
      throw new TypeError("Agent session corpus revision moved backwards.");
    }
    this.#revision = revision;
    this.#available = true;
    if (previousAvailability === false) {
      this.#notify("recovered");
      return;
    }
    if (previousRevision !== undefined && revision > previousRevision) {
      this.#notify(feedbackOnly ? "feedback_changed" : "changed");
    }
  }

  markUnavailable(): void {
    if (this.#available === false) return;
    this.#available = false;
    this.#notify("unavailable");
  }

  /** Immediate invalidation after a locally observed canonical mutation. */
  invalidate(reason: "changed" | "index_changed" = "changed"): void {
    this.#notify(reason);
  }

  subscribe(
    listener: (observation: SpatialCandidateCorpusObservation) => void,
  ): Disposable {
    this.#listeners.add(listener);
    if (this.#available === false) listener("unavailable");
    return {
      dispose: () => {
        this.#listeners.delete(listener);
      },
    };
  }

  dispose(): void {
    this.#listeners.clear();
    this.#revision = undefined;
    this.#available = undefined;
  }

  #notify(observation: SpatialCandidateCorpusObservation): void {
    for (const listener of [...this.#listeners]) {
      try {
        listener(observation);
      } catch {
        // One disposable view cannot prevent the remaining views from being
        // made stale after the shared canonical observation changes.
      }
    }
  }
}

function requireCorpusRevision(value: number): number {
  if (!Number.isSafeInteger(value) || value < 0) {
    throw new TypeError("Agent session corpus revision is invalid.");
  }
  return value;
}
