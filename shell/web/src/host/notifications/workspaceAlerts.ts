import type { AgentSessionSummary } from "../../contracts/agents/agentic";
import type { DesktopNotifications } from "./desktop";

/** Observe current view facts, without replaying terminal history or inferring approval. */
export function createWorkspaceAlerts(options: {
  desktop: () => Pick<DesktopNotifications, "show" | "close"> | undefined;
  open: (viewId: string) => void;
}) {
  const summaries = new Map<string, AgentSessionSummary>();
  const approvals = new Set<string>();
  let disposed = false;
  function remove(viewId: string) {
    summaries.delete(viewId); approvals.delete(viewId);
    options.desktop()?.close(`${viewId}:approval`);
    options.desktop()?.close(`${viewId}:terminal`);
  }
  return {
    summary(viewId: string, next: AgentSessionSummary) {
      if (disposed) return;
      const previous = summaries.get(viewId);
      // A confirmed submission can introduce a new active turn before the
      // next canonical summary read supplies its newer session revision.
      if (previous && (next.revision < previous.revision ||
        (next.revision === previous.revision &&
          !(next.activeTurnId && next.latestTurnId !== previous.latestTurnId)))) return;
      summaries.set(viewId, next);
      if (previous?.activeTurnId && next.latestTurnId === previous.activeTurnId && next.activeTurnId === null &&
        (next.latestTurnState === "completed" || next.latestTurnState === "failed" || next.latestTurnState === "cancelled" || next.latestTurnState === "outcome_unknown")) {
        approvals.delete(viewId); options.desktop()?.close(`${viewId}:approval`);
        if (next.latestTurnState !== "completed") {
          options.desktop()?.show(`${viewId}:terminal`, next.latestTurnState, () => options.open(viewId));
        }
      }
    },
    approval(viewId: string, pending: boolean) {
      if (disposed || approvals.has(viewId) === pending) return;
      if (pending) {
        approvals.add(viewId);
        options.desktop()?.show(`${viewId}:approval`, "approval", () => options.open(viewId));
      } else { approvals.delete(viewId); options.desktop()?.close(`${viewId}:approval`); }
    },
    retain(viewIds: ReadonlySet<string>) {
      for (const id of new Set([...summaries.keys(), ...approvals])) if (!viewIds.has(id)) remove(id);
    },
    dispose() { disposed = true; for (const id of new Set([...summaries.keys(), ...approvals])) remove(id); },
  };
}
