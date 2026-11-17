import {
  SPATIAL_LOCAL_LEXICAL_PROVIDER_ID,
  SPATIAL_SEMANTIC_NEIGHBORHOOD_CAPABILITY,
  SPATIAL_SEMANTIC_NEIGHBORHOOD_SCHEMA_ID,
  SPATIAL_SEMANTIC_NEIGHBORHOOD_V2_SCHEMA_ID,
  type AgenticSpatialSurfaceV3,
  type SpatialProviderBody,
  type SpatialSemanticItem,
  type SpatialToolActivityFact,
  type SpatialTurnFact,
  type SpatialSemanticNavigationTarget,
  type SpatialSemanticNeighborhood,
  type SpatialSemanticNeighborhoodFreshness,
  type SpatialSemanticNeighborhoodNode,
  type SpatialSemanticRecordNeighborhood
} from "../../../contracts/relevance/spatial";
import { compareOpaqueSpatialIds } from "../scene/geometry/spatialIdentityOrder";
import { validSpatialRelevanceScores } from "../../../contracts/relevance/scoreValidation";
const MAX_SPATIAL_ITEMS = 64;
const MAX_IDENTITY_LENGTH = 255;
const MAX_TITLE_LENGTH = 160;
const MAX_NEIGHBOR_TITLE_LENGTH = 256;
/** Core cuts related-message excerpts at this length without marking the cut. */
export const MAX_SUMMARY_LENGTH = 280;
const MAX_NEIGHBORHOOD_FOCUS_NODES = 16;
const MAX_NEIGHBORHOOD_NODES = 512;
const MAX_NEIGHBORHOOD_EDGES = 256;
const MAX_TURN_FACTS = 64;
const MAX_TOOL_ACTIVITY_FACTS = 32;
const MAX_PROVIDER_BODIES = 8;
const TURN_STATES = new Set<SpatialTurnFact["state"]>([
  "queued",
  "running",
  "cancellation_requested",
  "cancelled",
  "completed",
  "failed",
  "outcome_unknown",
]);
const TOOL_ACTIVITY_KINDS = new Set<SpatialToolActivityFact["kind"]>([
  "started",
  "progress",
  "completed",
  "failed",
]);
const PROVIDER_ROLES = new Set<SpatialProviderBody["role"]>([
  "leaf_model",
  "memory_embedding",
  "image_generation",
  "web_search",
]);
const GRANT_STATES = new Set<SpatialProviderBody["grantState"]>([
  "active",
  "missing",
  "revoked",
]);

/**
 * Optional enrichment: a malformed fact is dropped rather than failing the
 * whole projection, and every collection stays bounded.
 */
export function validateTurnFacts(value: unknown): readonly SpatialTurnFact[] {
  if (!Array.isArray(value)) return [];
  const facts: SpatialTurnFact[] = [];
  const ids = new Set<string>();
  for (const candidate of value.slice(-MAX_TURN_FACTS)) {
    const fact = candidate as Partial<SpatialTurnFact> | null;
    if (
      fact === null ||
      typeof fact !== "object" ||
      !boundedString(fact.turnId, 1, MAX_IDENTITY_LENGTH) ||
      ids.has(fact.turnId) ||
      !TURN_STATES.has(fact.state as SpatialTurnFact["state"]) ||
      !boundedString(fact.submittedMessageBraneId, 1, MAX_IDENTITY_LENGTH) ||
      (fact.outputMessageBraneId !== null &&
        !boundedString(fact.outputMessageBraneId, 1, MAX_IDENTITY_LENGTH)) ||
      !boundedString(fact.modelProviderId, 1, MAX_IDENTITY_LENGTH) ||
      !boundedString(fact.modelProviderPluginId, 1, MAX_IDENTITY_LENGTH) ||
      !boundedString(fact.modelId, 1, MAX_IDENTITY_LENGTH) ||
      !boundedString(fact.createdAt, 1, MAX_IDENTITY_LENGTH) ||
      (fact.startedAt !== null && !boundedString(fact.startedAt, 1, MAX_IDENTITY_LENGTH)) ||
      (fact.terminalAt !== null && !boundedString(fact.terminalAt, 1, MAX_IDENTITY_LENGTH)) ||
      !boundedCount(fact.attachmentCount) ||
      !boundedCount(fact.outputArtifactCount) ||
      !boundedCount(fact.acquiredArtifactCount) ||
      (fact.providerFailureCode !== null &&
        !boundedString(fact.providerFailureCode, 1, MAX_IDENTITY_LENGTH)) ||
      !Array.isArray(fact.toolActivity) ||
      typeof fact.awaitingApproval !== "boolean"
    ) {
      continue;
    }
    ids.add(fact.turnId);
    facts.push({
      turnId: fact.turnId,
      state: fact.state as SpatialTurnFact["state"],
      submittedMessageBraneId: fact.submittedMessageBraneId,
      outputMessageBraneId: fact.outputMessageBraneId ?? null,
      modelProviderId: fact.modelProviderId,
      modelProviderPluginId: fact.modelProviderPluginId,
      modelId: fact.modelId,
      createdAt: fact.createdAt,
      startedAt: fact.startedAt ?? null,
      terminalAt: fact.terminalAt ?? null,
      attachmentCount: fact.attachmentCount as number,
      outputArtifactCount: fact.outputArtifactCount as number,
      acquiredArtifactCount: fact.acquiredArtifactCount as number,
      providerFailureCode: fact.providerFailureCode ?? null,
      toolActivity: fact.toolActivity
        .filter(validToolActivity)
        .slice(-MAX_TOOL_ACTIVITY_FACTS),
      awaitingApproval: fact.awaitingApproval,
    });
  }
  return facts;
}

function validToolActivity(value: unknown): value is SpatialToolActivityFact {
  const item = value as Partial<SpatialToolActivityFact> | null;
  return (
    item !== null &&
    typeof item === "object" &&
    TOOL_ACTIVITY_KINDS.has(item.kind as SpatialToolActivityFact["kind"]) &&
    (item.toolName === null || boundedString(item.toolName, 1, MAX_IDENTITY_LENGTH)) &&
    boundedString(item.timestamp, 1, MAX_IDENTITY_LENGTH)
  );
}

export function validateProviderBodies(value: unknown): readonly SpatialProviderBody[] {
  if (!Array.isArray(value)) return [];
  const bodies: SpatialProviderBody[] = [];
  const keys = new Set<string>();
  for (const candidate of value.slice(0, MAX_PROVIDER_BODIES)) {
    const body = candidate as Partial<SpatialProviderBody> | null;
    if (
      body === null ||
      typeof body !== "object" ||
      !PROVIDER_ROLES.has(body.role as SpatialProviderBody["role"]) ||
      !boundedString(body.providerId, 1, MAX_IDENTITY_LENGTH) ||
      !boundedString(body.providerPluginId, 1, MAX_IDENTITY_LENGTH) ||
      !boundedString(body.modelId, 1, MAX_IDENTITY_LENGTH) ||
      (body.providerClass !== null &&
        !boundedString(body.providerClass, 1, MAX_IDENTITY_LENGTH)) ||
      !boundedString(body.dataEgressClass, 1, MAX_IDENTITY_LENGTH) ||
      (body.connectionTypeId !== null &&
        body.connectionTypeId !== undefined &&
        !boundedString(body.connectionTypeId, 1, MAX_IDENTITY_LENGTH)) ||
      !GRANT_STATES.has(body.grantState as SpatialProviderBody["grantState"])
    ) {
      continue;
    }
    const key = `${body.role}\0${body.providerId}\0${body.modelId}`;
    if (keys.has(key)) continue;
    keys.add(key);
    bodies.push({
      role: body.role as SpatialProviderBody["role"],
      providerId: body.providerId,
      providerPluginId: body.providerPluginId,
      modelId: body.modelId,
      providerClass: body.providerClass,
      dataEgressClass: body.dataEgressClass,
      connectionTypeId: body.connectionTypeId ?? null,
      grantState: body.grantState as SpatialProviderBody["grantState"],
    });
  }
  return bodies;
}

function boundedCount(value: unknown): value is number {
  return Number.isSafeInteger(value) && (value as number) >= 0;
}

export function requireSpatialSurface(value: unknown): AgenticSpatialSurfaceV3 {
  if (
    value === null ||
    typeof value !== "object" ||
    (value as Partial<AgenticSpatialSurfaceV3>).apiVersion !== 3 ||
    typeof (value as Partial<AgenticSpatialSurfaceV3>).viewId !== "string" ||
    typeof (value as Partial<AgenticSpatialSurfaceV3>).isActive !== "function" ||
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
      !validSpatialRelevanceScores(edge.relevanceScores) ||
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
