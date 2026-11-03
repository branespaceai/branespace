import { render } from "solid-js/web";
import { createSignal } from "solid-js";
import { afterEach, beforeEach, expect, test, vi } from "vitest";
import type { BackgroundWork, BackgroundWorkPage, LocalNotification, NotificationOperations, NotificationPage } from "../../contracts/operational/notifications";
import { NotificationCenter } from "./NotificationCenter";
import { createNotificationCenterController } from "./controller";

const at = "2026-09-25T10:00:00Z";
const notice: LocalNotification = { id: "notice-1", revision: 1, sourceKind: "plugin", sourceId: "fixture.plugin",
  title: "New message", body: "<img src=x onerror=alert(1)> ordinary text", severity: "info", createdAt: at, readAt: null, dismissedAt: null };
const notices: NotificationPage = { revision: 1, items: [notice], unreadCount: 1, observedAt: at, nextCursor: null };
const job: BackgroundWork = { key: "job-1", kind: "job", title: "Background job", ownerState: "running", jobState: "running",
  sessionId: null, turnId: null, jobId: "job-1", runId: null, moveId: null, sourcePluginId: null, ownerPluginId: null,
  createdAt: at, updatedAt: at, progress: null };
const work: BackgroundWorkPage = { items: [job], totalCount: 1, hasMore: false, nextCursor: null, observedAt: at };
const disposers: (() => void)[] = [];
beforeEach(() => { vi.stubGlobal("ResizeObserver", class { observe() {} unobserve() {} disconnect() {} }); vi.spyOn(window, "scrollTo").mockImplementation(() => undefined); });
afterEach(() => { disposers.splice(0).forEach(dispose => dispose()); document.body.replaceChildren(); vi.restoreAllMocks(); vi.unstubAllGlobals(); vi.useRealTimers(); });
function operations() {
  return { listNotifications: vi.fn<NotificationOperations["listNotifications"]>(async () => notices), listBackgroundWork: vi.fn<NotificationOperations["listBackgroundWork"]>(async () => work),
    changeNotificationAttention: vi.fn<NotificationOperations["changeNotificationAttention"]>(async (_id, action) => ({ ...notice, revision: 2, readAt: at, dismissedAt: action === "dismiss" ? at : null })),
    changeNotificationAttentionBatch: vi.fn<NotificationOperations["changeNotificationAttentionBatch"]>(async ({ action, throughRevision }) => ({ action, throughRevision, changedCount: 1, unreadCount: 0, revision: 2, nextCursor: null })) };
}
const button = (label: string) => [...document.querySelectorAll<HTMLButtonElement>("button")].find(item => item.textContent === label || item.getAttribute("aria-label") === label)!;
function deferred<T>() { let resolve!: (value: T) => void; const promise = new Promise<T>(done => { resolve = done; }); return { promise, resolve }; }
function mountController(ops = operations()) {
  const host = document.createElement("div"); document.body.append(host);
  let current!: ReturnType<typeof createNotificationCenterController>;
  let enabled!: (value: boolean) => void;
  disposers.push(render(() => { const [active, setActive] = createSignal(true); enabled = setActive;
    current = createNotificationCenterController({ operations: () => ops, enabled: active }); return null;
  }, host));
  return { current, enabled, ops };
}

test("opening and closing preserve unread facts, render inert text, and explicit controls update attention", async () => {
  const ops = operations();
  const host = document.createElement("div"); document.body.append(host);
  let opened!: (value: boolean) => void;
  disposers.push(render(() => { const [open, setOpen] = createSignal(false); opened = setOpen;
    return <NotificationCenter open={open()} operations={ops} onClose={() => setOpen(false)} onOpenIndexes={() => undefined} onOpenOperationalStatus={() => undefined} />;
  }, host));
  expect(ops.listNotifications).toHaveBeenCalledOnce();
  expect(ops.listNotifications.mock.calls[0]?.[0]).toMatchObject({ limit: 1 });
  expect(ops.listBackgroundWork).not.toHaveBeenCalled();
  opened(true);
  await vi.waitFor(() => expect(document.querySelector('[data-notification-id="notice-1"]')).not.toBeNull());
  expect(document.body.textContent).toContain(notice.body);
  expect(document.querySelector("img")).toBeNull();
  expect(ops.changeNotificationAttention).not.toHaveBeenCalled();
  button("Close Notification Center").click();
  expect(ops.changeNotificationAttention).not.toHaveBeenCalled();
  opened(true);
  await vi.waitFor(() => expect(button("Mark as read")).toBeDefined());
  button("Mark as read").click();
  await vi.waitFor(() => expect(ops.changeNotificationAttention).toHaveBeenCalledOnce());
  expect(ops.changeNotificationAttention.mock.calls[0]?.slice(0, 2)).toEqual([notice.id, "read"]);
});

test("polling keeps work details mounted and exposes owner units without invented progress", async () => {
  const ops = operations();
  const host = document.createElement("div"); document.body.append(host);
  disposers.push(render(() => <NotificationCenter open operations={ops} onClose={() => undefined} onOpenIndexes={() => undefined} onOpenOperationalStatus={() => undefined} />, host));
  await vi.waitFor(() => expect(button("Ongoing work")).toBeDefined()); button("Ongoing work").click();
  await vi.waitFor(() => expect(document.querySelector('[data-work-key="job-1"]')).not.toBeNull());
  expect(document.body.textContent).toContain("Recorded as running");
  expect(document.querySelector('[role="progressbar"]')).toBeNull();
  button("Details").click();
  const row = document.querySelector('[data-work-key="job-1"]');
  ops.listBackgroundWork.mockResolvedValue({ ...work, items: [{ ...job, updatedAt: "2026-09-25T10:01:00Z" }] });
  button("Refresh Notification Center").click();
  await vi.waitFor(() => expect(ops.listBackgroundWork).toHaveBeenCalledTimes(2));
  expect(document.querySelector('[data-work-key="job-1"]')).toBe(row);
  expect(button("Details").getAttribute("aria-expanded")).toBe("true");
  await vi.waitFor(() => expect(button("Refresh Notification Center").disabled).toBe(false));
  ops.listBackgroundWork.mockRejectedValue(new Error("offline"));
  button("Refresh Notification Center").click();
  await vi.waitFor(() => expect(document.body.textContent).toContain("Retained work is stale"));
  expect(document.querySelector('[data-work-key="job-1"]')).toBe(row);
});

test("polls single-flight only while open and visible, and bounds hanging reads", async () => {
  vi.useFakeTimers();
  const visibility = vi.spyOn(document, "hidden", "get").mockReturnValue(false);
  const pending = deferred<NotificationPage>(); const ops = operations(); ops.listNotifications.mockReturnValue(pending.promise);
  const { current, enabled } = mountController(ops);
  await vi.advanceTimersByTimeAsync(5_000); expect(ops.listNotifications).toHaveBeenCalledOnce();
  await vi.advanceTimersByTimeAsync(3_000);
  expect(current.notificationError()).toContain("could not be refreshed");
  expect(ops.listNotifications.mock.calls[0]?.[0]?.signal?.aborted).toBe(true);
  enabled(false); await vi.advanceTimersByTimeAsync(10_000); expect(ops.listNotifications).toHaveBeenCalledOnce();
  pending.resolve(notices); await vi.advanceTimersByTimeAsync(0); expect(current.notifications()).toBeUndefined();
  enabled(true); await vi.advanceTimersByTimeAsync(0); expect(current.notifications()?.items).toHaveLength(1);
  visibility.mockReturnValue(true); document.dispatchEvent(new Event("visibilitychange"));
  await vi.advanceTimersByTimeAsync(10_000); expect(ops.listNotifications).toHaveBeenCalledTimes(2);
});

test("a delayed pre-command poll cannot undo confirmed read or dismissal", async () => {
  const { current, ops } = mountController();
  await vi.waitFor(() => expect(current.notifications()).toBeDefined());
  const pending = deferred<NotificationPage>(); ops.listNotifications.mockReturnValueOnce(pending.promise);
  const refreshing = current.refresh();
  const marking = current.changeAttention(notice, "dismiss");
  await vi.waitFor(() => expect(current.notifications()?.items).toHaveLength(0));
  pending.resolve(notices); await refreshing; await marking;
  await vi.waitFor(() => expect(current.loading()).toBe(false));
  expect(current.notifications()?.items).toHaveLength(0);
  expect(ops.changeNotificationAttention).toHaveBeenCalledOnce();
});

test("lost attention response is inspected without repeating the command", async () => {
  const { current, ops } = mountController();
  await vi.waitFor(() => expect(current.notifications()).toBeDefined());
  ops.changeNotificationAttention.mockRejectedValue(new Error("lost response"));
  await current.changeAttention(notice, "read");
  expect(current.attentionError()).toContain("no command was repeated");
  expect(ops.changeNotificationAttention).toHaveBeenCalledOnce();
  expect(ops.listNotifications).toHaveBeenCalledTimes(2);
  expect(current.notifications()?.items[0]?.readAt).toBeNull();
});

test("dismissed history and pagination use only bounded reads and retain rows after a failed page", async () => {
  const { current, ops } = mountController();
  await vi.waitFor(() => expect(current.notifications()).toBeDefined());
  current.filterNotifications("dismissed");
  await vi.waitFor(() => expect(current.loading()).toBe(false));
  expect(ops.listNotifications.mock.calls.at(-1)?.[0]).toMatchObject({ attention: "dismissed", before: undefined });
  ops.listNotifications.mockRejectedValueOnce(new Error("page unavailable"));
  current.notificationPage("42");
  await vi.waitFor(() => expect(current.notificationError()).toBeDefined());
  expect(ops.listNotifications.mock.calls.at(-1)?.[0]).toMatchObject({ before: "42", attention: "dismissed" });
  expect(current.notifications()?.items).toHaveLength(0);
  current.workPage("next-work");
  await vi.waitFor(() => expect(current.loading()).toBe(false));
  expect(ops.listBackgroundWork.mock.calls.at(-1)?.[0]).toMatchObject({ cursor: "next-work" });
  expect(ops.changeNotificationAttention).not.toHaveBeenCalled();
});

test("authority replacement rejects late attention results", async () => {
  const old = operations(), next = operations();
  const pending = deferred<LocalNotification>(); old.changeNotificationAttention.mockReturnValue(pending.promise);
  const host = document.createElement("div"); document.body.append(host);
  let current!: ReturnType<typeof createNotificationCenterController>, replace!: (value: NotificationOperations) => void;
  disposers.push(render(() => { const [ops, setOps] = createSignal<NotificationOperations>(old); replace = setOps;
    current = createNotificationCenterController({ operations: ops, enabled: () => true }); return null;
  }, host));
  await vi.waitFor(() => expect(current.notifications()).toBeDefined());
  const changing = current.changeAttention(notice, "dismiss");
  replace(next);
  await vi.waitFor(() => expect(next.listNotifications).toHaveBeenCalledOnce());
  pending.resolve({ ...notice, revision: 2, dismissedAt: at, readAt: at }); await changing;
  expect(old.changeNotificationAttention.mock.calls[0]?.[2]?.aborted).toBe(true);
  expect(current.notifications()?.items[0]?.dismissedAt).toBeNull();
  expect(current.busy().size).toBe(0);
});

test("the notification table filters messages and opens inert details without marking read", async () => {
  const ops = operations();
  ops.listNotifications.mockResolvedValue({ ...notices, items: [notice, { ...notice, id: "notice-2", title: "Index updated", readAt: at }] });
  const host = document.createElement("div"); document.body.append(host);
  disposers.push(render(() => <NotificationCenter open operations={ops} onClose={() => undefined} onOpenIndexes={() => undefined} onOpenOperationalStatus={() => undefined} />, host));
  await vi.waitFor(() => expect(document.querySelectorAll("tbody tr[data-notification-id]")).toHaveLength(2));
  expect([...document.querySelectorAll("thead th")].map(cell => cell.textContent)).toEqual(["Notification", "Status", "Received", "Actions"]);
  expect(document.querySelector(".notification-center__toolbar")?.firstElementChild?.classList.contains("br-segmented")).toBe(true);
  expect(document.querySelector(".notification-center__toolbar")?.lastElementChild?.textContent).toBe("Mark all as readDismiss all…");
  expect(button("Show dismissed")).toBeUndefined();
  expect(document.querySelector('input[value="dismissed"]')).not.toBeNull();
  const search = document.querySelector<HTMLInputElement>('input[type="search"]')!;
  search.value = "Index"; search.dispatchEvent(new InputEvent("input", { bubbles: true }));
  expect(document.querySelectorAll("tbody tr[data-notification-id]")).toHaveLength(1);
  expect(document.querySelector("tbody")?.textContent).toContain("Index updated");
  search.value = "nonsense"; search.dispatchEvent(new InputEvent("input", { bubbles: true }));
  expect(document.body.textContent).toContain("No matching notifications on this page");
  button("Clear filters").click();
  document.querySelector<HTMLInputElement>('input[value="unread"]')!.click();
  await vi.waitFor(() => expect(document.querySelectorAll("tbody tr[data-notification-id]")).toHaveLength(1));
  button("Details").click();
  await vi.waitFor(() => expect(button("Close notification details")).toBeDefined());
  expect(document.querySelector(".notification-center__full-body")?.textContent).toBe(notice.body);
  expect(document.querySelector("img")).toBeNull();
  button("Close notification details").click();
  expect(ops.changeNotificationAttention).not.toHaveBeenCalled();
  expect(ops.changeNotificationAttentionBatch).not.toHaveBeenCalled();
});

test("dismiss all requires confirmation and keeps the revision reviewed before new arrivals", async () => {
  const ops = operations();
  const host = document.createElement("div"); document.body.append(host);
  disposers.push(render(() => <NotificationCenter open operations={ops} onClose={() => undefined} onOpenIndexes={() => undefined} onOpenOperationalStatus={() => undefined} />, host));
  await vi.waitFor(() => expect(button("Dismiss all…")?.disabled).toBe(false));
  button("Dismiss all…").click();
  expect(ops.changeNotificationAttentionBatch).not.toHaveBeenCalled();
  await vi.waitFor(() => expect(document.activeElement).toBe(button("Cancel")));
  button("Cancel").click();
  expect(ops.changeNotificationAttentionBatch).not.toHaveBeenCalled();
  button("Dismiss all…").click();
  ops.listNotifications.mockResolvedValue({ ...notices, revision: 2, unreadCount: 2 });
  button("Refresh Notification Center").click();
  await vi.waitFor(() => expect(ops.listNotifications).toHaveBeenCalledTimes(2));
  button("Dismiss notifications").click();
  await vi.waitFor(() => expect(ops.changeNotificationAttentionBatch).toHaveBeenCalledOnce());
  expect(ops.changeNotificationAttentionBatch.mock.calls[0]?.[0]).toMatchObject({ action: "dismiss", throughRevision: 1, before: undefined });
});

test("mark all reads every batch using one cutoff and keeps later arrivals unread", async () => {
  const { current, ops } = mountController();
  await vi.waitFor(() => expect(current.notifications()).toBeDefined());
  const nextBatch = deferred<Awaited<ReturnType<NotificationOperations["changeNotificationAttentionBatch"]>>>();
  ops.changeNotificationAttentionBatch.mockResolvedValueOnce({ action: "read", throughRevision: 1, changedCount: 50, unreadCount: 3, revision: 51, nextCursor: "1" })
    .mockReturnValueOnce(nextBatch.promise);
  ops.listNotifications.mockResolvedValue({ ...notices, revision: 53, unreadCount: 1 });
  const changing = current.changeAllAttention("read");
  await vi.waitFor(() => expect(ops.changeNotificationAttentionBatch).toHaveBeenCalledTimes(2));
  expect(current.bulkAction()).toBe("read"); expect(current.bulkCount()).toBe(50);
  expect(ops.changeNotificationAttentionBatch.mock.calls.map(call => [call[0].throughRevision, call[0].before])).toEqual([[1, undefined], [1, "1"]]);
  nextBatch.resolve({ action: "read", throughRevision: 1, changedCount: 2, unreadCount: 1, revision: 53, nextCursor: null });
  await changing;
  expect(current.unread().count).toBe(1);
  expect(current.attentionMessage()).toBe("52 notifications marked as read.");
  expect(current.bulkAction()).toBeUndefined();
});

test("an uncertain batch stops older batches and reports only confirmed progress", async () => {
  const { current, ops } = mountController();
  await vi.waitFor(() => expect(current.notifications()).toBeDefined());
  ops.changeNotificationAttentionBatch.mockResolvedValueOnce({ action: "dismiss", throughRevision: 1, changedCount: 50, unreadCount: 3, revision: 51, nextCursor: "1" })
    .mockRejectedValueOnce(new Error("lost acknowledgement"));
  await current.changeAllAttention("dismiss");
  expect(ops.changeNotificationAttentionBatch).toHaveBeenCalledTimes(2);
  expect(current.attentionError()).toContain("50 notifications were confirmed dismissed");
  expect(current.attentionError()).toContain("no command was repeated");
  expect(current.attentionMessage()).toBeUndefined();
  expect(current.bulkAction()).toBeUndefined();
});

test("a bulk action cannot continue into replaced authority", async () => {
  const old = operations(), next = operations();
  const pending = deferred<Awaited<ReturnType<NotificationOperations["changeNotificationAttentionBatch"]>>>();
  old.changeNotificationAttentionBatch.mockReturnValueOnce(pending.promise);
  const host = document.createElement("div"); document.body.append(host);
  let current!: ReturnType<typeof createNotificationCenterController>, replace!: (value: NotificationOperations) => void;
  disposers.push(render(() => { const [ops, setOps] = createSignal<NotificationOperations>(old); replace = setOps;
    current = createNotificationCenterController({ operations: ops, enabled: () => true }); return null;
  }, host));
  await vi.waitFor(() => expect(current.notifications()).toBeDefined());
  const changing = current.changeAllAttention("read");
  replace(next);
  await vi.waitFor(() => expect(next.listNotifications).toHaveBeenCalledOnce());
  pending.resolve({ action: "read", throughRevision: 1, changedCount: 50, unreadCount: 0, revision: 51, nextCursor: "1" });
  await changing;
  expect(old.changeNotificationAttentionBatch.mock.calls[0]?.[0].signal?.aborted).toBe(true);
  expect(old.changeNotificationAttentionBatch).toHaveBeenCalledOnce();
  expect(next.changeNotificationAttentionBatch).not.toHaveBeenCalled();
  expect(current.unread().count).toBe(1);
  expect(current.attentionMessage()).toBeUndefined();
});
