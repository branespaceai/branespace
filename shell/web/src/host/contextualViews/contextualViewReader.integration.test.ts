import { afterEach, expect, test, vi } from "vitest";
import { SpatialChrome } from "../../modules/spatial/presentation/chrome";
import { SpatialCards } from "../../modules/spatial/presentation/cards";
import { SpatialReaderLayout } from "../../modules/spatial/presentation/readerLayout";
import { SpatialPresentationMedia } from "../../modules/spatial/media/presentationMedia";
import type { SpatialViewProjection } from "../../modules/spatial/presentation/projection";
import { domainRecordTargetIdentity } from "../../modules/spatial/records/neighborhoodPages";
import { createContextualViewSurface } from "./contextualViewSurface";

const cleanups: (() => void)[] = [];
afterEach(() => {
  for (const cleanup of cleanups.splice(0).reverse()) cleanup();
  vi.restoreAllMocks();
  document.body.replaceChildren();
});

function fixture() {
  const setProperty = CSSStyleDeclaration.prototype.setProperty;
  vi.spyOn(CSSStyleDeclaration.prototype, "setProperty").mockImplementation(function (
    this: CSSStyleDeclaration, property, value, priority,
  ) {
    if (value !== "calc(NaN%)") setProperty.call(this, property, value, priority);
  });
  const abort = new AbortController();
  const container = document.createElement("section");
  document.body.append(container);
  const chrome = new SpatialChrome(container, abort.signal, vi.fn(), vi.fn());
  chrome.mount();
  const media = new SpatialPresentationMedia(async () => { throw new Error("Unexpected media"); }, vi.fn());
  let currentProjection: SpatialViewProjection;
  let fullSpatial = false;
  const requestLayout = vi.fn(() => layout.layout(currentProjection, fullSpatial));
  const cards = new SpatialCards(chrome, media, abort.signal, {
    onLayoutChanged: requestLayout,
    isFullSpatial: () => false, isAccelerated: () => false,
    createFeedbackControls: () => document.createElement("div"), previewSatellite: vi.fn(),
    selectSatellite: vi.fn(async () => {}), openSatellite: vi.fn(async () => {}),
    openPrimary: vi.fn(async () => {}), clearSelection: vi.fn(), previewArtifact: vi.fn(async () => false),
    selectDomainRecord: vi.fn(async () => {}), supportsInteractiveRecord: () => true,
    openInteractiveRecord: vi.fn(async () => {}), preview: vi.fn(), clearPreview: vi.fn(),
    toggleSelection: vi.fn(), syncRendererInteraction: vi.fn(),
  });
  const readerRoot = document.createElement("main");
  const composerRoot = document.createElement("form");
  chrome.field.getBoundingClientRect = () => new DOMRect(0, 0, 560, 900);
  readerRoot.getBoundingClientRect = () => new DOMRect(560, 0, 560, 900);
  const layout = new SpatialReaderLayout(chrome, cards, { readerRoot, composerRoot }, {
    hasMessageContinuation: () => false, hasDomainRecordContinuation: () => false,
    loadMessages: async () => false, loadMoreDomainRecordNeighborhood: async () => false,
  }, requestLayout, abort.signal);
  const update = (ids: readonly string[], revision = 1, full = false) => {
    const value = projection(ids, revision);
    currentProjection = value;
    fullSpatial = full;
    cards.sync(value);
    chrome.updateStatus(value, "reader-only", full, false, undefined,
      { conversations: false, records: false }, "conversation");
    layout.layout(value, full);
  };
  cleanups.push(() => { layout.dispose(); cards.dispose(); media.dispose(); chrome.dispose(); abort.abort(); });
  return { chrome, cards, layout, update };
}

test("record cards reserve both masonry columns, remeasure at full width and collapse independently", () => {
  const { chrome, cards, update } = fixture();
  const ids = ["one", "two", "three", "four"];
  update(ids);
  const [first, second, third, fourth] = [...cards.records.values()] as [HTMLElement, HTMLElement, HTMLElement, HTMLElement];
  const toggle = (card: HTMLElement) => card.querySelector<HTMLButtonElement>(".particle-width-toggle")!;
  Object.defineProperty(first, "scrollHeight", { get: () => first.style.gridColumn === "1 / -1" ? 80 : 220 });
  Object.defineProperty(second, "scrollHeight", { value: 100 });
  update(ids);
  const firstEnd = Number.parseInt(first.style.gridRow) + 19;
  toggle(third).focus(); toggle(third).click();
  expect(third.style.gridColumn).toBe("1 / -1");
  expect(Number.parseInt(third.style.gridRow)).toBe(firstEnd);
  expect(Number.parseInt(fourth.style.gridRow)).toBeGreaterThan(Number.parseInt(third.style.gridRow));
  expect(Number.parseInt(chrome.readerSemanticFooter.style.gridRow)).toBeGreaterThan(Number.parseInt(fourth.style.gridRow));
  expect(document.activeElement).toBe(toggle(third));

  toggle(first).click();
  expect(first.style.gridColumn).toBe("1 / -1");
  expect(first.style.gridRow).toBe("1 / span 8");
  expect(Number.parseInt(second.style.gridRow)).toBe(9);
  expect(Number.parseInt(third.style.gridRow)).toBe(18);
  toggle(first).click();
  expect(first.style.gridColumn).toBe("1");
  expect(first.style.gridRow).toBe("1 / span 19");
  expect(third.style.gridColumn).toBe("1 / -1");

  update(["three", "one", "two", "four"]);
  expect([...cards.records.values()]).toContain(third);
  expect(third.style.gridRow).toBe("1 / span 8");
  expect(toggle(third).getAttribute("aria-pressed")).toBe("true");
  chrome.field.getBoundingClientRect = () => new DOMRect(0, 0, 260, 900);
  update(["three", "one", "two", "four"]);
  expect(chrome.readerSemanticLayer.style.gridTemplateColumns).toBe("repeat(1, minmax(0, 1fr))");
  expect(Number.parseInt(first.style.gridRow)).toBe(9);
  toggle(third).click();
  expect(third.style.gridColumn).toBe("1");
});

test("ranking reorder, disappearance and revision replacement preserve the rich card's iframe and draft", () => {
  const { chrome, cards, update } = fixture();
  const rich = createContextualViewSurface({ owner: chrome.readerContextualLayer, title: "Query report",
    onClose: vi.fn(), onRevoke: vi.fn() });
  chrome.readerContextualLayer.hidden = false;
  Object.defineProperty(chrome.readerContextualLayer, "scrollHeight", { configurable: true, value: 510 });
  const iframe = document.createElement("iframe");
  rich.body.append(iframe);
  const documentAtMount = iframe.contentDocument!;
  const draft = documentAtMount.createElement("input");
  draft.value = "Unsubmitted filter";
  documentAtMount.body.append(draft);
  for (const [ids, revision] of [
    [["one", "two"], 1], [["two", "one"], 1], [["two"], 1], [[], 1], [["one", "two"], 2],
  ] as const) {
    update(ids, revision);
    expect(iframe.isConnected).toBe(true);
    expect(iframe.contentDocument).toBe(documentAtMount);
    expect(iframe.contentDocument!.querySelector("input")!.value).toBe("Unsubmitted filter");
    expect(rich.element.parentElement).toBe(chrome.readerContextualLayer);
    expect(chrome.readerSemanticLayer.firstElementChild).toBe(chrome.readerContextualLayer);
    expect(chrome.readerSemanticLayer.hidden).toBe(false);
    for (const card of cards.records.values()) expect(Number.parseInt(card.style.gridRow)).toBeGreaterThan(1);
  }
  const ranked = [...chrome.readerSemanticLayer.querySelectorAll<HTMLElement>(".spatial-reader-domain-record-card")];
  expect(ranked.map(card => card.dataset.spatialDomainRecordId)).toEqual(["one", "two"]);
  expect(chrome.readerContextualLayer.style.gridRow).toBe("1 / span 44");
  update([], 2, true);
  expect(chrome.readerSemanticLayer.hidden).toBe(false);
  expect(iframe.contentDocument).toBe(documentAtMount);
});

test("removing the last open card lets an empty ranked region disappear", () => {
  const { chrome, update } = fixture();
  chrome.readerContextualLayer.hidden = false;
  update([]);
  expect(chrome.readerSemanticLayer.hidden).toBe(false);
  chrome.readerContextualLayer.hidden = true;
  update([]);
  expect(chrome.readerSemanticLayer.hidden).toBe(true);
});

test("automatic creation respects the reader cosine cutoff, while full 3D keeps its existing semantics", () => {
  const { layout, update } = fixture();
  update(["one"]);
  const edge = { relevanceScores: [{ value: "0.63", metric: "cosine_similarity" as const,
    rankingSpaceId: "test.space", rankingSpaceDigest: `sha256:${"a".repeat(64)}`,
    scoreSemanticsId: "test.cosine", scoreSemanticsDigest: `sha256:${"b".repeat(64)}` }] };
  expect(layout.allowsContextualOffer(edge, false)).toBe(false);
  expect(layout.allowsContextualOffer(edge, true)).toBe(true);
  expect(layout.allowsContextualOffer({}, false)).toBe(true);
});

function projection(ids: readonly string[], revision: number): SpatialViewProjection {
  const records = ids.map(recordId => ({ recordTypeId: "example.query_report.v1", recordId, revision,
    versionBraneId: `${recordId}-${revision}`, label: recordId, summary: "Query report",
    updatedAt: "2026-09-28T00:00:00Z", sourceEventSequence: revision }));
  return {
    items: [], itemById: new Map(), satelliteById: new Map(), neighborhood: null,
    neighborhoodFreshness: "current", itemProjectionAvailable: true, neighborhoodProjectionAvailable: true,
    domainRecordTargetById: new Map(records.map(node => {
      const id = domainRecordTargetIdentity(node.recordTypeId, node.recordId, node.revision);
      return [id, { id, node, typeLabel: "Report", declaringPluginId: "example.plugin", sourceTitle: "Example" }];
    })),
    domainRecordFreshness: "current", domainRecordRelevanceState: "complete",
    domainRecordNeighborhood: {
      schemaId: "spatial.semantic_record_neighborhood.v2", state: "ready",
      focusSessionId: "conversation", focusTurnId: null, conversationWatermark: revision, domainRecordCorpusWatermark: `${revision}`,
      providerId: "ai.branespace.spatial.local_lexical.semantic_record_v2", providerPluginId: "ai.branespace.spatial.local_lexical",
      providerCapabilityName: "spatial.semantic_record_neighborhood.rank", candidateSnapshotTruncated: false, nextCursor: null,
      records, edges: records.map((node, index) => ({ sourceBraneId: "anchor", targetRecordTypeId: node.recordTypeId,
        targetRecordId: node.recordId, targetRevision: revision, kind: "semantic_similarity", score: 0.9 - index / 100,
        rank: index + 1 })),
    },
  };
}
