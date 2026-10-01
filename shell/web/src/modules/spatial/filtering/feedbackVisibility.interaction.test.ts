import "../workspace/spatialSurfaceFixtures";
import { describe, expect, test, vi } from "vitest";
import type { FeedbackAssessment, FeedbackOperations } from "../../../contracts/feedback/feedback";
import type { SpatialModuleOptions } from "../workspace/options";
import { domRect, fakeCanvasContext, flushMicrotasks, installResizeObserver, mediaQuery, mockRect, mountNeighborhoodSurface,
  pagedNeighborhoodWithRelatedTargets, rendererTransitionState, setupSpatialSurfaceFixtures } from "../workspace/spatialSurfaceFixtures";

async function mount(feedback: FeedbackOperations, accelerated = false, options: SpatialModuleOptions = {}) {
  if (accelerated) {
    vi.stubGlobal("WebGLRenderingContext", class {});
    vi.spyOn(HTMLCanvasElement.prototype, "getContext")
      .mockReturnValue(fakeCanvasContext() as unknown as CanvasRenderingContext2D);
    vi.stubGlobal("matchMedia", vi.fn(() => mediaQuery("(prefers-reduced-motion: reduce)", false)));
  }
  installResizeObserver();
  let frame = 0;
  vi.spyOn(window, "requestAnimationFrame").mockImplementation(callback => {
    if (!accelerated) queueMicrotask(() => callback(performance.now())); return ++frame;
  });
  vi.spyOn(window, "cancelAnimationFrame").mockImplementation(() => {});
  const original = { ...pagedNeighborhoodWithRelatedTargets(["one", "two"], null), focusVersionId: "focus-1" };
  const view = await mountNeighborhoodSurface(original, "brane-current", undefined, undefined,
    false, true, false, false, undefined, undefined, { feedback: () => feedback, ...options });
  mockRect(view.container.querySelector<HTMLElement>(".spatial-field")!, domRect(0, 0, 560, 720));
  mockRect(view.readerRoot, domRect(560, 0, 560, 720));
  mockRect(view.message, domRect(650, 180, 380, 120));
  mockRect(view.composerRoot, domRect(610, 540, 460, 140));
  window.dispatchEvent(new Event("resize"));
  await flushMicrotasks();
  return { ...view, original,
    reveal: view.container.querySelector<HTMLButtonElement>(".spatial-feedback-hidden")!,
    ids: () => [...view.container.querySelectorAll<HTMLElement>(".spatial-reader-semantic-card")]
      .map(card => card.dataset.spatialBraneId),
  };
}

describe("strong-negative presentation suppression", () => {
  setupSpatialSurfaceFixtures();

  test.each([false, true])("hides confirmed feedback (accelerated=%s); reveal permits canonical undo", async accelerated => {
    let saved: FeedbackAssessment = { direction: -1, strength: 3, revision: 1, observedTargetVersionId: "brane-one" };
    const operations: FeedbackOperations = {
      inspectFeedback: vi.fn(async subject => subject.target.braneId === "brane-one" ? saved : null),
      setFeedback: vi.fn(async command => saved = { direction: command.direction, strength: command.strength,
        revision: command.revision + 1, observedTargetVersionId: command.target.versionId }),
    };
    const view = await mount(operations, accelerated);
    expect(view.ids()).toEqual(["brane-two"]);
    expect(view.reveal.textContent).toBe("Hidden by feedback (1)");
    expect(view.reveal.hidden).toBe(false);
    expect(view.container.querySelector('[data-spatial-brane-id="brane-one"]')).toBeNull();
    if (accelerated) {
      await vi.waitFor(() => expect(rendererTransitionState.projections.at(-1)?.satellites).toBeDefined());
      view.container.querySelector<HTMLButtonElement>(".spatial-control--primary")!.click();
      expect(rendererTransitionState.projections.at(-1)?.satellites).toEqual([
        expect.objectContaining({ id: "brane-two" }),
      ]);
    }
    expect(view.original.edges.map(edge => [edge.targetBraneId, edge.rank, edge.score])).toEqual([
      ["brane-one", 1, 0.99], ["brane-two", 2, 0.98],
    ]);
    view.reveal.click();
    await flushMicrotasks();
    expect([...view.container.querySelectorAll<HTMLElement>(".spatial-alternative__item")]
      .map(item => item.dataset.spatialBraneId)).toEqual(["brane-one", "brane-two"]);
    if (!accelerated) expect(view.ids()).toEqual(["brane-one", "brane-two"]);
    const card = view.container.querySelector<HTMLElement>('.spatial-reader-semantic-card[data-spatial-brane-id="brane-one"]')!;
    card.querySelector<HTMLButtonElement>('[aria-label="Clear feedback"]')!.click();
    await vi.waitFor(() => expect(saved.direction).toBe(0));
    await flushMicrotasks();
    expect(view.reveal.hidden).toBe(true);
    expect(view.ids().sort()).toEqual(["brane-one", "brane-two"]);
    expect(operations.setFeedback).toHaveBeenCalledOnce();
  });

  test("a new strong vote hides only after confirmation and hands keyboard focus to reveal", async () => {
    let saved: FeedbackAssessment | null = null;
    let finish!: (value: FeedbackAssessment) => void;
    const operations: FeedbackOperations = {
      inspectFeedback: vi.fn(async () => saved),
      setFeedback: vi.fn(command => command.strength === 3
        ? new Promise<FeedbackAssessment>(resolve => { finish = value => { saved = value; resolve(value); }; })
        : Promise.resolve(saved = { direction: command.direction, strength: command.strength,
          revision: command.revision + 1, observedTargetVersionId: command.target.versionId })),
    };
    const view = await mount(operations);
    const card = view.container.querySelector<HTMLElement>('.spatial-reader-semantic-card[data-spatial-brane-id="brane-one"]')!;
    card.querySelector<HTMLButtonElement>('[aria-label="Less useful in this conversation"]')!.click();
    await vi.waitFor(() => expect(saved?.strength).toBe(2));
    const strength = card.querySelector("select")!;
    strength.focus(); strength.value = "3"; strength.dispatchEvent(new Event("change"));
    await vi.waitFor(() => expect(operations.setFeedback).toHaveBeenCalledTimes(2));
    expect(view.ids()).toContain("brane-one");
    finish({ direction: -1, strength: 3, revision: 2, observedTargetVersionId: "brane-one" });
    await vi.waitFor(() => expect(view.ids()).not.toContain("brane-one"));
    expect(document.activeElement).toBe(view.reveal);
  });

  test("an external undo restores an unmounted card without changing conversation or target versions", async () => {
    let saved: FeedbackAssessment = { direction: -1, strength: 3, revision: 1, observedTargetVersionId: "brane-one" };
    const listeners = new Set<() => void>();
    const operations: FeedbackOperations = {
      inspectFeedback: vi.fn(async subject => subject.target.braneId === "brane-one" ? saved : null),
      setFeedback: vi.fn(),
    };
    const view = await mount(operations, false, {
      subscribeFeedbackInvalidation(listener) {
        listeners.add(listener); return { dispose: () => { listeners.delete(listener); } };
      },
    });
    expect(view.ids()).toEqual(["brane-two"]);
    saved = { ...saved, direction: 0, strength: 0, revision: 2 };
    for (const listener of listeners) listener();
    await vi.waitFor(() => expect(view.ids()).toContain("brane-one"));
    expect(view.reveal.hidden).toBe(true);
    expect(operations.setFeedback).not.toHaveBeenCalled();
    expect(view.original.focusVersionId).toBe("focus-1");
  });
});
