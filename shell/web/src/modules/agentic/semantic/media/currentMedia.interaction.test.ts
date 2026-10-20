import { createWorkspaceFixture } from "../../interactionFixtures/workspace.test.fixture";
import { keepThumbnailsOutsideViewport } from "../../interactionFixtures/thumbnailVisibility.test.fixture";
import { describe, test, vi, expect } from "vitest";
import { completedSessionTurn, completedSubmission, SESSION_ID, sessionWithTurn, emptySession } from "../../interactionFixtures/sessions.test.fixture";
import type { ImportedLocalArtifact, AgentSessionTurn, AgenticViewOperations, AgentSessionView } from "../../../../contracts/agents/agentic";
import { waitForAbort, waitFor } from "../../interactionFixtures/browser.test.fixture";
describe("Agentic workspace interaction boundary", () => {
  const { renderAgentic } = createWorkspaceFixture();
  keepThumbnailsOutsideViewport();


  test("resolves bounded message presentations for exact current user and image-only assistant messages", async () => {
    vi.stubGlobal(
      "IntersectionObserver",
      class {
        readonly root = null;
        readonly rootMargin = "";
        readonly thresholds: readonly number[] = [];
        disconnect(): void {}
        observe(): void {}
        takeRecords(): readonly IntersectionObserverEntry[] { return []; }
        unobserve(): void {}
      },
    );
    const base = completedSessionTurn([], completedSubmission());
    const userContent = new Blob(["user"], { type: "image/png" });
    const assistantContent = new Blob(["answer"], { type: "image/webp" });
    const unsafeContent = new Blob(["<svg/>"], { type: "image/svg+xml" });
    const parameterizedContent = new Blob(["png"], {
      type: "image/png; charset=binary",
    });
    const userImage: ImportedLocalArtifact & { readonly position: number } = {
      position: 1,
      artifactId: `brane_${"1".repeat(32)}`,
      versionId: `brane_${"2".repeat(32)}`,
      contentObjectId: "1".repeat(64),
      contentSizeBytes: userContent.size,
      displayName: "question.png",
      mediaType: userContent.type,
    };
    const unsafeImage: ImportedLocalArtifact & { readonly position: number } = {
      position: 2,
      artifactId: `brane_${"3".repeat(32)}`,
      versionId: `brane_${"4".repeat(32)}`,
      contentObjectId: "2".repeat(64),
      contentSizeBytes: unsafeContent.size,
      displayName: "unsafe.svg",
      mediaType: unsafeContent.type,
    };
    const parameterizedImage: ImportedLocalArtifact & {
      readonly position: number;
    } = {
      position: 3,
      artifactId: `brane_${"b".repeat(32)}`,
      versionId: `brane_${"c".repeat(32)}`,
      contentObjectId: "6".repeat(64),
      contentSizeBytes: parameterizedContent.size,
      displayName: "parameterized.png",
      mediaType: parameterizedContent.type,
    };
    const assistantImage = {
      position: 1,
      artifactId: `brane_${"5".repeat(32)}`,
      versionId: `brane_${"6".repeat(32)}`,
      contentObjectId: "3".repeat(64),
      contentSizeBytes: assistantContent.size,
      displayName: "answer.webp",
      mediaType: assistantContent.type,
      sessionId: SESSION_ID,
      turnId: base.turnId,
    };
    const turn: AgentSessionTurn = {
      ...base,
      submittedTextBlocks: [],
      attachments: [userImage, unsafeImage, parameterizedImage],
      outputTextBlocks: [],
      outputArtifacts: [assistantImage],
    };
    const getContent = vi.fn<
      NonNullable<AgenticViewOperations["getAgentSessionArtifactContent"]>
    >(async ({ artifact }) =>
      artifact.versionId === userImage.versionId
        ? userContent
        : assistantContent,
    );
    const getTurn = vi.fn<
      NonNullable<AgenticViewOperations["getAgentSessionTurn"]>
    >(async () => turn);
    const { getSpatialSurface } = await renderAgentic({
      durableSession: sessionWithTurn(emptySession(), turn),
      getAgentSessionTurn: getTurn,
      getAgentSessionArtifactContent: getContent,
    });
    const surface = getSpatialSurface();
    const items = surface.getItems();
    const user = items.find((item) => item.braneId === turn.submittedMessageId);
    const assistant = items.find(
      (item) => item.braneId === turn.outputMessageId,
    );

    expect(surface.apiVersion).toBe(3);
    expect(user?.target).toBeDefined();
    expect(assistant?.target).toBeDefined();
    const userPresentation = await surface.resolveMessagePresentation({
      target: user!.target!,
      sourceRevision: user!.sourceRevision,
      maxContentBytes: 12 * 1024 * 1024,
    });
    const assistantPresentation = await surface.resolveMessagePresentation({
      target: assistant!.target!,
      sourceRevision: assistant!.sourceRevision,
      maxContentBytes: 12 * 1024 * 1024,
      maxItems: 1,
    });

    expect(userPresentation).toEqual({
      files: [userImage, unsafeImage, parameterizedImage].map((artifact) => ({
        versionId: artifact.versionId,
        displayName: artifact.displayName,
        mediaType: artifact.mediaType,
      })),
      media: [
        {
          versionId: userImage.versionId,
          displayName: userImage.displayName,
          mediaType: userImage.mediaType,
          contentSizeBytes: userImage.contentSizeBytes,
          content: userContent,
        },
      ],
    });
    expect(assistantPresentation).toEqual({
      files: [
        {
          versionId: assistantImage.versionId,
          displayName: assistantImage.displayName,
          mediaType: assistantImage.mediaType,
        },
      ],
      media: [
        {
          versionId: assistantImage.versionId,
          displayName: assistantImage.displayName,
          mediaType: assistantImage.mediaType,
          contentSizeBytes: assistantImage.contentSizeBytes,
          content: assistantContent,
        },
      ],
    });
    expect(userPresentation.media[0]).not.toHaveProperty("contentObjectId");
    expect(getTurn).toHaveBeenCalledTimes(2);
    expect(getContent).toHaveBeenNthCalledWith(1, {
      sessionId: SESSION_ID,
      turnId: turn.turnId,
      artifact: userImage,
      signal: expect.any(AbortSignal),
    });
    expect(getContent).toHaveBeenNthCalledWith(2, {
      sessionId: SESSION_ID,
      turnId: turn.turnId,
      artifact: assistantImage,
      signal: expect.any(AbortSignal),
    });
  });

  test("releases six safe raster previews from one exact assistant message", async () => {
    const base = completedSessionTurn(
      ["Create six reference images."],
      completedSubmission(),
    );
    const content = new Blob(["image"], { type: "image/png" });
    const versionCharacters = ["a", "b", "c", "d", "e", "f"] as const;
    const images = versionCharacters.map((character, index) => ({
      position: index + 1,
      artifactId: `brane_${String(index + 1).repeat(32)}`,
      versionId: `brane_${character.repeat(32)}`,
      contentObjectId: String(index + 1).repeat(64),
      contentSizeBytes: content.size,
      displayName: `reference-${index + 1}.png`,
      mediaType: content.type,
      sessionId: SESSION_ID,
      turnId: base.turnId,
    }));
    const turn: AgentSessionTurn = {
      ...base,
      outputArtifacts: images,
    };
    const getContent = vi.fn<
      NonNullable<AgenticViewOperations["getAgentSessionArtifactContent"]>
    >(async () => content);
    const { getSpatialSurface } = await renderAgentic({
      durableSession: sessionWithTurn(emptySession(), turn),
      getAgentSessionTurn: vi.fn(async () => turn),
      getAgentSessionArtifactContent: getContent,
    });
    const surface = getSpatialSurface();
    const assistant = surface.getItems().find(
      (item) => item.braneId === turn.outputMessageId,
    );

    const presentation = await surface.resolveMessagePresentation({
      target: assistant!.target!,
      sourceRevision: assistant!.sourceRevision,
      maxContentBytes: 12 * 1024 * 1024,
    });

    expect(presentation.files).toHaveLength(6);
    expect(presentation.media).toHaveLength(6);
    expect(presentation.media.map((item) => item.displayName)).toEqual(
      images.map((image) => image.displayName),
    );
    expect(getContent).toHaveBeenCalledTimes(6);
  });

  test("re-reads exact current descriptor-only assistant output without reading file bytes", async () => {
    const base = completedSessionTurn(["Create a report."], completedSubmission());
    const report = {
      position: 1,
      artifactId: `brane_${"d".repeat(32)}`,
      versionId: `brane_${"e".repeat(32)}`,
      contentObjectId: "7".repeat(64),
      contentSizeBytes: 2_048,
      displayName: "report.pdf",
      mediaType: "application/pdf",
      sessionId: SESSION_ID,
      turnId: base.turnId,
    };
    const turn: AgentSessionTurn = {
      ...base,
      outputTextBlocks: [],
      outputArtifacts: [report],
    };
    const getTurn = vi.fn<
      NonNullable<AgenticViewOperations["getAgentSessionTurn"]>
    >(async () => turn);
    const getContent = vi.fn<
      NonNullable<AgenticViewOperations["getAgentSessionArtifactContent"]>
    >();
    const { getSpatialSurface } = await renderAgentic({
      durableSession: sessionWithTurn(emptySession(), turn),
      getAgentSessionTurn: getTurn,
      getAgentSessionArtifactContent: getContent,
    });
    const surface = getSpatialSurface();
    const assistant = surface.getItems().find(
      (item) => item.braneId === turn.outputMessageId,
    );

    await expect(surface.resolveMessagePresentation({
      target: assistant!.target!,
      sourceRevision: assistant!.sourceRevision,
      maxContentBytes: 0,
      maxItems: 0,
    })).resolves.toEqual({
      files: [{
        versionId: report.versionId,
        displayName: report.displayName,
        mediaType: report.mediaType,
      }],
      media: [],
    });
    expect(getTurn).toHaveBeenCalledOnce();
    expect(getContent).not.toHaveBeenCalled();
  });

  test("excludes inherited current-user attachments before an exact turn read", async () => {
    const base = completedSessionTurn(["First message."], completedSubmission());
    const attachment: ImportedLocalArtifact & { readonly position: number } = {
      position: 1,
      artifactId: `brane_${"f".repeat(32)}`,
      versionId: `brane_${"1".repeat(32)}`,
      contentObjectId: "8".repeat(64),
      contentSizeBytes: 512,
      displayName: "context.pdf",
      mediaType: "application/pdf",
    };
    const first: AgentSessionTurn = {
      ...base,
      attachments: [attachment],
    };
    const second: AgentSessionTurn = {
      ...base,
      turnId: "7aaaaaaa-0000-4000-8000-000000000007",
      submittedMessageId: "8aaaaaaa-0000-4000-8000-000000000008",
      outputMessageId: "9aaaaaaa-0000-4000-8000-000000000009",
      submittedTextBlocks: ["Follow-up message."],
      attachments: [attachment],
      acceptedEventSequence: first.acceptedEventSequence + 10,
      latestEventSequence: first.latestEventSequence + 10,
      createdAt: "2026-08-22T10:02:00.000Z",
      updatedAt: "2026-08-22T10:02:02.000Z",
      startedAt: "2026-08-22T10:02:01.000Z",
      terminalAt: "2026-08-22T10:02:02.000Z",
    };
    const empty = emptySession();
    const view: AgentSessionView = {
      summary: {
        ...empty.summary,
        title: "First message.",
        updatedAt: second.updatedAt,
        turnCount: 2,
        latestTurnId: second.turnId,
        latestTurnState: second.state,
      },
      turns: [first, second],
      hasMore: false,
      nextCursor: null,
    };
    const getTurn = vi.fn<
      NonNullable<AgenticViewOperations["getAgentSessionTurn"]>
    >(async () => second);
    const { getSpatialSurface } = await renderAgentic({
      durableSession: view,
      getAgentSessionTurn: getTurn,
    });
    const surface = getSpatialSurface();
    const laterUser = surface.getItems().find(
      (item) => item.braneId === second.submittedMessageId,
    );

    await expect(surface.resolveMessagePresentation({
      target: laterUser!.target!,
      sourceRevision: laterUser!.sourceRevision,
      maxContentBytes: 0,
      maxItems: 0,
    })).resolves.toEqual({ files: [], media: [] });
    expect(getTurn).not.toHaveBeenCalled();
  });

  test("fences current message media by the exact turn revision as output arrives", async () => {
    const initialTurn = completedSessionTurn(
      ["Create an image."],
      completedSubmission(),
    );
    const initialSession = sessionWithTurn(emptySession(), initialTurn);
    const content = new Blob(["later-image"], { type: "image/png" });
    const image = {
      position: 1,
      artifactId: `brane_${"9".repeat(32)}`,
      versionId: `brane_${"a".repeat(32)}`,
      contentObjectId: "5".repeat(64),
      contentSizeBytes: content.size,
      displayName: "later.png",
      mediaType: content.type,
      sessionId: SESSION_ID,
      turnId: initialTurn.turnId,
    };
    const revisedTurn: AgentSessionTurn = {
      ...initialTurn,
      revision: initialTurn.revision + 1,
      outputArtifacts: [image],
      latestEventSequence: initialTurn.latestEventSequence + 1,
      updatedAt: "2026-08-22T10:01:03.000Z",
    };
    let exactTurn = initialTurn;
    let publish: ((snapshot: AgentSessionView) => void) | undefined;
    const stream = vi.fn<
      NonNullable<AgenticViewOperations["streamAgentSession"]>
    >(async ({ onSnapshot, signal }) => {
      publish = onSnapshot;
      await waitForAbort(signal);
    });
    const getContent = vi.fn<
      NonNullable<AgenticViewOperations["getAgentSessionArtifactContent"]>
    >(async () => content);
    const { getSpatialSurface } = await renderAgentic({
      durableSession: initialSession,
      streamAgentSession: stream,
      getAgentSessionTurn: vi.fn(async () => exactTurn),
      getAgentSessionArtifactContent: getContent,
    });
    const surface = getSpatialSurface();
    await waitFor(() => publish !== undefined);
    const initialItem = surface
      .getItems()
      .find((item) => item.braneId === initialTurn.outputMessageId)!;

    expect(initialItem.sourceRevision).toBe(initialTurn.revision);
    await expect(
      surface.resolveMessagePresentation({
        target: initialItem.target!,
        sourceRevision: initialItem.sourceRevision,
        maxContentBytes: 12 * 1024 * 1024,
      }),
    ).resolves.toEqual({ files: [], media: [] });
    expect(getContent).not.toHaveBeenCalled();

    exactTurn = revisedTurn;
    publish?.(sessionWithTurn(emptySession(), revisedTurn));
    await waitFor(
      () =>
        surface
          .getItems()
          .find((item) => item.braneId === revisedTurn.outputMessageId)
          ?.sourceRevision === revisedTurn.revision,
    );
    const revisedItem = surface
      .getItems()
      .find((item) => item.braneId === revisedTurn.outputMessageId)!;
    await expect(
      surface.resolveMessagePresentation({
        target: revisedItem.target!,
        sourceRevision: revisedItem.sourceRevision,
        maxContentBytes: 12 * 1024 * 1024,
      }),
    ).resolves.toEqual({
      files: [
        {
          versionId: image.versionId,
          displayName: image.displayName,
          mediaType: image.mediaType,
        },
      ],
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
    const contentReadsAtCurrentRevision = getContent.mock.calls.length;
    expect(contentReadsAtCurrentRevision).toBeGreaterThanOrEqual(1);
    await expect(
      surface.resolveMessagePresentation({
        target: revisedItem.target!,
        sourceRevision: initialTurn.revision,
        maxContentBytes: 12 * 1024 * 1024,
      }),
    ).resolves.toEqual({ files: [], media: [] });
    expect(getContent).toHaveBeenCalledTimes(contentReadsAtCurrentRevision);
  });
});
