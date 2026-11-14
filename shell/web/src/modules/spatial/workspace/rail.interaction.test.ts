import "./spatialSurfaceFixtures";
import { describe, expect, test, vi } from "vitest";
import { SpatialChrome } from "../presentation/chrome";
import type { SpatialViewProjection } from "../presentation/projection";
import { disposables, domRect, flushMicrotasks, installResizeObserver, mockRect,
  mountNeighborhoodSurface, setupSpatialSurfaceFixtures, validNeighborhood } from "./spatialSurfaceFixtures";

const projection = (ready = false): SpatialViewProjection => ({
  items: [], itemById: new Map(), satelliteById: new Map(ready ? [["related", validNeighborhood().nodes[1]!]] : []),
  neighborhood: ready ? validNeighborhood() : null, neighborhoodFreshness: "current",
  itemProjectionAvailable: true, neighborhoodProjectionAvailable: true,
  domainRecordTargetById: new Map(), domainRecordNeighborhood: null,
  domainRecordFreshness: "current", domainRecordRelevanceState: "complete",
});

function chromeFixture() {
  const container = document.createElement("div"), abort = new AbortController(), layout = vi.fn();
  const composer = document.createElement("form");
  document.body.append(container, composer);
  const chrome = new SpatialChrome(container, abort.signal, vi.fn(), layout, composer);
  chrome.mount();
  disposables.push({ dispose() { chrome.dispose(); abort.abort(); container.remove(); composer.remove(); } });
  const update = (value = projection(), empty = false, fullSpatial = false) =>
    chrome.updateStatus(value, "reader-only", fullSpatial, empty, undefined,
      { conversations: true, records: true }, "conversation");
  return { chrome, composer, layout, update };
}

describe("persistent particles rail", () => {
  setupSpatialSurfaceFixtures();

  test("keeps empty and calculating states reachable without opening an empty particle field", () => {
    const { chrome, update } = chromeFixture();
    update(projection(), true);
    expect(chrome.root.hidden).toBe(false);
    expect(chrome.toolbar.hidden).toBe(false);
    expect(chrome.field.hidden).toBe(true);
    expect(chrome.readerToggle.getAttribute("aria-disabled")).toBe("true");
    chrome.readerToggle.click();
    expect(chrome.root.dataset.particlesCollapsed).toBe("false");
    update({ ...projection(), neighborhoodFreshness: "refreshing" });
    expect(chrome.relevanceLoading.hidden).toBe(false);
    expect(chrome.relevanceLoading.dataset.uiTooltip).toBe("Calculating relevance…");
    expect(chrome.relevanceLoading.hasAttribute("aria-valuenow")).toBe(false);
    expect(chrome.field.hidden).toBe(true);
    update(projection(true));
    expect(chrome.relevanceLoading.hidden).toBe(true);
    expect(chrome.field.hidden).toBe(false);
    expect(chrome.readerToggle.getAttribute("aria-expanded")).toBe("true");
  });

  test("retains the view's explicit collapse through refreshes and spatial entry, without discarding mini-app state", () => {
    const { chrome, update } = chromeFixture(), other = chromeFixture();
    update(projection(true)); other.update(projection(true));
    const app = document.createElement("input"); app.value = "unsaved view filter";
    chrome.readerContextualLayer.hidden = false;
    chrome.readerSemanticLayer.hidden = false;
    chrome.readerContextualLayer.append(app); app.focus();
    chrome.readerToggle.click();
    expect(document.activeElement).toBe(chrome.readerToggle);
    expect(chrome.field.hidden).toBe(true);
    expect(chrome.root.dataset.readerReady).toBe("false");
    expect(other.chrome.field.hidden).toBe(false);
    for (const freshness of ["refreshing", "degraded", "current"] as const) {
      update({ ...projection(true), neighborhoodFreshness: freshness });
      expect(chrome.field.hidden).toBe(true);
    }
    update(projection(true), false, true);
    expect(chrome.field.hidden).toBe(false);
    expect(chrome.readerToggle.hidden).toBe(true);
    update(projection(true));
    expect(chrome.field.hidden).toBe(true);
    chrome.readerToggle.click();
    expect(chrome.field.hidden).toBe(false);
    expect(chrome.readerContextualLayer.firstChild).toBe(app);
    expect(app.value).toBe("unsaved view filter");
  });

  test("tracks either relevance lane, clears on failure, and returns focus when the indicator disappears", () => {
    const { chrome, update } = chromeFixture();
    update({ ...projection(), domainRecordFreshness: "refreshing" });
    expect(chrome.relevanceLoading.hidden).toBe(false);
    chrome.relevanceLoading.focus();
    update({ ...projection(), domainRecordFreshness: "unavailable" });
    expect(chrome.relevanceLoading.hidden).toBe(true);
    expect(document.activeElement).toBe(chrome.readerToggle);
    update({ ...projection(), neighborhoodFreshness: "refreshing", domainRecordFreshness: "refreshing" }, true);
    expect(chrome.relevanceLoading.hidden).toBe(true);
  });

  test("keeps routine source updates out of the composer while failure details stay reachable", async () => {
    vi.useFakeTimers();
    const { chrome, composer, update } = chromeFixture();
    const pending: SpatialViewProjection = {
      ...projection(true), domainRecordRelevanceState: "partial",
      domainRecordNeighborhood: {
        schemaId: "spatial.relevance_record_neighborhood.v1", state: "ready", federationState: "partial",
        focusSessionId: "conversation", focusTurnId: null, projectionIdentity: "projection",
        providerId: "relevance.federation.ordinal_rrf_k60.v1", providerPluginId: "ai.branespace.core.relevance",
        providerCapabilityName: "relevance.query", candidateSnapshotTruncated: false, nextCursor: null,
        records: [], edges: [], sourceDiagnostics: [{ sourcePluginId: "example.crm", state: "failed", failureCode: "relevance.query_busy" }],
      },
    };
    update(pending);
    expect(chrome.relevanceLoading.dataset.uiTooltip).toBe("Waiting for related sources…");
    chrome.root.dataset.readerLayout = "ambient";
    chrome.placeRelatedStatus();
    expect(chrome.alternative.parentElement).toBe(chrome.root);
    chrome.root.dataset.readerLayout = "grid";
    chrome.placeRelatedStatus();
    expect(chrome.alternative.parentElement).toBe(chrome.root);
    chrome.readerToggle.click();
    expect(chrome.alternative.parentElement).toBe(chrome.root);
    expect(chrome.status.hidden).toBe(true);
    expect(chrome.status.nextElementSibling).toBe(composer);
    for (const freshness of ["refreshing", "current"] as const) {
      update({ ...pending, domainRecordFreshness: freshness });
      expect(chrome.alternative.parentElement).toBe(chrome.root);
      expect(chrome.status.hidden).toBe(true);
    }
    update({ ...projection(true), domainRecordRelevanceState: "unavailable" });
    await vi.advanceTimersByTimeAsync(5_000);
    expect(chrome.relevanceLoading.hidden).toBe(true);
    expect(chrome.alternative.parentElement).toBe(chrome.root);
    const details = chrome.toolbar.querySelector<HTMLButtonElement>(".related-read-status-button")!;
    expect(details.hidden).toBe(false);
    expect(chrome.relatedStatusAnchor.previousElementSibling).toBe(chrome.readerSemanticFilter);
    expect(chrome.status.querySelector(".related-read-status-button")).toBeNull();
    expect(chrome.status.hidden).toBe(true);
    expect(chrome.status.parentElement).toBe(composer.parentElement);
    details.click();
    expect(document.body.querySelector(".related-read-status-details")?.textContent).toContain("Related records could not be checked");
    update(projection(true), false, true);
    expect(chrome.relatedStatusAnchor.parentElement).toBe(chrome.root);
    update(projection(true));
    expect(chrome.relatedStatusAnchor.parentElement).toBe(chrome.toolbar);
    expect(chrome.relatedStatusAnchor.previousElementSibling).toBe(chrome.readerSemanticFilter);
    update(pending);
    chrome.dispose();
    expect(chrome.alternative.isConnected).toBe(false);
  });

  test("keeps the slider and original card mounted while the reader grid is collapsed", async () => {
    vi.stubGlobal("WebGLRenderingContext", undefined); vi.stubGlobal("navigator", {});
    installResizeObserver(); let frame = 0;
    vi.spyOn(window, "requestAnimationFrame").mockImplementation(callback => {
      queueMicrotask(() => callback(performance.now())); return ++frame;
    });
    vi.spyOn(window, "cancelAnimationFrame").mockImplementation(() => {});
    const { container, readerRoot, setFreshness, navigateToTarget } = await mountNeighborhoodSurface(validNeighborhood());
    const root = container.querySelector<HTMLElement>(".spatial-enhancement")!;
    const field = container.querySelector<HTMLElement>(".spatial-field")!;
    const toggle = container.querySelector<HTMLButtonElement>(".spatial-reader-toggle")!;
    mockRect(root, domRect(0, 0, 560, 720)); mockRect(field, domRect(52, 0, 508, 720));
    mockRect(readerRoot, domRect(560, 0, 560, 720));
    window.dispatchEvent(new Event("resize")); await flushMicrotasks();
    const thumb = container.querySelector<HTMLElement>('[role="slider"]')!;
    const card = container.querySelector<HTMLElement>(".spatial-reader-semantic-card")!;
    thumb.focus();
    thumb.dispatchEvent(new KeyboardEvent("keydown", { key: "Home", bubbles: true, cancelable: true }));
    await flushMicrotasks();
    expect(thumb.getAttribute("aria-valuenow")).toBe("-1");
    toggle.click();
    mockRect(root, domRect(0, 0, 52, 720)); mockRect(field, domRect(0, 0, 0, 0));
    mockRect(readerRoot, domRect(52, 0, 1068, 720));
    window.dispatchEvent(new Event("resize")); await flushMicrotasks();
    expect(root.dataset.readerLayout).toBe("grid");
    expect(thumb.closest<HTMLElement>(".spatial-reader-semantic-filter")!.hidden).toBe(false);
    setFreshness("refreshing"); setFreshness("current");
    expect(field.hidden).toBe(true);
    toggle.click();
    mockRect(root, domRect(0, 0, 560, 720)); mockRect(field, domRect(52, 0, 508, 720));
    mockRect(readerRoot, domRect(560, 0, 560, 720));
    window.dispatchEvent(new Event("resize")); await flushMicrotasks();
    expect(field.hidden).toBe(false);
    expect(container.querySelector(".spatial-reader-semantic-card")).toBe(card);
    expect(container.querySelector('[role="slider"]')).toBe(thumb);
    expect(thumb.getAttribute("aria-valuenow")).toBe("-1");
    expect(navigateToTarget).not.toHaveBeenCalled();
  });
});
