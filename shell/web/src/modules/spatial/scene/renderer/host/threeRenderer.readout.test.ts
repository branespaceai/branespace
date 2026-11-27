import { describe, expect, test, vi } from "vitest";

// Install the shared Three.js mocks before importing the renderer.
import {
  drainFrames,
  frameCallbacks,
  mockRect,
  rect,
  rendererState,
} from "./threeRenderer.test.fixture";
import type { SpatialRendererPrimary, SpatialRendererReadout } from "./contracts";
import { mountThreeSpatialRenderer } from "./threeRenderer";

describe("ThreeSpatialRenderer frame readout", () => {
  test("reports bearing and rendered counts only when they change, and clears in the reader", async () => {
    const container = document.createElement("div");
    mockRect(container, rect(0, 0, 1000, 600));
    const reader = document.createElement("main");
    mockRect(reader, rect(100, 60, 800, 480));
    const composer = document.createElement("form");
    mockRect(composer, rect(350, 470, 300, 110));
    const makePrimary = (id: string, role: "user" | "assistant", top: number): SpatialRendererPrimary => {
      const element = document.createElement("article");
      mockRect(element, rect(400, top, 200, 90));
      const cardElement = document.createElement("button");
      Object.defineProperties(cardElement, {
        offsetWidth: { configurable: true, value: 220 },
        offsetHeight: { configurable: true, value: 100 },
      });
      container.append(element, cardElement);
      return { id, role, title: id, summary: "", element, cardElement };
    };
    const primary = [makePrimary("prompt", "user", 120), makePrimary("reply", "assistant", 260)];
    container.append(reader, composer);
    document.body.append(container);
    const onFrameReadout = vi.fn<(readout: SpatialRendererReadout | undefined) => void>();
    const renderer = await mountThreeSpatialRenderer(container, { onFrameReadout });
    renderer?.syncProjection({ readerRoot: reader, composerRoot: composer, primary });
    drainFrames(frameCallbacks);
    // The reader has no instrument to show.
    expect(onFrameReadout).not.toHaveBeenCalled();

    renderer?.setMode("sphere");
    drainFrames(frameCallbacks);
    expect(onFrameReadout).toHaveBeenCalled();
    const settled = onFrameReadout.mock.calls.at(-1)![0]!;
    expect(settled.messages).toBe(2);
    expect(settled.related).toBe(0);
    expect(settled.sources).toEqual({ conversation: 1, module: 0, source: 0 });
    expect(settled.distance).toBeGreaterThan(0);
    expect(Number.isInteger(settled.azimuthDegrees)).toBe(true);
    expect(Number.isInteger(settled.elevationDegrees)).toBe(true);
    for (const call of onFrameReadout.mock.calls) expect(call[0]).toBeDefined();

    // A still frame repeats nothing.
    const calls = onFrameReadout.mock.calls.length;
    renderer?.setInteraction({});
    drainFrames(frameCallbacks);
    expect(onFrameReadout.mock.calls.length).toBe(calls);

    for (const pending of [true, false]) {
      renderer?.syncProjection({ readerRoot: reader, composerRoot: composer, primary, indexing: { pending } });
      drainFrames(frameCallbacks);
      expect(onFrameReadout.mock.calls.at(-1)?.[0]?.indexing).toBe(pending);
    }

    const satellites = [
      { id: "prior-reply", sourceId: "conversation:first", sourceKind: "conversation" as const },
      { id: "prior-question", sourceId: "conversation:first", sourceKind: "conversation" as const },
      { id: "another-run", sourceId: "conversation:second", sourceKind: "conversation" as const },
      { id: "contact", sourceId: "module:crm", sourceKind: "module" as const },
    ].map(item => ({ ...item, type: "Result", title: "Shared title", summary: "", sourceTitle: "CRM test" }));
    renderer?.syncProjection({
      readerRoot: reader, composerRoot: composer, primary, satellites,
      relations: satellites.map((item, i) => ({
        anchorId: "prompt", satelliteId: item.id, similarity: 0.9, rank: i + 1,
      })),
    });
    drainFrames(frameCallbacks);
    const grouped = onFrameReadout.mock.calls.at(-1)?.[0];
    expect(grouped?.related).toBe(4);
    expect(grouped?.sources).toEqual({ conversation: 3, module: 1, source: 0 });
    const labels = rendererState.cssObjects
      .map(object => (object as { element?: HTMLElement }).element)
      .filter(element => element?.classList.contains("spatial-source-card"))
      .map(element => element?.querySelector(".spatial-source-card__kind")?.textContent);
    expect(labels.sort()).toEqual(["Current conversation", "Module", "Related conversation", "Related conversation"]);

    // Moving the orbit pivot changes the bearing, so a new readout is published.
    const controls = rendererState.orbitControls.at(-1) as unknown as { readonly target: { x: number } };
    controls.target.x += 40;
    renderer?.setInteraction({ hoveredPrimaryId: "reply" });
    drainFrames(frameCallbacks);
    const moved = onFrameReadout.mock.calls.at(-1)![0]!;
    expect(moved.azimuthDegrees).not.toBe(settled.azimuthDegrees);
    expect(moved.distance).toBeGreaterThan(settled.distance);

    renderer?.setMode("reader");
    drainFrames(frameCallbacks);
    expect(onFrameReadout.mock.calls.at(-1)![0]).toBeUndefined();
    renderer?.dispose();
  });
});
