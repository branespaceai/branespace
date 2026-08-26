import type { TrustedRouteClient } from "./trustedRouteClient";
import {
  requireArray,
  requireBoolean,
  requireBoundedText,
  requireExactRecord,
  requireIdentity,
  requireSequence,
  requireString,
} from "./agenticProjectionValidation";
import {
  SPATIAL_LOCAL_LEXICAL_PLUGIN_ID,
  SPATIAL_LOCAL_LEXICAL_PROVIDER_ID,
  SPATIAL_SEMANTIC_NEIGHBORHOOD_CAPABILITY,
  SPATIAL_SEMANTIC_NEIGHBORHOOD_SCHEMA_ID,
  type SpatialSemanticNeighborhood,
  type SpatialSemanticNeighborhoodEdge,
  type SpatialSemanticNeighborhoodNode,
  type SpatialSemanticRole,
} from "../contracts/spatial";

const QUERY_PATH = "/api/v1/spatial-semantic-neighborhoods/query";
const DEFAULT_MAX_NEIGHBORS = 12;
const MAX_NEIGHBORS = 24;
const MAX_FOCUS_MESSAGE_NODES = 16;
const MAX_RESPONSE_BYTES = 262_144;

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

function requireSpatialCapability(value: unknown): string {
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
