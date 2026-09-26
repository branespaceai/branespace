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
  const [loading, setLoading] = createSignal(false);
  const [busy, setBusy] = createSignal<ReadonlySet<string>>(new Set());
  const [includeDismissed, setIncludeDismissed] = createSignal(false);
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
          includeDismissed: detailed && includeDismissed(), signal: request.signal }), DEADLINE_MS, "Notification read"),
        detailed ? withDeadline(operations.listBackgroundWork({ cursor: cursor(), signal: request.signal }), DEADLINE_MS, "Background work read") : Promise.resolve(undefined),
      ]);
      if (!active() || ticket !== sequence || operations !== options.operations()) return;
      const [notices, jobs] = results;
      if (readAttentionRevision === attentionRevision && busy().size === 0) {
        if (notices.status === "fulfilled") {
          const page = notices.value;
          if (page.revision >= unreadRevision) {
            unreadRevision = page.revision;
            setUnread({ count: page.unreadCount, unavailable: false });
            if (detailed) setNotifications({ ...page, items: page.items.map(retained).filter(item => includeDismissed() || !item.dismissedAt) });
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
    if (!operations || busy().has(item.id) || disposed) return;
    const epoch = generation, request = new AbortController(); mutations.add(request);
    attentionRevision++;
    setBusy(current => new Set(current).add(item.id)); setAttentionError(undefined);
    try {
      const changed = await withDeadline(operations.changeNotificationAttention(item.id, action, request.signal), DEADLINE_MS, "Notification attention");
      if (disposed || epoch !== generation || operations !== options.operations()) return;
      attention.set(item.id, retained(changed));
      setNotifications(page => page ? { ...page, items: page.items.map(value => value.id === item.id ? retained(changed) : value)
        .filter(value => includeDismissed() || !value.dismissedAt) } : page);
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
  function changePage(change: () => void) { stopRead(); change(); void refresh(); }
  return { unread, notifications, work, notificationError, workError, attentionError, loading, busy, includeDismissed, before, cursor, refresh, changeAttention,
    showDismissed(value: boolean) { changePage(() => { setIncludeDismissed(value); setBefore(undefined); setNotifications(undefined); }); },
    notificationPage(value?: string) { changePage(() => setBefore(value)); },
    workPage(value?: string) { changePage(() => setCursor(value)); },
  };
}
