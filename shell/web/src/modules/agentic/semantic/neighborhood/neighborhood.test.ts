import { afterEach, describe, expect, test, vi } from "vitest";
import type { AgenticViewOperations } from "../../../../contracts/agents/agentic";
import {
  SpatialRelevanceIndexingPending,
  SpatialRelevanceQueryBusy,
  SpatialRelevanceQueryError,
  type SpatialSemanticNeighborhood,
} from "../../../../contracts/relevance/spatial";
import { SpatialCandidateGeneration, SpatialNeighborhoodQueryLane } from "../projection/candidates";
import { SpatialNeighborhoodController } from "./neighborhood";
import { RequestScope } from "../../lifecycle/requests";
import { ApiClientError } from "../../../../bridge/transport/apiClient";
import {
  deferred,
  flushPromises,
  neighborhoodFixture,
  requestFixture,
  sessionFixture,
  turnFixture,
} from "../projection/testFixtures";

type Query = NonNullable<AgenticViewOperations["querySpatialSemanticNeighborhood"]>;

afterEach(() => vi.useRealTimers());

describe("view-owned semantic neighborhoods", () => {
  test.each([true, false])("first viewing an existing session respects corpus monitoring: %s", async corpusMonitored => {
    const query = vi.fn<Query>().mockResolvedValue(neighborhoodFixture());
    const candidates = new SpatialCandidateGeneration({ corpusMonitored });
    const current = fixture(query, undefined, undefined, candidates);
    current.owner.refresh(current.session);
    await flushPromises();
    current.setActive(false);
    current.owner.release();
    const other = sessionFixture([turnFixture({ sessionId: "other-session" })]).summary;
    candidates.observe(other);
    current.setActive(true);
    current.owner.prepareActivation();
    current.owner.refresh(current.session);
    await flushPromises();
    expect(query).toHaveBeenCalledTimes(corpusMonitored ? 1 : 2);
    expect(current.owner.freshness).toBe("current");
    const initialReads = query.mock.calls.length;
    candidates.observe({ ...other, latestTurnId: "new-completed-turn", turnCount: 2 });
    await flushPromises();
    expect(query).toHaveBeenCalledTimes(initialReads + 1);
    candidates.observeCorpus("changed");
    await flushPromises();
    expect(query).toHaveBeenCalledTimes(initialReads + 2);
    candidates.observeCorpus("unavailable");
    expect(current.owner.freshness).toBe("degraded");
    candidates.observeCorpus("recovered");
    await flushPromises();
    expect(query).toHaveBeenCalledTimes(initialReads + 3);
  });

  test("defers a hidden tab's related-items lookup until its conversation is visible", async () => {
    const visibility = vi.spyOn(document, "visibilityState", "get").mockReturnValue("hidden");
    const query = vi.fn<Query>().mockResolvedValue(neighborhoodFixture());
    const current = fixture(query);
    try {
      current.owner.refresh(current.session);
      current.owner.invalidate();
      await flushPromises();
      expect(query).not.toHaveBeenCalled();
      visibility.mockReturnValue("visible");
      current.owner.refresh(current.session);
      await flushPromises();
      expect(query).toHaveBeenCalledOnce();
      expect(current.owner.freshness).toBe("current");
    } finally {
      current.owner.dispose();
      visibility.mockRestore();
    }
  });

  test("reuses a settled projection and cursor when returning to an unchanged view", async () => {
    const original = neighborhoodFixture();
    const query = vi.fn<Query>().mockResolvedValueOnce(original)
      .mockResolvedValueOnce(neighborhoodFixture(2, null));
    const current = fixture(query);
    current.owner.refresh(current.session);
    await flushPromises();
    current.setActive(false);
    current.owner.release();
    current.setActive(true);
    current.owner.prepareActivation();
    current.owner.refresh(current.session);
    await flushPromises();
    expect(query).toHaveBeenCalledOnce();
    expect(current.owner.projection).toBe(original);
    expect(current.owner.freshness).toBe("current");
    expect(await current.owner.loadMore()).toBe(true);
    expect(query.mock.calls[1]?.[0].cursor).toBe("next-page");
  });

  test("fences an inactive cached projection before returning after corpus invalidation", async () => {
    const read = deferred<SpatialSemanticNeighborhood>();
    const query = vi.fn<Query>().mockResolvedValueOnce(neighborhoodFixture())
      .mockImplementationOnce(() => read.promise);
    const current = fixture(query);
    current.owner.refresh(current.session);
    await flushPromises();
    current.setActive(false);
    current.owner.release();
    current.candidates.observeCorpus("changed");
    expect(current.owner.freshness).toBe("refreshing");
    expect(current.owner.projection).toMatchObject({ nextCursor: null });
    expect(await current.owner.loadMore()).toBe(false);
    expect(query).toHaveBeenCalledOnce();
    current.setActive(true);
    current.owner.prepareActivation();
    current.owner.refresh(current.session);
    await flushPromises();
    expect(query).toHaveBeenCalledTimes(2);
    expect(current.owner.freshness).toBe("refreshing");
    read.resolve(neighborhoodFixture(2, null));
    await flushPromises();
    expect(current.owner.freshness).toBe("current");
  });

  test("fences a cached projection when the warm canonical session read fails", async () => {
    const query = vi.fn<Query>().mockResolvedValueOnce(neighborhoodFixture())
      .mockResolvedValueOnce(neighborhoodFixture(2, null));
    const current = fixture(query);
    current.owner.refresh(current.session);
    await flushPromises();
    current.setActive(false);
    current.owner.release();
    current.setActive(true);
    current.owner.prepareActivation();
    expect(current.owner.freshness).toBe("current");
    current.owner.sessionReadFailed();
    expect(current.owner.freshness).toBe("degraded");
    expect(current.owner.problem).toBeUndefined();
    expect(current.owner.projection).toMatchObject({ nextCursor: null });
    expect(await current.owner.loadMore()).toBe(false);
    expect(query).toHaveBeenCalledOnce();
    current.owner.refresh(current.session);
    await flushPromises();
    expect(query).toHaveBeenCalledTimes(2);
    expect(current.owner.freshness).toBe("current");
  });

  test("does not repeat a settled failed read merely by switching views", async () => {
    const query = vi.fn<Query>().mockRejectedValue(new Error("lost response"));
    const current = fixture(query);
    current.owner.refresh(current.session);
    await flushPromises();
    current.setActive(false);
    current.owner.release();
    current.setActive(true);
    current.owner.prepareActivation();
    current.owner.refresh(current.session);
    await flushPromises();
    expect(query).toHaveBeenCalledOnce();
    expect(current.owner.problem).toBe("unavailable");
  });

  test("refreshes feedback ranking in the background and fences pagination even while queued", async () => {
    const original = neighborhoodFixture();
    const updated = neighborhoodFixture(2, null);
    const read = deferred<SpatialSemanticNeighborhood>();
    const lane = new SpatialNeighborhoodQueryLane();
    const query = vi.fn<Query>().mockResolvedValueOnce(original)
      .mockImplementationOnce(() => read.promise);
    const current = fixture(query, lane);
    current.owner.refresh(current.session);
    await flushPromises();
    current.changes.mockClear();
    const occupied = deferred<void>();
    void lane.invoke(() => occupied.promise, () => true);
    current.candidates.observeCorpus("feedback_changed");
    expect(current.owner.projection).toBe(original);
    expect(current.owner.freshness).toBe("current");
    expect(current.changes).not.toHaveBeenCalled();
    expect(await current.owner.loadMore()).toBe(false);
    expect(query).toHaveBeenCalledOnce();
    occupied.resolve();
    await flushPromises();
    expect(query).toHaveBeenCalledTimes(2);
    expect(await current.owner.loadMore()).toBe(false);
    read.resolve(updated);
    await flushPromises();
    expect(current.owner.projection).toBe(updated);
    expect(current.owner.freshness).toBe("current");
    expect(current.changes).toHaveBeenCalledOnce();
  });

  test("coalesces overlapping feedback reads and never publishes an older ranking", async () => {
    const original = neighborhoodFixture();
    const obsolete = deferred<SpatialSemanticNeighborhood>();
    const latest = deferred<SpatialSemanticNeighborhood>();
    const updated = neighborhoodFixture(3, null);
    const query = vi.fn<Query>().mockResolvedValueOnce(original)
      .mockImplementationOnce(() => obsolete.promise)
      .mockImplementationOnce(() => latest.promise);
    const current = fixture(query);
    current.owner.refresh(current.session);
    await flushPromises();
    current.changes.mockClear();
    current.candidates.observeCorpus("feedback_changed");
    await flushPromises();
    current.candidates.observeCorpus("feedback_changed");
    current.candidates.observeCorpus("feedback_changed");
    obsolete.resolve(neighborhoodFixture(2, null));
    await flushPromises();
    expect(query).toHaveBeenCalledTimes(3);
    expect(current.owner.projection).toBe(original);
    expect(current.changes).not.toHaveBeenCalled();
    latest.resolve(updated);
    await flushPromises();
    expect(current.owner.projection).toBe(updated);
    expect(current.changes).toHaveBeenCalledOnce();
  });

  test.each(["changed", "unavailable"] as const)("%s immediately fences a pending feedback refresh", async observation => {
    const read = deferred<SpatialSemanticNeighborhood>();
    const query = vi.fn<Query>().mockResolvedValueOnce(neighborhoodFixture())
      .mockImplementationOnce(() => read.promise)
      .mockResolvedValueOnce(neighborhoodFixture(3, null));
    const current = fixture(query);
    current.owner.refresh(current.session);
    await flushPromises();
    current.candidates.observeCorpus("feedback_changed");
    await flushPromises();
    current.candidates.observeCorpus(observation);
    expect(current.owner.freshness).toBe(observation === "changed" ? "refreshing" : "degraded");
    read.resolve(neighborhoodFixture(2, null));
    await flushPromises();
    expect(current.owner.projection?.edges[0]?.targetBraneId).not.toBe("related-message-2");
    if (observation === "unavailable") {
      current.candidates.observeCorpus("feedback_changed");
      await flushPromises();
      expect(query).toHaveBeenCalledTimes(2);
      expect(current.owner.freshness).toBe("degraded");
    }
  });

  test("feedback cannot preserve a projection across a changed conversation focus", async () => {
    const read = deferred<SpatialSemanticNeighborhood>();
    const query = vi.fn<Query>().mockResolvedValueOnce(neighborhoodFixture())
      .mockImplementationOnce(() => read.promise);
    const current = fixture(query);
    current.owner.refresh(current.session);
    await flushPromises();
    const next = sessionFixture([turnFixture({ submittedMessageId: "next-user", outputMessageId: "next-answer" })]);
    current.setSession(next);
    current.candidates.observeCorpus("feedback_changed");
    expect(current.owner.freshness).toBe("refreshing");
    current.owner.dispose();
    read.resolve(neighborhoodFixture(2, null));
    await flushPromises();
    expect(current.owner.projection?.edges[0]?.targetBraneId).toBe("related-message-1");
  });

  test.each([new Error("lost response"), new SpatialRelevanceQueryError("permission_needed", "revoked")])(
    "reports a real background refresh failure without repeating %s", async error => {
      const query = vi.fn<Query>().mockResolvedValueOnce(neighborhoodFixture()).mockRejectedValueOnce(error);
      const current = fixture(query);
      current.owner.refresh(current.session);
      await flushPromises();
      current.candidates.observeCorpus("feedback_changed");
      await flushPromises();
      expect(current.owner.freshness).toBe("degraded");
      expect(current.owner.problem).toBe(error instanceof SpatialRelevanceQueryError ? "permission_needed" : "unavailable");
      current.owner.refresh(current.session);
      await flushPromises();
      expect(query).toHaveBeenCalledTimes(2);
      expect(current.owner.projection).toMatchObject({ nextCursor: null });
    },
  );

  test("keeps feedback refresh quiet and pagination fenced during pre-dispatch admission deferral", async () => {
    vi.useFakeTimers();
    const query = vi.fn<Query>().mockResolvedValueOnce(neighborhoodFixture())
      .mockRejectedValueOnce(new SpatialRelevanceQueryBusy())
      .mockResolvedValueOnce(neighborhoodFixture(2, null));
    const current = fixture(query);
    current.owner.refresh(current.session);
    await flushPromises();
    current.changes.mockClear();
    current.candidates.observeCorpus("feedback_changed");
    await flushPromises();
    expect(current.owner.freshness).toBe("current");
    expect(current.changes).not.toHaveBeenCalled();
    expect(await current.owner.loadMore()).toBe(false);
    await vi.advanceTimersByTimeAsync(2_000);
    expect(current.owner.projection?.edges[0]?.targetBraneId).toBe("related-message-2");
    expect(current.changes).toHaveBeenCalledOnce();
  });

  test("backs off through prolonged admission contention without inventing failure and cancels stale retries", async () => {
    vi.useFakeTimers();
    const query = vi.fn<Query>().mockRejectedValueOnce(new SpatialRelevanceQueryBusy())
      .mockResolvedValueOnce(neighborhoodFixture());
    const current = fixture(query);
    current.owner.refresh(current.session);
    await flushPromises();
    expect(current.owner.freshness).toBe("refreshing");
    expect(current.owner.problem).toBeUndefined();
    await vi.advanceTimersByTimeAsync(2_000);
    expect(query).toHaveBeenCalledTimes(2);
    expect(current.owner.freshness).toBe("current");

    query.mockRejectedValue(new SpatialRelevanceQueryBusy());
    current.owner.invalidate();
    await flushPromises();
    await vi.advanceTimersByTimeAsync(20_000);
    expect(query).toHaveBeenCalledTimes(6);
    expect(current.owner.problem).toBeUndefined();
    expect(current.owner.freshness).toBe("refreshing");
    query.mockResolvedValue(neighborhoodFixture(2, null));
    await vi.advanceTimersByTimeAsync(10_000);
    expect(query).toHaveBeenCalledTimes(7);
    expect(current.owner.freshness).toBe("current");
    expect(current.owner.problem).toBeUndefined();

    query.mockRejectedValue(new SpatialRelevanceQueryBusy());
    current.owner.invalidate();
    await flushPromises();
    current.setActive(false);
    current.owner.release();
    await vi.advanceTimersByTimeAsync(20_000);
    expect(query).toHaveBeenCalledTimes(8);
  });

  test.each([new Error("lost response"),
    new SpatialRelevanceQueryError("indexing_needs_attention", "uncertain index"),
    new SpatialRelevanceQueryError("permission_needed", "revoked")])("does not retry %s after dispatch or denied authority", async error => {
    vi.useFakeTimers();
    const query = vi.fn<Query>().mockRejectedValue(error);
    const current = fixture(query);
    current.owner.refresh(current.session);
    await flushPromises();
    await vi.advanceTimersByTimeAsync(20_000);
    expect(query).toHaveBeenCalledOnce();
    expect(current.owner.problem).toBeDefined();
  });

  test("does not repeat a failed query when unchanged session snapshots arrive", async () => {
    const query = vi.fn<Query>().mockRejectedValueOnce(new Error("response lost"))
      .mockResolvedValue(neighborhoodFixture());
    const current = fixture(query);
    current.owner.refresh(current.session);
    await flushPromises();
    for (let index = 0; index < 3; index += 1) {
      current.owner.refresh({ ...current.session });
      await flushPromises();
    }
    expect(query).toHaveBeenCalledOnce();
    expect(current.owner.problem).toBe("unavailable");
    // An explicit retry still refreshes this exact focus.
    current.owner.invalidate();
    await flushPromises();
    expect(query).toHaveBeenCalledTimes(2);
    expect(current.owner.problem).toBeUndefined();
  });

  test.each(["unavailable", "permission_needed", "indexing_needs_attention", "source_unavailable"] as const)("indexing pending does not prove recovery from %s", async problem => {
    vi.useFakeTimers();
    const query = vi.fn<Query>()
      .mockRejectedValueOnce(new SpatialRelevanceQueryError(problem, "Needs attention"))
      .mockRejectedValueOnce(new SpatialRelevanceIndexingPending())
      .mockResolvedValue(neighborhoodFixture());
    const current = fixture(query);
    current.owner.refresh(current.session);
    await flushPromises();
    current.owner.invalidate();
    await flushPromises();
    expect(current.owner.problem).toBe(problem);
    expect(current.owner.freshness).toBe("refreshing");
    await vi.advanceTimersByTimeAsync(2_000);
    expect(current.owner.problem).toBeUndefined();
    expect(current.owner.freshness).toBe("current");
  });

  test.each(["unavailable", "permission_needed", "indexing_needs_attention", "source_unavailable"] as const)("prolonged contention does not clear a confirmed %s problem", async problem => {
    vi.useFakeTimers();
    const query = vi.fn<Query>()
      .mockRejectedValueOnce(new SpatialRelevanceQueryError(problem, "Needs attention"))
      .mockRejectedValue(new SpatialRelevanceQueryBusy());
    const current = fixture(query);
    current.owner.refresh(current.session);
    await flushPromises();
    current.owner.invalidate();
    await vi.advanceTimersByTimeAsync(20_000);
    expect(query).toHaveBeenCalledTimes(5);
    expect(current.owner.problem).toBe(problem);
    query.mockResolvedValue(neighborhoodFixture());
    await vi.advanceTimersByTimeAsync(10_000);
    expect(current.owner.problem).toBeUndefined();
    expect(current.owner.freshness).toBe("current");
  });

  test("inactive snapshots and stale query responses cannot clear a known failure", async () => {
    const query = vi.fn<Query>()
      .mockRejectedValueOnce(new SpatialRelevanceQueryError("indexing_needs_attention", "Unconfirmed indexing outcome"))
      .mockRejectedValueOnce(new ApiClientError("Focus changed", "http", 409));
    const current = fixture(query);
    current.owner.refresh(current.session);
    await flushPromises();
    current.setActive(false);
    current.owner.release();
    current.owner.refresh(current.session);
    expect(current.owner.problem).toBe("indexing_needs_attention");
    expect(query).toHaveBeenCalledOnce();
    current.setActive(true);
    current.owner.prepareActivation();
    current.owner.refresh(current.session);
    await flushPromises();
    expect(current.owner.problem).toBe("indexing_needs_attention");
  });

  test("a queued view gets its full request deadline after the preceding query settles", async () => {
    vi.useFakeTimers();
    const firstRead = deferred<SpatialSemanticNeighborhood>();
    const lane = new SpatialNeighborhoodQueryLane();
    const first = fixture(vi.fn<Query>(() => firstRead.promise), lane);
    const secondQuery = vi.fn<Query>(async () => neighborhoodFixture());
    const second = fixture(secondQuery, lane, new RequestScope(new AbortController().signal));
    first.owner.refresh(first.session);
    second.owner.refresh(second.session);
    await vi.advanceTimersByTimeAsync(20_001);
    expect(secondQuery).not.toHaveBeenCalled();
    expect(second.owner.problem).toBeUndefined();
    firstRead.resolve(neighborhoodFixture());
    await flushPromises();
    expect(secondQuery).toHaveBeenCalledOnce();
    expect(second.owner.freshness).toBe("current");
    expect(second.owner.problem).toBeUndefined();
  });

  test("defers optional semantic reads during active turns and ignores a prior read's late failure", async () => {
    const pending = deferred<SpatialSemanticNeighborhood>();
    const query = vi.fn<Query>().mockImplementationOnce(() => pending.promise)
      .mockResolvedValue(neighborhoodFixture());
    const current = fixture(query);
    current.owner.refresh(current.session);
    await flushPromises();
    for (const state of ["queued", "running", "cancellation_requested"] as const) {
      const active = sessionFixture([turnFixture({ state, outputMessageId: null })]);
      current.setSession(active);
      current.owner.refresh(active);
      current.owner.invalidate();
    }
    pending.reject(new Error("stale read failed"));
    await flushPromises();
    expect(query).toHaveBeenCalledOnce();
    expect(current.owner.problem).toBeUndefined();
    expect(current.owner.freshness).toBe("refreshing");
    const completed = sessionFixture();
    current.setSession(completed);
    current.owner.refresh(completed);
    await flushPromises();
    expect(query).toHaveBeenCalledTimes(2);
    expect(current.owner.freshness).toBe("current");
  });

  test.each(["unavailable", "permission_needed", "indexing_needs_attention", "source_unavailable"] as const)("keeps %s until a refresh proves recovery", async problem => {
    const pending = deferred<SpatialSemanticNeighborhood>();
    const query = vi.fn<Query>().mockRejectedValueOnce(new SpatialRelevanceQueryError(problem, "Unavailable"))
      .mockImplementationOnce(() => pending.promise);
    const current = fixture(query);
    current.owner.refresh(current.session);
    await flushPromises();
    current.candidates.observeCorpus("unavailable");
    expect(current.owner.problem).toBe(problem);
    current.setActive(false);
    current.owner.release();
    expect(current.owner.problem).toBe(problem);
    current.setActive(true);
    current.candidates.observeCorpus("recovered");
    expect(current.owner.problem).toBe(problem);
    await flushPromises();
    pending.resolve(neighborhoodFixture());
    await flushPromises();
    expect(current.owner.problem).toBeUndefined();
  });

  test("keeps the module lane occupied after release and rejects its late result", async () => {
    const firstRead = deferred<SpatialSemanticNeighborhood>();
    const lane = new SpatialNeighborhoodQueryLane();
    const firstQuery = vi.fn<Query>(() => firstRead.promise);
    const secondQuery = vi.fn<Query>(async () => neighborhoodFixture());
    const first = fixture(firstQuery, lane);
    const second = fixture(secondQuery, lane);

    first.owner.refresh(first.session);
    await flushPromises();
    expect(firstQuery).toHaveBeenCalledOnce();
    first.setActive(false);
    first.owner.release();
    second.owner.refresh(second.session);
    await flushPromises();
    expect(secondQuery).not.toHaveBeenCalled();
    expect(first.requests[0]!.abort).not.toHaveBeenCalled();

    firstRead.resolve(neighborhoodFixture());
    await flushPromises();
    expect(first.owner.projection).toBeNull();
    expect(secondQuery).toHaveBeenCalledOnce();
    expect(second.owner.freshness).toBe("current");
    expect(first.requests[0]!.finish).toHaveBeenCalledOnce();
  });

  test("does not dispatch a queued view that becomes ineligible", async () => {
    const read = deferred<SpatialSemanticNeighborhood>();
    const lane = new SpatialNeighborhoodQueryLane();
    const first = fixture(vi.fn<Query>(() => read.promise), lane);
    const secondQuery = vi.fn<Query>(async () => neighborhoodFixture());
    const second = fixture(secondQuery, lane);
    first.owner.refresh(first.session);
    second.owner.refresh(second.session);
    await flushPromises();
    second.setActive(false);
    second.owner.release();
    read.resolve(neighborhoodFixture());
    await flushPromises();
    expect(secondQuery).not.toHaveBeenCalled();
    expect(second.requests).toHaveLength(0);
    expect(second.owner.problem).toBeUndefined();
  });

  test("refresh failure retains only a degraded prefix without a continuation", async () => {
    const nextRead = deferred<SpatialSemanticNeighborhood>();
    const original = neighborhoodFixture();
    const query = vi.fn<Query>().mockResolvedValueOnce(original)
      .mockImplementationOnce(() => nextRead.promise);
    const { owner, session, changes } = fixture(query);
    owner.refresh(session);
    await flushPromises();
    expect(owner.projection).toBe(original);
    owner.invalidate();
    expect(owner.freshness).toBe("refreshing");
    expect(owner.problem).toBeUndefined();
    nextRead.reject(new Error("offline"));
    await flushPromises();
    expect(owner.projection).toEqual({ ...original, nextCursor: null });
    expect(owner.freshness).toBe("degraded");
    expect(owner.problem).toBe("unavailable");
    expect(await owner.loadMore()).toBe(false);
    expect(changes).toHaveBeenCalled();
  });

  test("keeps an indexing failure visible until a refresh proves it resolved", async () => {
    const nextRead = deferred<SpatialSemanticNeighborhood>();
    const query = vi.fn<Query>()
      .mockRejectedValueOnce(new SpatialRelevanceQueryError("indexing_needs_attention", "Indexing paused"))
      .mockImplementationOnce(() => nextRead.promise);
    const { owner, session } = fixture(query);
    owner.refresh(session);
    await flushPromises();
    expect(owner.problem).toBe("indexing_needs_attention");
    owner.invalidate();
    expect(owner.freshness).toBe("refreshing");
    expect(owner.problem).toBe("indexing_needs_attention");
    await flushPromises();
    nextRead.resolve(neighborhoodFixture());
    await flushPromises();
    expect(owner.problem).toBeUndefined();
    expect(owner.freshness).toBe("current");
  });

  test("merges exact pages, but rejects identity drift and discards continuation", async () => {
    const firstPage = neighborhoodFixture();
    const secondPage = neighborhoodFixture(2, "third-page");
    const thirdPage = { ...neighborhoodFixture(3, null), sourceWatermark: 72 };
    const query = vi.fn<Query>().mockResolvedValueOnce(firstPage)
      .mockResolvedValueOnce(secondPage).mockResolvedValueOnce(thirdPage);
    const { owner, session } = fixture(query);
    owner.refresh(session);
    await flushPromises();
    expect(await owner.loadMore()).toBe(true);
    expect(owner.projection?.edges.map((edge) => edge.rank)).toEqual([1, 2]);
    expect(query.mock.calls[1]![0]).toEqual({
      focusSessionId: session.summary.sessionId,
      cursor: "next-page",
      signal: expect.any(AbortSignal),
    });
    expect(await owner.loadMore()).toBe(false);
    expect(owner.projection?.edges.map((edge) => edge.rank)).toEqual([1, 2]);
    expect(owner.projection).toMatchObject({ nextCursor: null });
    expect(owner.freshness).toBe("degraded");
  });

  test("a continuation waits for admission without spending its request deadline", async () => {
    vi.useFakeTimers();
    const lane = new SpatialNeighborhoodQueryLane();
    const query = vi.fn<Query>().mockResolvedValueOnce(neighborhoodFixture())
      .mockResolvedValueOnce(neighborhoodFixture(2, null));
    const current = fixture(query, lane, new RequestScope(new AbortController().signal));
    current.owner.refresh(current.session);
    await flushPromises();
    const occupied = deferred<void>();
    void lane.invoke(() => occupied.promise, () => true);
    const page = current.owner.loadMore();
    expect(await current.owner.loadMore()).toBe(false);
    await vi.advanceTimersByTimeAsync(8_001);
    expect(query).toHaveBeenCalledOnce();
    occupied.resolve();
    expect(await page).toBe(true);
    expect(query).toHaveBeenCalledTimes(2);
    expect(current.owner.freshness).toBe("current");
  });

  test("a dispatched continuation timeout degrades the prefix and cannot retry its cursor", async () => {
    vi.useFakeTimers();
    const query = vi.fn<Query>().mockResolvedValueOnce(neighborhoodFixture())
      .mockImplementationOnce(({ signal }) => new Promise((_, reject) => {
        signal?.addEventListener("abort", () => reject(new DOMException("Timed out", "AbortError")));
      }));
    const current = fixture(query, undefined, new RequestScope(new AbortController().signal));
    current.owner.refresh(current.session);
    await flushPromises();
    const page = current.owner.loadMore();
    await vi.advanceTimersByTimeAsync(8_001);
    expect(await page).toBe(false);
    expect(current.owner.freshness).toBe("degraded");
    expect(current.owner.problem).toBe("unavailable");
    expect(current.owner.projection).toMatchObject({ nextCursor: null });
    expect(await current.owner.loadMore()).toBe(false);
    expect(query).toHaveBeenCalledTimes(2);
  });

  test("only retries indexing-pending and cancels that retry when released", async () => {
    vi.useFakeTimers();
    const query = vi.fn<Query>().mockRejectedValueOnce(new SpatialRelevanceIndexingPending())
      .mockResolvedValueOnce(neighborhoodFixture());
    const current = fixture(query);
    current.owner.refresh(current.session);
    await flushPromises();
    expect(current.owner.problem).toBeUndefined();
    await vi.advanceTimersByTimeAsync(2_000);
    expect(query).toHaveBeenCalledTimes(2);
    expect(current.owner.freshness).toBe("current");

    query.mockRejectedValueOnce(new SpatialRelevanceIndexingPending());
    current.owner.invalidate();
    await flushPromises();
    current.setActive(false);
    current.owner.release();
    await vi.advanceTimersByTimeAsync(2_000);
    expect(query).toHaveBeenCalledTimes(3);
  });

  test("unavailable corpus invalidates pending results and disposal removes observation", async () => {
    const pending = deferred<SpatialSemanticNeighborhood>();
    const query = vi.fn<Query>(() => pending.promise);
    const current = fixture(query);
    current.owner.refresh(current.session);
    await flushPromises();
    current.candidates.observeCorpus("unavailable");
    pending.resolve(neighborhoodFixture());
    await flushPromises();
    expect(current.owner.projection).toBeNull();
    expect(current.requests[0]!.abort).not.toHaveBeenCalled();
    current.owner.dispose();
    current.changes.mockClear();
    current.candidates.observeCorpus("recovered");
    expect(current.changes).not.toHaveBeenCalled();
    expect(query).toHaveBeenCalledOnce();
  });
});

function fixture(query: Query, lane = new SpatialNeighborhoodQueryLane(), requestScope?: RequestScope,
  candidates = new SpatialCandidateGeneration()) {
  let session = sessionFixture();
  const requests: (ReturnType<typeof requestFixture> | ReturnType<RequestScope["request"]>)[] = [];
  const changes = vi.fn();
  let active = true;
  const owner = new SpatialNeighborhoodController({
    sessionId: session.summary.sessionId,
    query,
    candidateGeneration: candidates,
    queryLane: lane,
    abortSignal: new AbortController().signal,
    isActive: () => active,
    isDisposed: () => false,
    getSession: () => session,
    request: (deadlineMs) => {
      const request = requestScope?.request(deadlineMs) ?? requestFixture();
      requests.push(request);
      return request;
    },
    onChange: changes,
  });
  return {
    owner, session, candidates, requests, changes,
    setSession(value: typeof session) { session = value; },
    setActive(value: boolean) { active = value; },
  };
}
