import { SpatialCandidateCorpusMonitor } from "../../../../host/workspace/runtime/spatialCandidateCorpus";
import { createWorkspaceFixture } from "../../interactionFixtures/workspace.test.fixture";
import { keepThumbnailsOutsideViewport } from "../../interactionFixtures/thumbnailVisibility.test.fixture";
import { describe, test, vi, expect } from "vitest";
import { completedSessionTurn, completedSubmission, completedTurnForSession, SESSION_ID, sessionWithTurn, emptySession } from "../../interactionFixtures/sessions.test.fixture";
import type { AgentSessionTurn, AgenticViewOperations, ImportedLocalArtifact } from "../../../../contracts/agents/agentic";
import type { SpatialSemanticNeighborhood } from "../../../../contracts/relevance/spatial";
import { semanticNeighborhood } from "../../interactionFixtures/semantics.test.fixture";
import { waitFor } from "../../interactionFixtures/browser.test.fixture";
describe("Agentic workspace interaction boundary", () => {
  const { renderAgentic } = createWorkspaceFixture();
  keepThumbnailsOutsideViewport();


  test("resolves bounded related assistant presentations only through the current exact neighborhood target and watermark", async () => {
    const focusTurn = completedSessionTurn(
      ["Find the earlier diagram."],
      completedSubmission(),
    );
    const relatedSessionId = "3bbbbbbb-0000-4000-8000-000000000003";
    const relatedTurn = completedTurnForSession(
      relatedSessionId,
      "4bbbbbbb-0000-4000-8000-000000000004",
      "5bbbbbbb-0000-4000-8000-000000000005",
      "6bbbbbbb-0000-4000-8000-000000000006",
    );
    const content = new Blob(["related"], { type: "image/jpeg" });
    const image = {
      position: 7,
      artifactId: `brane_${"7".repeat(32)}`,
      versionId: `brane_${"8".repeat(32)}`,
      contentObjectId: "4".repeat(64),
      contentSizeBytes: content.size,
      displayName: "related.jpg",
      mediaType: content.type,
      sessionId: relatedSessionId,
      turnId: relatedTurn.turnId,
    };
    const descriptorOnlyOutputs = Array.from({ length: 6 }, (_, index) => ({
      position: index + 1,
      artifactId: `brane_${String(index + 10).padStart(32, "0")}`,
      versionId: `brane_${String(index + 20).padStart(32, "0")}`,
      contentObjectId: String(index + 1).repeat(64),
      contentSizeBytes: 1,
      displayName: `related-${index + 1}.pdf`,
      mediaType: "application/pdf",
      sessionId: relatedSessionId,
      turnId: relatedTurn.turnId,
    }));
    const exactTurn: AgentSessionTurn = {
      ...relatedTurn,
      outputArtifacts: [
        ...descriptorOnlyOutputs,
        image,
        { ...image, position: 8 },
      ],
    };
    const sourceWatermark = 41;
    const projection: SpatialSemanticNeighborhood = {
      ...semanticNeighborhood(SESSION_ID, sourceWatermark),
      state: "ready",
      focusTurnId: focusTurn.turnId,
      nodes: [
        {
          braneId: exactTurn.outputMessageId!,
          sessionId: relatedSessionId,
          turnId: exactTurn.turnId,
          role: "assistant",
          title: "Assistant",
          summary: "The earlier diagram.",
          createdAt: exactTurn.updatedAt,
          sourceEventSequence: exactTurn.latestEventSequence,
          isFocus: false,
        },
      ],
    };
    const getTurn = vi.fn<
      NonNullable<AgenticViewOperations["getAgentSessionTurn"]>
    >(async () => exactTurn);
    const getContent = vi.fn<
      NonNullable<AgenticViewOperations["getAgentSessionArtifactContent"]>
    >(async () => content);
    const { getSpatialSurface } = await renderAgentic({
      durableSession: sessionWithTurn(emptySession(), focusTurn),
      querySpatialSemanticNeighborhood: vi.fn(async () => projection),
      getAgentSessionTurn: getTurn,
      getAgentSessionArtifactContent: getContent,
    });
    const surface = getSpatialSurface();
    await waitFor(
      () => surface.getSemanticNeighborhoodFreshness() === "current",
    );
    const target = {
      sessionId: relatedSessionId,
      turnId: exactTurn.turnId,
      messageBraneId: exactTurn.outputMessageId!,
    };
    const expectedFiles = [image, ...descriptorOnlyOutputs.slice(0, 5)].map(
      (artifact) => ({
        versionId: artifact.versionId,
        displayName: artifact.displayName,
        mediaType: artifact.mediaType,
      }),
    );

    await expect(
      surface.resolveMessagePresentation({
        target,
        sourceWatermark: sourceWatermark - 1,
        maxContentBytes: 12 * 1024 * 1024,
      }),
    ).resolves.toEqual({ files: [], media: [] });
    expect(getTurn).not.toHaveBeenCalled();

    const presentation = await surface.resolveMessagePresentation({
      target,
      sourceWatermark,
      maxContentBytes: 12 * 1024 * 1024,
    });
    expect(presentation).toEqual({
      files: expectedFiles,
      media: [
        {
          versionId: image.versionId,
          displayName: image.displayName,
          mediaType: image.mediaType,
          contentSizeBytes: image.contentSizeBytes,
          content,
        },
      ],
    });
    expect(presentation.files).toHaveLength(6);
    for (const file of presentation.files) {
      expect(file).not.toHaveProperty("artifactId");
      expect(file).not.toHaveProperty("contentObjectId");
      expect(file).not.toHaveProperty("contentSizeBytes");
      expect(file).not.toHaveProperty("content");
    }
    expect(getTurn).toHaveBeenCalledTimes(1);
    expect(getTurn).toHaveBeenCalledWith({
      sessionId: relatedSessionId,
      turnId: exactTurn.turnId,
      signal: expect.any(AbortSignal),
    });
    expect(getContent).toHaveBeenCalledTimes(1);
    expect(getContent).toHaveBeenCalledWith({
      sessionId: relatedSessionId,
      turnId: exactTurn.turnId,
      artifact: image,
      signal: expect.any(AbortSignal),
    });
  });

  test("excludes inherited cross-session user attachments from message presentations", async () => {
    const focusTurn = completedSessionTurn(
      ["Find the earlier image."],
      completedSubmission(),
    );
    const relatedSessionId = "3ddddddd-0000-4000-8000-000000000003";
    const relatedTurn = completedTurnForSession(
      relatedSessionId,
      "4ddddddd-0000-4000-8000-000000000004",
      "5ddddddd-0000-4000-8000-000000000005",
      "6ddddddd-0000-4000-8000-000000000006",
    );
    const content = new Blob(["inherited"], { type: "image/png" });
    const inheritedImage: ImportedLocalArtifact & {
      readonly position: number;
    } = {
      position: 1,
      artifactId: `brane_${"d".repeat(32)}`,
      versionId: `brane_${"e".repeat(32)}`,
      contentObjectId: "7".repeat(64),
      contentSizeBytes: content.size,
      displayName: "earlier.png",
      mediaType: content.type,
    };
    const exactTurn: AgentSessionTurn = {
      ...relatedTurn,
      attachments: [inheritedImage],
    };
    const sourceWatermark = 44;
    const projection: SpatialSemanticNeighborhood = {
      ...semanticNeighborhood(SESSION_ID, sourceWatermark),
      state: "ready",
      focusTurnId: focusTurn.turnId,
      nodes: [
        {
          braneId: exactTurn.submittedMessageId,
          sessionId: relatedSessionId,
          turnId: exactTurn.turnId,
          role: "user",
          title: "You",
          summary: "A later message retaining earlier context.",
          createdAt: exactTurn.createdAt,
          sourceEventSequence: exactTurn.latestEventSequence,
          isFocus: false,
        },
      ],
    };
    const getTurn = vi.fn<
      NonNullable<AgenticViewOperations["getAgentSessionTurn"]>
    >(async () => exactTurn);
    const getContent = vi.fn<
      NonNullable<AgenticViewOperations["getAgentSessionArtifactContent"]>
    >(async () => content);
    const { getSpatialSurface } = await renderAgentic({
      durableSession: sessionWithTurn(emptySession(), focusTurn),
      querySpatialSemanticNeighborhood: vi.fn(async () => projection),
      getAgentSessionTurn: getTurn,
      getAgentSessionArtifactContent: getContent,
    });
    const surface = getSpatialSurface();
    await waitFor(
      () => surface.getSemanticNeighborhoodFreshness() === "current",
    );

    await expect(
      surface.resolveMessagePresentation({
        target: {
          sessionId: relatedSessionId,
          turnId: exactTurn.turnId,
          messageBraneId: exactTurn.submittedMessageId,
        },
        sourceWatermark,
        maxContentBytes: 12 * 1024 * 1024,
      }),
    ).resolves.toEqual({ files: [], media: [] });
    expect(getTurn).toHaveBeenCalledOnce();
    expect(getContent).not.toHaveBeenCalled();
  });

  test("discards cross-session presentation descriptors when their projection becomes stale", async () => {
    const focusTurn = completedSessionTurn(["Find media."], completedSubmission());
    const relatedSessionId = "3ccccccc-0000-4000-8000-000000000003";
    const relatedTurn = completedTurnForSession(
      relatedSessionId,
      "4ccccccc-0000-4000-8000-000000000004",
      "5ccccccc-0000-4000-8000-000000000005",
      "6ccccccc-0000-4000-8000-000000000006",
    );
    const file = {
      position: 1,
      artifactId: `brane_${"1".repeat(32)}`,
      versionId: `brane_${"2".repeat(32)}`,
      contentObjectId: "1".repeat(64),
      contentSizeBytes: 4,
      displayName: "related.txt",
      mediaType: "text/plain",
      sessionId: relatedSessionId,
      turnId: relatedTurn.turnId,
    };
    const exactTurn: AgentSessionTurn = {
      ...relatedTurn,
      outputArtifacts: [file],
    };
    const sourceWatermark = 51;
    const projection: SpatialSemanticNeighborhood = {
      ...semanticNeighborhood(SESSION_ID, sourceWatermark),
      state: "ready",
      focusTurnId: focusTurn.turnId,
      nodes: [
        {
          braneId: exactTurn.outputMessageId!,
          sessionId: relatedSessionId,
          turnId: exactTurn.turnId,
          role: "assistant",
          title: "Assistant",
          summary: "Related response.",
          createdAt: exactTurn.updatedAt,
          sourceEventSequence: exactTurn.latestEventSequence,
          isFocus: false,
        },
      ],
    };
    const corpus = new SpatialCandidateCorpusMonitor();
    const getTurn = vi.fn<
      NonNullable<AgenticViewOperations["getAgentSessionTurn"]>
    >(async () => exactTurn);
    const getContent = vi.fn<
      NonNullable<AgenticViewOperations["getAgentSessionArtifactContent"]>
    >();
    const { getSpatialSurface } = await renderAgentic({
      durableSession: sessionWithTurn(emptySession(), focusTurn),
      querySpatialSemanticNeighborhood: vi.fn(async () => projection),
      getAgentSessionTurn: getTurn,
      getAgentSessionArtifactContent: getContent,
      subscribeSpatialCandidateCorpusInvalidation: listener => corpus.subscribe(reason => listener(reason === "index_changed" ? "changed" : reason)),
    });
    const surface = getSpatialSurface();
    await waitFor(
      () => surface.getSemanticNeighborhoodFreshness() === "current",
    );
    const target = {
      sessionId: relatedSessionId,
      turnId: exactTurn.turnId,
      messageBraneId: exactTurn.outputMessageId!,
    };

    await expect(
      surface.resolveMessagePresentation({
        target,
        sourceWatermark,
        maxContentBytes: 12 * 1024 * 1024,
      }),
    ).resolves.toEqual({
      files: [
        {
          versionId: file.versionId,
          displayName: file.displayName,
          mediaType: file.mediaType,
        },
      ],
      media: [],
    });
    expect(getTurn).toHaveBeenCalledTimes(1);
    expect(getContent).not.toHaveBeenCalled();

    getTurn.mockImplementationOnce(async () => {
      corpus.markUnavailable();
      return exactTurn;
    });
    await expect(
      surface.resolveMessagePresentation({
        target,
        sourceWatermark,
        maxContentBytes: 12 * 1024 * 1024,
      }),
    ).resolves.toEqual({ files: [], media: [] });
    expect(surface.getSemanticNeighborhoodFreshness()).toBe("degraded");
    expect(getTurn).toHaveBeenCalledTimes(2);
    expect(getContent).not.toHaveBeenCalled();
  });
});
