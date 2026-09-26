import { afterEach, describe, expect, test, vi } from "vitest";
import type { FeedbackAssessment } from "../../../contracts/feedback/feedback";
import { feedbackControls } from "../records/feedbackControls";
import { SpatialInspector } from "./inspector";
import type { SpatialViewProjection } from "./projection";

const cleanup: Array<() => void> = [];
afterEach(() => {
  for (const dispose of cleanup.splice(0)) dispose();
  vi.useRealTimers();
});
function setup() {
  vi.useFakeTimers();
  const root = document.createElement("aside");
  const mode = document.createElement("button");
  document.body.append(root, mode);
  const abort = new AbortController();
  const setFeedback = vi.fn(async (): Promise<FeedbackAssessment> => ({ direction: -1, strength: 2, revision: 1 }));
  const createFeedback = vi.fn((id: string) => feedbackControls({
    signal: abort.signal,
    subject: () => ({ kind: "context_usefulness", context: { authorityId: "local", braneId: "focus", versionId: "1" },
      target: { authorityId: "local", braneId: id, versionId: "1" } }),
    operations: () => ({ inspectFeedback: async () => null, setFeedback }),
  }));
  const inspector = new SpatialInspector(root, mode, createFeedback, abort.signal);
  const nodes = ["a", "b"].map(id => ({ braneId: id, sessionId: "session", turnId: "turn", role: "assistant" as const,
    title: `Particle ${id}`, summary: `Summary ${id}`, createdAt: "2026-09-25T00:00:00Z", sourceEventSequence: 1, isFocus: false }));
  const projection: SpatialViewProjection = {
    items: [], itemById: new Map(), satelliteById: new Map(nodes.map(node => [node.braneId, node])),
    neighborhood: null, neighborhoodFreshness: "current", itemProjectionAvailable: true, neighborhoodProjectionAvailable: true,
    domainRecordTargetById: new Map(), domainRecordNeighborhood: null, domainRecordFreshness: "unavailable", domainRecordRelevanceState: "idle",
  };
  cleanup.push(() => { abort.abort(); root.remove(); mode.remove(); });
  return { root, mode, inspector, projection, createFeedback, setFeedback, abort };
}

describe("interactive semantic preview", () => {
  test("is hidden without an active particle and clears a hover after the handoff window", async () => {
    const { root, inspector, projection } = setup();
    inspector.render(projection, {}, true);
    expect(root.hidden).toBe(true);
    inspector.render(projection, { hoveredSatelliteId: "a" }, true);
    expect(root.hidden).toBe(false);
    inspector.render(projection, {}, true);
    await vi.advanceTimersByTimeAsync(201);
    expect(root.hidden).toBe(true);
    expect(root.textContent).toBe("");
  });

  test("keeps the hovered preview reachable, then closes when the pointer leaves it", async () => {
    const { root, inspector, projection } = setup();
    inspector.render(projection, { hoveredSatelliteId: "a" }, true);
    inspector.render(projection, {}, true);
    root.dispatchEvent(new Event("pointerenter"));
    await vi.advanceTimersByTimeAsync(500);
    expect(root.hidden).toBe(false);
    root.dispatchEvent(new Event("pointerleave"));
    await vi.advanceTimersByTimeAsync(201);
    expect(root.hidden).toBe(true);
  });

  test("preserves focused feedback controls and a pending save across projection refreshes", async () => {
    const { root, inspector, projection, createFeedback, setFeedback, mode } = setup();
    let finish!: (value: FeedbackAssessment) => void;
    setFeedback.mockReturnValue(new Promise(resolve => { finish = resolve; }));
    inspector.render(projection, { hoveredSatelliteId: "a" }, true);
    await vi.advanceTimersByTimeAsync(0);
    const down = root.querySelector<HTMLButtonElement>('[aria-label="Less useful in this conversation"]')!;
    down.focus();
    inspector.render(projection, {}, true);
    await vi.advanceTimersByTimeAsync(500);
    expect(root.hidden).toBe(false);
    expect(document.activeElement).toBe(down);
    down.click();
    await vi.advanceTimersByTimeAsync(0);
    inspector.render({ ...projection }, {}, true);
    expect(root.querySelector('[aria-label="Less useful in this conversation"]')).toBe(down);
    expect(createFeedback).toHaveBeenCalledOnce();
    expect(setFeedback).toHaveBeenCalledOnce();
    finish({ direction: -1, strength: 2, revision: 1 });
    await vi.advanceTimersByTimeAsync(0);
    expect(down.getAttribute("aria-pressed")).toBe("true");
    mode.focus();
    await vi.advanceTimersByTimeAsync(201);
    expect(root.hidden).toBe(true);
  });

  test("Close and Escape dismiss a selection without reopening on the same snapshot", async () => {
    const { root, mode, inspector, projection } = setup();
    inspector.render(projection, { selectedSatelliteId: "a" }, true);
    const close = root.querySelector<HTMLButtonElement>('[aria-label="Close semantic preview"]')!;
    close.focus(); close.click();
    expect(root.hidden).toBe(true);
    expect(document.activeElement).toBe(mode);
    inspector.render({ ...projection }, { selectedSatelliteId: "a" }, true);
    expect(root.hidden).toBe(true);
    inspector.render(projection, { hoveredSatelliteId: "b" }, true);
    expect(root.hidden).toBe(false);
    const nextClose = root.querySelector<HTMLButtonElement>('[aria-label="Close semantic preview"]')!;
    nextClose.focus();
    const escaped = new KeyboardEvent("keydown", { key: "Escape", bubbles: true, cancelable: true });
    nextClose.dispatchEvent(escaped);
    expect(escaped.defaultPrevented).toBe(true);
    expect(root.hidden).toBe(true);
    expect(document.activeElement).toBe(mode);
    await vi.advanceTimersByTimeAsync(0);
  });

  test.each(["removed", "stale", "reader"])("immediately hides an interactive preview when %s", async reason => {
    const { root, inspector, projection } = setup();
    inspector.render(projection, { hoveredSatelliteId: "a" }, true);
    root.dispatchEvent(new Event("pointerenter"));
    inspector.render(reason === "removed" ? { ...projection, satelliteById: new Map() } :
      reason === "stale" ? { ...projection, neighborhoodFreshness: "degraded" } : projection, {}, reason !== "reader");
    expect(root.hidden).toBe(true);
    await vi.advanceTimersByTimeAsync(500);
    expect(root.hidden).toBe(true);
  });

  test("disposal cancels a pending hover handoff", async () => {
    const { root, inspector, projection, abort } = setup();
    inspector.render(projection, { hoveredSatelliteId: "a" }, true);
    inspector.render(projection, {}, true);
    abort.abort();
    expect(vi.getTimerCount()).toBe(0);
    expect(root.hidden).toBe(true);
  });
});
