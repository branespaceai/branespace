import { createSignal, onCleanup } from "solid-js";

const PREFERENCE = "branespace.desktop-notifications.v1";
export type DesktopAlertKind = "approval" | "completed" | "failed" | "cancelled" | "outcome_unknown";
export type DesktopNotifications = ReturnType<typeof createDesktopNotifications>;
const COPY: Record<DesktopAlertKind, string> = {
  approval: "A conversation needs your approval. Open Branespace to review it.",
  completed: "A conversation turn completed. Open Branespace to view the result.",
  failed: "A conversation turn failed. Open Branespace to inspect its status.",
  cancelled: "A conversation turn was cancelled. Open Branespace to inspect its status.",
  outcome_unknown: "A conversation turn has an uncertain outcome. Open Branespace to review it.",
};

/** Disposable OS presentation; this never publishes or mutates Core notices. */
export function createDesktopNotifications() {
  const supported = () => window.isSecureContext === true && typeof window.Notification === "function";
  const permission = () => supported() ? window.Notification.permission : "default";
  const saved = () => { try { return localStorage.getItem(PREFERENCE) === "enabled"; } catch { return false; } };
  const [enabled, setEnabled] = createSignal(saved());
  const [allowed, setAllowed] = createSignal<NotificationPermission>(permission());
  const [requesting, setRequesting] = createSignal(false);
  const [error, setError] = createSignal<string>();
  const notices = new Map<string, Notification>();
  const tagPrefix = globalThis.crypto?.randomUUID?.() ?? `${Date.now()}-${Math.random()}`;
  let disposed = false, generation = 0;
  function close(key: string) {
    const notice = notices.get(key);
    notices.delete(key);
    if (notice) {
      notice.onclick = null; notice.onclose = null; notice.onerror = null;
      try { notice.close(); } catch { /* OS presentation cannot block view cleanup. */ }
    }
  }
  function closeAll() { for (const key of notices.keys()) close(key); }
  function remember(value: boolean) {
    setEnabled(value);
    try { if (value) localStorage.setItem(PREFERENCE, "enabled"); else localStorage.removeItem(PREFERENCE); }
    catch { /* The explicit choice still applies to this page's lifetime. */ }
  }
  function refreshPermission() {
    setAllowed(permission());
    if (allowed() !== "granted") closeAll();
  }
  async function enable() {
    if (disposed || requesting() || !supported()) return;
    const ticket = ++generation;
    setRequesting(true); setError(undefined);
    try {
      // Call directly from the button's handler, before any await loses gesture custody.
      const result = await window.Notification.requestPermission();
      if (disposed || ticket !== generation) return;
      setAllowed(result);
      remember(result === "granted");
    } catch {
      if (!disposed && ticket === generation) setError("This browser could not enable desktop alerts.");
    } finally { if (!disposed && ticket === generation) setRequesting(false); }
  }
  function disable() {
    generation++; setRequesting(false); remember(false); setError(undefined); closeAll();
  }
  const storage = (event: StorageEvent) => {
    if (event.key !== PREFERENCE && event.key !== null) return;
    generation++; setRequesting(false); setEnabled(saved()); refreshPermission();
    if (!enabled()) closeAll();
  };
  window.addEventListener("focus", refreshPermission);
  window.addEventListener("storage", storage);
  onCleanup(() => {
    disposed = true; generation++; closeAll();
    window.removeEventListener("focus", refreshPermission); window.removeEventListener("storage", storage);
  });
  return {
    enabled, requesting, enable, disable, close,
    status: () => !supported() ? "Desktop alerts are unavailable here. Use a supported desktop browser over HTTPS or localhost."
      : error() ?? (allowed() === "denied" ? "Desktop alerts are blocked in this browser’s site settings."
        : enabled() && allowed() === "granted" ? "Desktop alerts are on for this browser."
          : "Desktop alerts are off."),
    canEnable: () => supported() && allowed() !== "denied" && !requesting(),
    show(key: string, kind: DesktopAlertKind, open: () => void) {
      if (disposed) return;
      if (!enabled() || !supported() || permission() !== "granted") { refreshPermission(); return; }
      close(key);
      try {
        const notice = new window.Notification("Branespace", { body: COPY[kind], tag: `${tagPrefix}:${key}` });
        notices.set(key, notice);
        notice.onclick = () => {
          if (disposed || notices.get(key) !== notice || !enabled()) return;
          close(key); window.focus(); open();
        };
        notice.onclose = () => { if (notices.get(key) === notice) notices.delete(key); };
        notice.onerror = () => {
          if (!disposed && notices.get(key) === notice) {
            close(key); setError("This browser could not show a desktop alert. In-app badges remain available.");
          }
        };
      } catch { setError("This browser could not show a desktop alert. In-app badges remain available."); }
    },
  };
}
