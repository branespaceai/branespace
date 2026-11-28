import "../workspace/spatialSurfaceFixtures";
import { describe, expect, test, vi } from "vitest";
import type { AgenticSpatialSurfaceV3, SpatialRelevanceScore, SpatialSemanticNeighborhood } from "../../../contracts/relevance/spatial";
import type { FeedbackOperations } from "../../../contracts/feedback/feedback";
import { domRect, fakeCanvasContext, flushMicrotasks, installResizeObserver, mediaQuery, mockRect, mountNeighborhoodSurface,
  pagedNeighborhoodWithRelatedTargets, setupSpatialSurfaceFixtures } from "../workspace/spatialSurfaceFixtures";

function cosine(value: string): SpatialRelevanceScore {
  return { value, metric: "cosine_similarity", rankingSpaceId: "test.space",
    rankingSpaceDigest: `sha256:${"a".repeat(64)}`, scoreSemanticsId: "test.cosine",
    scoreSemanticsDigest: `sha256:${"b".repeat(64)}` };
}
function neighborhood(values: readonly (string | null)[], nextCursor: string | null = null) {
  const base = pagedNeighborhoodWithRelatedTargets(values.map((_, i) => `target-${i}`), nextCursor);
  return { ...base, edges: base.edges.map((edge, i) => ({ ...edge,
    relevanceScores: values[i] === null ? undefined : [cosine(values[i]!)] })) };
}
async function mountGrid(projection: SpatialSemanticNeighborhood | null, loadMore = vi.fn(async () => true), accelerated = false,
  reads?: { media: AgenticSpatialSurfaceV3["resolveMessagePresentation"]; feedback: FeedbackOperations }) {
  vi.stubGlobal("WebGLRenderingContext", accelerated ? class {} : undefined);
  vi.stubGlobal("navigator", {});
  vi.stubGlobal("matchMedia", vi.fn(() => mediaQuery("(prefers-reduced-motion: reduce)", false)));
  if (accelerated) vi.spyOn(HTMLCanvasElement.prototype, "getContext")
    .mockReturnValue(fakeCanvasContext() as CanvasRenderingContext2D);
  installResizeObserver();
  let frame = 0;
  vi.spyOn(window, "requestAnimationFrame").mockImplementation(callback => {
    queueMicrotask(() => callback(performance.now())); return ++frame;
  });
  vi.spyOn(window, "cancelAnimationFrame").mockImplementation(() => {});
  const mounted = await mountNeighborhoodSurface(projection, "brane-current", undefined, reads?.media,
    false, true, false, false, loadMore, undefined, { feedback: () => reads?.feedback });
  mockRect(mounted.container.querySelector<HTMLElement>(".spatial-field")!, domRect(0, 0, 560, 720));
  mockRect(mounted.readerRoot, domRect(560, 0, 560, 720));
  mockRect(mounted.message, domRect(650, 180, 380, 120));
  mockRect(mounted.composerRoot, domRect(610, 540, 460, 140));
  window.dispatchEvent(new Event("resize"));
  await flushMicrotasks();
  const layer = mounted.container.querySelector<HTMLElement>(".spatial-reader-semantic-layer")!;
  return { ...mounted, layer, loadMore,
    thumb: mounted.container.querySelector<HTMLElement>('.spatial-reader-semantic-filter [role="slider"]')!,
    visible: () => [...layer.querySelectorAll<HTMLElement>('.spatial-reader-semantic-card:not([hidden])')]
      .map(card => card.dataset.spatialBraneId),
  };
}
async function key(thumb: HTMLElement, key: string) {
  thumb.dispatchEvent(new KeyboardEvent("keydown", { key, bubbles: true, cancelable: true }));
  await flushMicrotasks();
}

describe("reader cosine filtering", () => {
  setupSpatialSurfaceFixtures();
  test.each(["slider", "spatial"] as const)("defers filtered previews and feedback until revealed by %s", async reveal => {
    const media = vi.fn(async () => ({ files: [], media: [] }));
    const inspectFeedback = vi.fn(async () => null);
    const view = await mountGrid(null, undefined, reveal === "spatial", {
      media, feedback: { inspectFeedback, setFeedback: vi.fn() },
    });
    const projection = neighborhood(["0.1", "0.2"]);
    if (!("nextCursor" in projection)) throw new Error("Expected a paged projection");
    view.setNeighborhood({ ...projection, focusVersionId: "focus-1" });
    view.setFreshness("current");
    await flushMicrotasks();
    expect(view.visible()).toEqual([]);
    expect(media).not.toHaveBeenCalled();
    expect(inspectFeedback).not.toHaveBeenCalled();
    if (reveal === "slider") {
      const thumb = view.container.querySelector<HTMLElement>('.spatial-reader-semantic-filter [role="slider"]')!;
      thumb.focus();
      await key(thumb, "Home");
    } else {
      view.container.querySelector<HTMLButtonElement>(".spatial-control--primary")!.click();
      await flushMicrotasks();
    }
    expect(media).toHaveBeenCalledTimes(2);
    expect(inspectFeedback).toHaveBeenCalledTimes(2);
    expect(view.loadMore).not.toHaveBeenCalled();
    expect(view.refreshSemanticNeighborhood).not.toHaveBeenCalled();
  });

  test("defaults to inclusive 0.64, keeps unknown scores and changes locally without replacing controls", async () => {
    const view = await mountGrid(neighborhood(["0.63", "0.64", "0.9", null]));
    expect(view.visible()).toEqual(["brane-target-1", "brane-target-2", "brane-target-3"]);
    expect(view.layer.querySelector(".spatial-reader-semantic-count")?.getAttribute("aria-label"))
      .toContain("3 matching related objects (4 loaded)");
    view.layer.querySelector<HTMLButtonElement>(".spatial-reader-semantic-details")!.click();
    expect(document.querySelector(".spatial-reader-result-details")?.textContent)
      .toContain("Cosine scores unavailable for 1 item; kept visible.");
    document.querySelector<HTMLButtonElement>('[aria-label="Close related result details"]')!.click();
    expect(view.thumb.closest(".spatial-toolbar")).not.toBeNull();
    expect(view.layer.contains(view.thumb)).toBe(false);
    const retained = view.layer.querySelector('[data-spatial-brane-id="brane-target-1"]');
    view.thumb.focus();
    await key(view.thumb, "ArrowDown");
    expect(view.visible()).toEqual(["brane-target-0", "brane-target-1", "brane-target-2", "brane-target-3"]);
    expect(document.activeElement).toBe(view.thumb);
    expect(view.layer.querySelector('[data-spatial-brane-id="brane-target-1"]')).toBe(retained);
    expect(view.loadMore).not.toHaveBeenCalled();
    view.setNeighborhood(neighborhood(["0.63", "0.64", "0.9", null]));
    await flushMicrotasks();
    expect(view.thumb.getAttribute("aria-valuenow")).toBe("0.63");
    expect(view.visible()).toHaveLength(4);
  });

  test("keeps the slider and explicit pagination available when every loaded result is filtered out", async () => {
    const view = await mountGrid(neighborhood(["0.1", "0.2"], "next-page"));
    expect(view.visible()).toEqual([]);
    expect(view.layer.hidden).toBe(false);
    expect(view.thumb.closest<HTMLElement>(".spatial-reader-semantic-filter")!.hidden).toBe(false);
    expect(view.layer.querySelector(".spatial-reader-semantic-count")?.getAttribute("aria-label"))
      .toContain("0 of 0 matching related objects (2 loaded); more available");
    const more = view.layer.querySelector<HTMLButtonElement>(".spatial-reader-semantic-more")!;
    expect(more.dataset.action).toBe("load");
    expect(view.loadMore).not.toHaveBeenCalled();
    more.click(); await flushMicrotasks();
    expect(view.loadMore).toHaveBeenCalledOnce();
    view.thumb.focus();
    await key(view.thumb, "Home");
    expect(view.visible()).toEqual(["brane-target-0", "brane-target-1"]);
    expect(document.activeElement).toBe(view.thumb);
  });

  test("retains the rail slider and cutoff across spatial mode and narrow reader transitions", async () => {
    const view = await mountGrid(neighborhood(["0.63", "0.9"]), undefined, true);
    const mode = view.container.querySelector<HTMLButtonElement>(".spatial-control--primary")!;
    const filter = view.thumb.closest<HTMLElement>(".spatial-reader-semantic-filter")!;
    await key(view.thumb, "ArrowDown");
    expect(view.visible()).toHaveLength(2);
    expect(mode.disabled).toBe(false);
    mode.click();
    await flushMicrotasks();
    expect(mode.getAttribute("aria-pressed")).toBe("true");
    expect(mode.dataset.uiTooltip).toBe("Exit spatial");
    expect(mode.getAttribute("aria-label")).toBe("Exit spatial");
    const exitIcon = mode.querySelector("svg");
    expect(exitIcon?.getAttribute("aria-hidden")).toBe("true");
    expect(view.container.querySelector(".spatial-toolbar")?.textContent).not.toMatch(/Layout:|Table view/i);
    expect(filter.hidden).toBe(true);
    mode.click();
    await flushMicrotasks();
    expect(mode.dataset.uiTooltip).toBe("Enter spatial");
    expect(mode.getAttribute("aria-label")).toBe("Enter spatial");
    expect(mode.querySelector("svg")).not.toBe(exitIcon);
    expect(filter.hidden).toBe(false);
    expect(filter.querySelector('[role="slider"]')).toBe(view.thumb);
    expect(view.thumb.getAttribute("aria-valuenow")).toBe("0.63");
    expect(view.visible()).toHaveLength(2);

    mockRect(view.readerRoot, domRect(0, 0, 560, 720));
    window.dispatchEvent(new Event("resize"));
    await flushMicrotasks();
    expect(filter.hidden).toBe(true);
    mockRect(view.readerRoot, domRect(560, 0, 560, 720));
    window.dispatchEvent(new Event("resize"));
    await flushMicrotasks();
    expect(filter.hidden).toBe(false);
    expect(filter.querySelector('[role="slider"]')).toBe(view.thumb);
    expect(view.thumb.getAttribute("aria-valuenow")).toBe("0.63");
  });
});
