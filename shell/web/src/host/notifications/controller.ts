import { createEffect, createSignal, onCleanup, onMount, untrack } from "solid-js";
import { withDeadline } from "../../composition/lifecycle";
import type { BackgroundWorkPage, LocalNotification, NotificationOperations, NotificationPage } from "../../contracts/operational/notifications";

const DEADLINE_MS = 8_000;
const POLL_MS = 5_000;
const CLOSED_POLL_MS = 15_000;

export interface NotificationUnreadState {
  readonly count: number | undefined;
  readonly unavailable: boolean;
}

/** Disposable read projection. Only Core owns attention facts and work state. */
export function createNotificationCenterController(options: {
  operations: () => NotificationOperations | undefined;
  enabled: () => boolean;
  observeUnread?: boolean;
}) {
  const [unread, setUnread] = createSignal<NotificationUnreadState>({ count: undefined, unavailable: true });
  const [notifications, setNotifications] = createSignal<NotificationPage>();
  const [work, setWork] = createSignal<BackgroundWorkPage>();
  const [notificationError, setNotificationError] = createSignal<string>();
  const [workError, setWorkError] = createSignal<string>();
  const [attentionError, setAttentionError] = createSignal<string>();
  const [attentionMessage, setAttentionMessage] = createSignal<string>();
  const [bulkAction, setBulkAction] = createSignal<"read" | "dismiss">();
  const [bulkCount, setBulkCount] = createSignal(0);
  const [loading, setLoading] = createSignal(false);
  const [busy, setBusy] = createSignal<ReadonlySet<string>>(new Set());
  const [filter, setFilter] = createSignal<"all" | "unread" | "dismissed">("all");
  const [before, setBefore] = createSignal<string>();
  const [cursor, setCursor] = createSignal<string>();
  const [visible, setVisible] = createSignal(!document.hidden);
  let sequence = 0, generation = 0, attentionRevision = 0, unreadRevision = 0, disposed = false;
  let currentOperations: NotificationOperations | undefined;
  let controller: AbortController | undefined;
  const mutations = new Set<AbortController>();
  const attention = new Map<string, LocalNotification>();
  let timer: ReturnType<typeof setTimeout> | undefined;
  let inflight: Promise<void> | undefined;
  let refreshQueued = false;
  const active = () => !disposed && (options.enabled() || options.observeUnread === true) && visible();

  function stopRead() {
    sequence++; clearTimeout(timer); controller?.abort(); controller = undefined;
    inflight = undefined; refreshQueued = false; setLoading(false);
  }
  createEffect(() => {
    const operations = options.operations(), enabled = options.enabled(), isVisible = visible();
    stopRead();
    if (operations !== currentOperations) {
      generation++; currentOperations = operations;
      for (const mutation of mutations) mutation.abort();
      attention.clear(); setBusy(new Set<string>()); setNotifications(undefined); setWork(undefined);
      setBulkAction(undefined); setBulkCount(0); setAttentionMessage(undefined);
      setBefore(undefined); setCursor(undefined); setAttentionError(undefined);
      unreadRevision = 0; setUnread({ count: undefined, unavailable: true });
    }
    if ((enabled || options.observeUnread) && isVisible) untrack(() => void refresh());
  });
  onMount(() => {
    const change = () => setVisible(!document.hidden);
    const focus = () => { if (active() && !inflight) void refresh(); };
    document.addEventListener("visibilitychange", change);
    window.addEventListener("focus", focus);
    onCleanup(() => { document.removeEventListener("visibilitychange", change); window.removeEventListener("focus", focus); });
  });
  onCleanup(() => { disposed = true; generation++; stopRead(); for (const mutation of mutations) mutation.abort(); });

  function retained(item: LocalNotification): LocalNotification {
    const confirmed = attention.get(item.id);
    return confirmed && confirmed.revision > item.revision ? confirmed : item;
  }
  function matchesFilter(item: LocalNotification): boolean {
    return filter() === "dismissed" ? !!item.dismissedAt : !item.dismissedAt && (filter() !== "unread" || !item.readAt);
  }
  function refresh(): Promise<void> {
    if (!active()) return Promise.resolve();
    if (inflight) { refreshQueued = true; return inflight; }
    clearTimeout(timer);
    const operations = options.operations();
    if (!operations) {
      setUnread(previous => ({ ...previous, unavailable: true }));
      setNotificationError("Notifications are unavailable. Reconnect to Core to inspect the inbox.");
      setWorkError("Ongoing work is unavailable. Its completion could not be confirmed.");
      return Promise.resolve();
    }
    const ticket = ++sequence, readAttentionRevision = attentionRevision, detailed = options.enabled();
    const request = new AbortController(); controller = request; setLoading(true);
    const attempt = (async () => {
      const results = await Promise.allSettled([
        withDeadline(operations.listNotifications({ limit: detailed ? 50 : 1, before: detailed ? before() : undefined,
          includeDismissed: false, attention: detailed && filter() !== "all" ? filter() as "unread" | "dismissed" : undefined,
          signal: request.signal }), DEADLINE_MS, "Notification read"),
        detailed ? withDeadline(operations.listBackgroundWork({ cursor: cursor(), signal: request.signal }), DEADLINE_MS, "Background work read") : Promise.resolve(undefined),
      ]);
      if (!active() || ticket !== sequence || operations !== options.operations()) return;
      const [notices, jobs] = results;
      if (readAttentionRevision === attentionRevision && busy().size === 0 && !bulkAction()) {
        if (notices.status === "fulfilled") {
          const page = notices.value;
          if (page.revision >= unreadRevision) {
            unreadRevision = page.revision;
            setUnread({ count: page.unreadCount, unavailable: false });
            if (detailed) setNotifications({ ...page, items: page.items.map(retained).filter(matchesFilter) });
            setNotificationError(undefined);
          }
        } else {
          setUnread(previous => ({ ...previous, unavailable: true }));
          setNotificationError("Notifications could not be refreshed. Any retained messages are stale.");
        }
      }
      if (jobs.status === "fulfilled" && jobs.value) { setWork(jobs.value); setWorkError(undefined); }
      else if (jobs.status === "rejected") setWorkError("Ongoing work could not be refreshed. Retained work is stale; completion is unconfirmed.");
    })().finally(() => {
      request.abort();
      if (ticket !== sequence) return;
      controller = undefined; inflight = undefined; setLoading(false);
      if (active()) {
        if (refreshQueued) { refreshQueued = false; void refresh(); }
        else timer = setTimeout(() => void refresh(), options.enabled() ? POLL_MS : CLOSED_POLL_MS);
      }
    });
    inflight = attempt;
    return attempt;
  }

  async function changeAttention(item: LocalNotification, action: "read" | "dismiss") {
    const operations = options.operations();
    if (!operations || busy().has(item.id) || bulkAction() || disposed) return;
    const epoch = generation, request = new AbortController(); mutations.add(request);
    attentionRevision++;
    setBusy(current => new Set(current).add(item.id)); setAttentionError(undefined); setAttentionMessage(undefined);
    try {
      const changed = await withDeadline(operations.changeNotificationAttention(item.id, action, request.signal), DEADLINE_MS, "Notification attention");
      if (disposed || epoch !== generation || operations !== options.operations()) return;
      attention.set(item.id, retained(changed));
      setNotifications(page => page ? { ...page, items: page.items.map(value => value.id === item.id ? retained(changed) : value)
        .filter(matchesFilter) } : page);
    } catch {
      if (!disposed && epoch === generation) setAttentionError("The attention change could not be confirmed. Refresh to inspect its saved state; no command was repeated.");
    } finally {
      request.abort(); mutations.delete(request);
      if (!disposed && epoch === generation) {
        attentionRevision++;
        setBusy(current => { const next = new Set(current); next.delete(item.id); return next; });
        await refresh();
      }
    }
  }
  async function changeAllAttention(action: "read" | "dismiss", throughRevision = notifications()?.revision) {
    const operations = options.operations();
    if (!operations || bulkAction() || busy().size || disposed || notificationError() || throughRevision === undefined) return;
    const epoch = generation, request = new AbortController(); mutations.add(request);
    stopRead(); attentionRevision++; setBulkAction(action); setBulkCount(0);
    setAttentionError(undefined); setAttentionMessage(undefined);
    let before: string | undefined;
    try {
      do {
        const result = await withDeadline(operations.changeNotificationAttentionBatch({ action, throughRevision, before,
          signal: request.signal }), 30_000, "Notification attention batch");
        if (disposed || epoch !== generation || operations !== options.operations()) return;
        setBulkCount(value => value + result.changedCount);
        unreadRevision = Math.max(unreadRevision, result.revision);
        setUnread({ count: result.unreadCount, unavailable: false });
        before = result.nextCursor ?? undefined;
      } while (before !== undefined);
      setAttentionMessage(`${bulkCount()} ${bulkCount() === 1 ? "notification" : "notifications"} ${action === "read" ? "marked as read" : "dismissed"}.`);
    } catch {
      if (!disposed && epoch === generation) setAttentionError(
        `The last change could not be confirmed. ${bulkCount()} ${bulkCount() === 1 ? "notification was" : "notifications were"} confirmed ${action === "read" ? "read" : "dismissed"} before it stopped. Refresh to check the inbox; no command was repeated.`);
    } finally {
      request.abort(); mutations.delete(request);
      if (!disposed && epoch === generation) {
        attentionRevision++; setBulkAction(undefined);
        await refresh();
      }
    }
  }
  function changePage(change: () => void) { stopRead(); change(); void refresh(); }
  return { unread, notifications, work, notificationError, workError, attentionError, attentionMessage, bulkAction, bulkCount,
    loading, busy, filter, before, cursor, refresh, changeAttention, changeAllAttention,
    filterNotifications(value: "all" | "unread" | "dismissed") { changePage(() => { setFilter(value); setBefore(undefined); setNotifications(undefined); }); },
    notificationPage(value?: string) { changePage(() => setBefore(value)); },
    workPage(value?: string) { changePage(() => setCursor(value)); },
  };
}
