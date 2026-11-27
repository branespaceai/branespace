import { describe, expect, test, vi } from "vitest";
import type {
  AgenticViewOperations,
  AgentSessionTurn,
  AgentSessionView,
} from "../../../../contracts/agents/agentic";
import type {
  SpatialSemanticMediaQuery,
  SpatialSemanticNeighborhood,
  SpatialSemanticNeighborhoodFreshness,
} from "../../../../contracts/relevance/spatial";
import { SpatialMessagePresentationReader } from "./media";
import {
  artifactFixture,
  deferred,
  flushPromises,
  neighborhoodFixture,
  requestFixture,
  sessionFixture,
  turnFixture,
} from "../projection/testFixtures";

type ReadTurn = NonNullable<AgenticViewOperations["getAgentSessionTurn"]>;
type ReadContent = NonNullable<AgenticViewOperations["getAgentSessionArtifactContent"]>;

describe("exact semantic message presentation", () => {
  test.each([true, false, null, undefined])("admits related user images only with explicit origin proof (%s)", async proof => {
    const attached = { ...artifactFixture(), position: 1, isFirstAppearance: proof };
    const exact = turnFixture({ sessionId: "related-session-1", turnId: "related-turn-1",
      submittedMessageId: "related-message-1", attachments: [attached] });
    const current = fixture(vi.fn<ReadTurn>(async () => exact));
    const projection = neighborhoodFixture();
    current.setNeighborhood({ ...projection, nodes: projection.nodes.map(node => ({ ...node, role: "user" as const })) });
    const result = await current.reader.resolve(relatedQuery());
    expect(result.media).toHaveLength(proof === true ? 1 : 0);
    expect(result.files).toHaveLength(proof === true ? 1 : 0);
    expect(current.readContent).toHaveBeenCalledTimes(proof === true ? 1 : 0);
    expect(current.readTurn).toHaveBeenCalledOnce();
  });

  test("passes exact selectors and budgets to canonical reads without exposing private selectors", async () => {
    const current = fixture();
    const presentation = await current.reader.resolve(current.query);
    expect(current.readTurn).toHaveBeenCalledExactlyOnceWith({
      sessionId: "current-session",
      turnId: "current-turn",
      signal: current.requests[0]!.signal,
    });
    expect(current.readContent).toHaveBeenCalledExactlyOnceWith({
      sessionId: "current-session",
      turnId: "current-turn",
      artifact: current.turn.outputArtifacts[0],
      signal: current.requests[1]!.signal,
    });
    expect(current.deadlines).toEqual([8_000, 60_000]);
    expect(presentation.files).toEqual([{
      versionId: "image-version", displayName: "Image.png", mediaType: "image/png",
    }]);
    expect(Object.keys(presentation.media[0]!).sort()).toEqual([
      "content", "contentSizeBytes", "displayName", "mediaType", "versionId",
    ]);
    for (const request of current.requests) expect(request.finish).toHaveBeenCalledOnce();
  });

  test("keeps file descriptors at zero byte budget without reading content", async () => {
    const current = fixture();
    const presentation = await current.reader.resolve({ ...current.query, maxContentBytes: 0 });
    expect(presentation.files).toHaveLength(1);
    expect(presentation.media).toEqual([]);
    expect(current.readTurn).toHaveBeenCalledOnce();
    expect(current.readContent).not.toHaveBeenCalled();
  });

  test("rejects an exact turn whose current revision changes while it is read", async () => {
    const pending = deferred<AgentSessionTurn>();
    const current = fixture(vi.fn<ReadTurn>(() => pending.promise));
    const result = current.reader.resolve(current.query);
    current.setSession(sessionFixture([{ ...current.turn, revision: 4 }]));
    pending.resolve(current.turn);
    expect(await result).toEqual({ files: [], media: [] });
    expect(current.readContent).not.toHaveBeenCalled();
  });

  test("suppresses bytes when the selected turn changes during a content read", async () => {
    const pending = deferred<Blob>();
    const current = fixture(undefined, vi.fn<ReadContent>(() => pending.promise));
    const result = current.reader.resolve(current.query);
    await flushPromises();
    current.setSession(sessionFixture([{ ...current.turn, revision: 4 }]));
    pending.resolve(new Blob(["data"], { type: "image/png" }));
    expect(await result).toEqual({ files: [], media: [] });
    expect(current.requests[1]!.finish).toHaveBeenCalledOnce();
  });

  test("links caller cancellation to the bounded request and rejects late bytes", async () => {
    const pending = deferred<Blob>();
    const current = fixture(undefined, vi.fn<ReadContent>(() => pending.promise));
    const cancellation = new AbortController();
    const result = current.reader.resolve({ ...current.query, signal: cancellation.signal });
    const rejected = expect(result).rejects.toMatchObject({ name: "AbortError" });
    await flushPromises();
    cancellation.abort();
    expect(current.requests[1]!.signal.aborted).toBe(true);
    pending.resolve(new Blob(["data"], { type: "image/png" }));
    await rejected;
    expect(current.requests[1]!.finish).toHaveBeenCalledOnce();
    expect(current.requests[0]!.abort).not.toHaveBeenCalled();
  });

  test.each([true, false, null, undefined])(
    "uses exact first-appearance evidence (%s) for a user attachment when older history is paged out",
    async (proof) => {
      const attachment = { ...artifactFixture(), position: 0 };
      const projected = turnFixture({ attachments: [attachment] });
      const exact = turnFixture({ attachments: [{ ...attachment, isFirstAppearance: proof }] });
      const current = fixture(async () => exact);
      current.setSession({ ...sessionFixture([projected]), hasMore: true });
      const result = await current.reader.resolve({
        ...current.query,
        target: { ...current.query.target, messageBraneId: projected.submittedMessageId },
      });
      expect(current.readTurn).toHaveBeenCalledOnce();
      expect(result.files).toHaveLength(proof === true ? 1 : 0);
      expect(current.readContent).toHaveBeenCalledTimes(proof === true ? 1 : 0);
    },
  );

  test("omits an already observed attachment without another exact read", async () => {
    const current = fixture();
    const attached = turnFixture({
      attachments: [{ ...artifactFixture(), position: 0 }],
    });
    const userQuery = {
      ...current.query,
      target: { ...current.query.target, messageBraneId: attached.submittedMessageId },
    };
    const earlier = { ...attached, turnId: "earlier-turn", acceptedEventSequence: 39 };
    current.setSession(sessionFixture([earlier, attached]));
    expect(await current.reader.resolve(userQuery)).toEqual({ files: [], media: [] });
    expect(current.readTurn).not.toHaveBeenCalled();
  });

  test("rejects cross-session user attachments when the exact read does not prove their message", async () => {
    const current = fixture();
    const projection = neighborhoodFixture();
    current.setNeighborhood({
      ...projection,
      nodes: projection.nodes.map((node) => node.isFocus ? node : { ...node, role: "user" }),
    });
    expect(await current.reader.resolve(relatedQuery())).toEqual({ files: [], media: [] });
    expect(current.readTurn).toHaveBeenCalledOnce();
    expect(current.readContent).not.toHaveBeenCalled();
  });

  test("requires exact projection object and current freshness after a related read", async () => {
    const pending = deferred<AgentSessionTurn>();
    const current = fixture(vi.fn<ReadTurn>(() => pending.promise));
    const projection = neighborhoodFixture();
    current.setNeighborhood(projection);
    const result = current.reader.resolve(relatedQuery());
    current.setNeighborhood({ ...projection });
    pending.resolve(turnFixture({
      sessionId: "related-session-1", turnId: "related-turn-1",
      outputMessageId: "related-message-1",
    }));
    expect(await result).toEqual({ files: [], media: [] });
    expect(current.readContent).not.toHaveBeenCalled();

    current.setFreshness("degraded");
    expect(await current.reader.resolve(relatedQuery())).toEqual({ files: [], media: [] });
    expect(current.readTurn).toHaveBeenCalledOnce();
  });

  test("rejects inconsistent selector fences and mismatched canonical bytes", async () => {
    const current = fixture(undefined, vi.fn<ReadContent>(async () => new Blob(["wrong"], { type: "image/png" })));
    await expect(current.reader.resolve({ ...current.query, sourceWatermark: 71 }))
      .rejects.toThrow("freshness fence is invalid");
    await expect(current.reader.resolve(current.query)).rejects.toThrow("exact durable selector");
    expect(current.requests[1]!.finish).toHaveBeenCalledOnce();
  });
});

function relatedQuery(): SpatialSemanticMediaQuery {
  return {
    target: { sessionId: "related-session-1", turnId: "related-turn-1", messageBraneId: "related-message-1" },
    sourceWatermark: 71,
    maxContentBytes: 4,
  };
}

function fixture(readTurnOverride?: ReadTurn, readContentOverride?: ReadContent) {
  const turn = turnFixture({
    outputArtifacts: [{
      ...artifactFixture(), position: 0, sessionId: "current-session", turnId: "current-turn",
    }]
  });
  let session: AgentSessionView = sessionFixture([turn]);
  let neighborhood: SpatialSemanticNeighborhood | null = null;
  let freshness: SpatialSemanticNeighborhoodFreshness = "current";
  const readTurn = vi.fn<ReadTurn>(readTurnOverride ?? (async () => turn));
  const readContent = vi.fn<ReadContent>(readContentOverride ?? (async () => new Blob(["data"], { type: "image/png" })));
  const requests: ReturnType<typeof requestFixture>[] = [];
  const deadlines: number[] = [];
  const reader = new SpatialMessagePresentationReader({
    sessionId: session.summary.sessionId,
    readTurn, readContent,
    getSession: () => session,
    getNeighborhood: () => neighborhood,
    getFreshness: () => freshness,
    request: (deadlineMs) => {
      deadlines.push(deadlineMs);
      const request = requestFixture();
      requests.push(request);
      return request;
    },
  });
  const query: SpatialSemanticMediaQuery = {
    target: { sessionId: turn.sessionId, turnId: turn.turnId, messageBraneId: turn.outputMessageId! },
    sourceRevision: turn.revision,
    maxContentBytes: 4,
  };
  return {
    reader, turn, query, requests, deadlines, readTurn, readContent,
    setSession(value: AgentSessionView) { session = value; },
    setNeighborhood(value: SpatialSemanticNeighborhood) { neighborhood = value; },
    setFreshness(value: SpatialSemanticNeighborhoodFreshness) { freshness = value; },
  };
}
