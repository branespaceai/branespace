import { requireExactRecord, requireString } from "../agents/agenticProjectionValidation";
import type {
  OperationalAction, OperationalActionResult, OperationalFailure,
  OperationalHistoryPage, OperationalStatusSnapshot,
} from "./types";

function integer(value: unknown, minimum = 0): number {
  if (!Number.isSafeInteger(value) || (value as number) < minimum) {
    throw new TypeError("Operational status count is invalid.");
  }
  return value as number;
}

function text(value: unknown, limit = 512): string {
  return requireString(value, 1, limit, "Operational status value");
}

function timestamp(value: unknown): string {
  const result = text(value, 64);
  if (!Number.isFinite(Date.parse(result))) throw new TypeError("Operational status time is invalid.");
  return result;
}

function cursor(value: unknown): string | null {
  return value === null ? null : text(value, 1024);
}

function array(value: unknown, limit: number): readonly unknown[] {
  if (!Array.isArray(value) || value.length > limit) {
    throw new TypeError("Operational status page is invalid.");
  }
  return value;
}

function action(value: unknown): OperationalAction {
  const item = requireExactRecord(value, ["id", "label", "kind", "available", "unavailable_reason"]);
  if ((item.kind !== "command" && item.kind !== "settings" && item.kind !== "plugin") ||
      typeof item.available !== "boolean") throw new TypeError("Operational action is invalid.");
  return {
    id: text(item.id, 255), label: text(item.label, 128), kind: item.kind,
    available: item.available,
    unavailableReason: item.unavailable_reason === null ? null : text(item.unavailable_reason),
  };
}

export function parseOperationalFailure(value: unknown): OperationalFailure {
  const item = requireExactRecord(value, ["id", "revision", "status", "plugin_id", "operation",
    "scope_label", "title", "detail", "first_observed_at", "last_observed_at", "actions", "pending_recovery"]);
  if (item.status !== "unresolved" && item.status !== "recovering" &&
      item.status !== "outcome_unknown" && item.status !== "resolved") {
    throw new TypeError("Operational failure state is invalid.");
  }
  const actions = array(item.actions, 6).map(action);
  if (new Set(actions.map((entry) => entry.id)).size !== actions.length) {
    throw new TypeError("Operational actions are duplicated.");
  }
  const revision = integer(item.revision, 1);
  let pendingRecovery: OperationalFailure["pendingRecovery"] = null;
  if (item.pending_recovery !== null) {
    const request = requireExactRecord(item.pending_recovery, ["request_id", "action_id", "expected_revision"]);
    pendingRecovery = {
      requestId: text(request.request_id, 255), actionId: text(request.action_id, 255),
      expectedRevision: integer(request.expected_revision, 1),
    };
    if ((item.status !== "recovering" && item.status !== "outcome_unknown") ||
        pendingRecovery.expectedRevision >= revision) {
      throw new TypeError("Operational recovery reference is inconsistent.");
    }
  }
  if (item.status === "recovering" && pendingRecovery === null) {
    throw new TypeError("Operational recovery reference is missing.");
  }
  return {
    id: text(item.id, 255), revision, status: item.status,
    pluginId: text(item.plugin_id, 255), operation: text(item.operation, 255),
    scopeLabel: text(item.scope_label), title: text(item.title, 255), detail: text(item.detail, 2048),
    firstObservedAt: timestamp(item.first_observed_at), lastObservedAt: timestamp(item.last_observed_at), actions,
    pendingRecovery,
  };
}

export function parseOperationalStatus(value: unknown): OperationalStatusSnapshot {
  const item = requireExactRecord(value, ["mode", "unresolved_count", "observed_at", "failures", "next_cursor"]);
  const count = integer(item.unresolved_count);
  const failures = array(item.failures, 50).map(parseOperationalFailure);
  if ((item.mode !== "normal" && item.mode !== "alternate") ||
      (item.mode === "normal") !== (count === 0) || count < failures.length ||
      failures.some((entry) => entry.status === "resolved") ||
      new Set(failures.map((entry) => entry.id)).size !== failures.length) {
    throw new TypeError("Operational status is inconsistent.");
  }
  const nextCursor = cursor(item.next_cursor);
  if (count === 0 && nextCursor !== null) throw new TypeError("Operational status is incomplete.");
  return { mode: item.mode, unresolvedCount: count, observedAt: timestamp(item.observed_at), failures, nextCursor };
}

export function parseOperationalHistory(value: unknown): OperationalHistoryPage {
  const page = requireExactRecord(value, ["items", "next_cursor"]);
  return {
    items: array(page.items, 50).map((value) => {
      const item = requireExactRecord(value, ["id", "timestamp", "kind", "detail"]);
      return { id: text(item.id, 255), timestamp: timestamp(item.timestamp), kind: text(item.kind, 128), detail: text(item.detail, 2048) };
    }),
    nextCursor: cursor(page.next_cursor),
  };
}

export function parseOperationalActionResult(value: unknown, failureId: string): OperationalActionResult {
  const item = requireExactRecord(value, ["failure", "resolved", "resolution_event_id", "detail"]);
  const failure = parseOperationalFailure(item.failure);
  const resolutionEventId = item.resolution_event_id === null ? null : text(item.resolution_event_id, 255);
  if (typeof item.resolved !== "boolean" || failure.id !== failureId ||
      item.resolved !== (failure.status === "resolved") || item.resolved !== (resolutionEventId !== null)) {
    throw new TypeError("Operational recovery result could not be confirmed.");
  }
  return { failure, resolved: item.resolved, resolutionEventId, detail: text(item.detail, 2048) };
}
