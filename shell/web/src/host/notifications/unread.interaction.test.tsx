import { createSignal } from "solid-js";
import { render } from "solid-js/web";
import { afterEach, expect, test, vi } from "vitest";
import type { LocalNotification, NotificationOperations, NotificationPage } from "../../contracts/operational/notifications";
import { SystemMenu } from "../app/SystemMenu";
import { appearanceDefaults } from "../appearance/appearance";
import { createNotificationCenterController, type NotificationUnreadState } from "./controller";

const at = "2026-09-25T10:00:00Z";
const page = (revision: number, unreadCount: number): NotificationPage => ({ revision, unreadCount, items: [], nextCursor: null, observedAt: at });
const disposers: (() => void)[] = [];
afterEach(() => { disposers.splice(0).forEach(dispose => dispose()); document.body.replaceChildren(); vi.restoreAllMocks(); vi.useRealTimers(); });
function deferred<T>() { let resolve!: (value: T) => void; const promise = new Promise<T>(done => { resolve = done; }); return { promise, resolve }; }
function operations() {
  return {
    listNotifications: vi.fn<NotificationOperations["listNotifications"]>(async () => page(1, 4)),
    listBackgroundWork: vi.fn<NotificationOperations["listBackgroundWork"]>(async () => ({ items: [], totalCount: 0, hasMore: false, nextCursor: null, observedAt: at })),
    changeNotificationAttention: vi.fn<NotificationOperations["changeNotificationAttention"]>(),
    changeNotificationAttentionBatch: vi.fn<NotificationOperations["changeNotificationAttentionBatch"]>(),
  };
}
function mount(ops = operations()) {
  const host = document.createElement("div"); document.body.append(host);
  let current!: ReturnType<typeof createNotificationCenterController>;
  let open!: (value: boolean) => void, replace!: (value: NotificationOperations | undefined) => void;
  const dispose = render(() => {
    const [enabled, setEnabled] = createSignal(false), [provider, setProvider] = createSignal<NotificationOperations | undefined>(ops);
    open = setEnabled; replace = setProvider;
    current = createNotificationCenterController({ operations: provider, enabled, observeUnread: true });
    return null;
  }, host);
  disposers.push(dispose);
  return { current, ops, open, replace, dispose };
}

test("observes the global count with the panel closed without reading work, and pauses hidden polling", async () => {
  vi.useFakeTimers();
  const hidden = vi.spyOn(document, "hidden", "get").mockReturnValue(false);
  const { current, ops, dispose } = mount();
  await vi.advanceTimersByTimeAsync(0);
  expect(current.unread()).toEqual({ count: 4, unavailable: false });
  expect(current.notifications()).toBeUndefined();
  expect(ops.listNotifications.mock.calls[0]?.[0]).toMatchObject({ limit: 1, before: undefined, includeDismissed: false });
  expect(ops.listBackgroundWork).not.toHaveBeenCalled();
  ops.listNotifications.mockResolvedValue(page(2, 7));
  await vi.advanceTimersByTimeAsync(15_000);
  expect(current.unread().count).toBe(7);
  hidden.mockReturnValue(true); document.dispatchEvent(new Event("visibilitychange"));
  await vi.advanceTimersByTimeAsync(30_000);
  expect(ops.listNotifications).toHaveBeenCalledTimes(2);
  hidden.mockReturnValue(false); document.dispatchEvent(new Event("visibilitychange"));
  await vi.advanceTimersByTimeAsync(0);
  expect(ops.listNotifications).toHaveBeenCalledTimes(3);
  dispose(); await vi.advanceTimersByTimeAsync(30_000);
  expect(ops.listNotifications).toHaveBeenCalledTimes(3);
});

test("retains failed observations, rejects older revisions, refreshes on focus, and hides obsolete authority counts", async () => {
  vi.useFakeTimers();
  const { current, ops, replace } = mount(); await vi.advanceTimersByTimeAsync(0);
  ops.listNotifications.mockRejectedValueOnce(new Error("offline"));
  window.dispatchEvent(new Event("focus")); await vi.advanceTimersByTimeAsync(0);
  expect(current.unread()).toEqual({ count: 4, unavailable: true });
  ops.listNotifications.mockResolvedValue(page(2, 2));
  await current.refresh(); expect(current.unread()).toEqual({ count: 2, unavailable: false });
  ops.listNotifications.mockResolvedValue(page(1, 4));
  await current.refresh(); expect(current.unread().count).toBe(2);
  const pending = deferred<NotificationPage>(); ops.listNotifications.mockReturnValue(pending.promise);
  void current.refresh();
  replace(undefined); expect(current.unread().count).toBeUndefined();
  pending.resolve(page(99, 99)); await vi.advanceTimersByTimeAsync(0);
  expect(current.unread()).toEqual({ count: undefined, unavailable: true });
  const next = operations(); next.listNotifications.mockResolvedValue(page(1, 0)); replace(next);
  await vi.advanceTimersByTimeAsync(0);
  expect(current.unread()).toEqual({ count: 0, unavailable: false });
});

test("closed count requests are single-flight, bounded, and superseded when opening the panel", async () => {
  vi.useFakeTimers();
  const pending = deferred<NotificationPage>(); const ops = operations(); ops.listNotifications.mockReturnValueOnce(pending.promise);
  const { current, open } = mount(ops);
  window.dispatchEvent(new Event("focus")); await vi.advanceTimersByTimeAsync(7_999);
  expect(ops.listNotifications).toHaveBeenCalledOnce();
  await vi.advanceTimersByTimeAsync(1);
  expect(current.unread()).toEqual({ count: undefined, unavailable: true });
  expect(ops.listNotifications.mock.calls[0]?.[0]?.signal?.aborted).toBe(true);
  open(true); await vi.advanceTimersByTimeAsync(0);
  expect(ops.listNotifications.mock.calls[1]?.[0]?.limit).toBe(50);
  expect(ops.listBackgroundWork).toHaveBeenCalledOnce();
  pending.resolve(page(99, 99)); await vi.advanceTimersByTimeAsync(0);
  expect(current.unread().count).toBe(4);
});

test("an attention command settling after close refreshes the same count without repeating the command", async () => {
  vi.useFakeTimers();
  const { current, ops, open } = mount(); await vi.advanceTimersByTimeAsync(0);
  open(true); await vi.advanceTimersByTimeAsync(0);
  const pending = deferred<LocalNotification>(); ops.changeNotificationAttention.mockReturnValue(pending.promise);
  const notice: LocalNotification = { id: "one", revision: 1, sourceKind: "kernel", sourceId: "test", title: "Done", body: "", severity: "info", createdAt: at, readAt: null, dismissedAt: null };
  const changing = current.changeAttention(notice, "dismiss");
  open(false); await vi.advanceTimersByTimeAsync(0);
  ops.listNotifications.mockResolvedValue(page(2, 3));
  pending.resolve({ ...notice, revision: 2, readAt: at, dismissedAt: at });
  await changing;
  expect(current.unread()).toEqual({ count: 3, unavailable: false });
  expect(ops.listNotifications.mock.calls.at(-1)?.[0]?.limit).toBe(1);
  expect(ops.changeNotificationAttention).toHaveBeenCalledOnce();
});

test("the System trigger and first menu item use neutral Kobalte badges separate from operational issues", async () => {
  const host = document.createElement("div"); document.body.append(host);
  let setUnread!: (value: NotificationUnreadState) => void;
  disposers.push(render(() => {
    const [open, setOpen] = createSignal(false), [unread, update] = createSignal<NotificationUnreadState>({ count: 4, unavailable: false }); setUnread = update;
    return <SystemMenu open={open()} onOpenChange={setOpen} triggerRef={() => undefined} settingsOpen={false}
      workspace={{ archiveDialogOpen: false, archivedSessionCount: 0, busy: false, safeMode: false, spatialEnabled: false }}
      releaseDifferenceCount={0} operationalStatus={{ label: "Alternate", mode: "alternate", issueCount: 2, attentionCount: 2, unavailable: false, open() {} }}
      notificationUnread={unread()} appearance={appearanceDefaults} onAppearanceChange={() => undefined}
      onWorkspaceCommand={() => undefined} onOpenSection={() => undefined} onOpenOnboarding={() => undefined}
      onOpenAbout={() => undefined} onOpenRestart={() => undefined} onOpenOperationalStatus={() => undefined} onOpenNotifications={() => undefined}
      onCloseAutoFocus={() => undefined} modules={() => null} />;
  }, host));
  const trigger = host.querySelector<HTMLButtonElement>(".system-menu__trigger")!;
  const badge = trigger.querySelector<HTMLElement>(".system-menu__notification-count")!;
  expect(badge.classList.contains("br-badge")).toBe(true);
  expect(badge.hasAttribute("data-tone")).toBe(false);
  expect(badge.getAttribute("aria-label")).toBe("4 unread notifications");
  expect(trigger.getAttribute("aria-describedby")).toContain(badge.id);
  trigger.dispatchEvent(new MouseEvent("pointerdown", { button: 0, bubbles: true }));
  const item = document.querySelector<HTMLElement>('[role="menuitem"]')!;
  expect(item.textContent).toBe("Notification Center4");
  expect(item.querySelector(".br-badge")?.textContent).toBe("4");
  setUnread({ count: 1, unavailable: true });
  expect(document.querySelector('[role="menuitem"]')).toBe(item);
  expect(badge.title).toBe("Last known: 1 unread notification; current count unavailable");
  setUnread({ count: 0, unavailable: false });
  expect(document.querySelector(".system-menu__notification-count")).toBeNull();
  expect(trigger.querySelector(".system-menu__issue-count")?.textContent).toBe("2");
});
