import { afterEach, describe, expect, test, vi } from "vitest";
import type { SpatialRelevanceSourceDiagnostic } from "../../../contracts/relevance/spatial";
import type { SpatialViewProjection } from "./projection";
import { semanticSourceNotice } from "./sourceNotice";
import { SpatialChrome } from "./chrome";
import { SpatialCards } from "./cards";
import { SpatialPresentationMedia } from "../media/presentationMedia";

describe("semantic source notices", () => {
  const name = (id: string) => ({ "example.crm": "Customer records", "example.erp": "Inventory" })[id];

  test("distinguishes missing query authority from incomplete indexing", () => {
    const result = semanticSourceNotice(projection([
      { sourcePluginId: "example.crm", state: "failed", failureCode: "relevance.scoped_grant_unavailable" },
      { sourcePluginId: "example.erp", state: "incomplete", providerState: "ready", coverage: "lagging", freshness: "stale" },
    ]), name);
    expect(result).toMatchObject({
      message: "Permission to search Customer records could not be confirmed.",
      indexingMessage: "Some related items from Inventory may be missing.",
      permissions: true, indexing: true,
    });
    expect(result.message).not.toContain("example.");
  });

  test("does not assume arbitrary provider failures need a grant", () => {
    const result = semanticSourceNotice(projection([
      { sourcePluginId: "example.crm", state: "failed", failureCode: "provider.secret_permission_failed" },
    ]), name);
    expect(result).toMatchObject({ message: "Related items from Customer records could not be checked.", permissions: false, indexing: false, failure: true });
    expect(result.message).not.toContain("secret_permission_failed");
  });

  test("keeps disabled participation distinct from permission and failure", () => {
    expect(semanticSourceNotice(projection([
      { sourcePluginId: "example.erp", state: "not_participating" },
    ]), name)).toMatchObject({ message: "Inventory is not included in related items.", permissions: false, indexing: false });
  });

  test.each(["refreshing", "degraded"] as const)("does not reuse an old source diagnosis while %s", freshness => {
    const value = projection([{ sourcePluginId: "example.crm", state: "failed", failureCode: "relevance.scoped_grant_unavailable" }]);
    expect(semanticSourceNotice({ ...value, domainRecordFreshness: freshness }, name).message).toBe("");
    expect(semanticSourceNotice({ ...value, domainRecordRelevanceState: "complete" }, name).message).toBe("");
  });

  test("clears recovered source notices and uses source counts when a name is unavailable", () => {
    expect(semanticSourceNotice(projection([], "complete"), name)).toMatchObject({ message: "", permissions: false, indexing: false });
    const value = projection([{ sourcePluginId: "example.private_identifier", state: "failed", failureCode: "relevance.indexing_pending" }]);
    const result = semanticSourceNotice(value, id => id);
    expect(result.message).toBe("");
    expect(result.pending).toContain("Related items from 1 source have not been checked yet.");
    expect(result.pending).not.toContain("private_identifier");
  });

  test("does not hide partial coverage when canonical verification has no per-source detail", () => {
    expect(semanticSourceNotice(projection([]), name)).toMatchObject({
      message: "Some related records could not be checked.", permissions: false, indexing: false, failure: true,
    });
  });

  test.each(["relevance.query_busy", "relevance.indexing_pending", "relevance.source_refresh_pending"])(
    "keeps proved pending source %s out of errors and indexing repair",
    failureCode => {
      const result = semanticSourceNotice(projection([
        { sourcePluginId: "example.crm", state: "failed", failureCode },
        { sourcePluginId: "example.erp", state: "failed", failureCode },
      ]), name);
      expect(result.message).toBe("");
      expect(result.indexing).toBe(false);
      expect(result.permissions).toBe(false);
      expect(result.pending).toContain("Customer records and Inventory have not been checked yet");
      expect(result.failure).toBe(false);
    },
  );
});

describe("generic semantic status stability", () => {
  const cleanups: Array<() => void> = [];
  afterEach(() => {
    for (const cleanup of cleanups.splice(0)) cleanup();
    vi.useRealTimers();
    document.body.replaceChildren();
  });

  function fixture() {
    vi.useFakeTimers();
    const abort = new AbortController();
    const container = document.createElement("section");
    document.body.append(container);
    const retry = vi.fn();
    const chrome = new SpatialChrome(container, abort.signal, retry, vi.fn(), undefined, undefined,
      id => ({ "example.crm": "Customer records", "example.erp": "Inventory" })[id]);
    chrome.mount();
    const media = new SpatialPresentationMedia(async () => { throw new Error("Unexpected media read"); }, vi.fn());
    const cards = new SpatialCards(chrome, media, abort.signal, {
      onLayoutChanged: vi.fn(),
      isFullSpatial: () => false, isAccelerated: () => false,
      createFeedbackControls: () => document.createElement("div"), previewSatellite: vi.fn(),
      selectSatellite: vi.fn(async () => {}), openSatellite: vi.fn(async () => {}),
      openPrimary: vi.fn(async () => {}), clearSelection: vi.fn(), previewArtifact: vi.fn(async () => false),
      selectDomainRecord: vi.fn(async () => {}), supportsInteractiveRecord: () => false,
      openInteractiveRecord: vi.fn(async () => {}), preview: vi.fn(), clearPreview: vi.fn(),
      toggleSelection: vi.fn(), syncRendererInteraction: vi.fn(),
    });
    cleanups.push(() => { cards.dispose(); media.dispose(); chrome.dispose(); abort.abort(); });
    const update = (value: SpatialViewProjection, problem?: "unavailable" | "permission_needed" | "source_unavailable" | "indexing_needs_attention", session = "conversation", canRetry: boolean | { conversations: boolean; records: boolean } = true) => {
      cards.sync(value);
      chrome.updateStatus(value, "reader-only", false, false, problem, typeof canRetry === "boolean" ? { conversations: canRetry, records: canRetry } : canRetry, session);
    };
    const details = () => {
      container.querySelector<HTMLButtonElement>(".related-read-status-button")!.click();
      return document.querySelector<HTMLElement>(".related-read-status-details")!;
    };
    return { chrome, retry, update, details };
  }

  test("keeps pending coverage compact with read-only details and an explicit refresh", () => {
    const { chrome, retry, update } = fixture();
    const pending = projection([
      { sourcePluginId: "example.crm", state: "failed", failureCode: "relevance.source_refresh_pending" },
    ]);
    update(pending);
    chrome.setReaderCount("1 shown · 8 loaded", "Showing 1 of 1 matching related objects (8 loaded)");
    expect(chrome.readerSemanticFooter.textContent).toBe("1 shown · 8 loadedIncomplete");
    expect(document.querySelector(".spatial-reader-result-details")).toBeNull();
    expect(chrome.readerSourceRefresh.textContent).toBe("");
    expect(chrome.readerSourceRefresh.getAttribute("aria-label")).toBe("Refresh related items");
    expect(chrome.readerSourceRefresh.getAttribute("data-ui-tooltip")).toBe("Refresh related items");
    chrome.readerSemanticDetails.click();
    const details = document.querySelector(".spatial-reader-result-details")!;
    expect(details.textContent).toContain("Showing 1 of 1 matching related objects (8 loaded)");
    expect(details.textContent).toContain("Customer records have not been checked yet");
    expect(retry).not.toHaveBeenCalled();
    expect(chrome.readerSemanticDetails.getAttribute("aria-expanded")).toBe("true");
    document.querySelector<HTMLButtonElement>('[aria-label="Close related result details"]')!.click();
    chrome.readerSourceRefresh.click();
    expect(retry).toHaveBeenCalledExactlyOnceWith("records");
    update({ ...pending, domainRecordFreshness: "refreshing" });
    expect(chrome.readerSourceRefresh.disabled).toBe(true);
    chrome.readerSourceRefresh.click();
    expect(retry).toHaveBeenCalledOnce();
    update(projection([], "complete"));
    expect(chrome.readerSourceRefresh.hidden).toBe(true);
    expect(chrome.readerSourceCoverage.hidden).toBe(true);
    expect(chrome.readerSemanticDetails.getAttribute("aria-label")).toBe("Related result details");
  });

  test("closes result details and returns focus to the rail when particles are hidden", async () => {
    const { chrome, update } = fixture();
    update({ ...projection([], "complete"), satelliteById: new Map([["related", {
      braneId: "related", sessionId: "other", turnId: "turn", role: "user",
      title: "Related message", summary: "Related message", createdAt: "2026-09-28T00:00:00Z",
      sourceEventSequence: 1, isFocus: false,
    }]]) });
    chrome.readerSemanticFooter.hidden = chrome.readerSemanticLayer.hidden = false;
    chrome.readerSemanticDetails.focus();
    chrome.readerSemanticDetails.click();
    expect(chrome.readerSemanticDetails.getAttribute("aria-expanded")).toBe("true");
    chrome.readerToggle.click();
    await vi.advanceTimersByTimeAsync(0);
    expect(chrome.readerSemanticDetails.getAttribute("aria-expanded")).toBe("false");
    expect(document.activeElement).toBe(chrome.readerToggle);
  });

  test("quietly absorbs a recovered generic failure without changing freshness or requesting another read", async () => {
    const { chrome, retry, update } = fixture();
    const failed = projection([], "unavailable");
    update(failed);
    expect(chrome.status.hidden).toBe(true);
    await vi.advanceTimersByTimeAsync(4_999);
    expect(chrome.status.hidden).toBe(true);
    update(projection([], "complete"));
    await vi.advanceTimersByTimeAsync(20_000);
    expect(chrome.status.hidden).toBe(true);
    expect(failed.domainRecordRelevanceState).toBe("unavailable");
    expect(retry).not.toHaveBeenCalled();
  });

  test("tracks conversation and record failures independently without resetting on repeated renders", async () => {
    const { chrome, retry, update, details } = fixture();
    update(projection([], "complete"), "unavailable");
    await vi.advanceTimersByTimeAsync(3_000);
    update(projection([], "unavailable"), "unavailable");
    await vi.advanceTimersByTimeAsync(1_999);
    update(projection([], "unavailable"), "unavailable");
    expect(chrome.status.hidden).toBe(true);
    await vi.advanceTimersByTimeAsync(1);
    expect(details().textContent).toContain("Related conversations could not be checked.");
    expect(details().textContent).not.toContain("Related records");
    await vi.advanceTimersByTimeAsync(3_000);
    expect(details().textContent).toContain("Related records could not be checked.");
    update({ ...projection([], "unavailable"), domainRecordFreshness: "refreshing" }, "unavailable");
    expect(chrome.status.hidden).toBe(true);
    expect(details().textContent).toContain("Checking…");
    expect(retry).not.toHaveBeenCalled();
  });

  test("does not announce a retained failure during active recovery or let another lane's refresh mask a settled failure", async () => {
    const { chrome, update, details } = fixture();
    const failed = projection([], "unavailable");
    update(failed);
    await vi.advanceTimersByTimeAsync(4_000);
    update({ ...failed, domainRecordFreshness: "refreshing" });
    await vi.advanceTimersByTimeAsync(20_000);
    expect(chrome.status.hidden).toBe(true);
    update({ ...failed, neighborhoodFreshness: "refreshing" });
    await vi.advanceTimersByTimeAsync(4_999);
    expect(chrome.status.hidden).toBe(true);
    await vi.advanceTimersByTimeAsync(1);
    expect(details().textContent).toContain("Related records could not be checked");
  });

  test.each(["permission_needed", "source_unavailable"] as const)("keeps definite %s immediately actionable while a generic failure is settling", problem => {
    const { chrome, update } = fixture();
    update(projection([], "unavailable"), problem);
    expect(chrome.status.hidden).toBe(false);
    expect(chrome.status.querySelector("button")).not.toBeNull();
    expect(chrome.status.textContent).not.toContain("Related records could not be checked");
  });

  test("keeps indexing recovery in semantic details without a composer warning", () => {
    const { chrome, update, details, retry } = fixture();
    update(projection([], "unavailable"), "indexing_needs_attention");
    expect(chrome.status.hidden).toBe(true);
    expect(chrome.status.querySelector(".agentic-notice")).toBeNull();
    const dialog = details();
    expect(dialog.textContent).toContain("Related-item indexing is unavailable");
    expect(dialog.querySelector(".spatial-indexing-setup")).toBeNull();
    expect(dialog.querySelector(".spatial-relevance-permissions")?.textContent).toBe("Operational status");
    expect(retry).not.toHaveBeenCalled();
  });

  test("per-source frozen indexing has operational recovery without a second generic failure", async () => {
    const { chrome, update, details, retry } = fixture();
    update(projection([{ sourcePluginId: "example.crm", state: "failed",
      failureCode: "relevance.indexing_needs_attention" }], "unavailable"));
    await vi.advanceTimersByTimeAsync(5_000);
    expect(chrome.status.hidden).toBe(true);
    const dialog = details();
    expect(dialog.textContent).toContain("Indexing needs attention for Customer records");
    expect(dialog.textContent).not.toContain("Related records could not be checked");
    expect(dialog.querySelector(".spatial-indexing-setup")).toBeNull();
    expect(dialog.querySelector(".spatial-relevance-permissions")?.textContent).toBe("Operational status");
    expect(retry).not.toHaveBeenCalled();
  });

  test("keeps a definite permission explanation beside an already visible generic failure", async () => {
    const { chrome, update, details } = fixture();
    update(projection([], "unavailable"));
    await vi.advanceTimersByTimeAsync(5_000);
    update(projection([], "unavailable"), "permission_needed");
    expect(details().textContent).toContain("Related records could not be checked");
    expect(chrome.status.textContent).toContain("Allow access to your selected sources in Settings → Permissions");
    expect(chrome.status.querySelector(".spatial-relevance-permissions")).not.toBeNull();
  });

  test("drops old conversation and disposed timers", async () => {
    const { chrome, update } = fixture();
    update(projection([], "unavailable"), undefined, "first");
    await vi.advanceTimersByTimeAsync(4_000);
    update(projection([], "unavailable"), undefined, "second");
    await vi.advanceTimersByTimeAsync(1_000);
    expect(chrome.status.hidden).toBe(true);
    await vi.advanceTimersByTimeAsync(3_999);
    expect(chrome.status.hidden).toBe(true);
    chrome.dispose();
    await vi.advanceTimersByTimeAsync(20_000);
    expect(chrome.status.isConnected).toBe(false);
    expect(vi.getTimerCount()).toBe(0);
  });

  test("settles unknown partial-source failures independently while exposing known source permissions", async () => {
    const { chrome, update, details } = fixture();
    const failed = { sourcePluginId: "example.crm", state: "failed", failureCode: "relevance.unknown" } as const;
    update(projection([failed]));
    expect(chrome.status.hidden).toBe(true);
    await vi.advanceTimersByTimeAsync(3_000);
    update(projection([failed, { sourcePluginId: "example.erp", state: "failed", failureCode: "relevance.scoped_grant_unavailable" }]));
    expect(chrome.status.textContent).toContain("Permission to search Inventory");
    expect(chrome.status.textContent).not.toContain("Customer records could not be checked");
    await vi.advanceTimersByTimeAsync(2_000);
    expect(details().textContent).toContain("Related items from Customer records could not be checked");
    expect(chrome.status.textContent).toContain("Permission to search Inventory");
    update({ ...projection([failed]), domainRecordFreshness: "refreshing" });
    expect(details().textContent).toContain("Related items from Customer records could not be checked");
    expect(chrome.status.textContent).not.toContain("Permission to search Inventory");
    update(projection([], "complete"));
    expect(chrome.status.hidden).toBe(true);
  });

  test("applies the same finite grace to unexplained partial coverage and invalid projections", async () => {
    const { chrome, update, details } = fixture();
    update(projection([]));
    expect(chrome.status.hidden).toBe(true);
    await vi.advanceTimersByTimeAsync(5_000);
    expect(details().textContent).toContain("Some related records could not be checked");
    update({ ...projection([], "complete"), neighborhoodProjectionAvailable: false });
    expect(chrome.status.hidden).toBe(true);
    await vi.advanceTimersByTimeAsync(5_000);
    expect(details().textContent).toContain("The related-item view could not be displayed");
    update(projection([], "complete"));
    expect(chrome.status.hidden).toBe(true);
  });

  test("does not turn mixed-source nondispatch into a timed failure or indexing repair", async () => {
    const { chrome, retry, update } = fixture();
    update(projection([
      { sourcePluginId: "example.crm", state: "failed", failureCode: "relevance.query_busy" },
      { sourcePluginId: "example.erp", state: "failed", failureCode: "relevance.source_refresh_pending" },
    ]));
    await vi.advanceTimersByTimeAsync(30_000);
    expect(chrome.status.hidden).toBe(true);
    expect(chrome.indexingSetup.hidden).toBe(true);
    expect(retry).not.toHaveBeenCalled();
  });

  test("keeps zero-result pending coverage and explicit refresh in Related without opening the semantic field", async () => {
    const { chrome, retry, update } = fixture();
    const pending = projection([
      { sourcePluginId: "example.crm", state: "failed", failureCode: "relevance.query_busy" },
      { sourcePluginId: "example.erp", state: "failed", failureCode: "relevance.source_refresh_pending" },
    ]);
    update(pending);
    expect(chrome.field.hidden).toBe(true);
    expect(chrome.alternative.hidden).toBe(false);
    expect(chrome.alternativeList.hidden).toBe(true);
    expect(chrome.root.dataset.sourcePending).toBe("true");
    expect(chrome.alternativeLabel.textContent).toBe("Related · incomplete");
    expect(chrome.alternativeSourceCoverage.textContent).toContain("Customer records and Inventory have not been checked yet");
    chrome.alternative.open = true;
    chrome.alternativeSourceRefresh.click();
    expect(retry).toHaveBeenCalledOnce();
    update({ ...pending, domainRecordFreshness: "refreshing" });
    expect(chrome.alternative.hidden).toBe(false);
    expect(chrome.alternative.open).toBe(true);
    expect(chrome.alternativeSourceRefresh.disabled).toBe(true);
    await vi.advanceTimersByTimeAsync(30_000);
    expect(chrome.status.hidden).toBe(true);
    expect(retry).toHaveBeenCalledOnce();
    update(projection([], "complete"));
    expect(chrome.alternative.hidden).toBe(true);
    expect(chrome.alternativeSourceCoverage.hidden).toBe(true);
    expect(chrome.root.dataset.sourcePending).toBe("false");
  });

  test("pending sources do not hide a real permission problem or authorize a disabled refresh", () => {
    const { chrome, retry, update } = fixture();
    update(projection([
      { sourcePluginId: "example.crm", state: "failed", failureCode: "relevance.query_busy" },
      { sourcePluginId: "example.erp", state: "failed", failureCode: "relevance.scoped_grant_unavailable" },
    ]), undefined, "conversation", false);
    expect(chrome.status.textContent).toContain("Permission to search Inventory could not be confirmed.");
    expect(chrome.status.textContent).not.toContain("Customer records could not be checked");
    expect(chrome.alternativeSourceRefresh.disabled).toBe(true);
    chrome.alternativeSourceRefresh.click();
    expect(retry).not.toHaveBeenCalled();
  });

  test("keeps pending coverage reachable after earlier particles are replaced by zero results", () => {
    const { chrome, retry, update } = fixture();
    update({ ...projection([], "complete"), satelliteById: new Map([["related", {
      braneId: "related", sessionId: "other", turnId: "turn", role: "user",
      title: "Earlier result", summary: "Earlier related message", createdAt: "2026-09-28T00:00:00Z",
      sourceEventSequence: 1, isFocus: false,
    }]]) });
    expect(chrome.root.dataset.readerReady).toBe("true");
    expect(chrome.root.dataset.relatedEmpty).toBe("false");
    expect(chrome.alternativeList.hidden).toBe(false);
    const pending = projection([
      { sourcePluginId: "example.crm", state: "failed", failureCode: "relevance.source_refresh_pending" },
    ]);
    update(pending);
    expect(chrome.root.dataset.readerReady).toBe("true");
    expect(chrome.root.dataset.relatedEmpty).toBe("true");
    expect(chrome.root.dataset.sourcePending).toBe("true");
    expect(chrome.alternative.hidden).toBe(false);
    expect(chrome.alternativeList.hidden).toBe(true);
    chrome.alternative.open = true;
    chrome.alternativeSourceRefresh.click();
    expect(retry).toHaveBeenCalledOnce();
    update({ ...pending, domainRecordFreshness: "refreshing" });
    expect(chrome.root.dataset.relatedEmpty).toBe("true");
    expect(chrome.alternative.hidden).toBe(false);
    expect(chrome.alternative.open).toBe(true);
    expect(chrome.alternativeSourceRefresh.disabled).toBe(true);
    update(projection([], "complete"));
    expect(chrome.alternative.hidden).toBe(true);
    expect(chrome.root.dataset.sourcePending).toBe("false");
  });

  test.each(["relevance.invocation.source_no_longer_current", "relevance.invocation.provider_failed", "relevance.invocation.deadline_exceeded"])(
    "does not treat ambiguous or dispatched %s as pending",
    async failureCode => {
      const { chrome, retry, update, details } = fixture();
      update(projection([{ sourcePluginId: "example.crm", state: "failed", failureCode }]), undefined, "conversation", false);
      await vi.advanceTimersByTimeAsync(5_000);
      expect(details().textContent).toContain("Related items from Customer records could not be checked.");
      expect(chrome.alternativeSourceCoverage.hidden).toBe(true);
      expect(chrome.status.querySelector(".spatial-retrieval-retry")).toBeNull();
      expect(retry).not.toHaveBeenCalled();
    },
  );

  test("offers explicit retry for a real generic partial failure without inventing an indexing cause", async () => {
    const { chrome, retry, update, details } = fixture();
    update(projection([
      { sourcePluginId: "example.crm", state: "failed", failureCode: "relevance.invocation.provider_failed" },
    ]));
    await vi.advanceTimersByTimeAsync(5_000);
    expect(details().textContent).toContain("Related items from Customer records could not be checked.");
    expect(chrome.indexingSetup.hidden).toBe(true);
    const action = details().querySelector<HTMLButtonElement>("button");
    expect(action).not.toBeNull();
    action!.click();
    expect(retry).toHaveBeenCalledExactlyOnceWith("records");
    update({ ...projection([
      { sourcePluginId: "example.crm", state: "failed", failureCode: "relevance.invocation.provider_failed" },
    ]), domainRecordFreshness: "refreshing" });
    action!.click();
    expect(retry).toHaveBeenCalledOnce();
    expect(chrome.status.hidden).toBe(true);
  });

  test("only offers refresh for the lane with an available owner", async () => {
    const { retry, update, details } = fixture();
    update(projection([], "unavailable"), "unavailable", "conversation", { conversations: true, records: false });
    await vi.advanceTimersByTimeAsync(5_000);
    const buttons = [...details().querySelectorAll<HTMLButtonElement>("section button")];
    const records = buttons.find(button => button.textContent === "Refresh related records")!;
    const conversations = buttons.find(button => button.textContent === "Refresh related conversations")!;
    expect(records.hidden).toBe(true);
    expect(records.disabled).toBe(true);
    conversations.click();
    expect(retry).toHaveBeenCalledExactlyOnceWith("conversations");
  });
});

function projection(
  sourceDiagnostics: readonly SpatialRelevanceSourceDiagnostic[],
  federationState: "complete" | "partial" | "unavailable" = "partial",
): SpatialViewProjection {
  return {
    items: [], itemById: new Map(), satelliteById: new Map(), neighborhood: null,
    neighborhoodFreshness: "current", itemProjectionAvailable: true, neighborhoodProjectionAvailable: true,
    domainRecordTargetById: new Map(), domainRecordFreshness: "current", domainRecordRelevanceState: federationState,
    domainRecordNeighborhood: {
      schemaId: "spatial.relevance_record_neighborhood.v1", state: "ready", federationState,
      focusSessionId: "conversation", focusTurnId: null, projectionIdentity: "projection",
      providerId: "relevance.federation.ordinal_rrf_k60.v1", providerPluginId: "ai.branespace.core.relevance",
      providerCapabilityName: "relevance.query", candidateSnapshotTruncated: false, nextCursor: null,
      records: [], edges: [], sourceDiagnostics,
    },
  };
}
