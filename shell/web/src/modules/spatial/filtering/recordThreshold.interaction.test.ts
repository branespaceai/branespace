import "../workspace/spatialSurfaceFixtures";
import { expect, test, vi } from "vitest";
import type { SpatialRelevanceScore } from "../../../contracts/relevance/spatial";
import { SpatialChrome } from "../presentation/chrome";
import { SpatialReaderLayout } from "../presentation/readerLayout";
import type { SpatialCards } from "../presentation/cards";
import type { SpatialViewProjection } from "../presentation/projection";
import { domRect, mockRect, setupSpatialSurfaceFixtures } from "../workspace/spatialSurfaceFixtures";

setupSpatialSurfaceFixtures();

test("record layout filters original cosine evidence rather than ordinal geometry and preserves partial contributions", () => {
  const cosine = (value: string): SpatialRelevanceScore => ({ value, metric: "cosine_similarity",
    rankingSpaceId: "test.space", rankingSpaceDigest: `sha256:${"a".repeat(64)}`,
    scoreSemanticsId: "test.cosine", scoreSemanticsDigest: `sha256:${"b".repeat(64)}` });
  const evidence = [[cosine("0.63")], [cosine("0.64")], [cosine("0.1"), null],
    [cosine("0.2"), cosine("0.8")], undefined];
  const root = document.createElement("div");
  const readerRoot = document.createElement("div");
  const composerRoot = document.createElement("form");
  document.body.append(root, readerRoot, composerRoot);
  const abort = new AbortController();
  let layout: SpatialReaderLayout;
  let projection: SpatialViewProjection;
  const relayout = () => layout?.layout(projection, false);
  const chrome = new SpatialChrome(root, abort.signal, () => {}, relayout, composerRoot);
  chrome.mount();
  mockRect(chrome.field, domRect(0, 0, 560, 720));
  mockRect(readerRoot, domRect(560, 0, 560, 720));
  const cards = evidence.map((_, index) => {
    const card = document.createElement("article");
    card.textContent = `Record ${index}`;
    chrome.readerSemanticLayer.append(card);
    return card;
  });
  const identity = (index: number) => `domain-record:contact:${index}:1`;
  const recordCards = new Map(cards.map((card, index) => [identity(index), card]));
  const cardOwner = { messages: new Map(), records: recordCards, setReaderClusterExpanded: vi.fn(), setReaderRelevance: vi.fn() };
  projection = {
    items: [], itemById: new Map(), satelliteById: new Map(), neighborhood: null,
    neighborhoodFreshness: "unavailable", itemProjectionAvailable: true, neighborhoodProjectionAvailable: true,
    domainRecordFreshness: "current", domainRecordRelevanceState: "ready",
    domainRecordTargetById: new Map(cards.map((_, index) => [identity(index), {}])),
    domainRecordNeighborhood: { edges: evidence.map((relevanceScores, index) => ({
      sourceBraneId: "focus", targetRecordTypeId: "contact", targetRecordId: String(index),
      targetRevision: 1, score: 1 / (index + 1), rank: index + 1, relevanceScores,
    })) },
  } as unknown as SpatialViewProjection;
  const load = vi.fn(async () => false);
  layout = new SpatialReaderLayout(chrome, cardOwner as unknown as SpatialCards,
    { readerRoot, composerRoot }, { hasMessageContinuation: () => false,
      hasDomainRecordContinuation: () => false, loadMessages: load,
      loadMoreDomainRecordNeighborhood: load }, relayout, abort.signal);
  try {
    chrome.updateStatus(projection, "reader-only", false, false, undefined,
      { conversations: false, records: false }, "conversation");
    relayout();
    expect(cards.map(card => !card.hidden)).toEqual([false, true, true, true, true]);
    expect(chrome.readerSemanticCount.getAttribute("aria-label")).toContain("4 matching related objects (5 loaded)");
    expect(chrome.readerSemanticUnscored.textContent).toContain("2 items; kept visible");
    const thumb = chrome.readerSemanticFilter.querySelector<HTMLElement>(".br-slider__thumb")!;
    thumb.focus();
    thumb.dispatchEvent(new KeyboardEvent("keydown", { key: "End", bubbles: true }));
    expect(cards.map(card => !card.hidden)).toEqual([false, false, true, false, true]);
    expect(document.activeElement).toBe(thumb);
    expect(load).not.toHaveBeenCalled();
  } finally {
    layout.dispose(); abort.abort(); chrome.dispose();
  }
});
