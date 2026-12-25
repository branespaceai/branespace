import "./spatialSurfaceFixtures";
import {
  describe,
  expect,
  test,
  vi,
} from "vitest";
import { type AgenticSpatialSurfaceV3, type SpatialSemanticNeighborhood } from "../../../contracts/relevance/spatial";
import {
  flushMicrotasks,
  installSpatialRasterPipeline,
  mountNeighborhoodSurface,
  neighborhoodWithRelatedTargets,
  sizedRasterMedia,
  spatialFileDescriptor,
  validNeighborhood,
} from "./spatialSurfaceFixtures";
import {
  mountRelatedMedia,
  setupSpatialMediaFixtures,
  stubImageDecode,
  stubReducedMotion,
  stubThumbnailCanvas,
} from "./spatialMediaFixtures";

describe("Spatial semantic surface interaction", () => {
  setupSpatialMediaFixtures();

  test("keeps higher-priority thumbnails when a lower-priority target reaches the live bound", async () => {
    stubReducedMotion();
    let objectUrlSequence = 0;
    vi.spyOn(URL, "createObjectURL").mockImplementation(
      () => `blob:priority-${++objectUrlSequence}`,
    );
    vi.spyOn(URL, "revokeObjectURL").mockImplementation(() => {});
    stubThumbnailCanvas(64, 64);
    const restoreDecode = stubImageDecode(vi.fn(async () => {}));
    try {
      const base = validNeighborhood();
      const relatedNodes = Array.from({ length: 13 }, (_, index) => ({
        ...base.nodes[1]!,
        braneId: `brane-related-${String(index + 1).padStart(2, "0")}`,
        sessionId: `session-related-${String(index + 1).padStart(2, "0")}`,
        turnId: `turn-related-${String(index + 1).padStart(2, "0")}`,
        sourceEventSequence: 100 + index,
      }));
      const neighborhood: SpatialSemanticNeighborhood = {
        ...base,
        nodes: [base.nodes[0]!, ...relatedNodes],
        edges: relatedNodes.map((node, index) => ({
          sourceBraneId: base.nodes[0]!.braneId,
          targetBraneId: node.braneId,
          kind: "semantic_similarity" as const,
          score: 0.9 - index * 0.01,
          rank: index + 1,
        })),
      };
      const content = new Blob(["png"], { type: "image/png" });
      const resolveMessagePresentation = vi.fn(
        async (
          query: Parameters<
            AgenticSpatialSurfaceV3["resolveMessagePresentation"]
          >[0],
        ) => ({
          files: [1, 2].map((position) => ({
            versionId: `${query.target.messageBraneId}-version-${position}`,
            displayName: `image-${position}.png`,
            mediaType: "image/png",
          })),
          media: query.maxItems === 0 ? [] : [1, 2].map((position) => ({
            versionId: `${query.target.messageBraneId}-version-${position}`,
            displayName: `image-${position}.png`,
            mediaType: "image/png",
            contentSizeBytes: content.size,
            content,
          })),
        }),
      );
      const { container } = await mountNeighborhoodSurface(
        neighborhood,
        "brane-current",
        undefined,
        resolveMessagePresentation,
      );

      await vi.waitFor(() =>
        expect(resolveMessagePresentation).toHaveBeenCalledTimes(13),
      );
      await flushMicrotasks();
      expect(
        container.querySelector(
          '[data-spatial-brane-id="brane-related-01"] .spatial-reader-semantic-card__thumbnail',
        ),
      ).not.toBeNull();
      expect(
        container.querySelector(
          '[data-spatial-brane-id="brane-related-13"] .spatial-reader-semantic-card__thumbnail',
        ),
      ).toBeNull();
    } finally {
      restoreDecode();
    }
  });

  test.each([
    ["an oversized edge", 8_193, 1],
    ["an oversized pixel area", 8_192, 4_097],
  ])("rejects source media with %s", async (_case, width, height) => {
    stubReducedMotion();
    const raster = installSpatialRasterPipeline(
      "rejected-source",
      { width, height },
      { width: 1, height: 1 },
    );
    const media = sizedRasterMedia("rejected-version");
    const { container } = await mountRelatedMedia(async () => ({
      files: [spatialFileDescriptor(media)],
      media: [media],
    }));

    await vi.waitFor(() =>
      expect(raster.revokeObjectUrl).toHaveBeenCalledWith(
        "blob:rejected-source-source-1",
      ),
    );
    expect(raster.toBlob).not.toHaveBeenCalled();
    expect(
      container.querySelector(".spatial-reader-semantic-card__thumbnail"),
    ).toBeNull();
  });

  test("admits the exact intrinsic bounds and downscales the display bitmap to 512 pixels", async () => {
    stubReducedMotion();
    const raster = installSpatialRasterPipeline(
      "bounded-source",
      { width: 8_192, height: 4_096 },
      { width: 512, height: 256 },
    );
    const media = sizedRasterMedia("bounded-version");
    const { container } = await mountRelatedMedia(async () => ({
      files: [spatialFileDescriptor(media)],
      media: [media],
    }));

    await vi.waitFor(() =>
      expect(
        container.querySelector<HTMLImageElement>(
          ".spatial-reader-semantic-card__thumbnail",
        )?.src,
      ).toBe("blob:bounded-source-thumbnail-1"),
    );
    expect(raster.encodedSizes).toEqual([[512, 256]]);
    expect(raster.revokeObjectUrl).toHaveBeenCalledWith(
      "blob:bounded-source-source-1",
    );
  });

  test("releases the source URL when native image decode reaches its deadline", async () => {
    vi.useFakeTimers();
    stubReducedMotion();
    const createObjectUrl = vi
      .spyOn(URL, "createObjectURL")
      .mockReturnValue("blob:decode-timeout");
    const revokeObjectUrl = vi
      .spyOn(URL, "revokeObjectURL")
      .mockImplementation(() => {});
    const restoreDecode = stubImageDecode(vi.fn(() => new Promise<void>(() => {})));
    try {
      await mountRelatedMedia(async () => {
        const media = sizedRasterMedia("timeout-version");
        return { files: [spatialFileDescriptor(media)], media: [media] };
      });
      await flushMicrotasks();
      expect(createObjectUrl).toHaveBeenCalledOnce();

      await vi.advanceTimersByTimeAsync(5_000);
      await flushMicrotasks();

      expect(revokeObjectUrl).toHaveBeenCalledWith("blob:decode-timeout");
    } finally {
      restoreDecode();
      vi.useRealTimers();
    }
  });

  test("aborts pending native image decode and releases its source URL on invalidation", async () => {
    stubReducedMotion();
    vi.spyOn(URL, "createObjectURL").mockReturnValue("blob:decode-abort");
    const revokeObjectUrl = vi
      .spyOn(URL, "revokeObjectURL")
      .mockImplementation(() => {});
    const restoreDecode = stubImageDecode(vi.fn(() => new Promise<void>(() => {})));
    let requestSignal: AbortSignal | undefined;
    try {
      const { setFreshness } = await mountRelatedMedia(async (query) => {
        requestSignal = query.signal;
        const media = sizedRasterMedia("abort-version");
        return {
          files: [spatialFileDescriptor(media)],
          media: [media],
        };
      });
      await flushMicrotasks();

      setFreshness("degraded");

      await vi.waitFor(() =>
        expect(revokeObjectUrl).toHaveBeenCalledWith("blob:decode-abort"),
      );
      expect(requestSignal?.aborted).toBe(true);
    } finally {
      restoreDecode();
    }
  });

  test("caps aggregate encoded media at 48 MiB and revokes an evicted thumbnail URL", async () => {
    stubReducedMotion();
    const raster = installSpatialRasterPipeline(
      "aggregate",
      { width: 64, height: 64 },
      { width: 64, height: 64 },
    );
    const initialTargets = Array.from(
      { length: 7 },
      (_, index) => `bounded-${index + 1}`,
    );
    const resolveMessagePresentation = vi.fn(
      async (
        query: Parameters<
          AgenticSpatialSurfaceV3["resolveMessagePresentation"]
        >[0],
      ) => {
        const media = sizedRasterMedia(
          `version-${query.target.messageBraneId}`,
          8 * 1024 * 1024,
        );
        return {
          files: [spatialFileDescriptor(media)],
          media: query.maxItems === 0 ? [] : [media],
        };
      },
    );
    const mounted = await mountNeighborhoodSurface(
      neighborhoodWithRelatedTargets(initialTargets),
      "brane-current",
      undefined,
      resolveMessagePresentation,
    );

    await vi.waitFor(() =>
      expect(resolveMessagePresentation).toHaveBeenCalledTimes(7),
    );
    await flushMicrotasks();
    expect(resolveMessagePresentation).toHaveBeenCalledTimes(7);
    expect(
      resolveMessagePresentation.mock.calls[5]?.[0].maxContentBytes,
    ).toBe(
      8 * 1024 * 1024,
    );
    expect(resolveMessagePresentation.mock.calls[6]?.[0]).toEqual(
      expect.objectContaining({ maxContentBytes: 0, maxItems: 0 }),
    );
    const admittedThumbnailUrls = raster.createdUrls.filter((url) =>
      url.includes("-thumbnail-"),
    );
    expect(admittedThumbnailUrls).toHaveLength(6);
    expect(
      raster.revokeObjectUrl.mock.calls.some((call: unknown[]) =>
        admittedThumbnailUrls.includes(String(call[0])),
      ),
    ).toBe(false);

    mounted.setNeighborhood(
      neighborhoodWithRelatedTargets(["new-priority", ...initialTargets]),
    );

    await vi.waitFor(() =>
      expect(resolveMessagePresentation).toHaveBeenCalledTimes(8),
    );
    expect(
      resolveMessagePresentation.mock.calls[7]?.[0].target.messageBraneId,
    ).toBe(
      "brane-new-priority",
    );
    expect(
      raster.revokeObjectUrl.mock.calls.some((call: unknown[]) =>
        admittedThumbnailUrls.includes(String(call[0])),
      ),
    ).toBe(true);
  });

  test("revokes thumbnail URLs on exact projection replacement and view disposal", async () => {
    stubReducedMotion();
    const raster = installSpatialRasterPipeline(
      "lifecycle",
      { width: 64, height: 64 },
      { width: 64, height: 64 },
    );
    const resolveMessagePresentation = vi.fn(async () => {
      const media = sizedRasterMedia("lifecycle-version");
      return { files: [spatialFileDescriptor(media)], media: [media] };
    });
    const mounted = await mountRelatedMedia(resolveMessagePresentation);
    await vi.waitFor(() =>
      expect(
        mounted.container.querySelector<HTMLImageElement>(
          ".spatial-reader-semantic-card__thumbnail",
        )?.src,
      ).toBe("blob:lifecycle-thumbnail-1"),
    );

    mounted.setNeighborhood({
      ...validNeighborhood(),
      sourceWatermark: 43,
    });

    await vi.waitFor(() =>
      expect(
        mounted.container.querySelector<HTMLImageElement>(
          ".spatial-reader-semantic-card__thumbnail",
        )?.src,
      ).toBe("blob:lifecycle-thumbnail-2"),
    );
    expect(raster.revokeObjectUrl).toHaveBeenCalledWith(
      "blob:lifecycle-thumbnail-1",
    );

    await mounted.disposeSpatial();

    expect(raster.revokeObjectUrl).toHaveBeenCalledWith(
      "blob:lifecycle-thumbnail-2",
    );
  });
});
