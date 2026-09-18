import type { SpatialSemanticNavigationTarget } from "../../../contracts/relevance/spatial";
import { CANONICAL_SESSION_ID } from "../sessions/sessionViewIdentity";

const SEMANTIC_TARGET_TURN_QUERY_PARAMETER = "turn";
const SEMANTIC_TARGET_MESSAGE_QUERY_PARAMETER = "message";

export function requestedSessionIdFromUrl(): string | undefined {
  const value = new URL(window.location.href).searchParams.get("session");
  return value !== null && CANONICAL_SESSION_ID.test(value) ? value : undefined;
}

export function requestedSemanticNavigationTargetFromUrl():
  | SpatialSemanticNavigationTarget
  | undefined {
  const url = new URL(window.location.href);
  const sessionId = url.searchParams.get("session");
  const turnId = url.searchParams.get(SEMANTIC_TARGET_TURN_QUERY_PARAMETER);
  const messageBraneId = url.searchParams.get(
    SEMANTIC_TARGET_MESSAGE_QUERY_PARAMETER,
  );
  return sessionId !== null &&
    turnId !== null &&
    messageBraneId !== null &&
    CANONICAL_SESSION_ID.test(sessionId) &&
    CANONICAL_SESSION_ID.test(turnId) &&
    CANONICAL_SESSION_ID.test(messageBraneId)
    ? {
      sessionId,
      turnId,
      messageBraneId,
    }
    : undefined;
}

export function sameSemanticNavigationTarget(
  left: SpatialSemanticNavigationTarget | undefined,
  right: SpatialSemanticNavigationTarget,
): boolean {
  return (
    left !== undefined &&
    left.sessionId === right.sessionId &&
    left.turnId === right.turnId &&
    left.messageBraneId === right.messageBraneId
  );
}

export function setSelectedSessionUrl(
  sessionId: string | undefined,
  target?: SpatialSemanticNavigationTarget,
  historyMode: "replace" | "push" = "replace",
): void {
  const url = new URL(window.location.href);
  if (sessionId === undefined) {
    url.searchParams.delete("session");
  } else {
    url.searchParams.set("session", sessionId);
  }
  if (target !== undefined && target.sessionId === sessionId) {
    url.searchParams.set(SEMANTIC_TARGET_TURN_QUERY_PARAMETER, target.turnId);
    url.searchParams.set(
      SEMANTIC_TARGET_MESSAGE_QUERY_PARAMETER,
      target.messageBraneId,
    );
  } else {
    url.searchParams.delete(SEMANTIC_TARGET_TURN_QUERY_PARAMETER);
    url.searchParams.delete(SEMANTIC_TARGET_MESSAGE_QUERY_PARAMETER);
  }
  const nextLocation = `${url.pathname}${url.search}${url.hash}`;
  const currentLocation =
    `${window.location.pathname}${window.location.search}${window.location.hash}`;
  if (nextLocation === currentLocation) return;
  window.history[historyMode === "push" ? "pushState" : "replaceState"](
    window.history.state,
    document.title,
    nextLocation,
  );
}
