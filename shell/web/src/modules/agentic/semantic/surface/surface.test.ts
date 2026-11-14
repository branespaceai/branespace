import { describe, expect, test, vi } from "vitest";
import { SpatialSurfacePublisher } from "./surface";
import { neighborhoodFixture, sessionFixture, turnFixture } from "../projection/testFixtures";

describe("Agentic semantic surface publication", () => {
  test("keeps DOM identity and live projection access behind the existing typed seam", async () => {
    const readerRoot = document.createElement("section");
    const composerRoot = document.createElement("form");
    const getItems = vi.fn(() => []);
    let session = sessionFixture();
    let active = true;
    const neighborhood = {
      projection: neighborhoodFixture(),
      freshness: "current" as const,
      problem: undefined,
      invalidate: vi.fn(),
      loadMore: vi.fn(async () => true),
    };
    const resolve = vi.fn(async () => ({ files: [], media: [] }));
    const navigate = vi.fn(async () => true);
    const publisher = new SpatialSurfacePublisher({
      viewId: "current-view",
      isActive: () => active,
      getSession: () => session,
      neighborhood,
      resolveMessagePresentation: resolve,
      navigateToTarget: navigate,
    });
    const surface = publisher.snapshot({ readerRoot, composerRoot, getItems });
    expect(surface.readerRoot).toBe(readerRoot);
    expect(surface.composerRoot).toBe(composerRoot);
    expect(surface.isActive()).toBe(true);
    active = false;
    expect(surface.isActive()).toBe(false);
    expect(surface.getSemanticNeighborhood()).toBe(neighborhood.projection);
    surface.getItems(["assistant-message"]);
    expect(getItems).toHaveBeenCalledWith(["assistant-message"]);
    surface.refreshSemanticNeighborhood?.();
    expect(neighborhood.invalidate).toHaveBeenCalledOnce();
    expect(await surface.loadMoreSemanticNeighborhood?.()).toBe(true);
    session = sessionFixture([
      turnFixture(),
      turnFixture({ turnId: "later-turn", state: "running", latestEventSequence: 50 }),
    ]);
    expect(surface.getSemanticFocus?.()).toEqual({
      sessionId: "current-session", sourceTitle: "Current conversation", turnId: "current-turn", conversationRevision: 42,
    });
    const target = { sessionId: "target-session", turnId: "target-turn", messageBraneId: "target-message" };
    expect(await surface.navigateToTarget(target)).toBe(true);
    expect(navigate).toHaveBeenCalledWith(target);
  });

  test("isolates listener failures and removes subscriptions on disposal", () => {
    const publisher = new SpatialSurfacePublisher({
      viewId: "current-view",
      isActive: () => true,
      getSession: () => undefined,
      neighborhood: {
        projection: null, freshness: "unavailable", problem: undefined,
        invalidate: () => undefined, loadMore: async () => false,
      },
      resolveMessagePresentation: async () => ({ files: [], media: [] }),
    });
    const surface = publisher.snapshot({
      readerRoot: document.createElement("section"),
      composerRoot: document.createElement("form"),
      getItems: () => [],
    });
    const broken = vi.fn(() => { throw new Error("renderer failed"); });
    const listener = vi.fn();
    surface.subscribe(broken);
    const subscription = surface.subscribe(listener);
    expect(() => publisher.notify()).not.toThrow();
    expect(listener).toHaveBeenCalledOnce();
    subscription.dispose();
    publisher.notify();
    expect(listener).toHaveBeenCalledOnce();
    expect(broken).toHaveBeenCalledTimes(2);
    publisher.dispose();
    publisher.notify();
    expect(broken).toHaveBeenCalledTimes(2);
    expect(surface.getSemanticFocus?.()).toBeUndefined();
  });
});
