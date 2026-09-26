import { afterEach, describe, expect, test, vi } from "vitest";

// Install the shared Three.js mocks before importing the renderer.
import {
  drainFrames,
  frameCallbacks,
  mockRect,
  rect,
} from "./threeRenderer.test.fixture";
import type { SpatialRendererProjection, ThreeSpatialRenderer } from "./contracts";
import { mountThreeSpatialRenderer } from "./threeRenderer";

let visibility: DocumentVisibilityState = "visible";
Object.defineProperty(document, "visibilityState", {
  configurable: true,
  get: () => visibility,
});

function laidOutCanvas(): void {
  vi.spyOn(HTMLCanvasElement.prototype, "getClientRects").mockImplementation(
    () => [rect(0, 0, 1000, 600)] as unknown as DOMRectList,
  );
}

async function mountScene(): Promise<{
  renderer: ThreeSpatialRenderer;
  projection: SpatialRendererProjection;
}> {
  const container = document.createElement("div");
  mockRect(container, rect(0, 0, 1000, 600));
  const reader = document.createElement("main");
  mockRect(reader, rect(100, 60, 800, 480));
  const composer = document.createElement("form");
  mockRect(composer, rect(350, 470, 300, 110));
  container.append(reader, composer);
  document.body.append(container);
  const renderer = await mountThreeSpatialRenderer(container, {});
  if (renderer === undefined) throw new Error("Renderer did not mount.");
  const projection = { readerRoot: reader, composerRoot: composer, primary: [] };
  renderer.syncProjection(projection);
  return { renderer, projection };
}

afterEach(() => {
  visibility = "visible";
  vi.useRealTimers();
});

describe("ThreeSpatialRenderer heartbeat", () => {
  test("keeps a bounded heartbeat alive in the full scene and stops it when hidden or back in the reader", async () => {
    vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout"] });
    laidOutCanvas();
    const { renderer } = await mountScene();

    // The reader overlay keeps the old rule: a still scene requests nothing.
    drainFrames(frameCallbacks);
    vi.advanceTimersByTime(200);
    expect(frameCallbacks.size).toBe(0);

    renderer.setMode("sphere");
    expect(drainFrames(frameCallbacks)).toBeLessThan(300);
    expect(frameCallbacks.size).toBe(0);
    vi.advanceTimersByTime(40);
    expect(frameCallbacks.size).toBe(1);
    drainFrames(frameCallbacks);
    vi.advanceTimersByTime(40);
    expect(frameCallbacks.size).toBe(1);
    drainFrames(frameCallbacks);

    visibility = "hidden";
    document.dispatchEvent(new Event("visibilitychange"));
    vi.advanceTimersByTime(200);
    expect(frameCallbacks.size).toBe(0);
    visibility = "visible";
    document.dispatchEvent(new Event("visibilitychange"));
    vi.advanceTimersByTime(40);
    expect(frameCallbacks.size).toBe(1);
    drainFrames(frameCallbacks);

    renderer.setMode("reader");
    drainFrames(frameCallbacks);
    vi.advanceTimersByTime(200);
    expect(frameCallbacks.size).toBe(0);
    renderer.dispose();
    vi.advanceTimersByTime(200);
    expect(frameCallbacks.size).toBe(0);
  });

  test("never beats for a pane without layout or under reduced motion", async () => {
    vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout"] });
    const { renderer } = await mountScene();
    renderer.setMode("sphere");
    drainFrames(frameCallbacks);
    vi.advanceTimersByTime(200);
    expect(frameCallbacks.size).toBe(0);
    renderer.dispose();

    laidOutCanvas();
    Object.defineProperty(window, "matchMedia", {
      configurable: true,
      value: vi.fn(() => ({ matches: true, addEventListener: vi.fn() })),
    });
    const reduced = await mountScene();
    reduced.renderer.setMode("sphere");
    drainFrames(frameCallbacks);
    vi.advanceTimersByTime(200);
    expect(frameCallbacks.size).toBe(0);
    reduced.renderer.dispose();
  });
});
