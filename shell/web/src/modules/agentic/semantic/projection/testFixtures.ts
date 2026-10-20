import { vi } from "vitest";
import type {
  AgentSessionTurn,
  AgentSessionView,
  ImportedLocalArtifact,
} from "../../../../contracts/agents/agentic";
import type { SpatialSemanticNeighborhoodV2 } from "../../../../contracts/relevance/spatial";

export function turnFixture(
  values: Partial<AgentSessionTurn> = {},
): AgentSessionTurn {
  return {
    sessionId: "current-session",
    turnId: "current-turn",
    state: "completed",
    revision: 3,
    selection: {
      presetId: "preset",
      presetRevision: "revision",
      presetDisplayName: "Profile",
      agentProviderId: "agent-provider",
      agentProviderPluginId: "agent-plugin",
      modelProviderId: "model-provider",
      modelProviderPluginId: "model-plugin",
      modelId: "model",
    },
    submittedMessageId: "user-message",
    submittedTextBlocks: ["Question"],
    submittedContentError: null,
    attachments: [],
    attachmentEgressConfirmed: false,
    outputMessageId: "assistant-message",
    outputTextBlocks: ["Answer"],
    outputContentError: null,
    outputArtifacts: [],
    outputArtifactsError: null,
    agentRunInvocationId: null,
    jobId: null,
    runId: null,
    moveId: null,
    reasonCode: "completed",
    reason: "Completed",
    providerFailureCode: null,
    acceptedEventSequence: 40,
    latestEventSequence: 42,
    createdAt: "2026-09-18T10:00:00.000Z",
    updatedAt: "2026-09-18T10:00:02.000Z",
    startedAt: "2026-09-18T10:00:01.000Z",
    terminalAt: "2026-09-18T10:00:02.000Z",
    ...values,
  };
}

export function sessionFixture(
  turns: readonly AgentSessionTurn[] = [turnFixture()],
): AgentSessionView {
  const latest = turns.at(-1);
  return {
    summary: {
      sessionId: latest?.sessionId ?? "current-session",
      title: "Current conversation",
      createdAt: "2026-09-18T10:00:00.000Z",
      updatedAt: "2026-09-18T10:00:02.000Z",
      turnCount: turns.length,
      latestTurnId: latest?.turnId ?? null,
      latestTurnState: latest?.state ?? null,
      activeTurnId: null,
      activeTurnState: null,
      archived: false,
      revision: 3,
    },
    turns,
    hasMore: false,
    nextCursor: null,
  };
}

export function neighborhoodFixture(
  rank = 1,
  nextCursor: string | null = "next-page",
): SpatialSemanticNeighborhoodV2 {
  const targetId = `related-message-${rank}`;
  return {
    schemaId: "spatial.semantic_neighborhood.v2",
    state: "ready",
    focusSessionId: "current-session",
    focusTurnId: null,
    sourceWatermark: 71,
    conversationWatermark: 71,
    providerId: "provider",
    providerPluginId: "provider-plugin",
    providerCapabilityName: "relevance.query",
    candidateSnapshotTruncated: false,
    nextCursor,
    nodes: [
      {
        braneId: "assistant-message",
        sessionId: "current-session",
        turnId: "current-turn",
        role: "assistant",
        title: "Focus",
        summary: "Focus answer",
        createdAt: "2026-09-18T10:00:00.000Z",
        sourceEventSequence: 42,
        isFocus: true,
      },
      {
        braneId: targetId,
        sessionId: `related-session-${rank}`,
        turnId: `related-turn-${rank}`,
        role: "assistant",
        title: "Related",
        summary: "Related answer",
        createdAt: "2026-09-18T09:00:00.000Z",
        sourceEventSequence: 30 - rank,
        isFocus: false,
      },
    ],
    edges: [{
      sourceBraneId: "assistant-message",
      targetBraneId: targetId,
      kind: "semantic_similarity",
      score: 1 / rank,
      rank,
    }],
  };
}

export function artifactFixture(versionId = "image-version"): ImportedLocalArtifact {
  return {
    artifactId: "artifact",
    versionId,
    contentObjectId: "content-object",
    contentSizeBytes: 4,
    displayName: "Image.png",
    mediaType: "image/png",
  };
}

export function requestFixture() {
  const controller = new AbortController();
  return {
    signal: controller.signal,
    abort: vi.fn(() => controller.abort()),
    finish: vi.fn(),
  };
}

export function deferred<T>() {
  let resolve!: (value: T) => void;
  let reject!: (reason: unknown) => void;
  const promise = new Promise<T>((resolveValue, rejectValue) => {
    resolve = resolveValue;
    reject = rejectValue;
  });
  return { promise, resolve, reject };
}

export async function flushPromises(): Promise<void> {
  for (let index = 0; index < 8; index += 1) await Promise.resolve();
}
