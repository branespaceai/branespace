import { afterEach, describe, expect, test } from "vitest";
import { trackSpatialPointerGesture } from "./pointerGesture";

const cleanups: Array<() => void> = [];
afterEach(() => { for (const cleanup of cleanups.splice(0)) cleanup(); });
function setup() {
  const container = document.createElement("div");
  document.body.append(container);
  const abort = new AbortController();
  let enabled = true;
  const reject = trackSpatialPointerGesture(container, () => enabled, abort.signal);
  cleanups.push(() => { abort.abort(); container.remove(); });
  const pointer = (type: string, x: number, y = 20, id = 1, target: EventTarget = container) => {
    const event = new MouseEvent(type, { bubbles: true, clientX: x, clientY: y, button: 0 });
    Object.defineProperty(event, "pointerId", { value: id });
    target.dispatchEvent(event);
  };
  const click = (x: number, detail = 1) => reject(new MouseEvent("click", {
    clientX: x, clientY: 20, detail,
  }));
  return { container, abort, pointer, click, disable: () => { enabled = false; } };
}

describe("spatial pointer gestures", () => {
  test("keeps ordinary clicks and small hand movement; rejects drag then permits the next click", () => {
    const { pointer, click } = setup();
    pointer("pointerdown", 20); pointer("pointerup", 23);
    expect(click(23)).toBe(false);
    pointer("pointerdown", 20); pointer("pointermove", 80); pointer("pointerup", 80);
    expect(click(80)).toBe(true);
    pointer("pointerdown", 80); pointer("pointerup", 80);
    expect(click(80)).toBe(false);
  });
  test("remembers an excursion even when released at the original point", () => {
    const { pointer, click } = setup();
    pointer("pointerdown", 20); pointer("pointermove", 80); pointer("pointerup", 20);
    expect(click(20)).toBe(true);
  });
  test("checks the release position even when no move event was delivered", () => {
    const { pointer, click } = setup();
    pointer("pointerdown", 20); pointer("pointerup", 80);
    expect(click(80)).toBe(true);
  });
  test("tracks captured movement outside the scene and rejects cancelled gestures", () => {
    const { pointer, click } = setup();
    pointer("pointerdown", 20); pointer("pointermove", 80, 20, 1, window);
    pointer("pointerup", 20, 20, 1, window);
    expect(click(20)).toBe(true);
    pointer("pointerdown", 20); pointer("pointercancel", 20);
    expect(click(20)).toBe(true);
  });
  test("does not turn multi-pointer gestures into clicks", () => {
    const { pointer, click } = setup();
    pointer("pointerdown", 20); pointer("pointerdown", 20, 20, 2);
    pointer("pointerup", 20); pointer("pointerup", 20, 20, 2);
    expect(click(20)).toBe(true);
  });
  test("leaving the scene rejects the gesture without blocking keyboard activation", () => {
    const { pointer, click } = setup();
    pointer("pointerdown", 20); pointer("pointerleave", 20);
    expect(click(20, 0)).toBe(false);
    pointer("pointerup", 20);
    expect(click(20)).toBe(true);
  });
  test("does not intercept reader mode and removes listeners on disposal", () => {
    const { pointer, click, disable } = setup();
    disable(); pointer("pointerdown", 20); pointer("pointermove", 80);
    expect(click(80)).toBe(false);
    const disposed = setup();
    disposed.abort.abort();
    disposed.pointer("pointerdown", 20); disposed.pointer("pointermove", 80);
    expect(disposed.click(80)).toBe(false);
  });
});
