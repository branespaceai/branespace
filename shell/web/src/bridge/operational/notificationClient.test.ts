// @vitest-environment node
import { expect, test, vi } from "vitest";
import type { TrustedRouteClient } from "../transport/trustedRouteClient";
import { createNotificationOperations, parseBackgroundWorkPage, parseNotificationPage } from "./notificationClient";

const notice = { notification_id: "notice-1", revision: 1, source_kind: "kernel", source_id: "fixture.owner",
  title: "Finished", body: "<script>inert text</script>", severity: "success", created_at: "2026-09-25T10:00:00Z", read_at: null, dismissed_at: null };
const page = { items: [notice], unread_count: 1, next_cursor: "12", observed_at: notice.created_at, revision: 1 };

test("uses only fixed bounded routes and explicit attention commands", async () => {
  const get = vi.fn(async () => page), post = vi.fn(async () => ({ ...notice, read_at: notice.created_at, revision: 2 }));
  const operations = createNotificationOperations({ get, post } as unknown as TrustedRouteClient);
  const signal = new AbortController().signal;
  expect((await operations.listNotifications({ before: "30", includeDismissed: true, signal })).items[0]?.body).toBe(notice.body);
  expect(get).toHaveBeenCalledWith("/api/v1/notifications?limit=50&include_dismissed=true&before=30", expect.objectContaining({ signal }));
  expect((await operations.listNotifications({ limit: 1, signal })).unreadCount).toBe(1);
  expect(get).toHaveBeenLastCalledWith("/api/v1/notifications?limit=1&include_dismissed=false", expect.objectContaining({ signal }));
  await operations.listNotifications({ attention: "dismissed", signal });
  expect(get).toHaveBeenLastCalledWith("/api/v1/notifications?limit=50&include_dismissed=false&attention=dismissed", expect.objectContaining({ signal }));
  expect(post).not.toHaveBeenCalled();
  await operations.changeNotificationAttention("notice-1", "read", signal);
  expect(post).toHaveBeenCalledExactlyOnceWith("/api/v1/notifications/notice-1/attention", expect.objectContaining({ body: { action: "read" }, signal }));
});

test("rejects malformed, duplicated, oversized and mismatched attention responses", async () => {
  for (const bad of [{ ...page, items: [notice, notice] }, { ...page, revision: -1 },
    { ...page, next_cursor: "not-a-sequence" }, { ...page, items: [{ ...notice, title: "x".repeat(161) }] },
    { ...page, items: [{ ...notice, severity: "script" }] }]) expect(() => parseNotificationPage(bad)).toThrow();
  const post = vi.fn(async () => ({ ...notice, notification_id: "wrong", read_at: notice.created_at }));
  const operations = createNotificationOperations({ post } as unknown as TrustedRouteClient);
  await expect(operations.changeNotificationAttention("notice-1", "read")).rejects.toThrow();
  expect(post).toHaveBeenCalledOnce();
});

test("counts notification title and body limits as Unicode code points, matching Core", () => {
  const title = "🚀".repeat(160), body = "🚀".repeat(2000);
  const parsed = parseNotificationPage({ ...page, items: [{ ...notice, title, body }] }).items[0];
  expect(parsed?.title).toBe(title);
  expect(parsed?.body).toBe(body);
  expect(() => parseNotificationPage({ ...page, items: [{ ...notice, title: `${title}a` }] })).toThrow();
  expect(() => parseNotificationPage({ ...page, items: [{ ...notice, body: `${body}a` }] })).toThrow();
  expect(parseNotificationPage({ ...page, items: [{ ...notice, title: "e\u0301".repeat(80), body: "" }] }).items[0]?.body).toBe("");
  expect(() => parseNotificationPage({ ...page, items: [{ ...notice, title: "e\u0301".repeat(81) }] })).toThrow();
});

test("batch attention pins the cutoff and rejects mismatched or non-advancing results without retry", async () => {
  const batch = { action: "read", through_revision: 100, changed_count: 50, unread_count: 3, revision: 150, next_cursor: "30" };
  const post = vi.fn(async () => batch);
  const operations = createNotificationOperations({ post } as unknown as TrustedRouteClient);
  const signal = new AbortController().signal;
  expect(await operations.changeNotificationAttentionBatch({ action: "read", throughRevision: 100, signal })).toEqual({
    action: "read", throughRevision: 100, changedCount: 50, unreadCount: 3, revision: 150, nextCursor: "30",
  });
  expect(post).toHaveBeenLastCalledWith("/api/v1/notifications/attention", expect.objectContaining({
    body: { action: "read", through_revision: 100, before: null }, signal,
  }));
  for (const change of [{ action: "dismiss" }, { through_revision: 101 }, { changed_count: 51 },
    { unread_count: -1 }, { revision: 99 }, { next_cursor: "40" }, { next_cursor: "101" }, { next_cursor: "01" }]) {
    post.mockClear().mockResolvedValue({ ...batch, ...change });
    await expect(operations.changeNotificationAttentionBatch({ action: "read", throughRevision: 100, before: "40" })).rejects.toThrow();
    expect(post).toHaveBeenCalledOnce();
  }
});

test("admits only measured source-revision progress and explicit pagination", async () => {
  const work = { key: "job:1", kind: "relevance_index", title: "Index maintenance", owner_state: "indexing", job_state: "running",
    session_id: null, turn_id: null, job_id: "job-1", run_id: null, move_id: null,
    source_plugin_id: "fixture.source", owner_plugin_id: "fixture.index", created_at: notice.created_at, updated_at: notice.created_at,
    progress: { unit: "source_revisions", completed: 3, total: 10 } };
  const input = { items: [work], total_count: 2, has_more: true, next_cursor: "opaque", observed_at: notice.created_at };
  expect(parseBackgroundWorkPage(input).items[0]?.progress).toEqual({ unit: "source_revisions", completed: 3, total: 10 });
  expect(() => parseBackgroundWorkPage({ ...input, has_more: false })).toThrow();
  expect(() => parseBackgroundWorkPage({ ...input, items: [{ ...work, progress: { ...work.progress, unit: "percent" } }] })).toThrow();
  expect(() => parseBackgroundWorkPage({ ...input, items: [{ ...work, progress: { ...work.progress, completed: 11 } }] })).toThrow();
});
