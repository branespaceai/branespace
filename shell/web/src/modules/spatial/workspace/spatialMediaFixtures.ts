import { beforeEach, vi } from "vitest";
import type { AgenticSpatialSurfaceV3 } from "../../../contracts/relevance/spatial";
import * as spatialDom from "../presentation/dom";
import {
  fakeCanvasContext,
  mediaQuery,
  mountNeighborhoodSurface,
  setupSpatialSurfaceFixtures,
  validNeighborhood,
} from "./spatialSurfaceFixtures";

export function setupSpatialMediaFixtures() {
  setupSpatialSurfaceFixtures();
  beforeEach(() => {
    // Let layout admit previews even when GPU frames or decode timers are frozen.
    vi.spyOn(spatialDom, "requestFrame").mockImplementation((callback) => {
      queueMicrotask(() => callback(performance.now()));
      return 1;
    });
  });
}

export function mountRelatedMedia(
  resolveMessagePresentation: AgenticSpatialSurfaceV3["resolveMessagePresentation"],
) {
  return mountNeighborhoodSurface(validNeighborhood(), "brane-current", undefined, resolveMessagePresentation);
}

export function stubReducedMotion() {
  vi.stubGlobal("matchMedia", vi.fn((query: string) => mediaQuery(query, true)));
}

export function stubThumbnailCanvas(width: number, height: number) {
  const naturalWidth = vi.spyOn(HTMLImageElement.prototype, "naturalWidth", "get").mockReturnValue(width);
  const naturalHeight = vi.spyOn(HTMLImageElement.prototype, "naturalHeight", "get").mockReturnValue(height);
  vi.spyOn(HTMLCanvasElement.prototype, "getContext").mockReturnValue(
    fakeCanvasContext() as unknown as CanvasRenderingContext2D,
  );
  vi.spyOn(HTMLCanvasElement.prototype, "toBlob").mockImplementation(
    (callback) => callback(new Blob(["thumb"], { type: "image/webp" })),
  );
  return { naturalWidth, naturalHeight };
}

// Restore before the surface is disposed, including when jsdom had no decode method.
export function stubImageDecode(decode: HTMLImageElement["decode"]) {
  const image = HTMLImageElement.prototype;
  const previous = Object.getOwnPropertyDescriptor(image, "decode");
  Object.defineProperty(image, "decode", { configurable: true, value: decode });
  return () => {
    if (previous === undefined) Reflect.deleteProperty(image, "decode");
    else Object.defineProperty(image, "decode", previous);
  };
}
