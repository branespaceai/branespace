import { afterEach, expect, test, vi } from "vitest";
import { RelatedReadStatus } from "./relatedReadStatus";

const cleanups: Array<() => void> = [];
afterEach(() => {
  cleanups.splice(0).reverse().forEach(cleanup => cleanup());
  vi.useRealTimers();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
  document.body.replaceChildren();
});

function animation(element: HTMLElement, type: "animationstart" | "animationend", name: string): void {
  const event = new Event(type, { bubbles: true });
  Object.defineProperty(event, "animationName", { value: name });
  element.dispatchEvent(event);
}

async function animatedDetails() {
  vi.useFakeTimers();
  vi.spyOn(window, "scrollTo").mockImplementation(() => {});
  const computedStyle = window.getComputedStyle.bind(window);
  vi.stubGlobal("getComputedStyle", (element: Element, pseudo?: string | null) => {
    const style = computedStyle(element, pseudo);
    const originalAnimationName = style.animationName;
    // Browsers return live styles. jsdom has no CSS animation engine, so expose
    // UIKit's actual in/out names to the installed solid-presence lifecycle.
    Object.defineProperty(style, "animationName", { get: () => {
      const kind = element.matches(".br-dialog") ? "dialog" : element.matches(".br-overlay") ? "overlay" : undefined;
      return kind ? `br-${kind}-${element.hasAttribute("data-expanded") ? "in" : "out"}` : originalAnimationName;
    } });
    return style;
  });
  const composer = document.createElement("textarea");
  const status = new RelatedReadStatus(vi.fn(), () => composer);
  document.body.append(status.fallback, composer);
  cleanups.push(() => status.dispose());
  status.update("records", { message: "Record check failed.", refreshing: false });
  await vi.advanceTimersByTimeAsync(5_000);
  status.button.focus();
  status.button.click();
  await vi.advanceTimersByTimeAsync(0);
  const dialog = document.querySelector<HTMLElement>('[role="dialog"]')!;
  const overlay = document.querySelector<HTMLElement>(".br-overlay")!;
  animation(dialog, "animationstart", "br-dialog-in");
  animation(overlay, "animationstart", "br-overlay-in");
  const exited = vi.fn();
  dialog.addEventListener("focusScope.autoFocusOnUnmount", exited);
  return { status, composer, dialog, exited, finishExit: async () => {
    animation(dialog, "animationend", "br-dialog-out");
    animation(overlay, "animationend", "br-overlay-out");
    await vi.advanceTimersByTimeAsync(1);
  } };
}

test.each([false, true])("restores focus after animated exit and Kobalte cleanup (recovered=%s)", async recovered => {
  const { status, composer, dialog, exited, finishExit } = await animatedDetails();
  if (recovered) status.update("records", undefined);
  const target = recovered ? composer : status.button;
  const restore = vi.spyOn(target, "focus");
  dialog.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", bubbles: true }));
  await vi.advanceTimersByTimeAsync(50);
  expect(dialog.isConnected).toBe(true);
  expect(dialog.hasAttribute("data-closed")).toBe(true);
  expect(exited).not.toHaveBeenCalled();
  expect(restore).not.toHaveBeenCalled();
  await finishExit();
  expect(dialog.isConnected).toBe(false);
  expect(exited).toHaveBeenCalledOnce();
  expect(restore).toHaveBeenCalledOnce();
  expect(document.activeElement).toBe(target);
});

test("deactivation suppresses restoration through delayed exit cleanup", async () => {
  const { status, composer, dialog, exited, finishExit } = await animatedDetails();
  const restore = vi.spyOn(status.button, "focus");
  status.dismiss();
  composer.focus();
  await vi.advanceTimersByTimeAsync(50);
  expect(dialog.isConnected).toBe(true);
  expect(restore).not.toHaveBeenCalled();
  await finishExit();
  expect(exited).toHaveBeenCalledOnce();
  expect(restore).not.toHaveBeenCalled();
  expect(document.activeElement).toBe(composer);
  expect(status.button.getAttribute("aria-expanded")).toBe("false");
});
