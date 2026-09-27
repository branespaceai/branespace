import { afterEach, describe, expect, test, vi } from "vitest";
import type { SpatialRelevanceSourceDiagnostic } from "../../../contracts/relevance/spatial";
import type { SpatialViewProjection } from "./projection";
import { semanticSourceNotice } from "./sourceNotice";
import { SpatialChrome } from "./chrome";

describe("semantic source notices", () => {
  const name = (id: string) => ({ "example.crm": "Customer records", "example.erp": "Inventory" })[id];

  test("distinguishes missing query authority from incomplete indexing", () => {
    const result = semanticSourceNotice(projection([
      { sourcePluginId: "example.crm", state: "failed", failureCode: "relevance.scoped_grant_unavailable" },
      { sourcePluginId: "example.erp", state: "incomplete", providerState: "ready", coverage: "lagging", freshness: "stale" },
    ]), name);
    expect(result).toEqual({
      message: "Permission to search Customer records could not be confirmed. Some related items from Inventory may be missing.",
      permissions: true, indexing: true,
    });
    expect(result.message).not.toContain("example.");
  });

  test("does not assume arbitrary provider failures need a grant", () => {
    const result = semanticSourceNotice(projection([
      { sourcePluginId: "example.crm", state: "failed", failureCode: "provider.secret_permission_failed" },
    ]), name);
    expect(result).toEqual({ message: "Related items from Customer records could not be checked.", permissions: false, indexing: true });
    expect(result.message).not.toContain("secret_permission_failed");
  });

  test("keeps disabled participation distinct from permission and failure", () => {
    expect(semanticSourceNotice(projection([
      { sourcePluginId: "example.erp", state: "not_participating" },
    ]), name)).toEqual({ message: "Inventory is not included in related items.", permissions: false, indexing: true });
  });

  test.each(["refreshing", "degraded"] as const)("does not reuse an old source diagnosis while %s", freshness => {
    const value = projection([{ sourcePluginId: "example.crm", state: "failed", failureCode: "relevance.scoped_grant_unavailable" }]);
    expect(semanticSourceNotice({ ...value, domainRecordFreshness: freshness }, name).message).toBe("");
    expect(semanticSourceNotice({ ...value, domainRecordRelevanceState: "complete" }, name).message).toBe("");
  });

  test("clears recovered source notices and uses source counts when a name is unavailable", () => {
    expect(semanticSourceNotice(projection([], "complete"), name)).toEqual({ message: "", permissions: false, indexing: false });
    const value = projection([{ sourcePluginId: "example.private_identifier", state: "failed", failureCode: "relevance.indexing_pending" }]);
    const result = semanticSourceNotice(value, id => id);
    expect(result.message).toBe("1 source is still being indexed.");
    expect(result.message).not.toContain("private_identifier");
  });

  test("does not hide partial coverage when canonical verification has no per-source detail", () => {
    expect(semanticSourceNotice(projection([]), name)).toEqual({
      message: "Some related records could not be checked.", permissions: false, indexing: true,
    });
  });
});

describe("generic semantic warning stability", () => {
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
    cleanups.push(() => { chrome.dispose(); abort.abort(); });
    const update = (value: SpatialViewProjection, problem?: "unavailable" | "permission_needed" | "source_unavailable" | "indexing_needs_attention", session = "conversation") =>
      chrome.updateStatus(value, "reader-only", false, false, problem, true, session);
    return { chrome, retry, update };
  }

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
    const { chrome, retry, update } = fixture();
    update(projection([], "complete"), "unavailable");
    await vi.advanceTimersByTimeAsync(3_000);
    update(projection([], "unavailable"), "unavailable");
    await vi.advanceTimersByTimeAsync(1_999);
    update(projection([], "unavailable"), "unavailable");
    expect(chrome.status.hidden).toBe(true);
    await vi.advanceTimersByTimeAsync(1);
    expect(chrome.status.textContent).toContain("Related conversations could not be checked.");
    expect(chrome.status.textContent).not.toContain("Related records");
    await vi.advanceTimersByTimeAsync(3_000);
    expect(chrome.status.textContent).toContain("Related conversations and Related records could not be checked.");
    update({ ...projection([], "unavailable"), domainRecordFreshness: "refreshing" }, "unavailable");
    expect(chrome.status.hidden).toBe(false);
    expect(retry).not.toHaveBeenCalled();
  });

  test("does not announce a retained failure during active recovery or let another lane's refresh mask a settled failure", async () => {
    const { chrome, update } = fixture();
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
    expect(chrome.status.textContent).toContain("Related records could not be checked");
  });

  test.each(["permission_needed", "source_unavailable", "indexing_needs_attention"] as const)("keeps definite %s immediately actionable while a generic failure is settling", problem => {
    const { chrome, update } = fixture();
    update(projection([], "unavailable"), problem);
    expect(chrome.status.hidden).toBe(false);
    expect(chrome.status.querySelector("button")).not.toBeNull();
    expect(chrome.status.textContent).not.toContain("Related records could not be checked");
  });

  test("keeps a definite permission explanation beside an already visible generic failure", async () => {
    const { chrome, update } = fixture();
    update(projection([], "unavailable"));
    await vi.advanceTimersByTimeAsync(5_000);
    update(projection([], "unavailable"), "permission_needed");
    expect(chrome.status.textContent).toContain("Related records could not be checked");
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
    const { chrome, update } = fixture();
    const failed = { sourcePluginId: "example.crm", state: "failed", failureCode: "relevance.unknown" } as const;
    update(projection([failed]));
    expect(chrome.status.hidden).toBe(true);
    await vi.advanceTimersByTimeAsync(3_000);
    update(projection([failed, { sourcePluginId: "example.erp", state: "failed", failureCode: "relevance.scoped_grant_unavailable" }]));
    expect(chrome.status.textContent).toContain("Permission to search Inventory");
    expect(chrome.status.textContent).not.toContain("Customer records could not be checked");
    await vi.advanceTimersByTimeAsync(2_000);
    expect(chrome.status.textContent).toContain("Related items from Customer records could not be checked");
    expect(chrome.status.textContent).toContain("Permission to search Inventory");
    update({ ...projection([failed]), domainRecordFreshness: "refreshing" });
    expect(chrome.status.textContent).toContain("Related items from Customer records could not be checked");
    expect(chrome.status.textContent).not.toContain("Permission to search Inventory");
    update(projection([], "complete"));
    expect(chrome.status.hidden).toBe(true);
  });

  test("applies the same finite grace to unexplained partial coverage and invalid projections", async () => {
    const { chrome, update } = fixture();
    update(projection([]));
    expect(chrome.status.hidden).toBe(true);
    await vi.advanceTimersByTimeAsync(5_000);
    expect(chrome.status.textContent).toContain("Some related records could not be checked");
    update({ ...projection([], "complete"), neighborhoodProjectionAvailable: false });
    expect(chrome.status.hidden).toBe(true);
    await vi.advanceTimersByTimeAsync(5_000);
    expect(chrome.status.textContent).toContain("The related-item view could not be displayed");
    update(projection([], "complete"));
    expect(chrome.status.hidden).toBe(true);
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
