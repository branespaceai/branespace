import {
  SPATIAL_LOCAL_LEXICAL_PROVIDER_ID,
  SPATIAL_SEMANTIC_NEIGHBORHOOD_CAPABILITY,
  SPATIAL_SEMANTIC_NEIGHBORHOOD_SCHEMA_ID,
  SPATIAL_SEMANTIC_NEIGHBORHOOD_V2_SCHEMA_ID,
  type AgenticSpatialSurfaceV3,
  type SpatialSemanticItem,
  type SpatialSemanticNavigationTarget,
  type SpatialSemanticNeighborhood,
  type SpatialSemanticNeighborhoodFreshness,
  type SpatialSemanticNeighborhoodNode,
  type SpatialSemanticRecordNeighborhood
} from "../../../contracts/relevance/spatial";
import { compareOpaqueSpatialIds } from "../scene/geometry/spatialIdentityOrder";
const MAX_SPATIAL_ITEMS = 64;
const MAX_IDENTITY_LENGTH = 255;
const MAX_TITLE_LENGTH = 160;
const MAX_NEIGHBOR_TITLE_LENGTH = 256;
const MAX_SUMMARY_LENGTH = 280;
const MAX_NEIGHBORHOOD_FOCUS_NODES = 16;
const MAX_NEIGHBORHOOD_NODES = 512;
const MAX_NEIGHBORHOOD_EDGES = 256;

export function requireSpatialSurface(value: unknown): AgenticSpatialSurfaceV3 {
  if (
    value === null ||
    typeof value !== "object" ||
    (value as Partial<AgenticSpatialSurfaceV3>).apiVersion !== 3 ||
    typeof (value as Partial<AgenticSpatialSurfaceV3>).viewId !== "string" ||
    !((value as Partial<AgenticSpatialSurfaceV3>).readerRoot instanceof HTMLElement) ||
    !((value as Partial<AgenticSpatialSurfaceV3>).composerRoot instanceof HTMLElement) ||
    typeof (value as Partial<AgenticSpatialSurfaceV3>).getItems !== "function" ||
    typeof (value as Partial<AgenticSpatialSurfaceV3>).getSemanticNeighborhood !==
      "function" ||
    typeof (value as Partial<AgenticSpatialSurfaceV3>)
      .getSemanticNeighborhoodFreshness !== "function" ||
    typeof (value as Partial<AgenticSpatialSurfaceV3>)
      .resolveMessagePresentation !== "function" ||
    typeof (value as Partial<AgenticSpatialSurfaceV3>).navigateToTarget !==
      "function" ||
    typeof (value as Partial<AgenticSpatialSurfaceV3>).subscribe !== "function"
  ) {
    throw new TypeError("Agentic spatial surface contract is invalid.");
  }
  return value as AgenticSpatialSurfaceV3;
}

/**
 * Preserves provider-owned rank while asking Agentic for only exact rendered
 * lineage anchors. Message and record scores are not comparable, so equal
 * rank ordinals are interleaved by lane within the ordinary primary bound.
 */
export function semanticLineageSourceBraneIds(
  messageNeighborhood: SpatialSemanticNeighborhood | null,
  recordNeighborhood: SpatialSemanticRecordNeighborhood | null,
): readonly string[] {
  const candidates = [
    ...(messageNeighborhood?.edges ?? []).map((edge) => ({
      sourceBraneId: edge.sourceBraneId,
      rank: edge.rank,
      streamOrder: 0,
    })),
    ...(recordNeighborhood?.edges ?? []).map((edge) => ({
      sourceBraneId: edge.sourceBraneId,
      rank: edge.rank,
      streamOrder: 1,
    })),
  ].sort(
    (left, right) =>
      left.rank - right.rank ||
      left.streamOrder - right.streamOrder ||
      compareOpaqueSpatialIds(left.sourceBraneId, right.sourceBraneId),
  );
  const sourceBraneIds = new Set<string>();
  for (const candidate of candidates) {
    sourceBraneIds.add(candidate.sourceBraneId);
    if (sourceBraneIds.size >= MAX_SPATIAL_ITEMS) break;
  }
  return [...sourceBraneIds];
}

export function validateItems(value: readonly SpatialSemanticItem[]): readonly SpatialSemanticItem[] {
  if (!Array.isArray(value) || value.length > MAX_SPATIAL_ITEMS) {
    throw new TypeError("Spatial semantic item collection is invalid.");
  }
  const ids = new Set<string>();
  return value.map((item) => {
    if (
      item === null ||
      typeof item !== "object" ||
      !boundedString(item.id, 1, MAX_IDENTITY_LENGTH) ||
      ids.has(item.id) ||
      (item.braneId !== undefined &&
        !boundedString(item.braneId, 1, MAX_IDENTITY_LENGTH)) ||
      !boundedString(item.type, 1, MAX_IDENTITY_LENGTH) ||
      (item.role !== "user" && item.role !== "assistant" && item.role !== "neutral") ||
      !boundedString(item.title, 1, MAX_TITLE_LENGTH) ||
      !boundedString(item.summary, 0, MAX_SUMMARY_LENGTH) ||
      (item.createdAt !== undefined &&
        !boundedString(item.createdAt, 1, MAX_IDENTITY_LENGTH)) ||
      (item.sourceRevision !== undefined &&
        (!Number.isSafeInteger(item.sourceRevision) ||
          item.sourceRevision <= 0)) ||
      (item.target !== undefined &&
        (!validSpatialNavigationTarget(item.target) ||
          item.braneId !== item.target.messageBraneId ||
          item.sourceRevision === undefined)) ||
      !(item.element instanceof HTMLElement)
    ) {
      throw new TypeError("Spatial semantic item is invalid.");
    }
    ids.add(item.id);
    return item;
  });
}

export function validSpatialNavigationTarget(
  value: SpatialSemanticNavigationTarget,
): boolean {
  return (
    value !== null &&
    typeof value === "object" &&
    boundedString(value.sessionId, 1, MAX_IDENTITY_LENGTH) &&
    boundedString(value.turnId, 1, MAX_IDENTITY_LENGTH) &&
    boundedString(value.messageBraneId, 1, MAX_IDENTITY_LENGTH)
  );
}

export function validateNeighborhood(
  value: SpatialSemanticNeighborhood | null,
): SpatialSemanticNeighborhood | null {
  if (value === null) {
    return null;
  }
  if (value === undefined || typeof value !== "object") {
    throw new TypeError("Spatial semantic neighborhood is invalid.");
  }
  const v1 = value.schemaId === SPATIAL_SEMANTIC_NEIGHBORHOOD_SCHEMA_ID;
  const v2 = value.schemaId === SPATIAL_SEMANTIC_NEIGHBORHOOD_V2_SCHEMA_ID;
  if (
    (!v1 && !v2) ||
    (value.state !== "ready" && value.state !== "empty") ||
    !boundedString(value.focusSessionId, 1, MAX_IDENTITY_LENGTH) ||
    (value.focusTurnId !== null &&
      !boundedString(value.focusTurnId, 1, MAX_IDENTITY_LENGTH)) ||
    !Number.isSafeInteger(value.sourceWatermark) ||
    value.sourceWatermark < 0 ||
    (v1
      ? value.providerId !== SPATIAL_LOCAL_LEXICAL_PROVIDER_ID ||
        typeof value.truncated !== "boolean"
      : !boundedString(value.providerId, 1, MAX_IDENTITY_LENGTH) ||
        value.conversationWatermark !== value.sourceWatermark ||
        !Number.isSafeInteger(value.conversationWatermark) ||
        value.conversationWatermark < 0 ||
        typeof value.candidateSnapshotTruncated !== "boolean" ||
        (value.nextCursor !== null &&
          !boundedString(value.nextCursor, 1, 160))) ||
    !boundedString(value.providerPluginId, 1, MAX_IDENTITY_LENGTH) ||
    value.providerCapabilityName !== (v1 ? SPATIAL_SEMANTIC_NEIGHBORHOOD_CAPABILITY : "relevance.query") ||
    !Array.isArray(value.nodes) ||
    value.nodes.length > (v1 ? 40 : MAX_NEIGHBORHOOD_NODES) ||
    !Array.isArray(value.edges) ||
    value.edges.length > (v1 ? 24 : MAX_NEIGHBORHOOD_EDGES)
  ) {
    throw new TypeError("Spatial semantic neighborhood is invalid.");
  }
  const nodeIds = new Set<string>();
  const nodeById = new Map<string, SpatialSemanticNeighborhoodNode>();
  for (const node of value.nodes) {
    if (
      node === null ||
      typeof node !== "object" ||
      !boundedString(node.braneId, 1, MAX_IDENTITY_LENGTH) ||
      nodeIds.has(node.braneId) ||
      !boundedString(node.sessionId, 1, MAX_IDENTITY_LENGTH) ||
      !boundedString(node.turnId, 1, MAX_IDENTITY_LENGTH) ||
      (node.role !== "user" && node.role !== "assistant") ||
      !boundedString(node.title, 0, MAX_NEIGHBOR_TITLE_LENGTH) ||
      !boundedString(node.summary, 0, MAX_SUMMARY_LENGTH) ||
      !boundedString(node.createdAt, 1, 64) ||
      !Number.isSafeInteger(node.sourceEventSequence) ||
      node.sourceEventSequence < 0 ||
      typeof node.isFocus !== "boolean"
    ) {
      throw new TypeError("Spatial semantic neighborhood node is invalid.");
    }
    nodeIds.add(node.braneId);
    nodeById.set(node.braneId, node);
  }
  const edgeKeys = new Set<string>();
  const edgeRanks = new Set<number>();
  const reachableTargets = new Set<string>();
  for (const [index, edge] of value.edges.entries()) {
    const edgeKey = `${edge.sourceBraneId}\0${edge.targetBraneId}`;
    const source = nodeById.get(edge.sourceBraneId);
    const target = nodeById.get(edge.targetBraneId);
    if (
      edge === null ||
      typeof edge !== "object" ||
      source === undefined ||
      target === undefined ||
      edge.sourceBraneId === edge.targetBraneId ||
      edge.kind !== "semantic_similarity" ||
      typeof edge.score !== "number" ||
      !Number.isFinite(edge.score) ||
      edge.score < (v1 ? 0 : -1) ||
      edge.score > 1 ||
      !Number.isSafeInteger(edge.rank) ||
      edge.rank < 1 ||
      edge.rank > (v1 ? 24 : MAX_NEIGHBORHOOD_EDGES) ||
      edge.rank !== index + 1 ||
      edgeRanks.has(edge.rank) ||
      edgeKeys.has(edgeKey)
    ) {
      throw new TypeError("Spatial semantic neighborhood edge is invalid.");
    }
    if (
      !source.isFocus ||
      source.sessionId !== value.focusSessionId ||
      target.isFocus ||
      target.sessionId === value.focusSessionId
    ) {
      throw new TypeError(
        "Spatial semantic neighborhood edge direction is invalid.",
      );
    }
    edgeKeys.add(edgeKey);
    edgeRanks.add(edge.rank);
    reachableTargets.add(target.braneId);
  }
  const focusNodes = value.nodes.filter((node) => node.isFocus);
  const targetNodes = value.nodes.filter((node) => !node.isFocus);
  if (
    focusNodes.length >
      (v1 ? MAX_NEIGHBORHOOD_FOCUS_NODES : MAX_NEIGHBORHOOD_EDGES) ||
    targetNodes.length > (v1 ? 24 : MAX_NEIGHBORHOOD_EDGES)
  ) {
    throw new TypeError("Spatial semantic neighborhood node bound is invalid.");
  }
  if (
    focusNodes.some(
      (node) =>
        node.sessionId !== value.focusSessionId ||
        (value.focusTurnId !== null && node.turnId !== value.focusTurnId),
    )
  ) {
    throw new TypeError("Spatial semantic neighborhood focus is invalid.");
  }
  if (targetNodes.some((node) => node.sessionId === value.focusSessionId)) {
    throw new TypeError("Spatial semantic neighborhood target is invalid.");
  }
  if (value.state === "empty") {
    if (targetNodes.length !== 0 || value.edges.length !== 0) {
      throw new TypeError("Spatial semantic empty neighborhood is invalid.");
    }
    return value;
  }
  if (
    focusNodes.length === 0 ||
    targetNodes.length === 0 ||
    value.edges.length === 0 ||
    targetNodes.some((node) => !reachableTargets.has(node.braneId))
  ) {
    throw new TypeError("Spatial semantic neighborhood graph is incomplete.");
  }
  return value;
}

export function validateNeighborhoodFreshness(
  value: SpatialSemanticNeighborhoodFreshness,
  neighborhood: SpatialSemanticNeighborhood | null,
): SpatialSemanticNeighborhoodFreshness {
  if (
    value !== "unavailable" &&
    value !== "current" &&
    value !== "refreshing" &&
    value !== "degraded"
  ) {
    throw new TypeError("Spatial semantic neighborhood freshness is invalid.");
  }
  if (
    ((value === "current" || value === "degraded") && neighborhood === null) ||
    (value === "unavailable" && neighborhood !== null)
  ) {
    throw new TypeError(
      "Spatial semantic neighborhood freshness is inconsistent.",
    );
  }
  return value;
}

export function boundedString(value: unknown, minimum: number, maximum: number): value is string {
  if (typeof value !== "string") return false;
  // Match Core and JSON Schema character limits, including non-BMP text.
  const length = Array.from(value).length;
  return length >= minimum && length <= maximum && !value.includes("\0");
}
