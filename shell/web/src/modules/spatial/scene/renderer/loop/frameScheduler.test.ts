import { afterEach, beforeEach, describe, expect, test, vi } from "vitest";
import { FrameScheduler, HEARTBEAT_FRAME_MS, REST_AFTER_MS } from "./frameScheduler";

let visibility: DocumentVisibilityState = "visible";
Object.defineProperty(document, "visibilityState", {
  configurable: true,
  get: () => visibility,
});

const frames = new Map<number, FrameRequestCallback>();
let nextFrame = 1;

function drain(): number {
  const pending = [...frames.values()];
  frames.clear();
  for (const callback of pending) callback(performance.now());
  return pending.length;
}

function mount(options: { reduced?: boolean; isReader?: () => boolean } = {}) {
  const container = document.createElement("div");
  const canvas = document.createElement("canvas");
  vi.spyOn(canvas, "getClientRects").mockImplementation(
    () => [{ width: 10, height: 10 }] as unknown as DOMRectList,
  );
  const calls: string[] = [];
  const scheduler = new FrameScheduler({
    container,
    canvas,
    reducedMotion: options.reduced ? ({ matches: true } as MediaQueryList) : undefined,
    signal: new AbortController().signal,
    isReader: options.isReader ?? (() => false),
    ambientAllowed: () => true,
    draw: (_time, immediate) => {
      scheduler.beginFrame();
      calls.push(immediate ? "draw:now" : "draw");
      scheduler.frameDone(false);
    },
    onRest: (resting) => calls.push(`rest:${resting}`),
  });
  return { scheduler, container, calls };
}

beforeEach(() => {
  vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout", "performance"] });
  vi.stubGlobal("requestAnimationFrame", (callback: FrameRequestCallback) => {
    const id = nextFrame++;
    frames.set(id, callback);
    return id;
  });
  vi.stubGlobal("cancelAnimationFrame", (id: number) => frames.delete(id));
});

afterEach(() => {
  visibility = "visible";
  frames.clear();
  vi.unstubAllGlobals();
  vi.useRealTimers();
});

describe("frame scheduler", () => {
  test("reduced-motion scene changes share a single settled frame without starting animation", () => {
    let reader = false;
    const { scheduler, calls } = mount({ reduced: true, isReader: () => reader });
    scheduler.invalidate(); // conversation's cards have changed
    scheduler.invalidate(); // their related particles have now changed too
    expect(calls).toEqual([]);
    expect(drain()).toBe(1);
    expect(calls).toEqual(["draw:now"]);
    vi.advanceTimersByTime(HEARTBEAT_FRAME_MS * 4);
    expect(drain()).toBe(0);
    scheduler.invalidate();
    reader = true;
    scheduler.invalidate(); // reader geometry and hover still settle synchronously
    expect(calls).toEqual(["draw:now", "draw:now"]);
    expect(drain()).toBe(0);
    scheduler.dispose();
  });

  test("heartbeats after a still frame, rests after long silence, and wakes on input", () => {
    const { scheduler, container, calls } = mount();
    scheduler.invalidate();
    expect(drain()).toBe(1);
    expect(calls).toEqual(["draw"]);
    // A still frame leaves a heartbeat behind, at a bounded rate.
    vi.advanceTimersByTime(HEARTBEAT_FRAME_MS + 1);
    expect(drain()).toBe(1);
    expect(calls).toEqual(["draw", "draw"]);

    // Silence for the rest period: the scene rests and asks for nothing.
    vi.advanceTimersByTime(REST_AFTER_MS + 1);
    drain();
    calls.length = 0;
    expect(scheduler.resting).toBe(true);
    expect(scheduler.heartbeatAllowed()).toBe(false);
    vi.advanceTimersByTime(HEARTBEAT_FRAME_MS * 4);
    expect(frames.size).toBe(0);

    // A pointer on the scene wakes it: ambient sources resume and a frame comes.
    container.dispatchEvent(new PointerEvent("pointermove", { bubbles: true }));
    expect(scheduler.resting).toBe(false);
    expect(calls).toEqual(["rest:false"]);
    expect(drain()).toBe(1);
    vi.advanceTimersByTime(HEARTBEAT_FRAME_MS + 1);
    expect(frames.size).toBe(1);
    scheduler.dispose();
    expect(frames.size).toBe(0);
  });

  test("a hidden page stops the heartbeat and coming back wakes even a resting scene", () => {
    const { scheduler, calls } = mount();
    scheduler.invalidate();
    drain();
    visibility = "hidden";
    document.dispatchEvent(new Event("visibilitychange"));
    vi.advanceTimersByTime(HEARTBEAT_FRAME_MS * 3);
    expect(frames.size).toBe(0);
    vi.advanceTimersByTime(REST_AFTER_MS);
    expect(calls.at(-1)).toBe("rest:true");
    visibility = "visible";
    document.dispatchEvent(new Event("visibilitychange"));
    expect(scheduler.resting).toBe(false);
    expect(calls.at(-1)).toBe("rest:false");
    expect(drain()).toBe(1);
    scheduler.dispose();
  });
});
