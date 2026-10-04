import { createRoot } from "solid-js";
import { render } from "solid-js/web";
import { afterEach, beforeEach, expect, test, vi } from "vitest";
import { NotificationCenter } from "./NotificationCenter";
import { createDesktopNotifications, type DesktopNotifications } from "./desktop";

const disposers: Array<() => void> = [];
const notices: Array<{ title: string; options: NotificationOptions; close: ReturnType<typeof vi.fn>;
  onclick: (() => void) | null; onclose: (() => void) | null; onerror: (() => void) | null }> = [];
let permission: NotificationPermission;
let fail: boolean;
const requestPermission = vi.fn<() => Promise<NotificationPermission>>(async () => permission = "granted");
const browserNotification = Object.assign(vi.fn(function (title: string, options: NotificationOptions) {
  if (fail) throw new TypeError("Unsupported constructor");
  const notice = { title, options, close: vi.fn(), onclick: null, onclose: null, onerror: null };
  notices.push(notice); return notice;
}), { requestPermission });
Object.defineProperty(browserNotification, "permission", { get: () => permission });
function setup() {
  let desktop!: DesktopNotifications;
  createRoot(dispose => { disposers.push(dispose); desktop = createDesktopNotifications(); });
  return desktop;
}
beforeEach(() => {
  vi.stubGlobal("ResizeObserver", class { observe() {} unobserve() {} disconnect() {} });
  localStorage.clear(); permission = "default"; fail = false; notices.length = 0;
  requestPermission.mockReset().mockImplementation(async () => permission = "granted");
  browserNotification.mockClear();
  vi.stubGlobal("Notification", browserNotification); vi.stubGlobal("isSecureContext", true);
  vi.spyOn(window, "focus").mockImplementation(() => undefined);
});
afterEach(() => {
  for (const dispose of disposers.splice(0).reverse()) dispose();
  document.body.replaceChildren(); localStorage.clear(); vi.restoreAllMocks(); vi.unstubAllGlobals();
});

test("permission requires the enable button; fixed-text alerts click only navigates", async () => {
  const desktop = setup(), open = vi.fn();
  const host = document.createElement("div"); document.body.append(host);
  disposers.push(render(() => <NotificationCenter open desktop={desktop} operations={undefined}
    onClose={() => undefined} onOpenIndexes={() => undefined} onOpenOperationalStatus={() => undefined} />, host));
  desktop.show("view:approval", "approval", open);
  expect(requestPermission).not.toHaveBeenCalled(); expect(notices).toHaveLength(0);
  const button = Array.from(document.querySelectorAll("button")).find(button => button.textContent === "Enable desktop alerts")!;
  button.click(); expect(requestPermission).toHaveBeenCalledOnce();
  await vi.waitFor(() => expect(desktop.enabled()).toBe(true));
  expect(button.textContent).toBe("Turn off desktop alerts");
  desktop.show("view:approval", "approval", open);
  expect(notices[0]!.title).toBe("Branespace");
  expect(notices[0]!.options.body).toBe("A conversation needs your approval. Open Branespace to review it.");
  notices[0]!.onclick?.();
  expect(window.focus).toHaveBeenCalledOnce(); expect(open).toHaveBeenCalledOnce();
  expect(notices[0]!.close).toHaveBeenCalledOnce();
  button.click(); expect(desktop.enabled()).toBe(false);
  desktop.show("next", "failed", open); expect(notices).toHaveLength(1);
});

test("denied, dismissed, and unsupported permission never enable notifications", async () => {
  const desktop = setup();
  requestPermission.mockImplementationOnce(async () => permission = "denied"); await desktop.enable();
  expect(desktop.enabled()).toBe(false); expect(desktop.canEnable()).toBe(false); expect(desktop.status()).toContain("blocked");
  permission = "default"; window.dispatchEvent(new Event("focus"));
  requestPermission.mockImplementationOnce(async () => permission = "default"); await desktop.enable();
  expect(desktop.enabled()).toBe(false);
  vi.stubGlobal("Notification", undefined);
  expect(desktop.status()).toContain("unavailable"); await desktop.enable(); expect(requestPermission).toHaveBeenCalledTimes(2);
});

test("late permission cannot reenable after disable or disposal", async () => {
  let resolve!: (value: NotificationPermission) => void;
  requestPermission.mockImplementation(() => new Promise(r => { resolve = r; }));
  const desktop = setup(); const enable = desktop.enable(); desktop.disable();
  resolve("granted"); await enable; expect(desktop.enabled()).toBe(false);
  const late = desktop.enable(); disposers.pop()!(); resolve("granted"); await late;
  expect(localStorage.length).toBe(0);
});

test("replaced alerts lose navigation; delivery errors preserve the app path", async () => {
  const desktop = setup(), old = vi.fn(), next = vi.fn(); await desktop.enable();
  desktop.show("same", "approval", old); const delayedClick = notices[0]!.onclick;
  desktop.show("same", "completed", next); delayedClick?.();
  expect(old).not.toHaveBeenCalled(); expect(notices[0]!.close).toHaveBeenCalledOnce();
  notices[1]!.onerror?.(); expect(desktop.status()).toContain("could not show");
  fail = true; expect(() => desktop.show("failure", "failed", next)).not.toThrow();
  expect(desktop.status()).toContain("In-app badges remain available");
});

test("revocation, preference changes and cleanup close alerts", async () => {
  const desktop = setup(); await desktop.enable(); desktop.show("one", "approval", vi.fn());
  permission = "denied"; window.dispatchEvent(new Event("focus")); expect(notices[0]!.close).toHaveBeenCalledOnce();
  permission = "granted"; desktop.show("two", "approval", vi.fn());
  localStorage.clear(); window.dispatchEvent(new StorageEvent("storage", { key: null }));
  expect(desktop.enabled()).toBe(false); expect(notices[1]!.close).toHaveBeenCalledOnce();
  await desktop.enable(); desktop.show("three", "approval", vi.fn());
  const click = notices[2]!.onclick; disposers.pop()!(); click?.();
  expect(notices[2]!.close).toHaveBeenCalledOnce(); expect(window.focus).not.toHaveBeenCalled();
});
