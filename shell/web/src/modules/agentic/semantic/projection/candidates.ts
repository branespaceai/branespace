import type { Disposable } from "../../../../composition/contracts";
import type { AgentSessionSummary } from "../../../../contracts/agents/agentic";

/**
 * The backend semantic-provider lane is deliberately single-flight. Keep the
 * Shell's read-only projections in the same order so a tab activation cannot
 * race the previous tab's bounded query.
 */
export class SpatialNeighborhoodQueryLane {
  #tail: Promise<void> = Promise.resolve();

  invoke<T>(
    operation: () => Promise<T>,
    isEligible: () => boolean,
  ): Promise<T> {
    const invocation = this.#tail.then(() => {
      if (!isEligible()) throw inactiveSpatialQueryError();
      return operation();
    });
    this.#tail = invocation.then(
      () => undefined,
      () => undefined,
    );
    return invocation;
  }
}

function inactiveSpatialQueryError(): DOMException {
  return new DOMException(
    "Spatial semantic query is no longer owned by the active view.",
    "AbortError",
  );
}

/**
 * Ephemeral invalidation only. Core remains the source of candidate truth and
 * every listener re-reads the existing bounded neighborhood projection.
 */
export class SpatialCandidateGeneration {
  readonly #summaries = new Map<string, AgentSessionSummary>();
  readonly #listeners = new Set<(available: boolean, background?: boolean) => void>();
  #available = true;

  constructor(private readonly options: { readonly corpusMonitored?: boolean } = {}) {}

  observe(summary: AgentSessionSummary): void {
    const previous = this.#summaries.get(summary.sessionId);
    this.#summaries.set(summary.sessionId, summary);
    // Opening an existing session is a first observation for this Shell, not
    // evidence that Core's corpus changed. The canonical monitor owns that
    // invalidation; known session transitions still invalidate immediately.
    if (previous === undefined && this.options.corpusMonitored) return;
    if (!spatialCandidateSetChanged(previous, summary)) return;
    if (this.#available) this.#notify(true);
  }

  subscribe(listener: (available: boolean, background?: boolean) => void): Disposable {
    this.#listeners.add(listener);
    if (!this.#available) listener(false);
    return {
      dispose: () => {
        this.#listeners.delete(listener);
      },
    };
  }

  observeCorpus(
    observation: "changed" | "feedback_changed" | "unavailable" | "recovered",
  ): void {
    if (observation === "unavailable") {
      if (!this.#available) return;
      this.#available = false;
      this.#notify(false);
      return;
    }
    if ((observation === "changed" || observation === "feedback_changed") && !this.#available) return;
    this.#available = true;
    this.#notify(true, observation === "feedback_changed");
  }

  isAvailable(): boolean {
    return this.#available;
  }

  dispose(): void {
    this.#listeners.clear();
    this.#summaries.clear();
    this.#available = false;
  }

  #notify(available: boolean, background = false): void {
    for (const listener of [...this.#listeners]) {
      if (background) listener(available, true);
      else listener(available);
    }
  }
}

function spatialCandidateSetChanged(
  previous: AgentSessionSummary | undefined,
  next: AgentSessionSummary,
): boolean {
  if (previous === undefined) {
    return !next.archived && next.latestTurnState === "completed";
  }
  if (previous.archived !== next.archived) {
    // A session can have older completed turns even when its latest turn did
    // not complete. Conservatively invalidate when a non-empty session enters
    // or leaves the bounded candidate population.
    return previous.turnCount > 0 || next.turnCount > 0;
  }
  if (next.archived || next.latestTurnState !== "completed") {
    return false;
  }
  return (
    previous.latestTurnState !== "completed" ||
    previous.latestTurnId !== next.latestTurnId ||
    previous.turnCount !== next.turnCount
  );
}
