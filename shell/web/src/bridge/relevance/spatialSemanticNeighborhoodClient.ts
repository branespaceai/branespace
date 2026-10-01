import type { TrustedRouteClient } from "../transport/trustedRouteClient";
import { ApiClientError } from "../transport/apiClient";
import { parseRelevanceScore } from "./relevanceScore";
import {
  SpatialRelevanceIndexingPending,
  SpatialRelevanceQueryBusy,
  SpatialRelevanceQueryError,
} from "../../contracts/relevance/spatial";
import {
  requireArray,
  requireBoolean,
  requireBoundedText,
  requireExactRecord,
  requireIdentity,
  requireSequence,
  requireString,
  requireRecord,
} from "../agents/agenticProjectionValidation";
import {
  SPATIAL_LOCAL_LEXICAL_PLUGIN_ID,
  SPATIAL_LOCAL_LEXICAL_PROVIDER_ID,
  SPATIAL_SEMANTIC_NEIGHBORHOOD_CAPABILITY,
  SPATIAL_SEMANTIC_NEIGHBORHOOD_SCHEMA_ID,
  SPATIAL_SEMANTIC_NEIGHBORHOOD_V2_SCHEMA_ID,
  type SpatialSemanticNeighborhood,
  type SpatialSemanticNeighborhoodEdge,
  type SpatialSemanticNeighborhoodNode,
  type SpatialSemanticNeighborhoodV2,
  type SpatialSemanticRole,
} from "../../contracts/relevance/spatial";

const QUERY_PATH = "/api/v1/spatial-semantic-neighborhoods/query";
const PAGED_QUERY_PATH =
  "/api/v1/spatial-semantic-neighborhoods/paged-query";
const DEFAULT_MAX_NEIGHBORS = 12;
const MAX_NEIGHBORS = 24;
const MAX_FOCUS_MESSAGE_NODES = 16;
const MAX_PAGED_RESULTS = 256;
const MAX_PAGED_CURSOR_LENGTH = 160;
const MAX_RESPONSE_BYTES = 262_144;

export type SpatialSemanticPagedQueryOptions =
  | {
      readonly focusSessionId: string;
      readonly focusTurnId?: string;
      readonly pageSize?: number;
      readonly cursor?: never;
      readonly signal?: AbortSignal;
    }
  | {
      readonly focusSessionId: string;
      readonly focusTurnId?: string;
      readonly pageSize?: never;
      readonly cursor: string;
      readonly signal?: AbortSignal;
    };

/**
 * Reads one exact v2 page. Continuation cursors are opaque and are never
 * interpreted or restarted by the Shell.
 */
export async function queryPagedSpatialSemanticNeighborhood(
  client: TrustedRouteClient,
  options: SpatialSemanticPagedQueryOptions,
): Promise<SpatialSemanticNeighborhoodV2> {
  const focusSessionId = requireIdentity(
    options.focusSessionId,
    "Spatial focus session identity",
  );
  const focusTurnId =
    options.focusTurnId === undefined
      ? null
      : requireIdentity(options.focusTurnId, "Spatial focus turn identity");
  const cursor =
    options.cursor === undefined
      ? null
      : requireString(
          options.cursor,
          1,
          MAX_PAGED_CURSOR_LENGTH,
          "Spatial continuation cursor",
        );
  const pageSize = cursor === null ? options.pageSize ?? MAX_NEIGHBORS : null;
  if (
    pageSize !== null &&
    (!Number.isSafeInteger(pageSize) || pageSize < 1 || pageSize > MAX_NEIGHBORS)
  ) {
    throw new TypeError("Spatial neighborhood page bound is invalid.");
  }

  const body: Record<string, unknown> = {
    focus_session_id: focusSessionId,
  };
  if (focusTurnId !== null) {
    body.focus_turn_id = focusTurnId;
  }
  if (cursor === null) {
    body.page_size = pageSize;
  } else {
    body.cursor = cursor;
  }

  return parsePagedSpatialSemanticNeighborhood(
    await client.post(PAGED_QUERY_PATH, {
      errorDetails: { 425: ["relevance.source_refresh_pending"], 429: ["relevance.query_busy"], 503: ["relevance.source_unavailable"] },
      signal: options.signal,
      maxResponseBytes: MAX_RESPONSE_BYTES,
      body,
    }).catch((error: unknown) => {
      if (error instanceof ApiClientError && error.status === 425 &&
        error.detailCode === "relevance.source_refresh_pending") {
        throw new SpatialRelevanceQueryBusy();
      }
      if (error instanceof ApiClientError && error.status === 503 &&
        error.detailCode === "relevance.source_unavailable") {
        throw new SpatialRelevanceQueryError("source_unavailable", "The conversation source is unavailable.");
      }
      if (error instanceof ApiClientError && error.status === 429 &&
        error.detailCode === "relevance.query_busy") {
        throw new SpatialRelevanceQueryBusy();
      }
      if (error instanceof ApiClientError && error.status === 423) {
        throw new SpatialRelevanceQueryError(
          "indexing_needs_attention",
          "Related-item indexing is paused after an unconfirmed request.",
        );
      }
      if (error instanceof ApiClientError && error.status === 425) {
        throw new SpatialRelevanceIndexingPending();
      }
      throw error;
    }),
    {
      focusSessionId,
      focusTurnId,
      maximumPageItems: pageSize ?? MAX_NEIGHBORS,
      firstPage: cursor === null,
    },
  );
}

export async function querySpatialSemanticNeighborhood(
  client: TrustedRouteClient,
  options: {
    focusSessionId: string;
    focusTurnId?: string;
    maxNeighbors?: number;
    signal?: AbortSignal;
  },
): Promise<SpatialSemanticNeighborhood> {
  const focusSessionId = requireIdentity(
    options.focusSessionId,
    "Spatial focus session identity",
  );
  const focusTurnId =
    options.focusTurnId === undefined
      ? null
      : requireIdentity(options.focusTurnId, "Spatial focus turn identity");
  const maxNeighbors = options.maxNeighbors ?? DEFAULT_MAX_NEIGHBORS;
  if (
    !Number.isSafeInteger(maxNeighbors) ||
    maxNeighbors < 1 ||
    maxNeighbors > MAX_NEIGHBORS
  ) {
    throw new TypeError("Spatial neighborhood bound is invalid.");
  }

  const body: Record<string, unknown> = {
    focus_session_id: focusSessionId,
    max_neighbors: maxNeighbors,
  };
  if (focusTurnId !== null) {
    body.focus_turn_id = focusTurnId;
  }

  return parseSpatialSemanticNeighborhood(
    await client.post(QUERY_PATH, {
      signal: options.signal,
      maxResponseBytes: MAX_RESPONSE_BYTES,
      body,
    }),
    { focusSessionId, focusTurnId, maxNeighbors },
  );
}

function parseSpatialSemanticNeighborhood(
  value: unknown,
  expected: {
    focusSessionId: string;
    focusTurnId: string | null;
    maxNeighbors: number;
  },
): SpatialSemanticNeighborhood {
  const record = requireExactRecord(value, [
    "schema_id",
    "state",
    "focus_session_id",
    "focus_turn_id",
    "source_watermark",
    "provider_id",
    "provider_plugin_id",
    "provider_capability_name",
    "truncated",
    "nodes",
    "edges",
  ]);
  if (record.schema_id !== SPATIAL_SEMANTIC_NEIGHBORHOOD_SCHEMA_ID) {
    throw new TypeError("Spatial neighborhood schema is invalid.");
  }
  const state = requireString(record.state, 1, 16, "Spatial neighborhood state");
  if (state !== "ready" && state !== "empty") {
    throw new TypeError("Spatial neighborhood state is invalid.");
  }
  if (record.focus_session_id !== expected.focusSessionId) {
    throw new TypeError("Spatial neighborhood session correlation is invalid.");
  }
  const focusTurnId =
    record.focus_turn_id === null
      ? null
      : requireIdentity(record.focus_turn_id, "Spatial focus turn identity");
  if (focusTurnId !== expected.focusTurnId) {
    throw new TypeError("Spatial neighborhood turn correlation is invalid.");
  }
  if (record.provider_id !== SPATIAL_LOCAL_LEXICAL_PROVIDER_ID) {
    throw new TypeError("Spatial semantic provider correlation is invalid.");
  }
  if (record.provider_plugin_id !== SPATIAL_LOCAL_LEXICAL_PLUGIN_ID) {
    throw new TypeError(
      "Spatial semantic provider plugin correlation is invalid.",
    );
  }

  const nodes = parseNodes(record.nodes, expected.maxNeighbors);
  const nodeIds = new Set(nodes.map((node) => node.braneId));
  if (nodeIds.size !== nodes.length) {
    throw new TypeError("Spatial neighborhood node identities are not unique.");
  }
  const edges = parseEdges(record.edges, expected.maxNeighbors, nodeIds);
  validateGraphClosure({
    state,
    focusSessionId: expected.focusSessionId,
    focusTurnId,
    maxNeighbors: expected.maxNeighbors,
    nodes,
    edges,
  });

  return {
    schemaId: SPATIAL_SEMANTIC_NEIGHBORHOOD_SCHEMA_ID,
    state,
    focusSessionId: expected.focusSessionId,
    focusTurnId,
    sourceWatermark: requireSequence(
      record.source_watermark,
      "Spatial source watermark",
    ),
    providerId: SPATIAL_LOCAL_LEXICAL_PROVIDER_ID,
    providerPluginId: SPATIAL_LOCAL_LEXICAL_PLUGIN_ID,
    providerCapabilityName: requireSpatialCapability(
      record.provider_capability_name,
    ),
    truncated: requireBoolean(record.truncated, "Spatial projection truncation"),
    nodes,
    edges,
  };
}

function parsePagedSpatialSemanticNeighborhood(
  value: unknown,
  expected: {
    focusSessionId: string;
    focusTurnId: string | null;
    maximumPageItems: number;
    firstPage: boolean;
  },
): SpatialSemanticNeighborhoodV2 {
  const raw = requireRecord(value, "Relevance message page");
  const record = requireExactRecord(raw, [
    ...(Object.hasOwn(raw, "focus_version_id") ? ["focus_version_id"] : []),
    "schema_id",
    "state",
    "focus_session_id",
    "focus_turn_id",
    "conversation_watermark",
    "provider_id",
    "provider_plugin_id",
    "provider_capability_name",
    "candidate_snapshot_truncated",
    "next_cursor",
    "nodes",
    "edges",
  ]);
  if (record.schema_id !== SPATIAL_SEMANTIC_NEIGHBORHOOD_V2_SCHEMA_ID) {
    throw new TypeError("Spatial paged neighborhood schema is invalid.");
  }
  const state = requireString(
    record.state,
    1,
    16,
    "Spatial paged neighborhood state",
  );
  if (state !== "ready" && state !== "empty") {
    throw new TypeError("Spatial paged neighborhood state is invalid.");
  }
  if (record.focus_session_id !== expected.focusSessionId) {
    throw new TypeError("Spatial paged neighborhood session correlation is invalid.");
  }
  const focusTurnId =
    record.focus_turn_id === null
      ? null
      : requireIdentity(record.focus_turn_id, "Spatial focus turn identity");
  if (focusTurnId !== expected.focusTurnId) {
    throw new TypeError("Spatial paged neighborhood turn correlation is invalid.");
  }
  const providerId = requireIdentity(record.provider_id, "Relevance provider identity");
  const providerPluginId = requireIdentity(record.provider_plugin_id, "Relevance plugin identity");
  if (record.provider_capability_name !== "relevance.query") {
    throw new TypeError("Message relevance capability is invalid.");
  }

  const nodes = parsePagedNodes(record.nodes, expected.maximumPageItems);
  const nodeIds = new Set(nodes.map((node) => node.braneId));
  if (nodeIds.size !== nodes.length) {
    throw new TypeError(
      "Spatial paged neighborhood node identities are not unique.",
    );
  }
  const edges = parsePagedEdges(
    record.edges,
    expected.maximumPageItems,
    nodeIds,
    expected.firstPage,
  );
  validatePagedGraphClosure({
    state,
    focusSessionId: expected.focusSessionId,
    focusTurnId,
    maximumPageItems: expected.maximumPageItems,
    nodes,
    edges,
  });
  const conversationWatermark = requireSequence(
    record.conversation_watermark,
    "Spatial conversation watermark",
  );
  const nextCursor =
    record.next_cursor === null
      ? null
      : requireString(
          record.next_cursor,
          1,
          MAX_PAGED_CURSOR_LENGTH,
          "Spatial continuation cursor",
        );
  if (state === "empty" && nextCursor !== null) {
    throw new TypeError("Spatial empty neighborhood cannot continue.");
  }

  return {
    schemaId: SPATIAL_SEMANTIC_NEIGHBORHOOD_V2_SCHEMA_ID,
    state,
    focusSessionId: expected.focusSessionId,
    focusTurnId,
    sourceWatermark: conversationWatermark,
    conversationWatermark,
    providerId,
    providerPluginId,
    providerCapabilityName: "relevance.query",
    ...(record.focus_version_id == null ? {} : {
      focusVersionId: requireString(record.focus_version_id, 1, 512, "Focus version"),
    }),
    candidateSnapshotTruncated: requireBoolean(
      record.candidate_snapshot_truncated,
      "Spatial candidate snapshot truncation",
    ),
    nextCursor,
    nodes,
    edges,
  };
}

function parsePagedNodes(
  value: unknown,
  maximumPageItems: number,
): readonly SpatialSemanticNeighborhoodNode[] {
  const raw = requireArray(value, "Spatial paged neighborhood nodes");
  if (raw.length > maximumPageItems * 2) {
    throw new TypeError("Spatial paged neighborhood node bound is invalid.");
  }
  return raw.map((candidate) => {
    const node = requireExactRecord(candidate, [
      "brane_id",
      "session_id",
      "turn_id",
      "role",
      "title",
      "summary",
      "created_at",
      "source_event_sequence",
      "is_focus",
    ]);
    const role = requireString(node.role, 1, 16, "Spatial node role");
    if (role !== "user" && role !== "assistant") {
      throw new TypeError("Spatial node role is invalid.");
    }
    return {
      braneId: requireIdentity(node.brane_id, "Spatial node brane identity"),
      sessionId: requireIdentity(
        node.session_id,
        "Spatial node session identity",
      ),
      turnId: requireIdentity(node.turn_id, "Spatial node turn identity"),
      role: role as SpatialSemanticRole,
      title: requireBoundedText(node.title, 256, "Spatial node title"),
      summary: requireBoundedText(node.summary, 280, "Spatial node summary"),
      createdAt: requireString(
        node.created_at,
        1,
        64,
        "Spatial node creation time",
      ),
      sourceEventSequence: requireSequence(
        node.source_event_sequence,
        "Spatial node source event sequence",
      ),
      isFocus: requireBoolean(node.is_focus, "Spatial node focus state"),
    };
  });
}

function parsePagedEdges(
  value: unknown,
  maximumPageItems: number,
  nodeIds: ReadonlySet<string>,
  firstPage: boolean,
): readonly SpatialSemanticNeighborhoodEdge[] {
  const raw = requireArray(value, "Spatial paged neighborhood edges");
  if (raw.length > maximumPageItems) {
    throw new TypeError("Spatial paged neighborhood edge bound is invalid.");
  }
  const edgeKeys = new Set<string>();
  let firstRank: number | undefined;
  return raw.map((candidate, index) => {
    const record = requireRecord(candidate, "Spatial paged neighborhood edge");
    const edge = requireExactRecord(record, [
      ...(Object.hasOwn(record, "score_details") ? ["score_details"] : []),
      "source_brane_id",
      "target_brane_id",
      "kind",
      "score",
      "rank",
    ]);
    const sourceBraneId = requireIdentity(
      edge.source_brane_id,
      "Spatial edge source identity",
    );
    const targetBraneId = requireIdentity(
      edge.target_brane_id,
      "Spatial edge target identity",
    );
    if (
      sourceBraneId === targetBraneId ||
      !nodeIds.has(sourceBraneId) ||
      !nodeIds.has(targetBraneId)
    ) {
      throw new TypeError("Spatial paged neighborhood edge reference is invalid.");
    }
    if (edge.kind !== "semantic_similarity") {
      throw new TypeError("Spatial paged neighborhood edge kind is invalid.");
    }
    if (
      typeof edge.score !== "number" ||
      !Number.isFinite(edge.score) ||
      edge.score < -1 ||
      edge.score > 1
    ) {
      throw new TypeError("Spatial paged neighborhood edge score is invalid.");
    }
    const rank = requireSequence(
      edge.rank,
      "Spatial paged neighborhood edge rank",
    );
    firstRank ??= rank;
    if (
      rank < 1 ||
      rank > MAX_PAGED_RESULTS ||
      rank !== firstRank + index ||
      (firstPage && firstRank !== 1)
    ) {
      throw new TypeError("Spatial paged neighborhood edge rank is invalid.");
    }
    const key = `${sourceBraneId}\0${targetBraneId}`;
    if (edgeKeys.has(key)) {
      throw new TypeError("Spatial paged neighborhood edges are not unique.");
    }
    edgeKeys.add(key);
    const scoreDetails = parseRelevanceScore(edge.score_details);
    return {
      sourceBraneId,
      targetBraneId,
      kind: "semantic_similarity",
      score: edge.score,
      rank,
      ...(scoreDetails === undefined ? {} : { relevanceScores: Object.freeze([scoreDetails]) }),
    };
  });
}

function validatePagedGraphClosure(value: {
  state: "ready" | "empty";
  focusSessionId: string;
  focusTurnId: string | null;
  maximumPageItems: number;
  nodes: readonly SpatialSemanticNeighborhoodNode[];
  edges: readonly SpatialSemanticNeighborhoodEdge[];
}): void {
  const nodeById = new Map(value.nodes.map((node) => [node.braneId, node]));
  const focusNodes = value.nodes.filter((node) => node.isFocus);
  const targetNodes = value.nodes.filter((node) => !node.isFocus);
  if (
    focusNodes.length > value.maximumPageItems ||
    targetNodes.length > value.maximumPageItems
  ) {
    throw new TypeError("Spatial paged neighborhood node class bound is invalid.");
  }
  for (const node of focusNodes) {
    if (
      node.sessionId !== value.focusSessionId ||
      (value.focusTurnId !== null && node.turnId !== value.focusTurnId)
    ) {
      throw new TypeError("Spatial paged neighborhood focus provenance is invalid.");
    }
  }
  if (targetNodes.some((node) => node.sessionId === value.focusSessionId)) {
    throw new TypeError("Spatial paged neighborhood target provenance is invalid.");
  }
  if (value.state === "empty") {
    if (value.nodes.length !== 0 || value.edges.length !== 0) {
      throw new TypeError("Spatial paged empty neighborhood graph is invalid.");
    }
    return;
  }
  if (focusNodes.length === 0 || targetNodes.length === 0 || value.edges.length === 0) {
    throw new TypeError("Spatial paged ready neighborhood graph is incomplete.");
  }
  const linkedFocus = new Set<string>();
  const linkedTargets = new Set<string>();
  for (const edge of value.edges) {
    const source = nodeById.get(edge.sourceBraneId);
    const target = nodeById.get(edge.targetBraneId);
    if (
      source === undefined ||
      target === undefined ||
      !source.isFocus ||
      source.sessionId !== value.focusSessionId ||
      target.isFocus ||
      target.sessionId === value.focusSessionId
    ) {
      throw new TypeError("Spatial paged neighborhood edge direction is invalid.");
    }
    linkedFocus.add(source.braneId);
    linkedTargets.add(target.braneId);
  }
  if (
    focusNodes.some((node) => !linkedFocus.has(node.braneId)) ||
    targetNodes.some((node) => !linkedTargets.has(node.braneId))
  ) {
    throw new TypeError("Spatial paged neighborhood contains an unlinked node.");
  }
}

function parseNodes(
  value: unknown,
  maxNeighbors: number,
): readonly SpatialSemanticNeighborhoodNode[] {
  const raw = requireArray(value, "Spatial neighborhood nodes");
  if (raw.length > maxNeighbors + MAX_FOCUS_MESSAGE_NODES) {
    throw new TypeError("Spatial neighborhood node bound is invalid.");
  }
  return raw.map((candidate) => {
    const node = requireExactRecord(candidate, [
      "brane_id",
      "session_id",
      "turn_id",
      "role",
      "title",
      "summary",
      "created_at",
      "source_event_sequence",
      "is_focus",
    ]);
    const role = requireString(node.role, 1, 16, "Spatial node role");
    if (role !== "user" && role !== "assistant") {
      throw new TypeError("Spatial node role is invalid.");
    }
    return {
      braneId: requireIdentity(node.brane_id, "Spatial node brane identity"),
      sessionId: requireIdentity(node.session_id, "Spatial node session identity"),
      turnId: requireIdentity(node.turn_id, "Spatial node turn identity"),
      role: role as SpatialSemanticRole,
      title: requireBoundedText(node.title, 256, "Spatial node title"),
      summary: requireBoundedText(node.summary, 280, "Spatial node summary"),
      createdAt: requireString(
        node.created_at,
        1,
        64,
        "Spatial node creation time",
      ),
      sourceEventSequence: requireSequence(
        node.source_event_sequence,
        "Spatial node source event sequence",
      ),
      isFocus: requireBoolean(node.is_focus, "Spatial node focus state"),
    };
  });
}

function requireSpatialCapability(
  value: unknown,
): typeof SPATIAL_SEMANTIC_NEIGHBORHOOD_CAPABILITY {
  const capability = requireIdentity(
    value,
    "Spatial provider capability identity",
  );
  if (capability !== SPATIAL_SEMANTIC_NEIGHBORHOOD_CAPABILITY) {
    throw new TypeError("Spatial provider capability identity is invalid.");
  }
  return capability;
}

function parseEdges(
  value: unknown,
  maxNeighbors: number,
  nodeIds: ReadonlySet<string>,
): readonly SpatialSemanticNeighborhoodEdge[] {
  const raw = requireArray(value, "Spatial neighborhood edges");
  if (raw.length > maxNeighbors) {
    throw new TypeError("Spatial neighborhood edge bound is invalid.");
  }
  const edgeKeys = new Set<string>();
  const edgeRanks = new Set<number>();
  return raw.map((candidate, index) => {
    const edge = requireExactRecord(candidate, [
      "source_brane_id",
      "target_brane_id",
      "kind",
      "score",
      "rank",
    ]);
    const sourceBraneId = requireIdentity(
      edge.source_brane_id,
      "Spatial edge source identity",
    );
    const targetBraneId = requireIdentity(
      edge.target_brane_id,
      "Spatial edge target identity",
    );
    if (
      sourceBraneId === targetBraneId ||
      !nodeIds.has(sourceBraneId) ||
      !nodeIds.has(targetBraneId)
    ) {
      throw new TypeError("Spatial neighborhood edge reference is invalid.");
    }
    if (edge.kind !== "semantic_similarity") {
      throw new TypeError("Spatial neighborhood edge kind is invalid.");
    }
    if (
      typeof edge.score !== "number" ||
      !Number.isFinite(edge.score) ||
      edge.score < 0 ||
      edge.score > 1
    ) {
      throw new TypeError("Spatial neighborhood edge score is invalid.");
    }
    const rank = requireSequence(edge.rank, "Spatial neighborhood edge rank");
    if (
      rank < 1 ||
      rank > maxNeighbors ||
      rank !== index + 1 ||
      edgeRanks.has(rank)
    ) {
      throw new TypeError("Spatial neighborhood edge rank is invalid.");
    }
    const key = `${sourceBraneId}\0${targetBraneId}`;
    if (edgeKeys.has(key)) {
      throw new TypeError("Spatial neighborhood edges are not unique.");
    }
    edgeKeys.add(key);
    edgeRanks.add(rank);
    return {
      sourceBraneId,
      targetBraneId,
      kind: "semantic_similarity",
      score: edge.score,
      rank,
    };
  });
}

function validateGraphClosure(value: {
  state: "ready" | "empty";
  focusSessionId: string;
  focusTurnId: string | null;
  maxNeighbors: number;
  nodes: readonly SpatialSemanticNeighborhoodNode[];
  edges: readonly SpatialSemanticNeighborhoodEdge[];
}): void {
  const nodeById = new Map(value.nodes.map((node) => [node.braneId, node]));
  const focusNodes = value.nodes.filter((node) => node.isFocus);
  const targetNodes = value.nodes.filter((node) => !node.isFocus);
  if (
    focusNodes.length > MAX_FOCUS_MESSAGE_NODES ||
    targetNodes.length > value.maxNeighbors
  ) {
    throw new TypeError("Spatial neighborhood node class bound is invalid.");
  }

  for (const node of focusNodes) {
    if (
      node.sessionId !== value.focusSessionId ||
      (value.focusTurnId !== null && node.turnId !== value.focusTurnId)
    ) {
      throw new TypeError("Spatial neighborhood focus provenance is invalid.");
    }
  }
  if (targetNodes.some((node) => node.sessionId === value.focusSessionId)) {
    throw new TypeError("Spatial neighborhood target provenance is invalid.");
  }

  if (value.state === "empty") {
    if (targetNodes.length !== 0 || value.edges.length !== 0) {
      throw new TypeError("Spatial empty neighborhood graph is invalid.");
    }
    return;
  }
  if (focusNodes.length === 0 || targetNodes.length === 0 || value.edges.length === 0) {
    throw new TypeError("Spatial ready neighborhood graph is incomplete.");
  }

  const reachableTargets = new Set<string>();
  for (const edge of value.edges) {
    const source = nodeById.get(edge.sourceBraneId);
    const target = nodeById.get(edge.targetBraneId);
    if (
      source === undefined ||
      target === undefined ||
      !source.isFocus ||
      source.sessionId !== value.focusSessionId ||
      target.isFocus ||
      target.sessionId === value.focusSessionId
    ) {
      throw new TypeError("Spatial neighborhood edge direction is invalid.");
    }
    reachableTargets.add(target.braneId);
  }
  if (targetNodes.some((node) => !reachableTargets.has(node.braneId))) {
    throw new TypeError("Spatial neighborhood contains an unlinked target.");
  }
}
