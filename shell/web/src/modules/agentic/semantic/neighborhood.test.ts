import { afterEach, describe, expect, test, vi } from "vitest";
import type { AgenticViewOperations } from "../../../contracts/agents/agentic";
import {
  SpatialRelevanceIndexingPending,
  SpatialRelevanceQueryBusy,
  SpatialRelevanceQueryError,
  type SpatialSemanticNeighborhood,
} from "../../../contracts/relevance/spatial";
import { SpatialCandidateGeneration, SpatialNeighborhoodQueryLane } from "./candidates";
import { SpatialNeighborhoodController } from "./neighborhood";
import {
  deferred,
  flushPromises,
  neighborhoodFixture,
  requestFixture,
  sessionFixture,
  turnFixture,
} from "./testFixtures";

type Query = NonNullable<AgenticViewOperations["querySpatialSemanticNeighborhood"]>;

afterEach(() => vi.useRealTimers());

describe("view-owned semantic neighborhoods", () => {
  test("waits quietly for query admission, bounds deferrals, and cancels stale retries", async () => {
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
    expect(query).toHaveBeenCalledTimes(6); // initial attempt plus three deferrals
    expect(current.owner.problem).toBe("unavailable");
    expect(current.owner.freshness).toBe("degraded");

    current.owner.invalidate();
    await flushPromises();
    current.setActive(false);
    current.owner.release();
    await vi.advanceTimersByTimeAsync(20_000);
    expect(query).toHaveBeenCalledTimes(7);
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

  test.each(["unavailable", "permission_needed", "indexing_needs_attention"] as const)("keeps %s until a refresh proves recovery", async problem => {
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
    expect(second.requests[0]!.finish).toHaveBeenCalledOnce();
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

  test("defers startup queries until required profile work settles", async () => {
    const query = vi.fn<Query>(async () => neighborhoodFixture());
    const current = fixture(query);
    current.setProfileLoading(true);
    current.owner.refresh(current.session);
    await flushPromises();
    expect(query).not.toHaveBeenCalled();
    expect(current.owner.freshness).toBe("refreshing");
    current.setProfileLoading(false);
    current.owner.refresh(current.session);
    await flushPromises();
    expect(query).toHaveBeenCalledOnce();
    expect(current.owner.freshness).toBe("current");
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

function fixture(query: Query, lane = new SpatialNeighborhoodQueryLane()) {
  let session = sessionFixture();
  const candidates = new SpatialCandidateGeneration();
  const requests: ReturnType<typeof requestFixture>[] = [];
  const changes = vi.fn();
  let active = true;
  let profileLoading = false;
  const owner = new SpatialNeighborhoodController({
    sessionId: session.summary.sessionId,
    query,
    candidateGeneration: candidates,
    queryLane: lane,
    abortSignal: new AbortController().signal,
    isActive: () => active,
    isDisposed: () => false,
    isProfileLoading: () => profileLoading,
    getSession: () => session,
    request: () => {
      const request = requestFixture();
      requests.push(request);
      return request;
    },
    onChange: changes,
  });
  return {
    owner, session, candidates, requests, changes,
    setSession(value: typeof session) { session = value; },
    setActive(value: boolean) { active = value; },
    setProfileLoading(value: boolean) { profileLoading = value; },
  };
}
