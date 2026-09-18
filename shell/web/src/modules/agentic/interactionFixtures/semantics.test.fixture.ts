import type { SpatialSemanticNeighborhood, SpatialSemanticNeighborhoodV2 } from "../../../contracts/relevance/spatial";


export function semanticNeighborhood(
  sessionId: string,
  sourceWatermark: number,
): SpatialSemanticNeighborhood {
  return {
    schemaId: "spatial.semantic_neighborhood.v1",
    state: "empty",
    focusSessionId: sessionId,
    focusTurnId: null,
    sourceWatermark,
    providerId: "ai.branespace.spatial.local_lexical.default",
    providerPluginId: "ai.branespace.spatial.local_lexical",
    providerCapabilityName: "relevance.query",
    truncated: false,
    nodes: [],
    edges: [],
  };
}

export function pagedSemanticNeighborhood(
  sessionId: string,
  rank: number,
  targetSuffix: string,
  nextCursor: string | null,
  score: number,
): SpatialSemanticNeighborhoodV2 {
  const focusBraneId = `brane_${"1".repeat(32)}`;
  const targetBraneId = `brane_${targetSuffix.repeat(32)}`;
  return {
    schemaId: "spatial.semantic_neighborhood.v2",
    state: "ready",
    focusSessionId: sessionId,
    focusTurnId: null,
    sourceWatermark: 71,
    conversationWatermark: 71,
    providerId: "ai.branespace.spatial.local_lexical.neighborhood_v2",
    providerPluginId: "ai.branespace.spatial.local_lexical",
    providerCapabilityName: "relevance.query",
    candidateSnapshotTruncated: false,
    nextCursor,
    nodes: [
      {
        braneId: focusBraneId,
        sessionId,
        turnId: "7aaaaaaa-0000-4000-8000-000000000007",
        role: "assistant",
        title: "Focus response",
        summary: "One exact message from the active conversation.",
        createdAt: "2026-08-31T19:00:00.000Z",
        sourceEventSequence: 70,
        isFocus: true,
      },
      {
        braneId: targetBraneId,
        sessionId: `${targetSuffix.repeat(8)}-0000-4000-8000-000000000008`,
        turnId: `${targetSuffix.repeat(8)}-0000-4000-8000-000000000009`,
        role: "assistant",
        title: `Related response ${targetSuffix}`,
        summary: "One exact result from the provider-authored order.",
        createdAt: "2026-08-30T19:00:00.000Z",
        sourceEventSequence: 69 - rank,
        isFocus: false,
      },
    ],
    edges: [
      {
        sourceBraneId: focusBraneId,
        targetBraneId,
        kind: "semantic_similarity",
        score,
        rank,
      },
    ],
  };
}
