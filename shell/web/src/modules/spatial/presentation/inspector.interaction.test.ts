import { afterEach, describe, expect, test, vi } from "vitest";
import type { FeedbackAssessment } from "../../../contracts/feedback/feedback";
import type { SpatialSemanticFilePreview, SpatialSemanticItem } from "../../../contracts/relevance/spatial";
import type { SpatialMediaPreview } from "../media/types";
import { feedbackControls } from "../records/feedbackControls";
import { createContextualViewSurface } from "../../../host/contextualViews/contextualViewSurface";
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
  test("offers a selected record's native interactive view and keeps its frame under the original owner", () => {
    const { root, mode, projection, abort } = setup();
    const node = { recordTypeId: "record.type", recordId: "r", revision: 3, versionBraneId: "v3",
      label: "Design notes", summary: "Draft", updatedAt: "2026-09-25T00:00:00Z", sourceEventSequence: 4 };
    const record = { id: "record:r:3", typeLabel: "Notes", declaringPluginId: "example", sourceTitle: "Records", node };
    const snapshot = { ...projection, domainRecordFreshness: "current" as const,
      domainRecordTargetById: new Map([[record.id, record]]) };
    const owner = document.createElement("aside");
    document.body.append(owner);
    const native = createContextualViewSurface({ owner, title: node.label, kind: "record",
      onClose: vi.fn(), onRevoke: vi.fn(), focusOnOpen: false });
    const frame = document.createElement("iframe");
    native.body.append(frame);
    cleanup.push(() => { native.dispose(); owner.remove(); });
    const recordViewFor = vi.fn((_record: typeof record): { article?: HTMLElement } | undefined => ({}));
    const openInteractiveRecord = vi.fn((_id: string, _trigger: HTMLElement, _stillSelected: () => boolean) => {});
    const onInstrumentChange = vi.fn();
    const inspector = new SpatialInspector(root, mode, () => document.createElement("div"), abort.signal, {},
      { recordViewFor, openInteractiveRecord, onInstrumentChange });
    mode.focus();
    inspector.render(snapshot, { hoveredSatelliteId: record.id }, true);
    expect(recordViewFor).not.toHaveBeenCalled();
    expect(root.querySelector<HTMLButtonElement>(".spatial-inspector__open")!.hidden).toBe(true);
    const selected = { selectedSatelliteId: record.id };
    inspector.render(snapshot, selected, true);
    const open = root.querySelector<HTMLButtonElement>(".spatial-inspector__open")!;
    expect(open.textContent).toBe("Open interactive view");
    expect(open.hidden).toBe(false);
    expect(openInteractiveRecord).not.toHaveBeenCalled();
    open.click();
    expect(openInteractiveRecord).toHaveBeenCalledExactlyOnceWith(record.id, open, expect.any(Function));
    const stillSelected = openInteractiveRecord.mock.calls[0]![2];
    expect(stillSelected()).toBe(true);
    expect(onInstrumentChange).not.toHaveBeenCalled();
    recordViewFor.mockReturnValue({ article: native.element });
    inspector.render(snapshot, selected, true);
    inspector.render(snapshot, selected, true);
    expect(onInstrumentChange).toHaveBeenCalledExactlyOnceWith({ satelliteId: record.id, element: native.element });
    expect(root.parentElement).toBe(native.element);
    expect(frame.parentElement).toBe(native.body);
    expect(native.element.parentElement).toBe(owner);
    expect(open.hidden).toBe(true);
    expect(document.activeElement).toBe(mode);
    inspector.render({ ...snapshot, domainRecordFreshness: "refreshing" }, selected, true);
    expect(onInstrumentChange).toHaveBeenLastCalledWith(undefined);
    expect(stillSelected()).toBe(false);
    expect(root.parentElement).not.toBe(native.element);
    expect(frame.parentElement).toBe(native.body);
    recordViewFor.mockReturnValue(undefined);
    inspector.render(snapshot, selected, true);
    expect(open.hidden).toBe(true);
    expect(openInteractiveRecord).toHaveBeenCalledOnce();
  });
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

  test("keeps the pinned item and its controls while the pointer crosses another card", () => {
    const { root, inspector, projection, createFeedback } = setup();
    inspector.render(projection, { selectedSatelliteId: "a" }, true);
    const button = root.querySelector("button")!;
    button.focus();
    inspector.render(projection, { selectedSatelliteId: "a", hoveredSatelliteId: "b" }, true);
    expect(root.dataset.spatialInspectorState).toBe("selected");
    expect(root.textContent).toContain("Summary a");
    expect(root.textContent).not.toContain("Summary b");
    expect(document.activeElement).toBe(button);
    expect(createFeedback).toHaveBeenCalledTimes(1);
    inspector.render(projection, { hoveredSatelliteId: "b" }, true);
    expect(root.textContent).toContain("Summary b");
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

  test("a pinned reply shares the live card with its reader and releases it on Back or removal", () => {
    const { projection: base } = setup();
    const host = document.createElement("section");
    host.classList.add("spatial-enhancement--full");
    const dock = document.createElement("div");
    const root = document.createElement("aside");
    const mode = document.createElement("button");
    host.append(root, mode, dock);
    document.body.append(host);
    const abort = new AbortController();
    disposers.push(() => { abort.abort(); host.remove(); });
    const view = (title: string, kind: "tool-result" | "file-version") => createContextualViewSurface({
      owner: dock, title, kind, onClose: vi.fn(), onRevoke: vi.fn(), focusOnOpen: false,
    });
    const cube = view("Scene", "tool-result"), later = view("Scene", "tool-result"), file = view("Document", "file-version");
    const frame = document.createElement("iframe");
    cube.body.append(frame);
    const frameWindow = frame.contentWindow;
    const item: SpatialSemanticItem = { id: "reply", braneId: "reply", type: "conversation.message",
      role: "assistant", title: "Assistant", summary: "Here is your scene.", element: document.createElement("article") };
    const projection = { ...base, items: [item], itemById: new Map([[item.id, item]]) };
    const results = vi.fn(() => [cube.element, file.element, later.element]);
    const onDismiss = vi.fn();
    const inspector = new SpatialInspector(root, mode, () => document.createElement("div"), abort.signal,
      {}, { interactiveCardsFor: results, onDismiss });
    const pin = () => inspector.render(projection, { selectedPrimaryId: item.id }, true);
    mode.focus();
    inspector.render(projection, { hoveredPrimaryId: item.id }, true);
    expect(results).not.toHaveBeenCalled();
    pin();
    expect(cube.element.dataset.spatialInstrument).toBe("inspected");
    expect(root.parentElement).toBe(cube.element);
    expect(cube.element.parentElement).toBe(dock);
    expect(document.activeElement).toBe(mode);
    const chooser = root.querySelector("select")!;
    expect([...chooser.options].map(option => option.textContent)).toEqual(["Scene (1 of 2)", "Scene (2 of 2)", "Document"]);
    cube.setExpanded(true);
    chooser.value = "2";
    chooser.dispatchEvent(new Event("change"));
    expect(later.element.dataset.spatialInstrument).toBe("inspected");
    expect(cube.element.classList.contains("contextual-view--expanded")).toBe(false);
    expect(cube.element.querySelector('[aria-label="Expand Scene"]')?.getAttribute("aria-expanded")).toBe("false");
    chooser.value = "1";
    chooser.dispatchEvent(new Event("change"));
    pin();
    expect(file.element.dataset.spatialInstrument).toBe("inspected");
    expect(cube.element.dataset.spatialInstrument).toBeUndefined();
    expect(document.activeElement).toBe(chooser);
    expect(frame.contentWindow).toBe(frameWindow);
    const expand = file.element.querySelector<HTMLButtonElement>('[aria-label="Expand Document"]')!;
    expand.focus();
    expand.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", bubbles: true, cancelable: true }));
    expect(onDismiss).toHaveBeenCalledOnce();
    expect(file.element.dataset.spatialInstrument).toBeUndefined();
    expect(root.nextElementSibling).toBe(mode);
    expect(document.activeElement).toBe(mode);
    inspector.render(projection, {}, true);
    pin();
    cube.element.remove();
    results.mockReturnValue([]);
    pin();
    expect(root.parentElement).toBe(host);
    expect(root.hidden).toBe(false);
    expect(chooser.hidden).toBe(true);
    expect(file.element.dataset.spatialInstrument).toBeUndefined();
  });

  test("a pinned user message offers only attachments already described by the media lane", () => {
    const { root, mode, projection, abort } = setup();
    const target = { sessionId: "session", turnId: "turn", messageBraneId: "question" };
    const item: SpatialSemanticItem = { id: "input", braneId: "question", type: "conversation.message", role: "user",
      title: "Scene", summary: "Inspect this scene", element: document.createElement("article"), sourceRevision: 3, target };
    const snapshot = { ...projection, items: [item], itemById: new Map([[item.id, item]]) };
    const files = [{ versionId: "scene-version", displayName: "chairs.shumbark", mediaType: "application/x-scene" }];
    const filesForItem = vi.fn((_item: SpatialSemanticItem): readonly SpatialSemanticFilePreview[] => files);
    const interactiveCardsFor = vi.fn(() => []);
    const previewArtifact = vi.fn();
    const inspector = new SpatialInspector(root, mode, () => document.createElement("div"), abort.signal,
      { filesForItem }, { interactiveCardsFor, previewArtifact });
    inspector.render(snapshot, { hoveredPrimaryId: item.id }, true);
    expect(interactiveCardsFor).not.toHaveBeenCalled();
    filesForItem.mockReturnValueOnce([]);
    inspector.render(snapshot, { selectedPrimaryId: item.id }, true);
    expect(interactiveCardsFor).not.toHaveBeenCalled();
    inspector.render(snapshot, { selectedPrimaryId: item.id }, true);
    expect(interactiveCardsFor).toHaveBeenCalledExactlyOnceWith(item, files);
    expect(filesForItem).toHaveBeenLastCalledWith(item);
    expect(previewArtifact).not.toHaveBeenCalled();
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
    const previewAcquiredFile = vi.fn();
    const openPrimary = vi.fn();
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
      { previewArtifact, previewAcquiredFile, openPrimary },
    );
    const projection: SpatialViewProjection = {
      items: [item],
      itemById: new Map([[item.id, item]]),
      turnFacts: [{
        turnId: target.turnId, state: "completed", submittedMessageBraneId: "user-message",
        outputMessageBraneId: target.messageBraneId, modelProviderId: "provider", modelProviderPluginId: "plugin",
        modelId: "model", createdAt: item.createdAt!, startedAt: null, terminalAt: null,
        attachmentCount: 0, outputArtifactCount: 2, acquiredArtifactCount: 1, providerFailureCode: null,
        toolActivity: [], awaitingApproval: false,
      }],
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
      fallbackFocus: expect.any(Function),
    });

    // The image already shows as a thumbnail; only the other file lists.
    const rows = root.querySelectorAll(".spatial-inspector__file");
    expect(rows).toHaveLength(1);
    expect(rows[0]?.textContent).toContain("ostrava-report.pdf");
    const open = rows[0]?.querySelector<HTMLButtonElement>(".spatial-inspector__file-open");
    open?.focus();
    open?.click();
    expect(previewArtifact).toHaveBeenLastCalledWith({
      target,
      sourceRevision: 3,
      versionId: "version-report",
      trigger: open,
      fallbackFocus: expect.any(Function),
    });
    const restore = previewArtifact.mock.lastCall![0].fallbackFocus;
    // Opening turn-owned files stays in the scene and carries no file selector.
    expect(root.querySelector('[aria-label="Acquired: 1 acquired"]')).not.toBeNull();
    const showFiles = root.querySelector<HTMLButtonElement>(".spatial-inspector__open")!;
    const acquired = root.querySelector<HTMLButtonElement>(".spatial-inspector__acquired")!;
    expect(acquired.textContent).toBe("Preview acquired file");
    expect(previewAcquiredFile).not.toHaveBeenCalled();
    acquired.focus();
    acquired.click();
    expect(previewAcquiredFile).toHaveBeenCalledExactlyOnceWith({ target, sourceRevision: 3,
      trigger: acquired, fallbackFocus: expect.any(Function) });
    expect(openPrimary).not.toHaveBeenCalled();
    expect(showFiles.textContent).toBe("Show in conversation");
    showFiles.click();
    expect(openPrimary).toHaveBeenCalledExactlyOnceWith(item);

    const second = { ...item, id: "another-particle", braneId: "another-message",
      target: { ...target, messageBraneId: "another-message" } };
    const twoItems = { ...projection, items: [item, second], itemById: new Map([[item.id, item], [second.id, second]]) };
    inspector.render(twoItems, { selectedPrimaryId: second.id }, true);
    expect(restore()).toBeUndefined();
    expect(previewAcquiredFile.mock.lastCall![0].fallbackFocus()).toBeUndefined();
    inspector.render(twoItems, { selectedPrimaryId: item.id }, true);
    const replacement = previewAcquiredFile.mock.lastCall![0].fallbackFocus();
    expect(replacement).not.toBe(acquired);
    replacement.focus();
    expect(document.activeElement).toBe(replacement);
    const restored = restore() as HTMLButtonElement;
    expect(restored).not.toBe(open);
    expect(restored.getAttribute("aria-label")).toBe("Preview ostrava-report.pdf");
    restored.focus();
    expect(document.activeElement).toBe(restored);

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
