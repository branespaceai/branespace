import type { Disposable } from "../../../composition/contracts";
import type { AgentSessionSummary } from "../../../contracts/agents/agentic";

export type AgentSessionSummaryListener = (
  summary: AgentSessionSummary | undefined,
) => void;

/**
 * Routes catalog-fenced session metadata to the exact bound browser view.
 * Transcript content remains owned by the view's authorized Core read.
 */
export class AgentSessionSummaryBroker {
  readonly #listeners = new Map<string, Set<AgentSessionSummaryListener>>();
  #summaries = new Map<string, AgentSessionSummary>();

  subscribe(
    sessionId: string,
    listener: AgentSessionSummaryListener,
  ): Disposable {
    const listeners = this.#listeners.get(sessionId) ?? new Set();
    listeners.add(listener);
    this.#listeners.set(sessionId, listeners);
    const current = this.#summaries.get(sessionId);
    if (current !== undefined) listener(current);
    return {
      dispose: () => {
        listeners.delete(listener);
        if (listeners.size === 0) this.#listeners.delete(sessionId);
      },
    };
  }

  publish(summaries: readonly AgentSessionSummary[]): void {
    const summariesBySession = new Map(
      summaries.map((summary) => [summary.sessionId, summary]),
    );
    const previousSummaries = this.#summaries;
    this.#summaries = summariesBySession;
    for (const [sessionId, listeners] of this.#listeners) {
      const previous = previousSummaries.get(sessionId);
      const summary = summariesBySession.get(sessionId);
      if (previous?.revision === summary?.revision) continue;
      for (const listener of [...listeners]) {
        try {
          listener(summary);
        } catch {
          // One disposable view cannot block invalidation for another view.
        }
      }
    }
  }

  dispose(): void {
    this.#listeners.clear();
    this.#summaries.clear();
  }
}
