import { describe, expect, test, vi } from "vitest";
import type { AgentSessionTurn } from "../../../../contracts/agents/agentic";
import {
  SESSION_ID,
  completedSessionTurn,
  completedSubmission,
  emptySession,
  sessionWithTurn,
} from "../../interactionFixtures/sessions.test.fixture";
import { RequestScope } from "../../lifecycle/requests";
import { SpatialMessagePresentationReader } from "./media";

describe("spatial artifact preview", () => {
  test("presents only an artifact the media lane admits for the exact target", async () => {
    const baseTurn = completedSessionTurn(["Draw Ostrava in winter."], completedSubmission());
    const artifact = {
      position: 1,
      sessionId: SESSION_ID,
      turnId: baseTurn.turnId,
      artifactId: `brane_${"6".repeat(32)}`,
      versionId: `brane_${"7".repeat(32)}`,
      contentObjectId: "b".repeat(64),
      displayName: "ostrava-winter.webp",
      mediaType: "image/webp",
      contentSizeBytes: 4,
    } as const;
    const turn: AgentSessionTurn = { ...baseTurn, outputArtifacts: [artifact] };
    const session = sessionWithTurn(emptySession(), turn);
    const present = vi.fn(async () => undefined);
    const scope = new RequestScope(new AbortController().signal);
    const reader = new SpatialMessagePresentationReader({
      sessionId: SESSION_ID,
      readTurn: async () => turn,
      getSession: () => session,
      getNeighborhood: () => null,
      getFreshness: () => "unavailable",
      request: (deadlineMs) => scope.request(deadlineMs),
      presentArtifact: present,
    });
    const target = {
      sessionId: SESSION_ID,
      turnId: turn.turnId,
      messageBraneId: turn.outputMessageId!,
    };
    const trigger = document.createElement("button");

    await expect(reader.preview({
      target,
      sourceRevision: turn.revision,
      versionId: artifact.versionId,
      trigger,
    })).resolves.toBe(true);
    expect(present).toHaveBeenCalledExactlyOnceWith({
      sessionId: SESSION_ID,
      turnId: turn.turnId,
      artifact: expect.objectContaining({ versionId: artifact.versionId }),
      trigger,
    });

    // An artifact the message does not own, a stale revision, or a missing
    // fence is never shown.
    await expect(reader.preview({
      target,
      sourceRevision: turn.revision,
      versionId: `brane_${"9".repeat(32)}`,
    })).resolves.toBe(false);
    await expect(reader.preview({
      target,
      sourceRevision: turn.revision + 1,
      versionId: artifact.versionId,
    })).resolves.toBe(false);
    await expect(reader.preview({ target, versionId: artifact.versionId })).resolves.toBe(false);
    expect(present).toHaveBeenCalledOnce();

    const withoutDialog = new SpatialMessagePresentationReader({
      sessionId: SESSION_ID,
      readTurn: async () => turn,
      getSession: () => session,
      getNeighborhood: () => null,
      getFreshness: () => "unavailable",
      request: (deadlineMs) => scope.request(deadlineMs),
    });
    await expect(withoutDialog.preview({
      target,
      sourceRevision: turn.revision,
      versionId: artifact.versionId,
    })).resolves.toBe(false);
  });
});
