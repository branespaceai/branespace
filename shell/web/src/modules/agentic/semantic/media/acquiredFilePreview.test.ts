import { describe, expect, test, vi } from "vitest";
import type { AgentSessionTurn } from "../../../../contracts/agents/agentic";
import { artifactFixture, deferred, requestFixture, sessionFixture, turnFixture } from "../projection/testFixtures";
import { SpatialMessagePresentationReader } from "./media";

function fixture() {
  const target = { sessionId: "current-session", turnId: "current-turn", messageBraneId: "assistant-message" };
  const acquired = (id: string, position: number) => ({
    ...artifactFixture(id), sessionId: target.sessionId, turnId: target.turnId, position,
    mediaType: "application/pdf", displayName: id + ".pdf",
  });
  const [inherited, first, second] = [acquired("inherited", 1), acquired("first", 2), acquired("second", 3)] as const;
  const earlier = turnFixture({ turnId: "previous", acceptedEventSequence: 10, attachments: [inherited] });
  const turn = turnFixture({ acquiredArtifacts: [second, inherited, first] });
  let session = sessionFixture([earlier, turn]);
  const readTurn = vi.fn(async () => turn);
  const readContent = vi.fn();
  const presentArtifact = vi.fn(async () => {});
  const reader = new SpatialMessagePresentationReader({ sessionId: target.sessionId,
    readTurn, readContent, presentArtifact, getSession: () => session, getNeighborhood: () => null,
    getFreshness: () => "unavailable", request: requestFixture });
  return { turn, earlier, first, second, readTurn, readContent, presentArtifact, reader,
    query: { target, sourceRevision: turn.revision },
    setTurn: (replacement: AgentSessionTurn) => { session = sessionFixture([earlier, replacement]); } };
}

describe("acquired files of the open conversation", () => {
  test("uses the normal viewer's first eligible acquisition only on an explicit turn action", async () => {
    const { reader, query, first, readTurn, readContent, presentArtifact } = fixture();
    expect(await reader.resolve({ ...query, maxContentBytes: 64 })).toEqual({ media: [], files: [] });
    expect(readTurn).not.toHaveBeenCalled();
    const trigger = document.createElement("button");
    expect(await reader.previewAcquiredFile({ ...query, trigger })).toBe(true);
    expect(readTurn).toHaveBeenCalledOnce();
    expect(presentArtifact).toHaveBeenCalledExactlyOnceWith(expect.objectContaining({
      sessionId: query.target.sessionId, turnId: query.target.turnId, artifact: first, trigger,
    }));
    expect(readContent).not.toHaveBeenCalled();
    expect(await reader.preview({ ...query, versionId: first.versionId })).toBe(false);
  });

  test("rejects a different session, turn, role or revision before exact lookup", async () => {
    const { query, reader, readTurn, presentArtifact } = fixture();
    for (const changed of [{ sessionId: "related" }, { turnId: "previous" }, { messageBraneId: "user-message" }]) {
      expect(await reader.previewAcquiredFile({ ...query, target: { ...query.target, ...changed } })).toBe(false);
    }
    expect(await reader.previewAcquiredFile({ ...query, sourceRevision: 99 })).toBe(false);
    const mixedFence = { ...query, sourceWatermark: 71 };
    expect(await reader.previewAcquiredFile(mixedFence)).toBe(false);
    expect(readTurn).not.toHaveBeenCalled();
    expect(presentArtifact).not.toHaveBeenCalled();
  });

  test("rejects substituted canonical targets or selectors and disappearing acquisitions", async () => {
    const { query, turn, first, reader, readTurn, presentArtifact } = fixture();
    for (const changed of [{ outputMessageId: "other" }, { turnId: "other" }, { sessionId: "other" },
      { submittedMessageId: query.target.messageBraneId }, { revision: turn.revision + 1 },
      { acquiredArtifacts: [] }, { acquiredArtifacts: [{ ...first, contentObjectId: "other" }] },
      { acquiredArtifacts: [{ ...first, turnId: "previous" }] }]) {
      readTurn.mockResolvedValueOnce({ ...turn, ...changed });
      expect(await reader.previewAcquiredFile(query)).toBe(false);
    }
    expect(presentArtifact).not.toHaveBeenCalled();
  });

  test("a current-revision change during the read prevents a stale viewer from opening", async () => {
    const { query, turn, reader, readTurn, presentArtifact, setTurn } = fixture();
    const pending = deferred<AgentSessionTurn>();
    readTurn.mockReturnValueOnce(pending.promise);
    const opening = reader.previewAcquiredFile(query);
    setTurn({ ...turn, revision: turn.revision + 1 });
    pending.resolve(turn);
    expect(await opening).toBe(false);
    expect(presentArtifact).not.toHaveBeenCalled();
  });
});
