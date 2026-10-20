import { afterEach, describe, expect, test } from "vitest";

import type {
  AgentSessionTurn,
  AgentSessionView,
} from "../../../../contracts/agents/agentic";
import { collectSpatialItems } from "./items";
import { renderAgentSession } from "../../sessions/presentation";
import { buildWorkspace } from "../../workspace/view";

const SESSION_ID = "00000000-0000-4000-8000-000000000001";

describe("agentic spatial primary projection", () => {
  afterEach(() => document.body.replaceChildren());

  test("keeps the latest 50 durable messages as exact long-session anchors", () => {
    const turns = Array.from({ length: 30 }, (_, index) => completedTurn(index));
    const elements = buildWorkspace("long-session-spatial-window");
    document.body.append(elements.root);

    renderAgentSession(elements, sessionView(turns));
    const items = collectSpatialItems(elements, SESSION_ID);
    const expectedBraneIds = turns
      .flatMap((turn) => [turn.submittedMessageId, turn.outputMessageId])
      .filter((id): id is string => id !== null)
      .slice(-50);

    expect(items).toHaveLength(50);
    expect(items.map((item) => item.braneId)).toEqual(expectedBraneIds);
    expect(items[0]?.braneId).toBe(turns[5]?.submittedMessageId);
    expect(items.at(-1)?.braneId).toBe(turns.at(-1)?.outputMessageId);
    expect(items.map((item) => item.braneId)).not.toContain(
      turns[4]?.outputMessageId,
    );
    expect(items.at(-1)?.target).toEqual({
      sessionId: SESSION_ID,
      turnId: turns.at(-1)?.turnId,
      messageBraneId: turns.at(-1)?.outputMessageId,
    });
    expect(items.at(-1)?.sourceRevision).toBe(turns.at(-1)?.revision);
    expect(
      items.every(
        (item) =>
          item.braneId !== undefined &&
          item.braneId === item.element.dataset.spatialId,
      ),
    ).toBe(true);
  });

  test("retains an exact older semantic-lineage message inside the bounded primary window", () => {
    const turns = Array.from({ length: 40 }, (_, index) => completedTurn(index));
    const elements = buildWorkspace("long-session-semantic-lineage");
    document.body.append(elements.root);

    renderAgentSession(elements, sessionView(turns));
    const oldTopicBraneId = turns[2]!.submittedMessageId;
    const items = collectSpatialItems(elements, SESSION_ID, [oldTopicBraneId]);

    expect(items).toHaveLength(51);
    expect(items.map((item) => item.braneId)).toContain(oldTopicBraneId);
    expect(items.at(-1)?.braneId).toBe(turns.at(-1)?.outputMessageId);
    expect(items.map((item) => item.braneId)).not.toContain(
      turns[14]?.outputMessageId,
    );
  });

  test("keeps image-only assistant output and user attachments as exact message targets", () => {
    const base = completedTurn(1);
    const userImage = {
      position: 1,
      artifactId: durableId("8", 1),
      versionId: durableId("9", 1),
      contentObjectId: "a".repeat(64),
      contentSizeBytes: 1_024,
      displayName: "input.png",
      mediaType: "image/png",
    };
    const outputImage = {
      ...userImage,
      artifactId: durableId("a", 1),
      versionId: durableId("b", 1),
      displayName: "answer.webp",
      mediaType: "image/webp",
      sessionId: SESSION_ID,
      turnId: base.turnId,
    };
    const userFile = {
      ...userImage,
      artifactId: durableId("c", 1),
      versionId: durableId("d", 1),
      displayName: "notes.txt",
      mediaType: "text/plain",
    };
    const outputFile = {
      ...outputImage,
      artifactId: durableId("e", 1),
      versionId: durableId("f", 1),
      displayName: "brief.pdf",
      mediaType: "application/pdf",
    };
    const turn: AgentSessionTurn = {
      ...base,
      submittedTextBlocks: [],
      attachments: [userImage, userFile],
      outputTextBlocks: [],
      outputArtifacts: [outputImage, outputFile],
    };
    const elements = buildWorkspace("image-only-spatial-message");
    document.body.append(elements.root);

    renderAgentSession(elements, sessionView([turn]));
    const items = collectSpatialItems(elements, SESSION_ID);

    expect(items).toHaveLength(2);
    expect(items[0]).toMatchObject({
      braneId: turn.submittedMessageId,
      summary: "Attached image: input.png",
      target: {
        sessionId: SESSION_ID,
        turnId: turn.turnId,
        messageBraneId: turn.submittedMessageId,
      },
    });
    expect(items[1]).toMatchObject({
      braneId: turn.outputMessageId,
      summary: "Created image: answer.webp",
      target: {
        sessionId: SESSION_ID,
        turnId: turn.turnId,
        messageBraneId: turn.outputMessageId,
      },
    });
    expect(items[0]).not.toHaveProperty("files");
    expect(items[1]).not.toHaveProperty("files");
  });

  test("keeps a non-raster file metadata-only without treating it as raster media", () => {
    const base = completedTurn(2);
    const turn: AgentSessionTurn = {
      ...base,
      outputTextBlocks: [],
      outputArtifacts: [
        {
          position: 1,
          artifactId: durableId("a", 2),
          versionId: durableId("b", 2),
          contentObjectId: "b".repeat(64),
          contentSizeBytes: 1_024,
          displayName: "vector.svg",
          mediaType: "image/svg+xml",
          sessionId: SESSION_ID,
          turnId: base.turnId,
        },
      ],
    };
    const elements = buildWorkspace("unsafe-image-spatial-message");
    document.body.append(elements.root);

    renderAgentSession(elements, sessionView([turn]));
    const items = collectSpatialItems(elements, SESSION_ID);

    expect(items).toHaveLength(2);
    expect(items[1]).toMatchObject({
      braneId: turn.outputMessageId,
      summary: "Created file: vector.svg",
    });
    expect(items[1]).not.toHaveProperty("files");
  });
});

function completedTurn(index: number): AgentSessionTurn {
  const createdAt = new Date(Date.UTC(2026, 7, 24, 10, index)).toISOString();
  const updatedAt = new Date(
    Date.UTC(2026, 7, 24, 10, index, 2),
  ).toISOString();
  return {
    turnId: durableId("1", index),
    sessionId: SESSION_ID,
    state: "completed",
    revision: 3,
    selection: {
      presetId: `preset_${"a".repeat(32)}`,
      presetRevision: `rev_${"b".repeat(32)}`,
      presetDisplayName: "Local test profile",
      agentProviderId: "ai.branespace.core.agentic_engine.agent_run",
      agentProviderPluginId: "ai.branespace.core.agentic_engine",
      modelProviderId: "ai.branespace.provider.test.default",
      modelProviderPluginId: "ai.branespace.provider.test",
      modelId: "test-model",
    },
    submittedMessageId: durableId("2", index),
    submittedTextBlocks: [`Question ${index}`],
    submittedContentError: null,
    attachments: [],
    attachmentEgressConfirmed: false,
    outputMessageId: durableId("3", index),
    outputTextBlocks: [`Answer ${index}`],
    outputContentError: null,
    outputArtifacts: [],
    outputArtifactsError: null,
    agentRunInvocationId: durableId("4", index),
    jobId: durableId("5", index),
    runId: durableId("6", index),
    moveId: durableId("7", index),
    reasonCode: "completed",
    reason: "Agent run completed.",
    providerFailureCode: null,
    acceptedEventSequence: index * 3 + 1,
    latestEventSequence: index * 3 + 3,
    createdAt,
    updatedAt,
    startedAt: createdAt,
    terminalAt: updatedAt,
  };
}

function sessionView(turns: readonly AgentSessionTurn[]): AgentSessionView {
  const latest = turns.at(-1);
  return {
    summary: {
      sessionId: SESSION_ID,
      title: "Long durable conversation",
      createdAt: turns[0]?.createdAt ?? "2026-08-24T10:00:00.000Z",
      updatedAt: latest?.updatedAt ?? "2026-08-24T10:00:00.000Z",
      turnCount: turns.length,
      latestTurnId: latest?.turnId ?? null,
      latestTurnState: latest?.state ?? null,
      activeTurnId: null,
      activeTurnState: null,
      archived: false,
      revision: turns.length,
    },
    turns,
    hasMore: false,
    nextCursor: null,
  };
}

function durableId(namespace: string, index: number): string {
  return `${namespace.repeat(8)}-0000-4000-8000-${index
    .toString(16)
    .padStart(12, "0")}`;
}
