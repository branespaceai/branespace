import { afterEach, describe, expect, test, vi } from "vitest";
import type { FeedbackAssessment } from "../../../contracts/feedback/feedback";
import type { SpatialSemanticItem } from "../../../contracts/relevance/spatial";
import type { SpatialMediaPreview } from "../media/types";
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

describe("spatial inspector artifact previews", () => {
  const disposers: (() => void)[] = [];
  afterEach(() => {
    disposers.splice(0).forEach((item) => item());
  });

  test("opens the conversation's file preview from a thumbnail or a file row with the exact query", () => {
    const root = document.createElement("aside");
    const mode = document.createElement("button");
    document.body.append(root, mode);
    const abort = new AbortController();
    disposers.push(() => { abort.abort(); root.remove(); mode.remove(); });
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
