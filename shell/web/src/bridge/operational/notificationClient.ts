import { requireExactRecord, requireString } from "../agents/agenticProjectionValidation";
import type { TrustedRouteClient } from "../transport/trustedRouteClient";
import type { BackgroundWork, BackgroundWorkPage, LocalNotification, NotificationOperations, NotificationPage } from "../../contracts/operational/notifications";

const text = (value: unknown, limit = 256) => requireString(value, 1, limit, "Notification Center value");
const nullable = (value: unknown) => value === null ? null : text(value, 1024);
function notificationText(value: unknown, minimum: number, maximum: number): string {
  // Core's Python string limits count Unicode code points, not UTF-16 units.
  const result = requireString(value, minimum, maximum * 2, "Notification text");
  if ([...result].length > maximum) throw new TypeError("Notification text is invalid.");
  return result;
}
function count(value: unknown): number {
  if (!Number.isSafeInteger(value) || (value as number) < 0) throw new TypeError("Notification Center count is invalid.");
  return value as number;
}
function timestamp(value: unknown): string {
  const result = text(value, 64);
  if (!Number.isFinite(Date.parse(result))) throw new TypeError("Notification Center time is invalid.");
  return result;
}
function items<T>(value: unknown, parse: (value: unknown) => T, key: (item: T) => string): readonly T[] {
  if (!Array.isArray(value) || value.length > 50) throw new TypeError("Notification Center page is invalid.");
  const result = value.map(parse);
  if (new Set(result.map(key)).size !== result.length) throw new TypeError("Notification Center identities are duplicated.");
  return result;
}
export function parseNotification(value: unknown): LocalNotification {
  const item = requireExactRecord(value, ["notification_id", "revision", "source_kind", "source_id", "title", "body", "severity", "created_at", "read_at", "dismissed_at"]);
  if ((item.source_kind !== "kernel" && item.source_kind !== "plugin") ||
    !["info", "success", "warning", "error"].includes(item.severity as string) || count(item.revision) < 1) throw new TypeError("Notification is invalid.");
  return { id: text(item.notification_id), revision: count(item.revision), sourceKind: item.source_kind,
    sourceId: text(item.source_id), title: notificationText(item.title, 1, 160), body: notificationText(item.body, 0, 2000),
    severity: item.severity as LocalNotification["severity"], createdAt: timestamp(item.created_at),
    readAt: item.read_at === null ? null : timestamp(item.read_at), dismissedAt: item.dismissed_at === null ? null : timestamp(item.dismissed_at) };
}
export function parseNotificationPage(value: unknown): NotificationPage {
  const page = requireExactRecord(value, ["items", "unread_count", "next_cursor", "observed_at", "revision"]);
  const nextCursor = nullable(page.next_cursor);
  if (nextCursor !== null && !/^[1-9][0-9]*$/.test(nextCursor)) throw new TypeError("Notification cursor is invalid.");
  return { revision: count(page.revision), items: items(page.items, parseNotification, item => item.id), unreadCount: count(page.unread_count),
    nextCursor, observedAt: timestamp(page.observed_at) };
}
function parseWork(value: unknown): BackgroundWork {
  const item = requireExactRecord(value, ["key", "kind", "title", "owner_state", "job_state", "session_id", "turn_id", "job_id", "run_id", "move_id", "source_plugin_id", "owner_plugin_id", "created_at", "updated_at", "progress"]);
  if (!["agent_turn", "relevance_index", "memory_revectorization", "job"].includes(item.kind as string)) throw new TypeError("Background work kind is invalid.");
  let progress: BackgroundWork["progress"] = null;
  if (item.progress !== null) {
    const value = requireExactRecord(item.progress, ["unit", "completed", "total"]);
    if (value.unit !== "source_revisions" || count(value.completed) > count(value.total)) throw new TypeError("Background work progress is invalid.");
    progress = { unit: value.unit, completed: count(value.completed), total: count(value.total) };
  }
  return { key: text(item.key, 1024), kind: item.kind as BackgroundWork["kind"], title: text(item.title),
    ownerState: text(item.owner_state, 64), jobState: nullable(item.job_state), sessionId: nullable(item.session_id),
    turnId: nullable(item.turn_id), jobId: nullable(item.job_id), runId: nullable(item.run_id), moveId: nullable(item.move_id),
    sourcePluginId: nullable(item.source_plugin_id), ownerPluginId: nullable(item.owner_plugin_id),
    createdAt: timestamp(item.created_at), updatedAt: timestamp(item.updated_at), progress };
}
export function parseBackgroundWorkPage(value: unknown): BackgroundWorkPage {
  const page = requireExactRecord(value, ["items", "total_count", "has_more", "next_cursor", "observed_at"]);
  const result = items(page.items, parseWork, item => item.key), nextCursor = nullable(page.next_cursor);
  if (typeof page.has_more !== "boolean" || page.has_more !== (nextCursor !== null) || count(page.total_count) < result.length) throw new TypeError("Background work page is inconsistent.");
  return { items: result, totalCount: count(page.total_count), hasMore: page.has_more, nextCursor, observedAt: timestamp(page.observed_at) };
}
export function createNotificationOperations(client: TrustedRouteClient): NotificationOperations {
  return Object.freeze({
    async listNotifications(options = {}) {
      const query = new URLSearchParams({ limit: String(options.limit ?? 50), include_dismissed: String(options.includeDismissed ?? false) });
      if (options.before !== undefined) query.set("before", options.before);
      if (options.attention !== undefined) query.set("attention", options.attention);
      return parseNotificationPage(await client.get(`/api/v1/notifications?${query}`, { signal: options.signal, maxResponseBytes: 1_048_576 }));
    },
    async changeNotificationAttention(id, action, signal) {
      const result = parseNotification(await client.post(`/api/v1/notifications/${encodeURIComponent(id)}/attention`, { body: { action }, signal, maxResponseBytes: 32768 }));
      if (result.id !== id || (action === "read" ? result.readAt === null : result.dismissedAt === null)) throw new TypeError("Notification attention could not be confirmed.");
      return result;
    },
    async changeNotificationAttentionBatch(options) {
      const { action, throughRevision, before, signal } = options;
      const result = requireExactRecord(await client.post("/api/v1/notifications/attention", {
        body: { action, through_revision: throughRevision, before: before ?? null }, signal, maxResponseBytes: 4096,
      }), ["action", "through_revision", "changed_count", "unread_count", "revision", "next_cursor"]);
      const nextCursor = nullable(result.next_cursor), revision = count(result.revision);
      if (result.action !== action || result.through_revision !== throughRevision || revision < throughRevision ||
          count(result.changed_count) > 50 || nextCursor !== null && (!/^[1-9][0-9]*$/.test(nextCursor) ||
            !Number.isSafeInteger(Number(nextCursor)) || Number(nextCursor) > throughRevision || before !== undefined && Number(nextCursor) >= Number(before))) {
        throw new TypeError("Notification attention batch could not be confirmed.");
      }
      return { action, throughRevision, changedCount: count(result.changed_count),
        unreadCount: count(result.unread_count), revision, nextCursor };
    },
    async listBackgroundWork(options = {}) {
      const query = new URLSearchParams({ limit: "50" });
      if (options.cursor !== undefined) query.set("cursor", options.cursor);
      return parseBackgroundWorkPage(await client.get(`/api/v1/background-work?${query}`, { signal: options.signal, maxResponseBytes: 262144 }));
    },
  } satisfies NotificationOperations);
}
