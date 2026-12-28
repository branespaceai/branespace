import type { AgenticViewOperations, AgentSessionSummary, AgentSessionTurn, AgentSessionView } from "../../../contracts/agents/agentic";
const MAX_SESSION_PAGES = 20;


export type DurableAgentSessionOperations = Required<
  Pick<AgenticViewOperations, "getAgentSession" | "submitAgentSessionTurn">
> &
  Pick<
    AgenticViewOperations,
    "cancelAgentSessionTurn" | "streamAgentSession"
  >;


export function durableSessionOperations(
  value: Pick<AgenticViewOperations, "getAgentSession" | "submitAgentSessionTurn" | "cancelAgentSessionTurn" | "streamAgentSession"> | undefined,
): DurableAgentSessionOperations | undefined {
  if (
    value === undefined ||
    typeof value.getAgentSession !== "function" ||
    typeof value.submitAgentSessionTurn !== "function"
  ) {
    return undefined;
  }
  return value as DurableAgentSessionOperations;
}


export async function readCompleteSession(
  operations: DurableAgentSessionOperations,
  sessionId: string,
  signal: AbortSignal,
): Promise<AgentSessionView> {
  let cursor: number | undefined;
  let summary: AgentSessionSummary | undefined;
  const turns = [] as AgentSessionView["turns"][number][];
  for (let pageIndex = 0; pageIndex < MAX_SESSION_PAGES; pageIndex += 1) {
    const page = await operations.getAgentSession({
      sessionId,
      limit: 100,
      afterSequence: cursor,
      signal,
    });
    summary = page.summary;
    turns.push(...page.turns);
    if (!page.hasMore) {
      return { summary, turns, hasMore: false, nextCursor: null };
    }
    if (
      page.nextCursor === null ||
      (cursor !== undefined && page.nextCursor <= cursor)
    ) {
      throw new TypeError("Agent session cursor did not advance.");
    }
    cursor = page.nextCursor;
  }
  if (summary === undefined) {
    throw new TypeError("Agent session projection is empty.");
  }
  return { summary, turns, hasMore: true, nextCursor: cursor ?? null };
}


export function mergeSessionViews(
  current: AgentSessionView | undefined,
  incoming: AgentSessionView,
): AgentSessionView {
  if (current === undefined || current.summary.sessionId !== incoming.summary.sessionId) {
    return fenceTerminalActiveTurn(incoming);
  }
  const turns = new Map(current.turns.map((turn) => [turn.turnId, turn]));
  for (const turn of incoming.turns) {
    const previous = turns.get(turn.turnId);
    if (previous === undefined || (turn.revision >= previous.revision &&
      turn.latestEventSequence >= previous.latestEventSequence)) {
      turns.set(turn.turnId, turn);
    }
  }
  const mergedTurns = [...turns.values()].sort(
    (left, right) =>
      left.acceptedEventSequence - right.acceptedEventSequence ||
      left.turnId.localeCompare(right.turnId),
  );
  const summary = incoming.summary.turnCount < current.summary.turnCount ||
    (incoming.summary.turnCount === current.summary.turnCount && incoming.summary.revision < current.summary.revision)
    ? current.summary : incoming.summary;
  const complete = mergedTurns.length >= summary.turnCount;
  return fenceTerminalActiveTurn({
    summary,
    turns: mergedTurns,
    hasMore: complete ? false : current.hasMore || incoming.hasMore,
    nextCursor: complete
      ? null
      : (incoming.nextCursor ?? current.nextCursor),
  });
}


export function fenceTerminalActiveTurn(view: AgentSessionView): AgentSessionView {
  const activeTurnId = view.summary.activeTurnId;
  if (activeTurnId === null) return view;
  const activeTurn = view.turns.find((turn) => turn.turnId === activeTurnId);
  if (activeTurn === undefined || (
    !isTerminalSessionTurn(activeTurn) && activeTurn.state !== "cancellation_requested"
  )) return view;
  // Summary and turn pages can straddle cancellation or terminalization. Only
  // the exact summary-referenced turn disproves an older active state; an
  // absent turn remains uncertain and keeps the ordinary reconciliation path.
  return {
    ...view,
    summary: {
      ...view.summary,
      activeTurnId: activeTurn.state === "cancellation_requested" ? activeTurnId : null,
      activeTurnState: activeTurn.state === "cancellation_requested" ? "cancellation_requested" : null,
    },
  };
}


export function sessionViewForExactTurn(
  current: AgentSessionView,
  turn: AgentSessionTurn,
): AgentSessionView {
  if (turn.sessionId !== current.summary.sessionId) {
    throw new TypeError("Exact Agent session turn belongs to another session.");
  }
  return {
    summary: current.summary,
    turns: [turn],
    hasMore: current.hasMore,
    nextCursor: current.nextCursor,
  };
}


export function sessionViewWithAcceptedTurn(
  view: AgentSessionView,
  turn: AgentSessionView["turns"][number],
): AgentSessionView {
  const existing = view.turns.some((item) => item.turnId === turn.turnId);
  const turns = existing
    ? view.turns.map((item) => (item.turnId === turn.turnId ? turn : item))
    : [...view.turns, turn];
  const active =
    turn.state === "queued" ||
    turn.state === "running" ||
    turn.state === "cancellation_requested";
  return {
    summary: {
      ...view.summary,
      updatedAt: turn.updatedAt,
      turnCount: view.summary.turnCount + (existing ? 0 : 1),
      latestTurnId: turn.turnId,
      latestTurnState: turn.state,
      activeTurnId: active ? turn.turnId : null,
      activeTurnState: active ? turn.state : null,
    },
    turns,
    hasMore: view.hasMore,
    nextCursor: view.nextCursor,
  };
}


export function sessionStatusText(summary: AgentSessionSummary): string {
  if (summary.activeTurnState === "queued") {
    return "Queued";
  }
  if (summary.activeTurnState === "running") {
    return "Working…";
  }
  if (summary.activeTurnState === "cancellation_requested") {
    return "Stopping when safe…";
  }
  // Settled turn counts already live in the durable session information under
  // the workspace tab. Repeating them above the reader creates a second status
  // panel without adding an actionable fact.
  return "";
}


export function isTerminalSessionTurn(
  turn: AgentSessionView["turns"][number],
): boolean {
  return (
    turn.outputTextBlocks.length > 0 ||
    turn.state === "cancelled" ||
    turn.state === "completed" ||
    turn.state === "failed" ||
    turn.state === "outcome_unknown"
  );
}


export function isActiveSessionTurn(
  turn: AgentSessionView["turns"][number],
): boolean {
  return (
    turn.state === "queued" ||
    turn.state === "running" ||
    turn.state === "cancellation_requested"
  );
}
