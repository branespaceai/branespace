// @vitest-environment node
import { describe, expect, test, vi } from "vitest";

import type { TrustedRouteClient } from "../transport/trustedRouteClient";
import {
  createSpatialSemanticRecordOperations,
  queryPagedSpatialSemanticRecordNeighborhood,
} from "./spatialSemanticRecordClient";

describe("trusted semantic-record spatial bridge", () => {
  test("requests and validates an exact whole-conversation record page", async () => {
    const post = vi.fn<TrustedRouteClient["post"]>().mockResolvedValue(
      pagedProjection(),
    );

    await expect(queryPagedSpatialSemanticRecordNeighborhood(
      { post } as unknown as TrustedRouteClient,
      {
        focusSessionId: "session-1",
        focusTurnId: "turn-1",
        pageSize: 24,
      },
    )).resolves.toMatchObject({
      schemaId: "spatial.semantic_record_neighborhood.v2",
      providerId: "ai.branespace.spatial.local_lexical.semantic_record_v2",
      candidateSnapshotTruncated: false,
      nextCursor: "record-page-2",
      edges: [{ rank: 1 }],
    });
    expect(post).toHaveBeenCalledWith(
      "/api/v1/spatial-semantic-record-neighborhoods/paged-query",
      {
        body: {
          focus_session_id: "session-1",
          focus_turn_id: "turn-1",
          page_size: 24,
        },
        signal: undefined,
        maxResponseBytes: 262_144,
      },
    );
  });

  test("returns an absolute-rank continuation without interpreting its cursor", async () => {
    const post = vi.fn<TrustedRouteClient["post"]>().mockResolvedValue(
      pagedProjection({ rank: 25, nextCursor: null, focusTurnId: null }),
    );

    const result = await queryPagedSpatialSemanticRecordNeighborhood(
      { post } as unknown as TrustedRouteClient,
      { focusSessionId: "session-1", cursor: "record-page-2" },
    );

    expect(post.mock.calls[0]?.[1].body).toEqual({
      focus_session_id: "session-1",
      cursor: "record-page-2",
    });
    expect(result.edges[0]?.rank).toBe(25);
    expect(result.nextCursor).toBeNull();
  });

  test("rejects drifting v2 provenance and first-page rank", async () => {
    const wrongProvider = pagedProjection({ focusTurnId: null });
    wrongProvider.provider_id = "ai.example.semantic.default";
    await expect(queryPagedSpatialSemanticRecordNeighborhood(
      {
        post: vi.fn<TrustedRouteClient["post"]>().mockResolvedValue(
          wrongProvider,
        ),
      } as unknown as TrustedRouteClient,
      { focusSessionId: "session-1" },
    )).rejects.toThrow("provider correlation");

    await expect(queryPagedSpatialSemanticRecordNeighborhood(
      {
        post: vi.fn<TrustedRouteClient["post"]>().mockResolvedValue(
          pagedProjection({ rank: 25, focusTurnId: null }),
        ),
      } as unknown as TrustedRouteClient,
      { focusSessionId: "session-1" },
    )).rejects.toThrow("edge rank");
  });

  test("uses the fixed body-scoped route and parses the closed projection", async () => {
    const post = vi.fn<TrustedRouteClient["post"]>().mockResolvedValue(projection());
    const operations = createSpatialSemanticRecordOperations(
      { post } as unknown as TrustedRouteClient,
    );

    await expect(
      operations.querySpatialSemanticRecordNeighborhood({
        focusSessionId: "session-1",
        focusTurnId: "turn-1",
        maxNeighbors: 12,
      }),
    ).resolves.toMatchObject({
      schemaId: "spatial.semantic_record_neighborhood.v1",
      records: [{ recordTypeId: "example.record.v1", recordId: "record-1" }],
      edges: [{ sourceBraneId: "message-brane-1", targetRevision: 3 }],
    });
    expect(post).toHaveBeenCalledWith(
      "/api/v1/spatial-semantic-record-neighborhoods/query",
      {
        body: {
          focus_session_id: "session-1",
          focus_turn_id: "turn-1",
          max_neighbors: 12,
        },
        signal: undefined,
        maxResponseBytes: 262_144,
      },
    );
  });

  test("omits an absent focus turn instead of serializing null", async () => {
    const value = projection();
    value.focus_turn_id = null;
    const post = vi.fn<TrustedRouteClient["post"]>().mockResolvedValue(value);
    const operations = createSpatialSemanticRecordOperations(
      { post } as unknown as TrustedRouteClient,
    );
    await operations.querySpatialSemanticRecordNeighborhood({
      focusSessionId: "session-1",
      maxNeighbors: 1,
    });
    expect(post.mock.calls[0]?.[1].body).toEqual({
      focus_session_id: "session-1",
      max_neighbors: 1,
    });
  });

  test("accepts the ADR-151 512-scalar summary bound", async () => {
    const value = projection();
    value.records[0]!.label = " Padded but printable label ";
    value.records[0]!.summary = `first\n${"s".repeat(394)}\nsecond`;
    const operations = createSpatialSemanticRecordOperations({
      post: vi.fn<TrustedRouteClient["post"]>().mockResolvedValue(value),
    } as unknown as TrustedRouteClient);
    await expect(operations.querySpatialSemanticRecordNeighborhood({
      focusSessionId: "session-1",
      focusTurnId: "turn-1",
      maxNeighbors: 1,
    })).resolves.toMatchObject({
      records: [{
        label: " Padded but printable label ",
        summary: `first\n${"s".repeat(394)}\nsecond`,
      }],
    });
  });

  test("rejects drifting shapes and edges outside the bounded projection", async () => {
    const extra = projection();
    Object.assign(extra.records[0], { script: "alert(1)" });
    const extraOperations = createSpatialSemanticRecordOperations({
      post: vi.fn<TrustedRouteClient["post"]>().mockResolvedValue(extra),
    } as unknown as TrustedRouteClient);
    await expect(
      extraOperations.querySpatialSemanticRecordNeighborhood({
        focusSessionId: "session-1",
        focusTurnId: "turn-1",
        maxNeighbors: 12,
      }),
    ).rejects.toThrow("response shape");

    const dangling = projection();
    dangling.edges[0].target_record_id = "missing";
    const danglingOperations = createSpatialSemanticRecordOperations({
      post: vi.fn<TrustedRouteClient["post"]>().mockResolvedValue(dangling),
    } as unknown as TrustedRouteClient);
    await expect(
      danglingOperations.querySpatialSemanticRecordNeighborhood({
        focusSessionId: "session-1",
        focusTurnId: "turn-1",
        maxNeighbors: 12,
      }),
    ).rejects.toThrow("outside the projection");
  });
});

function projection() {
  return {
    schema_id: "spatial.semantic_record_neighborhood.v1",
    state: "ready",
    focus_session_id: "session-1",
    focus_turn_id: "turn-1" as string | null,
    conversation_watermark: 4,
    domain_record_corpus_watermark: `sha256:${"8".repeat(64)}`,
    provider_id: "ai.example.semantic.default",
    provider_plugin_id: "ai.example.semantic",
    provider_capability_name: "spatial.semantic_record_neighborhood.rank",
    truncated: false,
    records: [
      {
        record_type_id: "example.record.v1",
        record_id: "record-1",
        revision: 3,
        version_brane_id: "record-version-brane-3",
        label: "Example",
        summary: "A semantically related record",
        updated_at: "2026-08-29T10:00:00Z",
        source_event_sequence: 9,
      },
    ],
    edges: [
      {
        source_brane_id: "message-brane-1",
        target_record_type_id: "example.record.v1",
        target_record_id: "record-1",
        target_revision: 3,
        kind: "semantic_similarity",
        score: 0.84,
        rank: 1,
      },
    ],
  };
}

function pagedProjection(
  options: {
    readonly rank?: number;
    readonly nextCursor?: string | null;
    readonly focusTurnId?: string | null;
  } = {},
) {
  const value = projection();
  value.schema_id = "spatial.semantic_record_neighborhood.v2";
  value.provider_id =
    "ai.branespace.spatial.local_lexical.semantic_record_v2";
  value.provider_plugin_id = "ai.branespace.spatial.local_lexical";
  value.focus_turn_id = options.focusTurnId === undefined
    ? "turn-1"
    : options.focusTurnId;
  value.edges[0]!.rank = options.rank ?? 1;
  const { truncated: _legacyTruncation, ...base } = value;
  void _legacyTruncation;
  return {
    ...base,
    candidate_snapshot_truncated: false,
    next_cursor: options.nextCursor === undefined
      ? "record-page-2"
      : options.nextCursor,
  };
}
