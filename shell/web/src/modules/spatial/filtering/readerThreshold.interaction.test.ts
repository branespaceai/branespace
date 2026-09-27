import "../workspace/spatialSurfaceFixtures";
import { describe, expect, test, vi } from "vitest";
import type { SpatialRelevanceScore, SpatialSemanticNeighborhood } from "../../../contracts/relevance/spatial";
import { domRect, flushMicrotasks, installResizeObserver, mockRect, mountNeighborhoodSurface,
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
async function mountGrid(projection: SpatialSemanticNeighborhood, loadMore = vi.fn(async () => true)) {
  vi.stubGlobal("WebGLRenderingContext", undefined);
  vi.stubGlobal("navigator", {});
  installResizeObserver();
  let frame = 0;
  vi.spyOn(window, "requestAnimationFrame").mockImplementation(callback => {
    queueMicrotask(() => callback(performance.now())); return ++frame;
  });
  vi.spyOn(window, "cancelAnimationFrame").mockImplementation(() => {});
  const mounted = await mountNeighborhoodSurface(projection, "brane-current", undefined, undefined,
    false, true, false, false, loadMore);
  mockRect(mounted.container.querySelector<HTMLElement>(".spatial-field")!, domRect(0, 0, 560, 720));
  mockRect(mounted.readerRoot, domRect(560, 0, 560, 720));
  mockRect(mounted.message, domRect(650, 180, 380, 120));
  mockRect(mounted.composerRoot, domRect(610, 540, 460, 140));
  window.dispatchEvent(new Event("resize"));
  await flushMicrotasks();
  const layer = mounted.container.querySelector<HTMLElement>(".spatial-reader-semantic-layer")!;
  return { ...mounted, layer, loadMore,
    thumb: layer.querySelector<HTMLElement>('[role="slider"]')!,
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
  test("defaults to inclusive 0.64, keeps unknown scores and changes locally without replacing controls", async () => {
    const view = await mountGrid(neighborhood(["0.63", "0.64", "0.9", null]));
    expect(view.visible()).toEqual(["brane-target-1", "brane-target-2", "brane-target-3"]);
    expect(view.layer.textContent).toContain("3 matching related objects (4 loaded)");
    expect(view.layer.textContent).toContain("Cosine scores unavailable for 1 item; kept visible.");
    const retained = view.layer.querySelector('[data-spatial-brane-id="brane-target-1"]');
    view.thumb.focus();
    await key(view.thumb, "ArrowLeft");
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
    expect(view.layer.textContent).toContain("0 of 0 matching related objects (2 loaded); more available");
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
});
