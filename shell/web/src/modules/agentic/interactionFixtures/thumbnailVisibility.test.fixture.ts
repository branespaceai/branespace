import { beforeEach, vi } from "vitest";

/** These media-read scenarios address exact content without revealing DOM thumbnails. */
export function keepThumbnailsOutsideViewport(): void {
  beforeEach(() => {
    vi.stubGlobal(
      "IntersectionObserver",
      class {
        readonly root = null;
        readonly rootMargin = "";
        readonly thresholds: readonly number[] = [];
        disconnect(): void { }
        observe(): void { }
        takeRecords(): readonly IntersectionObserverEntry[] { return []; }
        unobserve(): void { }
      },
    );
  });
}
