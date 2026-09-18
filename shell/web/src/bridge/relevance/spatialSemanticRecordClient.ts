import {
  SPATIAL_LOCAL_LEXICAL_PLUGIN_ID,
  SPATIAL_LOCAL_LEXICAL_RECORD_V2_PROVIDER_ID,
  SPATIAL_SEMANTIC_RECORD_NEIGHBORHOOD_CAPABILITY,
  SPATIAL_SEMANTIC_RECORD_NEIGHBORHOOD_SCHEMA_ID,
  SPATIAL_SEMANTIC_RECORD_NEIGHBORHOOD_V2_SCHEMA_ID,
  type SpatialSemanticRecordEdge,
  type SpatialSemanticRecordNeighborhoodV1,
  type SpatialSemanticRecordNeighborhoodV2,
  type SpatialSemanticRecordNode,
  type SpatialSemanticRecordOperations,
  type SpatialSemanticRecordPagedQueryOptions,
  type SpatialSemanticRecordQueryOptions,
} from "../../contracts/relevance/spatial";
import type { TrustedRouteClient } from "../transport/trustedRouteClient";

const MAX_RESPONSE_BYTES = 262_144;
const MAX_NEIGHBORS = 24;
const MAX_PAGED_RESULTS = 256;
const MAX_CURSOR_LENGTH = 160;
const MAX_ID_LENGTH = 255;
const MAX_LABEL_LENGTH = 160;
const MAX_SUMMARY_LENGTH = 512;
const ID = /^[a-z0-9](?:[a-z0-9._-]{0,254})$/;
const SHA256 = /^sha256:[0-9a-f]{64}$/;

export function createSpatialSemanticRecordOperations(
  client: TrustedRouteClient,
): SpatialSemanticRecordOperations {
  return Object.freeze({
    async querySpatialSemanticRecordNeighborhood(
      options: SpatialSemanticRecordQueryOptions,
    ) {
      const focusSessionId = scalar(
        options.focusSessionId,
        1,
        MAX_ID_LENGTH,
        "Semantic record focus session identity",
      );
      const focusTurnId = options.focusTurnId === undefined
        ? undefined
        : scalar(
          options.focusTurnId,
          1,
          MAX_ID_LENGTH,
          "Semantic record focus turn identity",
        );
      const maxNeighbors = integer(
        options.maxNeighbors,
        1,
        MAX_NEIGHBORS,
        "Semantic record neighbor limit",
      );
      const response = await client.post(
        "/api/v1/spatial-semantic-record-neighborhoods/query",
        {
          body: {
            focus_session_id: focusSessionId,
            ...(focusTurnId === undefined
              ? {}
              : { focus_turn_id: focusTurnId }),
            max_neighbors: maxNeighbors,
          },
          signal: options.signal,
          maxResponseBytes: MAX_RESPONSE_BYTES,
        },
      );
      return parseNeighborhood(response, focusSessionId, focusTurnId);
    },
    queryPagedSpatialSemanticRecordNeighborhood: (
      options: SpatialSemanticRecordPagedQueryOptions,
    ) =>
      queryPagedSpatialSemanticRecordNeighborhood(client, options),
  });
}

/**
 * Reads one exact generic record-neighborhood v2 page. A continuation cursor
 * is opaque: the Shell sends it back unchanged and never restarts a failed
 * continuation as a fresh query.
 */
export async function queryPagedSpatialSemanticRecordNeighborhood(
  client: TrustedRouteClient,
  options: SpatialSemanticRecordPagedQueryOptions,
): Promise<SpatialSemanticRecordNeighborhoodV2> {
  const focusSessionId = scalar(
    options.focusSessionId,
    1,
    MAX_ID_LENGTH,
    "Semantic record focus session identity",
  );
  const focusTurnId = options.focusTurnId === undefined
    ? null
    : scalar(
      options.focusTurnId,
      1,
      MAX_ID_LENGTH,
      "Semantic record focus turn identity",
    );
  const cursor = options.cursor === undefined
    ? null
    : scalar(
      options.cursor,
      1,
      MAX_CURSOR_LENGTH,
      "Semantic record continuation cursor",
    );
  const pageSize = cursor === null ? options.pageSize ?? MAX_NEIGHBORS : null;
  if (
    pageSize !== null &&
    (!Number.isSafeInteger(pageSize) || pageSize < 1 || pageSize > MAX_NEIGHBORS)
  ) {
    throw new TypeError("Semantic record neighborhood page bound is invalid.");
  }
  const body: Record<string, unknown> = {
    focus_session_id: focusSessionId,
    ...(focusTurnId === null ? {} : { focus_turn_id: focusTurnId }),
    ...(cursor === null ? { page_size: pageSize } : { cursor }),
  };
  const response = await client.post(
    "/api/v1/spatial-semantic-record-neighborhoods/paged-query",
    {
      body,
      signal: options.signal,
      maxResponseBytes: MAX_RESPONSE_BYTES,
    },
  );
  return parsePagedNeighborhood(response, {
    focusSessionId,
    focusTurnId,
    maximumPageItems: pageSize ?? MAX_NEIGHBORS,
    firstPage: cursor === null,
  });
}

function parseNeighborhood(
  value: unknown,
  expectedSessionId: string,
  expectedTurnId: string | undefined,
): SpatialSemanticRecordNeighborhoodV1 {
  const record = object(value, "Semantic record neighborhood");
  exactKeys(record, [
    "schema_id",
    "state",
    "focus_session_id",
    "focus_turn_id",
    "conversation_watermark",
    "domain_record_corpus_watermark",
    "provider_id",
    "provider_plugin_id",
    "provider_capability_name",
    "truncated",
    "records",
    "edges",
  ]);
  if (record.schema_id !== SPATIAL_SEMANTIC_RECORD_NEIGHBORHOOD_SCHEMA_ID) {
    throw new TypeError("Semantic record neighborhood schema is unsupported.");
  }
  const state = oneOf(record.state, ["ready", "empty"] as const, "state");
  const focusSessionId = scalar(
    record.focus_session_id,
    1,
    MAX_ID_LENGTH,
    "Semantic record focus session identity",
  );
  const focusTurnId = record.focus_turn_id === null
    ? null
    : scalar(
      record.focus_turn_id,
      1,
      MAX_ID_LENGTH,
      "Semantic record focus turn identity",
    );
  if (
    focusSessionId !== expectedSessionId ||
    focusTurnId !== (expectedTurnId ?? null)
  ) {
    throw new TypeError("Semantic record neighborhood focus is inconsistent.");
  }
  const records = array(record.records, MAX_NEIGHBORS, "Semantic records")
    .map(parseRecord);
  const edges = array(record.edges, MAX_NEIGHBORS, "Semantic record edges")
    .map((candidate) => parseEdge(candidate));
  unique(
    records.map(recordKey),
    "Semantic record neighborhood contains duplicate record revisions.",
  );
  unique(
    edges.map((edge) => `${edge.sourceBraneId}\u0000${recordEdgeKey(edge)}`),
    "Semantic record neighborhood contains duplicate edges.",
  );
  unique(
    edges.map((edge) => String(edge.rank)),
    "Semantic record neighborhood contains duplicate ranks.",
  );
  const recordKeys = new Set(records.map(recordKey));
  if (edges.some((edge) => !recordKeys.has(recordEdgeKey(edge)))) {
    throw new TypeError("Semantic record edge target is outside the projection.");
  }
  if (state === "empty" && (records.length !== 0 || edges.length !== 0)) {
    throw new TypeError("Empty semantic record neighborhood contains results.");
  }
  const providerCapabilityName = scalar(
    record.provider_capability_name,
    1,
    MAX_ID_LENGTH,
    "Semantic record provider capability",
  );
  if (
    providerCapabilityName !==
    SPATIAL_SEMANTIC_RECORD_NEIGHBORHOOD_CAPABILITY
  ) {
    throw new TypeError("Semantic record provider capability is unsupported.");
  }
  if (typeof record.truncated !== "boolean") {
    throw new TypeError("Semantic record truncation marker is invalid.");
  }
  return {
    schemaId: SPATIAL_SEMANTIC_RECORD_NEIGHBORHOOD_SCHEMA_ID,
    state,
    focusSessionId,
    focusTurnId,
    conversationWatermark: integer(
      record.conversation_watermark,
      0,
      Number.MAX_SAFE_INTEGER,
      "Conversation watermark",
    ),
    domainRecordCorpusWatermark: digest(
      record.domain_record_corpus_watermark,
      "Domain record corpus watermark",
    ),
    providerId: identifier(record.provider_id, "Semantic record provider"),
    providerPluginId: identifier(
      record.provider_plugin_id,
      "Semantic record provider plugin",
    ),
    providerCapabilityName:
      SPATIAL_SEMANTIC_RECORD_NEIGHBORHOOD_CAPABILITY,
    truncated: record.truncated,
    records,
    edges,
  };
}

function parsePagedNeighborhood(
  value: unknown,
  expected: {
    readonly focusSessionId: string;
    readonly focusTurnId: string | null;
    readonly maximumPageItems: number;
    readonly firstPage: boolean;
  },
): SpatialSemanticRecordNeighborhoodV2 {
  const record = object(value, "Paged semantic record neighborhood");
  exactKeys(record, [
    "schema_id",
    "state",
    "focus_session_id",
    "focus_turn_id",
    "conversation_watermark",
    "domain_record_corpus_watermark",
    "provider_id",
    "provider_plugin_id",
    "provider_capability_name",
    "candidate_snapshot_truncated",
    "next_cursor",
    "records",
    "edges",
  ]);
  if (record.schema_id !== SPATIAL_SEMANTIC_RECORD_NEIGHBORHOOD_V2_SCHEMA_ID) {
    throw new TypeError("Paged semantic record neighborhood schema is unsupported.");
  }
  const state = oneOf(record.state, ["ready", "empty"] as const, "state");
  const focusSessionId = scalar(
    record.focus_session_id,
    1,
    MAX_ID_LENGTH,
    "Semantic record focus session identity",
  );
  const focusTurnId = record.focus_turn_id === null
    ? null
    : scalar(
      record.focus_turn_id,
      1,
      MAX_ID_LENGTH,
      "Semantic record focus turn identity",
    );
  if (
    focusSessionId !== expected.focusSessionId ||
    focusTurnId !== expected.focusTurnId
  ) {
    throw new TypeError("Paged semantic record neighborhood focus is inconsistent.");
  }
  if (
    record.provider_id !== SPATIAL_LOCAL_LEXICAL_RECORD_V2_PROVIDER_ID ||
    record.provider_plugin_id !== SPATIAL_LOCAL_LEXICAL_PLUGIN_ID ||
    record.provider_capability_name !==
      SPATIAL_SEMANTIC_RECORD_NEIGHBORHOOD_CAPABILITY
  ) {
    throw new TypeError("Paged semantic record provider correlation is invalid.");
  }
  const records = array(
    record.records,
    expected.maximumPageItems,
    "Paged semantic records",
  ).map(parseRecord);
  const edges = parsePagedEdges(
    record.edges,
    expected.maximumPageItems,
    expected.firstPage,
  );
  unique(
    records.map(recordKey),
    "Paged semantic record neighborhood contains duplicate record revisions.",
  );
  unique(
    edges.map((edge) => `${edge.sourceBraneId}\u0000${recordEdgeKey(edge)}`),
    "Paged semantic record neighborhood contains duplicate edges.",
  );
  const recordKeys = new Set(records.map(recordKey));
  const edgeTargets = new Set(edges.map(recordEdgeKey));
  if (
    edges.some((edge) => !recordKeys.has(recordEdgeKey(edge))) ||
    records.some((candidate) => !edgeTargets.has(recordKey(candidate)))
  ) {
    throw new TypeError("Paged semantic record graph is not closed.");
  }
  const nextCursor = record.next_cursor === null
    ? null
    : scalar(
      record.next_cursor,
      1,
      MAX_CURSOR_LENGTH,
      "Semantic record continuation cursor",
    );
  if (
    (state === "empty" &&
      (records.length !== 0 || edges.length !== 0 || nextCursor !== null)) ||
    (state === "ready" && (records.length === 0 || edges.length === 0))
  ) {
    throw new TypeError("Paged semantic record neighborhood state is inconsistent.");
  }
  if (typeof record.candidate_snapshot_truncated !== "boolean") {
    throw new TypeError("Paged semantic record candidate truncation is invalid.");
  }
  return {
    schemaId: SPATIAL_SEMANTIC_RECORD_NEIGHBORHOOD_V2_SCHEMA_ID,
    state,
    focusSessionId,
    focusTurnId,
    conversationWatermark: integer(
      record.conversation_watermark,
      0,
      Number.MAX_SAFE_INTEGER,
      "Conversation watermark",
    ),
    domainRecordCorpusWatermark: digest(
      record.domain_record_corpus_watermark,
      "Domain record corpus watermark",
    ),
    providerId: SPATIAL_LOCAL_LEXICAL_RECORD_V2_PROVIDER_ID,
    providerPluginId: SPATIAL_LOCAL_LEXICAL_PLUGIN_ID,
    providerCapabilityName: SPATIAL_SEMANTIC_RECORD_NEIGHBORHOOD_CAPABILITY,
    candidateSnapshotTruncated: record.candidate_snapshot_truncated,
    nextCursor,
    records,
    edges,
  };
}

function parsePagedEdges(
  value: unknown,
  maximumPageItems: number,
  firstPage: boolean,
): readonly SpatialSemanticRecordEdge[] {
  const raw = array(value, maximumPageItems, "Paged semantic record edges");
  let firstRank: number | undefined;
  return raw.map((candidate, index) => {
    const edge = parseEdge(candidate, MAX_PAGED_RESULTS);
    firstRank ??= edge.rank;
    if (
      edge.rank > MAX_PAGED_RESULTS ||
      edge.rank !== firstRank + index ||
      (firstPage && firstRank !== 1)
    ) {
      throw new TypeError("Paged semantic record edge rank is invalid.");
    }
    return edge;
  });
}

function parseRecord(value: unknown): SpatialSemanticRecordNode {
  const record = object(value, "Semantic record");
  exactKeys(record, [
    "record_type_id",
    "record_id",
    "revision",
    "version_brane_id",
    "label",
    "summary",
    "updated_at",
    "source_event_sequence",
  ]);
  return {
    recordTypeId: identifier(record.record_type_id, "Semantic record type"),
    recordId: scalar(record.record_id, 1, MAX_ID_LENGTH, "Semantic record identity"),
    revision: integer(record.revision, 1, Number.MAX_SAFE_INTEGER, "Semantic record revision"),
    versionBraneId: scalar(
      record.version_brane_id,
      1,
      MAX_ID_LENGTH,
      "Semantic record version brane identity",
    ),
    label: displayText(
      record.label,
      1,
      MAX_LABEL_LENGTH,
      false,
      "Semantic record label",
    ),
    summary: displayText(
      record.summary,
      0,
      MAX_SUMMARY_LENGTH,
      true,
      "Semantic record summary",
    ),
    updatedAt: timestamp(record.updated_at, "Semantic record update time"),
    sourceEventSequence: integer(
      record.source_event_sequence,
      1,
      Number.MAX_SAFE_INTEGER,
      "Semantic record source event sequence",
    ),
  };
}

function parseEdge(
  value: unknown,
  maximumRank = MAX_NEIGHBORS,
): SpatialSemanticRecordEdge {
  const record = object(value, "Semantic record edge");
  exactKeys(record, [
    "source_brane_id",
    "target_record_type_id",
    "target_record_id",
    "target_revision",
    "kind",
    "score",
    "rank",
  ]);
  if (record.kind !== "semantic_similarity") {
    throw new TypeError("Semantic record edge kind is invalid.");
  }
  const score = record.score;
  if (typeof score !== "number" || !Number.isFinite(score) || score < 0 || score > 1) {
    throw new TypeError("Semantic record edge score is invalid.");
  }
  return {
    sourceBraneId: scalar(
      record.source_brane_id,
      1,
      MAX_ID_LENGTH,
      "Semantic record edge source",
    ),
    targetRecordTypeId: identifier(
      record.target_record_type_id,
      "Semantic record edge target type",
    ),
    targetRecordId: scalar(
      record.target_record_id,
      1,
      MAX_ID_LENGTH,
      "Semantic record edge target",
    ),
    targetRevision: integer(
      record.target_revision,
      1,
      Number.MAX_SAFE_INTEGER,
      "Semantic record edge target revision",
    ),
    kind: "semantic_similarity",
    score,
    rank: integer(
      record.rank,
      1,
      maximumRank,
      "Semantic record edge rank",
    ),
  };
}

function recordKey(record: SpatialSemanticRecordNode): string {
  return `${record.recordTypeId}\u0000${record.recordId}\u0000${record.revision}`;
}

function recordEdgeKey(edge: SpatialSemanticRecordEdge): string {
  return `${edge.targetRecordTypeId}\u0000${edge.targetRecordId}\u0000${edge.targetRevision}`;
}

function object(value: unknown, label: string): Record<string, unknown> {
  if (typeof value !== "object" || value === null || Array.isArray(value)) {
    throw new TypeError(`${label} is invalid.`);
  }
  return value as Record<string, unknown>;
}

function exactKeys(record: Record<string, unknown>, keys: readonly string[]): void {
  const expected = new Set(keys);
  if (
    keys.some((key) => !Object.hasOwn(record, key)) ||
    Object.keys(record).some((key) => !expected.has(key))
  ) {
    throw new TypeError("Semantic record response shape is invalid.");
  }
}

function array(value: unknown, maximum: number, label: string): readonly unknown[] {
  if (!Array.isArray(value) || value.length > maximum) {
    throw new TypeError(`${label} is invalid.`);
  }
  return value;
}

function identifier(value: unknown, label: string): string {
  const result = scalar(value, 1, MAX_ID_LENGTH, label);
  if (!ID.test(result)) throw new TypeError(`${label} is invalid.`);
  return result;
}

function scalar(
  value: unknown,
  minimum: number,
  maximum: number,
  label: string,
): string {
  if (typeof value !== "string" || value !== value.trim()) {
    throw new TypeError(`${label} is invalid.`);
  }
  const length = [...value].length;
  if (length < minimum || length > maximum || /[\u0000-\u001f\u007f]/u.test(value)) {
    throw new TypeError(`${label} is invalid.`);
  }
  return value;
}

function displayText(
  value: unknown,
  minimum: number,
  maximum: number,
  allowHostSeparators: boolean,
  label: string,
): string {
  if (typeof value !== "string" || value.normalize("NFC") !== value) {
    throw new TypeError(`${label} is invalid.`);
  }
  const characters = [...value];
  if (characters.length < minimum || characters.length > maximum) {
    throw new TypeError(`${label} is invalid.`);
  }
  for (const character of characters) {
    if (allowHostSeparators && character === "\n") continue;
    if (character !== " " && /[\p{C}\p{Z}]/u.test(character)) {
      throw new TypeError(`${label} is invalid.`);
    }
  }
  return value;
}

function integer(
  value: unknown,
  minimum: number,
  maximum: number,
  label: string,
): number {
  if (!Number.isSafeInteger(value) || (value as number) < minimum || (value as number) > maximum) {
    throw new TypeError(`${label} is invalid.`);
  }
  return value as number;
}

function digest(value: unknown, label: string): string {
  if (typeof value !== "string" || !SHA256.test(value)) {
    throw new TypeError(`${label} is invalid.`);
  }
  return value;
}

function timestamp(value: unknown, label: string): string {
  const result = scalar(value, 1, 64, label);
  if (!Number.isFinite(Date.parse(result))) throw new TypeError(`${label} is invalid.`);
  return result;
}

function oneOf<const Values extends readonly string[]>(
  value: unknown,
  values: Values,
  label: string,
): Values[number] {
  if (typeof value !== "string" || !values.includes(value)) {
    throw new TypeError(`Semantic record neighborhood ${label} is invalid.`);
  }
  return value as Values[number];
}

function unique(values: readonly string[], message: string): void {
  if (new Set(values).size !== values.length) throw new TypeError(message);
}
