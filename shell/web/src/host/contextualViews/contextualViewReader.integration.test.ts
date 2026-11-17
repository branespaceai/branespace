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
  const selectDomainRecord = vi.fn(async () => {});
  const cards = new SpatialCards(chrome, media, abort.signal, {
    onLayoutChanged: requestLayout,
    isFullSpatial: () => false, isAccelerated: () => false,
    createFeedbackControls: () => document.createElement("div"), previewSatellite: vi.fn(),
    selectSatellite: vi.fn(async () => {}), openSatellite: vi.fn(async () => {}),
    openPrimary: vi.fn(async () => {}), clearSelection: vi.fn(), previewArtifact: vi.fn(async () => false),
    selectDomainRecord, supportsInteractiveRecord: () => true,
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
  const update = (ids: readonly string[], revision = 1, full = false,
    adjust: (value: SpatialViewProjection) => SpatialViewProjection = value => value) => {
    const value = adjust(projection(ids, revision));
    currentProjection = value;
    fullSpatial = full;
    cards.sync(value);
    chrome.updateStatus(value, "reader-only", full, false, undefined,
      { conversations: false, records: false }, "conversation");
    layout.layout(value, full);
  };
  cleanups.push(() => { layout.dispose(); cards.dispose(); media.dispose(); chrome.dispose(); abort.abort(); });
  return { chrome, cards, layout, update, selectDomainRecord, requestLayout };
}

test("record cards reserve both masonry columns, remeasure at full width and collapse independently", async () => {
  const { chrome, cards, update, selectDomainRecord } = fixture();
  const ids = ["one", "two", "three", "four"];
  update(ids);
  const [first, second, third, fourth] = [...cards.records.values()] as [HTMLElement, HTMLElement, HTMLElement, HTMLElement];
  const sizeTrigger = (card: HTMLElement) => card.querySelector<HTMLButtonElement>(".particle-size__trigger")!;
  const resize = async (card: HTMLElement, label: string) => {
    const trigger = sizeTrigger(card);
    trigger.focus();
    trigger.dispatchEvent(new KeyboardEvent("keydown", { key: "ArrowDown", bubbles: true, cancelable: true }));
    const item = await vi.waitFor(() => {
      const match = [...document.querySelectorAll<HTMLElement>('[role="menuitemradio"]')]
        .find(candidate => candidate.textContent === label);
      expect(match).toBeDefined();
      return match!;
    });
    item.dispatchEvent(new KeyboardEvent("keydown", { key: "Enter", bubbles: true, cancelable: true }));
    await vi.waitFor(() => expect(document.querySelector('[role="menu"]')).toBeNull());
  };
  Object.defineProperty(first, "scrollHeight", { get: () => first.style.gridColumn === "1 / -1" ? 80 : 220 });
  Object.defineProperty(second, "scrollHeight", { value: 100 });
  update(ids);
  const firstEnd = Number.parseInt(first.style.gridRow) + 19;
  await resize(third, "Wide");
  expect(third.style.gridColumn).toBe("1 / -1");
  expect(Number.parseInt(third.style.gridRow)).toBe(firstEnd);
  expect(Number.parseInt(fourth.style.gridRow)).toBeGreaterThan(Number.parseInt(third.style.gridRow));
  expect(Number.parseInt(chrome.readerSemanticFooter.style.gridRow)).toBeGreaterThan(Number.parseInt(fourth.style.gridRow));
  await vi.waitFor(() => expect(document.activeElement).toBe(sizeTrigger(third)));

  await resize(first, "Wide");
  expect(first.style.gridColumn).toBe("1 / -1");
  expect(first.style.gridRow).toBe("1 / span 8");
  expect(Number.parseInt(second.style.gridRow)).toBe(9);
  expect(Number.parseInt(third.style.gridRow)).toBe(18);
  await resize(first, "Regular");
  expect(first.style.gridColumn).toBe("1");
  expect(first.style.gridRow).toBe("1 / span 19");
  expect(third.style.gridColumn).toBe("1 / -1");
  // Large spans both columns like Wide; returning to Regular restores the layout.
  await resize(second, "Large");
  expect(second.style.gridColumn).toBe("1 / -1");
  await resize(second, "Regular");
  expect(second.style.gridColumn).not.toBe("1 / -1");

  update(["three", "one", "two", "four"]);
  expect([...cards.records.values()]).toContain(third);
  expect(third.style.gridRow).toBe("1 / span 8");
  expect(third.dataset.particleSize).toBe("wide");
  chrome.field.getBoundingClientRect = () => new DOMRect(0, 0, 260, 900);
  update(["three", "one", "two", "four"]);
  expect(chrome.readerSemanticLayer.style.gridTemplateColumns).toBe("repeat(1, minmax(0, 1fr))");
  expect(Number.parseInt(first.style.gridRow)).toBe(9);
  await resize(third, "Regular");
  expect(third.style.gridColumn).toBe("1");
  // A pointer click on the size button opens its menu, never the record itself.
  sizeTrigger(fourth).dispatchEvent(new MouseEvent("click", { bubbles: true, cancelable: true }));
  await Promise.resolve();
  expect(selectDomainRecord).not.toHaveBeenCalled();
});

test("the rail's density switch sits beside Enter spatial and compacts the grid's regular cards", async () => {
  const { chrome, cards, update, requestLayout } = fixture();
  update(["one", "two"]);
  const density = chrome.toolbar.querySelector<HTMLButtonElement>(".spatial-reader-density")!;
  expect(density.previousElementSibling).toBe(chrome.mode);
  // Without moveBefore a reorder re-inserts cards, so they never fade in.
  expect(chrome.readerSemanticLayer.dataset.cardEntrance).toBe("false");
  expect(density.hidden).toBe(false);
  expect(density.getAttribute("aria-label")).toBe("Compact cards");
  requestLayout.mockClear();
  density.click();
  expect(density.getAttribute("aria-pressed")).toBe("true");
  expect(chrome.root.dataset.readerDensity).toBe("compact");
  expect(requestLayout).toHaveBeenCalledOnce();
  // A card without a chosen size says Compact in its size menu.
  const trigger = [...cards.records.values()][0]!.querySelector<HTMLButtonElement>(".particle-size__trigger")!;
  trigger.focus();
  trigger.dispatchEvent(new KeyboardEvent("keydown", { key: "ArrowDown", bubbles: true, cancelable: true }));
  const checked = await vi.waitFor(() => {
    const items = [...document.querySelectorAll<HTMLElement>('[role="menuitemradio"]')];
    expect(items).toHaveLength(5);
    return items.filter(item => item.getAttribute("aria-checked") === "true").map(item => item.textContent);
  });
  expect(checked).toEqual(["Compact"]);
  document.activeElement!.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", bubbles: true, cancelable: true }));
  await vi.waitFor(() => expect(document.querySelector('[role="menu"]')).toBeNull());
  density.click();
  expect(density.getAttribute("aria-pressed")).toBe("false");
  expect(chrome.root.dataset.readerDensity).toBe("regular");
  // Outside the dedicated grid the switch leaves the rail.
  update(["one", "two"], 1, true);
  expect(density.hidden).toBe(true);
});

test("record cards keep their age and relevance off the card face, in a note their menu reads as it opens", async () => {
  // The fixture's record was updated at 2026-09-28T00:00:00Z; this clock starts five minutes later.
  vi.useFakeTimers({ toFake: ["Date"], now: Date.parse("2026-09-28T00:05:00Z") });
  try {
    const { cards, update } = fixture();
    update(["one"]);
    const [card] = [...cards.records.values()] as [HTMLElement];
    expect(card.querySelector(".spatial-reader-semantic-card__header .particle-resize-grip")).not.toBeNull();
    expect(card.querySelector(".spatial-reader-semantic-card__source")).toBeNull();
    const note = async () => {
      const trigger = card.querySelector<HTMLButtonElement>(".particle-menu__trigger")!;
      trigger.focus();
      trigger.dispatchEvent(new KeyboardEvent("keydown", { key: "ArrowDown", bubbles: true, cancelable: true }));
      const text = await vi.waitFor(() => {
        const menu = document.querySelector<HTMLElement>('[role="menu"]');
        expect(menu).not.toBeNull();
        return menu!.querySelector(".particle-menu__note")?.textContent;
      });
      document.activeElement!.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", bubbles: true, cancelable: true }));
      await vi.waitFor(() => expect(document.querySelector('[role="menu"]')).toBeNull());
      return text;
    };
    // The edge has a lexical score but no cosine evidence, so the note states no relevance.
    expect(await note()).toBe("Updated 5 minutes ago");
    // A cosine score reads rounded down, so a card stays visible at the cutoff its score reads,
    // and the age is worked out as the menu opens, so it is never stale.
    cards.setReaderRelevance(card, "0.6499");
    expect(card.textContent).not.toMatch(/ago|Relevance|0\.64/u);
    vi.setSystemTime(Date.parse("2026-09-28T02:00:00Z"));
    expect(await note()).toBe("Updated 2 hours ago · Relevance 0.64");
  } finally {
    vi.useRealTimers();
  }
});

test("a record card's grip resizes it live through the real grid, keeps it in view and restores it", async () => {
  const { chrome, cards, update, requestLayout } = fixture();
  update(["one", "two", "three"]);
  const card = [...cards.records.values()][1]!;
  const grip = card.querySelector<HTMLElement>(".particle-resize-grip")!;
  const scroll = vi.fn();
  card.scrollIntoView = scroll;
  const pointer = (type: string, x: number, y: number) => {
    const event = new MouseEvent(type, { bubbles: true, cancelable: true, clientX: x, clientY: y,
      button: 0, buttons: type === "pointerup" ? 0 : 1 });
    Object.defineProperty(event, "pointerId", { value: 1 });
    return event;
  };
  requestLayout.mockClear();
  grip.dispatchEvent(pointer("pointerdown", 100, 100));
  // jsdom gives the card no width, so a third of it is the 48-pixel minimum.
  window.dispatchEvent(pointer("pointermove", 160, 100));
  expect(card.style.gridColumn).toBe("1 / -1");
  expect(requestLayout).toHaveBeenCalled();
  expect(scroll).toHaveBeenCalledWith({ block: "nearest" });
  window.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape" }));
  expect(card.style.gridColumn).not.toBe("1 / -1");
  expect(card.dataset.particleSize).toBeUndefined();
  window.dispatchEvent(pointer("pointerup", 160, 100));
  expect(scroll).toHaveBeenCalledOnce();
  // The click that follows a release belongs to the gesture; the next one is the person's own.
  await new Promise(resolve => setTimeout(resolve, 0));
  // Under the Compact cards switch a card without a chosen size starts its drag at Compact.
  chrome.toolbar.querySelector<HTMLButtonElement>(".spatial-reader-density")!.click();
  grip.dispatchEvent(pointer("pointerdown", 100, 100));
  expect(grip.textContent).toBe("Compact");
  window.dispatchEvent(pointer("pointermove", 100, 156));
  expect([grip.textContent, card.dataset.particleSize]).toEqual(["Regular", "regular"]);
  window.dispatchEvent(pointer("pointerup", 100, 156));
});

test("a card reached by several relations states the strongest cosine score among them", async () => {
  const { cards, update } = fixture();
  const cosine = (value: string) => ({ value, metric: "cosine_similarity" as const, rankingSpaceId: "test.space",
    rankingSpaceDigest: `sha256:${"a".repeat(64)}`, scoreSemanticsId: "test.cosine",
    scoreSemanticsDigest: `sha256:${"b".repeat(64)}` });
  // The best-ranked relation scores 0.7; a second relation to the same record scores 0.9.
  update(["one"], 1, false, value => {
    const neighborhood = value.domainRecordNeighborhood!;
    const [edge] = neighborhood.edges;
    return { ...value, domainRecordNeighborhood: { ...neighborhood, edges: [
      { ...edge!, rank: 1, relevanceScores: [cosine("0.7")] },
      { ...edge!, sourceBraneId: "anchor-2", rank: 2, relevanceScores: [cosine("0.9")] },
    ] } };
  });
  const [card] = [...cards.records.values()] as [HTMLElement];
  const trigger = card.querySelector<HTMLButtonElement>(".particle-menu__trigger")!;
  trigger.focus();
  trigger.dispatchEvent(new KeyboardEvent("keydown", { key: "ArrowDown", bubbles: true, cancelable: true }));
  const note = await vi.waitFor(() => {
    const text = document.querySelector('[role="menu"] .particle-menu__note')?.textContent;
    expect(text).toBeDefined();
    return text!;
  });
  expect(note).toMatch(/ · Relevance 0\.90$/u);
  document.activeElement!.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", bubbles: true, cancelable: true }));
  await vi.waitFor(() => expect(document.querySelector('[role="menu"]')).toBeNull());
});

test("reorders cards with moveBefore where the browser has it, and only then lets them fade in", () => {
  const moved: Node[] = [];
  Object.defineProperty(HTMLElement.prototype, "moveBefore", { configurable: true,
    value(this: HTMLElement, node: Node, child: Node | null) { moved.push(node); this.insertBefore(node, child); } });
  try {
    const { chrome, cards, update } = fixture();
    expect(chrome.readerSemanticLayer.dataset.cardEntrance).toBe("true");
    update(["one", "two", "three", "four"]);
    const [first, , third] = [...cards.records.values()] as [HTMLElement, HTMLElement, HTMLElement];
    moved.length = 0;
    update(["three", "one", "two", "four"]);
    expect(moved).toContain(third);
    const order = [...chrome.readerSemanticLayer.children];
    expect(order.indexOf(third)).toBeLessThan(order.indexOf(first));
  } finally {
    delete (HTMLElement.prototype as { moveBefore?: unknown }).moveBefore;
  }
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
    // One spare row under the app card leaves room for the toolbar on the edge of the card below.
    if (ids.length > 0)
      expect(Math.min(...[...cards.records.values()].filter(card => !card.hidden)
        .map(card => Number.parseInt(card.style.gridRow)))).toBe(Number.parseInt(chrome.readerContextualLayer.style.gridRow.split("span ")[1]!) + 2);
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
