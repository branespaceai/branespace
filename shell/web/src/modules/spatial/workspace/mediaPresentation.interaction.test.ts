import "./spatialSurfaceFixtures";
import {
  describe,
  beforeEach,
  expect,
  test,
  vi,
} from "vitest";
import * as spatialDom from "../presentation/dom";
import { type AgenticSpatialSurfaceV3, type SpatialSemanticMessagePresentation } from "../../../contracts/relevance/spatial";
import {
  emptyNeighborhood,
  fakeCanvasContext,
  flushMicrotasks,
  malformedPresentationFiles,
  mediaQuery,
  mountNeighborhoodSurface,
  rendererTransitionState,
  setupSpatialSurfaceFixtures,
  sizedRasterMedia,
  spatialFileDescriptor,
  validNeighborhood,
  validPresentationFile,
} from "./spatialSurfaceFixtures";

describe("Spatial semantic surface interaction", () => {
  setupSpatialSurfaceFixtures();
  beforeEach(() => {
    // Exercise the controller's layout admission even when GPU frames are frozen.
    vi.spyOn(spatialDom, "requestFrame").mockImplementation(callback => {
      queueMicrotask(() => callback(performance.now()));
      return 1;
    });
  });

  test("previews related images and files separately from text navigation and releases stale media", async () => {
    vi.stubGlobal("WebGLRenderingContext", class {});
    vi.stubGlobal("requestAnimationFrame", vi.fn(() => 1));
    vi.stubGlobal("cancelAnimationFrame", vi.fn());
    vi.spyOn(HTMLCanvasElement.prototype, "getContext").mockImplementation(
      () => null,
    );
    vi.stubGlobal(
      "matchMedia",
      vi.fn((query: string) => mediaQuery(query, true)),
    );
    const createObjectUrl = vi
      .spyOn(URL, "createObjectURL")
      .mockReturnValueOnce("blob:spatial-related-source")
      .mockReturnValueOnce("blob:spatial-related-image");
    const revokeObjectUrl = vi
      .spyOn(URL, "revokeObjectURL")
      .mockImplementation(() => {});
    const naturalWidth = vi
      .spyOn(HTMLImageElement.prototype, "naturalWidth", "get")
      .mockReturnValue(96);
    const naturalHeight = vi
      .spyOn(HTMLImageElement.prototype, "naturalHeight", "get")
      .mockReturnValue(64);
    const previousDecode = Object.getOwnPropertyDescriptor(
      HTMLImageElement.prototype,
      "decode",
    );
    let finishSourceDecode: (() => void) | undefined;
    const pendingSourceDecode = new Promise<void>((resolve) => {
      finishSourceDecode = resolve;
    });
    Object.defineProperty(HTMLImageElement.prototype, "decode", {
      configurable: true,
      value: vi
        .fn()
        .mockImplementationOnce(() => pendingSourceDecode)
        .mockResolvedValue(undefined),
    });
    vi.spyOn(HTMLCanvasElement.prototype, "getContext").mockReturnValue(
      fakeCanvasContext() as unknown as CanvasRenderingContext2D,
    );
    vi.spyOn(HTMLCanvasElement.prototype, "toBlob").mockImplementation(
      (callback) => callback(new Blob(["thumb"], { type: "image/webp" })),
    );
    try {
      const content = new Blob(["png"], { type: "image/png" });
      const resolveMessagePresentation = vi.fn(async (
        _query: Parameters<AgenticSpatialSurfaceV3["resolveMessagePresentation"]>[0],
      ) => ({ files: [{
        versionId: "version-image",
        displayName: "generated-map.png",
        mediaType: "image/png",
      }, {
        versionId: "version-report",
        displayName: "generated-report.pdf",
        mediaType: "application/pdf",
      }], media: [{
        versionId: "version-image",
        displayName: "generated-map.png",
        mediaType: "image/png",
        contentSizeBytes: content.size,
        content,
      }] }));
      const { container, navigateToTarget, setFreshness, surface } =
        await mountNeighborhoodSurface(
          validNeighborhood(),
          "brane-current",
          undefined,
          resolveMessagePresentation,
        );
      const previewArtifact = vi.fn(async () => true);
      surface.previewArtifact = previewArtifact;
      await vi.waitFor(() => expect(createObjectUrl).toHaveBeenCalledTimes(1));
      // A same-evidence surface refresh during decode must neither stale the
      // result nor strand the target without a queued replacement.
      setFreshness("current");
      finishSourceDecode?.();
      await vi.waitFor(() => {
        expect(
          container.querySelector<HTMLImageElement>(
            ".spatial-reader-semantic-card__thumbnail",
          )?.src,
        ).toBe("blob:spatial-related-image");
      });

      const card = container.querySelector<HTMLButtonElement>(
        ".spatial-reader-semantic-card",
      );
      const image = card?.querySelector<HTMLImageElement>(
        ".spatial-reader-semantic-card__thumbnail",
      );
      expect(image?.src).toBe("blob:spatial-related-image");
      expect(image?.alt).toBe("");
      expect(card?.getAttribute("aria-label")).toContain(
        "Includes image: generated-map.png",
      );
      expect(resolveMessagePresentation).toHaveBeenCalledWith(
        expect.objectContaining({
          target: {
            sessionId: "session-related",
            turnId: "turn-related",
            messageBraneId: "brane-related",
          },
          sourceWatermark: 42,
          maxContentBytes: 12 * 1024 * 1024,
          maxItems: 6,
        }),
      );
      expect(rendererTransitionState.projections.at(-1)?.satellites)
        .toContainEqual(expect.objectContaining({
          id: "brane-related",
          files: [
            {
              identity: "version-image",
              displayName: "generated-map.png",
              mediaType: "image/png",
            },
            {
              identity: "version-report",
              displayName: "generated-report.pdf",
              mediaType: "application/pdf",
            },
          ],
        }));
      const imageButton = image!.closest<HTMLButtonElement>("button")!;
      expect(imageButton.getAttribute("aria-label")).toBe("Preview generated-map.png");
      expect(imageButton.closest(".spatial-reader-semantic-card__open")).toBeNull();
      imageButton.click();
      await flushMicrotasks();
      expect(previewArtifact).toHaveBeenCalledExactlyOnceWith({
        target: { sessionId: "session-related", turnId: "turn-related", messageBraneId: "brane-related" },
        sourceWatermark: 42, versionId: "version-image", trigger: imageButton, signal: expect.any(AbortSignal),
        fallbackFocus: expect.any(Function),
      });
      expect(navigateToTarget).not.toHaveBeenCalled();
      setFreshness("current");
      expect(imageButton.isConnected).toBe(true);
      expect(card?.querySelector(".spatial-reader-semantic-card__thumbnail")?.closest("button")).toBe(imageButton);
      const pdfButton = card!.querySelector<HTMLButtonElement>('[data-version-id="version-report"]')!;
      expect(pdfButton.textContent).toBe("generated-report.pdf");
      pdfButton.click();
      await flushMicrotasks();
      expect(previewArtifact).toHaveBeenLastCalledWith(expect.objectContaining({
        versionId: "version-report", trigger: pdfButton, sourceWatermark: 42,
      }));
      expect(navigateToTarget).not.toHaveBeenCalled();
      expect(resolveMessagePresentation).toHaveBeenCalledOnce();
      card?.click();
      expect(navigateToTarget).not.toHaveBeenCalled();
      card?.querySelector<HTMLElement>(".spatial-reader-semantic-card__title")?.click();
      await flushMicrotasks();
      expect(navigateToTarget).toHaveBeenCalledExactlyOnceWith({
        sessionId: "session-related", turnId: "turn-related", messageBraneId: "brane-related",
      });

      setFreshness("degraded");
      expect(
        card?.querySelector(".spatial-reader-semantic-card__thumbnail"),
      ).toBeNull();
      expect(revokeObjectUrl).toHaveBeenCalledWith(
        "blob:spatial-related-image",
      );
      expect(revokeObjectUrl).toHaveBeenCalledWith(
        "blob:spatial-related-source",
      );
      expect(createObjectUrl).toHaveBeenCalledTimes(2);
      expect(rendererTransitionState.projections.at(-1)?.satellites).toEqual(
        [],
      );
      // Retired controls cannot preview an artifact using an old projection.
      imageButton.click();
      pdfButton.click();
      expect(previewArtifact).toHaveBeenCalledTimes(2);
    } finally {
      naturalWidth.mockRestore();
      naturalHeight.mockRestore();
      if (previousDecode === undefined) {
        Reflect.deleteProperty(HTMLImageElement.prototype, "decode");
      } else {
        Object.defineProperty(
          HTMLImageElement.prototype,
          "decode",
          previousDecode,
        );
      }
    }
  });

  test("previews descriptor-only files without loading thumbnails or navigating", async () => {
    const files = [
      { versionId: "notes", displayName: "<img src=x>.txt", mediaType: "text/plain" },
      { versionId: "data", displayName: "results.json", mediaType: "application/json" },
      { versionId: "vector", displayName: "drawing.svg", mediaType: "image/svg+xml" },
    ];
    const readPresentation = vi.fn(async () => ({ files, media: [] }));
    const createObjectUrl = vi.spyOn(URL, "createObjectURL");
    const { container, surface, navigateToTarget, setFreshness } = await mountNeighborhoodSurface(
      validNeighborhood(), "brane-current", undefined, readPresentation,
    );
    const previewArtifact = vi.fn(async () => true);
    surface.previewArtifact = previewArtifact;
    const card = container.querySelector<HTMLElement>(".spatial-reader-semantic-card")!;
    await vi.waitFor(() => expect(card.querySelectorAll(".spatial-reader-semantic-card__artifact")).toHaveLength(3));
    const buttons = [...card.querySelectorAll<HTMLButtonElement>(".spatial-reader-semantic-card__artifact")];
    expect(card.querySelectorAll("img")).toHaveLength(0);
    for (const [index, trigger] of buttons.entries()) {
      expect(trigger.type).toBe("button");
      expect(trigger.textContent).toBe(files[index]!.displayName);
      expect(trigger.getAttribute("aria-haspopup")).toBe("dialog");
      trigger.click();
      await flushMicrotasks();
      expect(previewArtifact).toHaveBeenLastCalledWith(expect.objectContaining({
        versionId: files[index]!.versionId, trigger, sourceWatermark: 42,
        target: { sessionId: "session-related", turnId: "turn-related", messageBraneId: "brane-related" },
      }));
    }
    expect(readPresentation).toHaveBeenCalledOnce();
    expect(createObjectUrl).not.toHaveBeenCalled();
    expect(navigateToTarget).not.toHaveBeenCalled();
    setFreshness("refreshing");
    expect(card.querySelectorAll(".spatial-reader-semantic-card__artifact")).toHaveLength(0);
    buttons.forEach(button => button.click());
    expect(previewArtifact).toHaveBeenCalledTimes(3);
  });

  test("a later file click supersedes a pending preview, and closing the view cancels its last read", async () => {
    const files = ["first", "second"].map(versionId => ({
      versionId, displayName: `${versionId}.pdf`, mediaType: "application/pdf",
    }));
    const mounted = await mountNeighborhoodSurface(
      validNeighborhood(), "brane-current", undefined, async () => ({ files, media: [] }),
    );
    const pending: Array<{ signal: AbortSignal; finish: (shown: boolean) => void }> = [];
    mounted.surface.previewArtifact = (query) => new Promise(resolve => {
      pending.push({ signal: query.signal!, finish: resolve });
    });
    const card = mounted.container.querySelector<HTMLElement>(".spatial-reader-semantic-card")!;
    await vi.waitFor(() => expect(card.querySelectorAll(".spatial-reader-semantic-card__artifact")).toHaveLength(2));
    const [first, second] = card.querySelectorAll<HTMLButtonElement>(".spatial-reader-semantic-card__artifact");
    first!.click();
    second!.click();
    expect(pending.map(read => read.signal.aborted)).toEqual([true, false]);
    pending[1]!.finish(true);
    pending[0]!.finish(false);
    await flushMicrotasks();
    expect(mounted.container.textContent).not.toContain("This file cannot be previewed");
    first!.click();
    await mounted.disposeSpatial();
    expect(pending[2]!.signal.aborted).toBe(true);
    pending[2]!.finish(false);
    await flushMicrotasks();
  });

  test("bounds six-preview decoding to two pipelines and revokes every URL when stale", async () => {
    vi.stubGlobal(
      "matchMedia",
      vi.fn((query: string) => mediaQuery(query, true)),
    );
    const createdUrls: string[] = [];
    let sourceSequence = 0;
    let thumbnailSequence = 0;
    vi.spyOn(URL, "createObjectURL").mockImplementation((content) => {
      const url = content instanceof Blob && content.type === "image/webp"
        ? `blob:six-thumbnail-${++thumbnailSequence}`
        : `blob:six-source-${++sourceSequence}`;
      createdUrls.push(url);
      return url;
    });
    const revokeObjectUrl = vi
      .spyOn(URL, "revokeObjectURL")
      .mockImplementation(() => {});
    vi.spyOn(
      HTMLImageElement.prototype,
      "naturalWidth",
      "get",
    ).mockReturnValue(96);
    vi.spyOn(
      HTMLImageElement.prototype,
      "naturalHeight",
      "get",
    ).mockReturnValue(64);
    const pendingDecodes: Array<() => void> = [];
    let activeDecodes = 0;
    let peakActiveDecodes = 0;
    const previousDecodeDescriptor = Object.getOwnPropertyDescriptor(
      HTMLImageElement.prototype,
      "decode",
    );
    Object.defineProperty(HTMLImageElement.prototype, "decode", {
      configurable: true,
      value: vi.fn(() => {
        activeDecodes += 1;
        peakActiveDecodes = Math.max(peakActiveDecodes, activeDecodes);
        return new Promise<void>((resolve) => {
          pendingDecodes.push(() => {
            activeDecodes -= 1;
            resolve();
          });
        });
      }),
    });
    vi.spyOn(HTMLCanvasElement.prototype, "getContext").mockReturnValue(
      fakeCanvasContext() as unknown as CanvasRenderingContext2D,
    );
    vi.spyOn(HTMLCanvasElement.prototype, "toBlob").mockImplementation(
      (callback) => callback(new Blob(["thumb"], { type: "image/webp" })),
    );
    try {
      const media = Array.from({ length: 6 }, (_, index) =>
        sizedRasterMedia(`six-version-${index + 1}`)
      );
      const resolveMessagePresentation = vi.fn(async () => ({
        files: media.map(spatialFileDescriptor),
        media,
      }));
      const mounted = await mountNeighborhoodSurface(
        validNeighborhood(),
        "brane-current",
        undefined,
        resolveMessagePresentation,
      );

      await vi.waitFor(() => expect(pendingDecodes).toHaveLength(2));
      expect(peakActiveDecodes).toBe(2);
      const heldFirstDecode = pendingDecodes.shift();
      if (heldFirstDecode === undefined) {
        throw new Error("The first controlled image decode was not started.");
      }
      // Let items 2–6 finish before item 1. The bounded worker pool must still
      // publish previews in canonical artifact order, not completion order.
      for (let completed = 0; completed < 10; completed += 1) {
        await vi.waitFor(() =>
          expect(pendingDecodes.length).toBeGreaterThan(0)
        );
        pendingDecodes.shift()?.();
        await flushMicrotasks();
        expect(activeDecodes).toBeLessThanOrEqual(2);
      }
      expect(activeDecodes).toBe(1);
      heldFirstDecode();
      await flushMicrotasks();
      await vi.waitFor(() =>
        expect(pendingDecodes.length).toBeGreaterThan(0)
      );
      pendingDecodes.shift()?.();
      await flushMicrotasks();
      await vi.waitFor(() =>
        expect(
          mounted.container.querySelectorAll(
            ".spatial-reader-semantic-card__thumbnail",
          ),
        ).toHaveLength(6)
      );
      expect(activeDecodes).toBe(0);
      expect(peakActiveDecodes).toBe(2);
      expect(createdUrls).toHaveLength(12);
      const relatedCard = mounted.container.querySelector<HTMLElement>(
        "[data-spatial-brane-id='brane-related']",
      );
      expect(relatedCard?.getAttribute("aria-label")).toContain(
        "Includes 6 images: six-version-1.png, six-version-2.png, " +
          "six-version-3.png, six-version-4.png, six-version-5.png, " +
          "six-version-6.png.",
      );
      expect(resolveMessagePresentation).toHaveBeenCalledWith(
        expect.objectContaining({
          target: {
            sessionId: "session-related",
            turnId: "turn-related",
            messageBraneId: "brane-related",
          },
          sourceWatermark: 42,
          maxItems: 6,
        }),
      );

      mounted.setFreshness("degraded");
      await flushMicrotasks();
      for (const url of createdUrls) {
        expect(
          revokeObjectUrl.mock.calls.filter(([candidate]) => candidate === url),
        ).toHaveLength(1);
      }
    } finally {
      if (previousDecodeDescriptor === undefined) {
        Reflect.deleteProperty(HTMLImageElement.prototype, "decode");
      } else {
        Object.defineProperty(HTMLImageElement.prototype, "decode", {
          ...previousDecodeDescriptor,
        });
      }
    }
  });

  test("poisons the media lane when browser-native decodes exceed their deadline", async () => {
    vi.useFakeTimers();
    vi.stubGlobal(
      "matchMedia",
      vi.fn((query: string) => mediaQuery(query, true)),
    );
    const createdUrls: string[] = [];
    vi.spyOn(URL, "createObjectURL").mockImplementation(() => {
      const url = `blob:hung-source-${createdUrls.length + 1}`;
      createdUrls.push(url);
      return url;
    });
    const revokeObjectUrl = vi
      .spyOn(URL, "revokeObjectURL")
      .mockImplementation(() => {});
    const previousDecodeDescriptor = Object.getOwnPropertyDescriptor(
      HTMLImageElement.prototype,
      "decode",
    );
    const decode = vi.fn(() => new Promise<void>(() => {}));
    Object.defineProperty(HTMLImageElement.prototype, "decode", {
      configurable: true,
      value: decode,
    });
    try {
      const media = Array.from({ length: 6 }, (_, index) =>
        sizedRasterMedia(`hung-version-${index + 1}`)
      );
      const mounted = await mountNeighborhoodSurface(
        validNeighborhood(),
        "brane-current",
        undefined,
        async () => ({
          files: media.map(spatialFileDescriptor),
          media,
        }),
      );
      await flushMicrotasks();

      expect(decode).toHaveBeenCalledTimes(2);
      expect(createdUrls).toHaveLength(2);
      await vi.advanceTimersByTimeAsync(5_001);
      await flushMicrotasks();

      // Both browser promises are intentionally still pending. No later item
      // may start decoding, and source URL custody must already be released.
      expect(decode).toHaveBeenCalledTimes(2);
      expect(createdUrls).toHaveLength(2);
      for (const url of createdUrls) {
        expect(
          revokeObjectUrl.mock.calls.filter(([candidate]) => candidate === url),
        ).toHaveLength(1);
      }
      mounted.setFreshness("degraded");
      await flushMicrotasks();
      expect(
        mounted.container.querySelectorAll(
          ".spatial-reader-semantic-card__thumbnail",
        ),
      ).toHaveLength(0);
    } finally {
      if (previousDecodeDescriptor === undefined) {
        Reflect.deleteProperty(HTMLImageElement.prototype, "decode");
      } else {
        Object.defineProperty(
          HTMLImageElement.prototype,
          "decode",
          previousDecodeDescriptor,
        );
      }
      vi.useRealTimers();
    }
  });

  test("projects current-message media into the CSS3D conversation particle", async () => {
    vi.stubGlobal("WebGLRenderingContext", class {});
    vi.stubGlobal("requestAnimationFrame", vi.fn(() => 1));
    vi.stubGlobal("cancelAnimationFrame", vi.fn());
    vi.stubGlobal(
      "matchMedia",
      vi.fn((query: string) => mediaQuery(query, true)),
    );
    vi.spyOn(URL, "createObjectURL")
      .mockReturnValueOnce("blob:spatial-current-source")
      .mockReturnValueOnce("blob:spatial-current-image");
    vi.spyOn(URL, "revokeObjectURL").mockImplementation(() => {});
    const naturalWidth = vi
      .spyOn(HTMLImageElement.prototype, "naturalWidth", "get")
      .mockReturnValue(120);
    const naturalHeight = vi
      .spyOn(HTMLImageElement.prototype, "naturalHeight", "get")
      .mockReturnValue(90);
    const previousDecode = Object.getOwnPropertyDescriptor(
      HTMLImageElement.prototype,
      "decode",
    );
    Object.defineProperty(HTMLImageElement.prototype, "decode", {
      configurable: true,
      value: vi.fn(async () => {}),
    });
    vi.spyOn(HTMLCanvasElement.prototype, "getContext").mockReturnValue(
      fakeCanvasContext() as unknown as CanvasRenderingContext2D,
    );
    vi.spyOn(HTMLCanvasElement.prototype, "toBlob").mockImplementation(
      (callback) => callback(new Blob(["thumb"], { type: "image/webp" })),
    );
    try {
      const content = new Blob(["jpeg"], { type: "image/jpeg" });
      const resolveMessagePresentation = vi.fn(async (
        _query: Parameters<AgenticSpatialSurfaceV3["resolveMessagePresentation"]>[0],
      ) => ({ files: [{
        versionId: "version-current-image",
        displayName: "assistant-image.jpg",
        mediaType: "image/jpeg",
      }, {
        versionId: "version-current-readme",
        displayName: "README.TXT",
        mediaType: "text/plain",
      }], media: [{
        versionId: "version-current-image",
        displayName: "assistant-image.jpg",
        mediaType: "image/jpeg",
        contentSizeBytes: content.size,
        content,
      }] }));
      const { container } = await mountNeighborhoodSurface(
        emptyNeighborhood(),
        "brane-current",
        undefined,
        resolveMessagePresentation,
        true,
      );
      await vi.waitFor(() => {
        expect(
          container.querySelector<HTMLImageElement>(
            ".spatial-card__thumbnail",
          )?.src,
        ).toBe("blob:spatial-current-image");
      });

      const card = container.querySelector<HTMLButtonElement>(".spatial-card");
      expect(
        card?.querySelector<HTMLImageElement>(".spatial-card__thumbnail")?.src,
      ).toBe("blob:spatial-current-image");
      expect(card?.getAttribute("aria-label")).toContain(
        "Includes image: assistant-image.jpg",
      );
      expect(rendererTransitionState.projections.at(-1)?.primary)
        .toContainEqual(expect.objectContaining({
          id: "message-current",
          media: [{
            identity: "version-current-image",
            displayName: "assistant-image.jpg",
            url: "blob:spatial-current-image",
          }],
          files: [
            {
              identity: "version-current-image",
              displayName: "assistant-image.jpg",
              mediaType: "image/jpeg",
            },
            {
              identity: "version-current-readme",
              displayName: "README.TXT",
              mediaType: "text/plain",
            },
          ],
        }));
      expect(resolveMessagePresentation).toHaveBeenCalledWith(
        expect.objectContaining({
          target: {
            sessionId: "session-current",
            turnId: "turn-current",
            messageBraneId: "brane-current",
          },
          sourceRevision: 1,
        }),
      );
      expect(resolveMessagePresentation.mock.calls[0]?.[0]).not.toHaveProperty(
        "sourceWatermark",
      );
    } finally {
      naturalWidth.mockRestore();
      naturalHeight.mockRestore();
      if (previousDecode === undefined) {
        Reflect.deleteProperty(HTMLImageElement.prototype, "decode");
      } else {
        Object.defineProperty(
          HTMLImageElement.prototype,
          "decode",
          previousDecode,
        );
      }
    }
  });

  test("rejects a media surface result that exceeds the per-message item bound", async () => {
    vi.stubGlobal(
      "matchMedia",
      vi.fn((query: string) => mediaQuery(query, true)),
    );
    const createObjectUrl = vi.spyOn(URL, "createObjectURL");
    const content = new Blob(["png"], { type: "image/png" });
    const resolveMessagePresentation = vi.fn(async () => ({
      files: [1, 2, 3, 4, 5, 6, 7].map((position) => ({
        versionId: `version-image-${position}`,
        displayName: `image-${position}.png`,
        mediaType: "image/png",
      })),
      media: [1, 2, 3, 4, 5, 6, 7].map((position) => ({
        versionId: `version-image-${position}`,
        displayName: `image-${position}.png`,
        mediaType: "image/png",
        contentSizeBytes: content.size,
        content,
      })),
    }));
    const { container } = await mountNeighborhoodSurface(
      validNeighborhood(),
      "brane-current",
      undefined,
      resolveMessagePresentation,
    );

    await vi.waitFor(() =>
      expect(resolveMessagePresentation).toHaveBeenCalledOnce()
    );
    await flushMicrotasks();
    expect(
      container.querySelector(".spatial-reader-semantic-card__thumbnail"),
    ).toBeNull();
    expect(createObjectUrl).not.toHaveBeenCalled();
  });

  test.each(malformedPresentationFiles)(
    "rejects a message presentation with %s",
    async (_label, files) => {
      vi.stubGlobal(
        "matchMedia",
        vi.fn((query: string) => mediaQuery(query, true)),
      );
      const createObjectUrl = vi.spyOn(URL, "createObjectURL");
      const resolveMessagePresentation = vi.fn(async () => ({
        files,
        media: [],
      }) as unknown as SpatialSemanticMessagePresentation);

      await mountNeighborhoodSurface(
        validNeighborhood(),
        "brane-current",
        undefined,
        resolveMessagePresentation,
      );

      await vi.waitFor(() =>
        expect(resolveMessagePresentation).toHaveBeenCalledOnce()
      );
      await flushMicrotasks();
      const related = rendererTransitionState.projections.at(-1)?.satellites
        ?.find((item) => item.id === "brane-related");
      expect(related?.files ?? []).toEqual([]);
      expect(createObjectUrl).not.toHaveBeenCalled();
    },
  );

  test("retains only sanitized file descriptor fields from a valid presentation", async () => {
    vi.stubGlobal("WebGLRenderingContext", class {});
    vi.stubGlobal("requestAnimationFrame", vi.fn(() => 1));
    vi.stubGlobal("cancelAnimationFrame", vi.fn());
    vi.spyOn(HTMLCanvasElement.prototype, "getContext").mockImplementation(
      () => null,
    );
    vi.stubGlobal(
      "matchMedia",
      vi.fn((query: string) => mediaQuery(query, true)),
    );
    const resolveMessagePresentation = vi.fn(async () => ({
      files: [{
        ...validPresentationFile,
        artifactId: "private-artifact-selector",
        contentObjectId: "private-content-selector",
        path: "/private/source/path",
        content: new Blob(["private"]),
      }],
      media: [],
    }) as unknown as SpatialSemanticMessagePresentation);

    await mountNeighborhoodSurface(
      validNeighborhood(),
      "brane-current",
      undefined,
      resolveMessagePresentation,
    );

    await vi.waitFor(() => {
      const related = rendererTransitionState.projections.at(-1)?.satellites
        ?.find((item) => item.id === "brane-related");
      expect(related?.files).toEqual([{
        identity: validPresentationFile.versionId,
        displayName: validPresentationFile.displayName,
        mediaType: validPresentationFile.mediaType,
      }]);
      expect(related?.files?.[0]).not.toHaveProperty("artifactId");
      expect(related?.files?.[0]).not.toHaveProperty("contentObjectId");
      expect(related?.files?.[0]).not.toHaveProperty("path");
      expect(related?.files?.[0]).not.toHaveProperty("content");
    });
  });
});
