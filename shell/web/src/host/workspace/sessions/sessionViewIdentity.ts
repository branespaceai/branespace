import type { FrontendViewSnapshot } from "../../../composition/contracts";
import type { AgentSessionSummary } from "../../../contracts/agents/agentic";
import { AGENTIC_FRONTEND_MODULE_ID } from "../../../modules/agentic/workspace/descriptor";

interface AgenticViewState {
  readonly schemaVersion: 1;
  readonly sessionId: string;
  readonly draftText?: string;
}

export const CANONICAL_SESSION_ID =
  /^[0-9a-f]{8}-[0-9a-f]{4}-[1-5][0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/;

export function sessionIdForView(
  snapshot: FrontendViewSnapshot | undefined,
): string | undefined {
  if (snapshot?.instance.moduleId !== AGENTIC_FRONTEND_MODULE_ID) return undefined;
  const state = snapshot.instance.state;
  if (typeof state !== "object" || state === null || Array.isArray(state)) {
    return undefined;
  }
  const value = state as Partial<AgenticViewState>;
  return value.schemaVersion === 1 &&
    typeof value.sessionId === "string" &&
    CANONICAL_SESSION_ID.test(value.sessionId)
    ? value.sessionId
    : undefined;
}

export function sessionSummaryForView(
  snapshot: FrontendViewSnapshot | undefined,
  summaries: ReadonlyMap<string, AgentSessionSummary>,
): AgentSessionSummary | undefined {
  const sessionId = sessionIdForView(snapshot);
  return sessionId === undefined ? undefined : summaries.get(sessionId);
}

export function mapWithSession(
  current: ReadonlyMap<string, AgentSessionSummary>,
  session: AgentSessionSummary,
): Map<string, AgentSessionSummary> {
  const next = new Map(current);
  next.set(session.sessionId, session);
  return next;
}
