import { afterEach, describe, expect, test, vi } from "vitest";
import type { SpatialSemanticItem } from "../../../contracts/relevance/spatial";
import type { SpatialMediaPreview } from "../media/types";
import { SpatialInspector } from "./inspector";
import type { SpatialViewProjection } from "./projection";

describe("spatial inspector artifact previews", () => {
  const cleanup: (() => void)[] = [];
  afterEach(() => {
    cleanup.splice(0).forEach((item) => item());
  });

  test("opens the conversation's file preview from a thumbnail or a file row with the exact query", () => {
    const root = document.createElement("aside");
    const mode = document.createElement("button");
    document.body.append(root, mode);
    const abort = new AbortController();
    cleanup.push(() => { abort.abort(); root.remove(); mode.remove(); });
    const target = { sessionId: "session-current", turnId: "turn-1", messageBraneId: "brane-a1" };
    const item: SpatialSemanticItem = {
      id: "spatial:conversation.message:brane-a1",
      braneId: "brane-a1",
      type: "conversation.message",
      role: "assistant",
      title: "Assistant",
      summary: "I created a winter version of the Ostrava picture.",
      createdAt: "2026-09-26T22:09:00.000Z",
      sourceRevision: 3,
      target,
      element: document.createElement("article"),
    };
    const image: SpatialMediaPreview = {
      versionId: "version-image",
      displayName: "ostrava-winter.webp",
      mediaType: "image/webp",
      contentSizeBytes: 4,
      url: "blob:spatial-image",
      image: new Image(),
    };
    const previewArtifact = vi.fn();
    const inspector = new SpatialInspector(
      root,
      mode,
      () => document.createElement("div"),
      abort.signal,
      {
        forItem: () => [image],
        filesForItem: () => [
          { versionId: "version-image", displayName: "ostrava-winter.webp", mediaType: "image/webp" },
          { versionId: "version-report", displayName: "ostrava-report.pdf", mediaType: "application/pdf" },
        ],
      },
      { previewArtifact },
    );
    const projection: SpatialViewProjection = {
      items: [item],
      itemById: new Map([[item.id, item]]),
      satelliteById: new Map(),
      neighborhood: null,
      neighborhoodFreshness: "unavailable",
      itemProjectionAvailable: true,
      neighborhoodProjectionAvailable: false,
      domainRecordTargetById: new Map(),
      domainRecordNeighborhood: null,
      domainRecordFreshness: "unavailable",
      domainRecordRelevanceState: "idle",
    };
    inspector.render(projection, { hoveredPrimaryId: item.id }, true);

    const thumbnail = root.querySelector<HTMLButtonElement>(".spatial-inspector__thumbnail-button");
    expect(thumbnail?.getAttribute("aria-label")).toBe("Preview ostrava-winter.webp");
    expect(thumbnail?.querySelector("img")?.src).toBe("blob:spatial-image");
    thumbnail?.click();
    expect(previewArtifact).toHaveBeenCalledExactlyOnceWith({
      target,
      sourceRevision: 3,
      versionId: "version-image",
      trigger: thumbnail,
    });

    // The image already shows as a thumbnail; only the other file lists.
    const rows = root.querySelectorAll(".spatial-inspector__file");
    expect(rows).toHaveLength(1);
    expect(rows[0]?.textContent).toContain("ostrava-report.pdf");
    const open = rows[0]?.querySelector<HTMLButtonElement>(".spatial-inspector__file-open");
    open?.click();
    expect(previewArtifact).toHaveBeenLastCalledWith({
      target,
      sourceRevision: 3,
      versionId: "version-report",
      trigger: open,
    });

    // Without a preview action the thumbnails are plain images and no rows show.
    inspector.render(projection, {}, false);
    expect(root.childElementCount).toBe(0);
    const plain = new SpatialInspector(root, mode, () => document.createElement("div"), abort.signal, {
      forItem: () => [image],
      filesForItem: () => [{ versionId: "version-report", displayName: "ostrava-report.pdf", mediaType: "application/pdf" }],
    });
    plain.render(projection, { hoveredPrimaryId: item.id }, true);
    expect(root.querySelector(".spatial-inspector__thumbnail-button")).toBeNull();
    expect(root.querySelector("img.spatial-inspector__thumbnail")).not.toBeNull();
    expect(root.querySelector<HTMLElement>(".spatial-inspector__files")?.hidden).toBe(true);
  });
});
