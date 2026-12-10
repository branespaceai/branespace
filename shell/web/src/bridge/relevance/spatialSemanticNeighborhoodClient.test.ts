// @vitest-environment node
import { describe, expect, test, vi } from "vitest";

import type { TrustedRouteClient } from "../transport/trustedRouteClient";
import { ApiClientError } from "../transport/apiClient";
import {
  queryPagedSpatialSemanticNeighborhood,
  querySpatialSemanticNeighborhood,
} from "./spatialSemanticNeighborhoodClient";
import {
  SPATIAL_LOCAL_LEXICAL_PLUGIN_ID,
  SPATIAL_LOCAL_LEXICAL_PROVIDER_ID,
  SPATIAL_LOCAL_LEXICAL_V2_PROVIDER_ID,
  SpatialRelevanceQueryBusy,
} from "../../contracts/relevance/spatial";

const SESSION_ID = "74c2fe12-9b37-44c3-adb5-d0aae6c3c648";
const FOCUS_BRANE_ID = `brane_${"a".repeat(32)}`;
const NEIGHBOR_BRANE_ID = `brane_${"b".repeat(32)}`;

describe("spatial semantic neighborhood Core adapter", () => {
  test("preserves raw declared cosine independently of the presentation score", async () => {
    const page = pagedProjection();
    const scoreDetails = {
      value: "0.64", metric: "cosine_similarity", ranking_space_id: "example.space.v1",
      ranking_space_digest: `sha256:${"a".repeat(64)}`, score_semantics_id: "example.score.v1",
      score_semantics_digest: `sha256:${"b".repeat(64)}`,
    };
    Object.assign(page.edges[0]!, { score_details: scoreDetails });
    const post = vi.fn<TrustedRouteClient["post"]>().mockResolvedValue(page);
    const result = await queryPagedSpatialSemanticNeighborhood(routeClient(post), { focusSessionId: SESSION_ID });
    expect(result.edges[0]).toMatchObject({ score: 0.82, relevanceScores: [{
      value: "0.64", metric: "cosine_similarity", rankingSpaceId: "example.space.v1",
      rankingSpaceDigest: scoreDetails.ranking_space_digest, scoreSemanticsId: "example.score.v1",
      scoreSemanticsDigest: scoreDetails.score_semantics_digest,
    }] });
  });

  test.each([undefined, null])("does not infer cosine from an old message score (%s)", async details => {
    const page = pagedProjection();
    if (details !== undefined) Object.assign(page.edges[0]!, { score_details: details });
    const post = vi.fn<TrustedRouteClient["post"]>().mockResolvedValue(page);
    const result = await queryPagedSpatialSemanticNeighborhood(routeClient(post), { focusSessionId: SESSION_ID });
    expect(result.edges[0]).not.toHaveProperty("relevanceScores");
  });

  test.each(["1.0000000000000001", "0.640", 0.64])("rejects invalid declared message cosine %s", async value => {
    const page = pagedProjection();
    Object.assign(page.edges[0]!, { score_details: {
      value, metric: "cosine_similarity", ranking_space_id: "example.space.v1",
      ranking_space_digest: `sha256:${"a".repeat(64)}`, score_semantics_id: "example.score.v1",
      score_semantics_digest: `sha256:${"b".repeat(64)}`,
    } });
    const post = vi.fn<TrustedRouteClient["post"]>().mockResolvedValue(page);
    await expect(queryPagedSpatialSemanticNeighborhood(routeClient(post), { focusSessionId: SESSION_ID }))
      .rejects.toThrow("Relevance score is invalid");
  });

  test.each(["a".repeat(279) + "🌧", "🌧".repeat(280)])("accepts a summary bounded in Unicode code points", async (summary) => {
    const page = pagedProjection();
    page.nodes[0]!.summary = summary;
    const post = vi.fn<TrustedRouteClient["post"]>().mockResolvedValue(page);
    const result = await queryPagedSpatialSemanticNeighborhood(routeClient(post), { focusSessionId: SESSION_ID });
    expect(result.nodes[0]!.summary).toBe(summary);
    page.nodes[0]!.summary += "a";
    await expect(queryPagedSpatialSemanticNeighborhood(routeClient(post), { focusSessionId: SESSION_ID }))
      .rejects.toThrow("Spatial node summary is invalid.");
  });

  test("recognizes only the exact pre-dispatch busy response and never retries in transport", async () => {
    for (const [status, detailCode] of [[429, "relevance.query_busy"], [425, "relevance.source_refresh_pending"], [429, undefined],
      [503, "relevance.query_busy"]] as const) {
      const error = new ApiClientError("Unavailable", "http", status, detailCode);
      const post = vi.fn<TrustedRouteClient["post"]>().mockRejectedValue(error);
      const result = queryPagedSpatialSemanticNeighborhood(routeClient(post), { focusSessionId: SESSION_ID });
      if ((status === 429 && detailCode === "relevance.query_busy") ||
        (status === 425 && detailCode === "relevance.source_refresh_pending")) {
        await expect(result).rejects.toBeInstanceOf(SpatialRelevanceQueryBusy);
      } else await expect(result).rejects.toBe(error);
      expect(post).toHaveBeenCalledOnce();
      expect(post.mock.calls[0]?.[1].errorDetails).toEqual({
        425: ["relevance.source_refresh_pending"], 429: ["relevance.query_busy"], 503: ["relevance.source_unavailable"],
      });
    }
  });

  test("recognizes only Core's exact source-unavailable response without retrying", async () => {
    for (const [status, detailCode] of [[503, "relevance.source_unavailable"],
      [503, undefined], [403, "relevance.source_unavailable"]] as const) {
      const error = new ApiClientError("Unavailable", "http", status, detailCode);
      const post = vi.fn<TrustedRouteClient["post"]>().mockRejectedValue(error);
      const result = queryPagedSpatialSemanticNeighborhood(routeClient(post), { focusSessionId: SESSION_ID });
      if (status === 503 && detailCode === "relevance.source_unavailable") {
        await expect(result).rejects.toMatchObject({ outcome: "source_unavailable" });
      } else await expect(result).rejects.toBe(error);
      expect(post).toHaveBeenCalledOnce();
    }
  });

  test("distinguishes a frozen index from a transient failure without retrying", async () => {
    const post = vi.fn<TrustedRouteClient["post"]>().mockRejectedValue(
      new ApiClientError("Locked", "http", 423),
    );
    await expect(queryPagedSpatialSemanticNeighborhood(routeClient(post), {
      focusSessionId: SESSION_ID,
    })).rejects.toMatchObject({ outcome: "indexing_needs_attention" });
    expect(post).toHaveBeenCalledTimes(1);
  });

  test("requests and validates the first whole-conversation page", async () => {
    const post = vi.fn<TrustedRouteClient["post"]>(async () =>
      pagedProjection(),
    );

    const result = await queryPagedSpatialSemanticNeighborhood(
      routeClient(post),
      {
        focusSessionId: SESSION_ID,
        pageSize: 24,
      },
    );

    expect(post).toHaveBeenCalledWith(
      "/api/v1/spatial-semantic-neighborhoods/paged-query",
      expect.objectContaining({
        maxResponseBytes: 262_144,
        body: {
          focus_session_id: SESSION_ID,
          page_size: 24,
        },
      }),
    );
    expect(result).toMatchObject({
      schemaId: "spatial.semantic_neighborhood.v2",
      sourceWatermark: 401,
      conversationWatermark: 401,
      providerId: SPATIAL_LOCAL_LEXICAL_V2_PROVIDER_ID,
      candidateSnapshotTruncated: false,
      nextCursor: "cursor-page-2",
    });
    expect(result.edges[0]?.rank).toBe(1);
  });

  test("sends an opaque continuation without changing its absolute rank", async () => {
    const post = vi.fn<TrustedRouteClient["post"]>(async () =>
      pagedProjection({ rank: 25, nextCursor: null }),
    );

    const result = await queryPagedSpatialSemanticNeighborhood(
      routeClient(post),
      {
        focusSessionId: SESSION_ID,
        cursor: "cursor-page-2",
      },
    );

    expect(post).toHaveBeenCalledWith(
      "/api/v1/spatial-semantic-neighborhoods/paged-query",
      expect.objectContaining({
        body: {
          focus_session_id: SESSION_ID,
          cursor: "cursor-page-2",
        },
      }),
    );
    expect(post.mock.calls[0]?.[1]).not.toHaveProperty("body.page_size");
    expect(result.edges[0]?.rank).toBe(25);
    expect(result.nextCursor).toBeNull();
  });

  test("rejects a first page whose absolute ranks do not start at one", async () => {
    const post = vi.fn<TrustedRouteClient["post"]>(async () =>
      pagedProjection({ rank: 25 }),
    );

    await expect(
      queryPagedSpatialSemanticNeighborhood(routeClient(post), {
        focusSessionId: SESSION_ID,
      }),
    ).rejects.toThrow("Spatial paged neighborhood edge rank is invalid.");
  });

  test("rejects an invalid page bound before contacting Core", async () => {
    const post = vi.fn<TrustedRouteClient["post"]>();

    await expect(
      queryPagedSpatialSemanticNeighborhood(routeClient(post), {
        focusSessionId: SESSION_ID,
        pageSize: 25,
      }),
    ).rejects.toThrow("Spatial neighborhood page bound is invalid.");
    expect(post).not.toHaveBeenCalled();
  });

  test("queries the exact bounded semantic provider and validates provenance", async () => {
    const post = vi.fn<TrustedRouteClient["post"]>(async () => projection());
    const result = await querySpatialSemanticNeighborhood(routeClient(post), {
      focusSessionId: SESSION_ID,
      maxNeighbors: 12,
    });

    expect(post).toHaveBeenCalledWith(
      "/api/v1/spatial-semantic-neighborhoods/query",
      expect.objectContaining({
        maxResponseBytes: 262_144,
        body: {
          focus_session_id: SESSION_ID,
          max_neighbors: 12,
        },
      }),
    );
    expect(result).toMatchObject({
      state: "ready",
      focusSessionId: SESSION_ID,
      providerId: SPATIAL_LOCAL_LEXICAL_PROVIDER_ID,
      providerPluginId: SPATIAL_LOCAL_LEXICAL_PLUGIN_ID,
      sourceWatermark: 248,
    });
    expect(result.nodes.map((node) => node.braneId)).toEqual([
      FOCUS_BRANE_ID,
      NEIGHBOR_BRANE_ID,
    ]);
    expect(result.edges).toEqual([
      {
        sourceBraneId: FOCUS_BRANE_ID,
        targetBraneId: NEIGHBOR_BRANE_ID,
        kind: "semantic_similarity",
        score: 0.82,
        rank: 1,
      },
    ]);
  });

  test("rejects a projection from a different semantic provider", async () => {
    const post = vi.fn<TrustedRouteClient["post"]>(async () => ({
      ...projection(),
      provider_id: "ai.branespace.spatial.unexpected.default",
    }));

    await expect(
      querySpatialSemanticNeighborhood(routeClient(post), {
        focusSessionId: SESSION_ID,
      }),
    ).rejects.toThrow("Spatial semantic provider correlation is invalid.");
  });

  test("rejects a projection attributed to a different provider plugin", async () => {
    const post = vi.fn<TrustedRouteClient["post"]>(async () => ({
      ...projection(),
      provider_plugin_id: "ai.branespace.spatial.unexpected",
    }));

    await expect(
      querySpatialSemanticNeighborhood(routeClient(post), {
        focusSessionId: SESSION_ID,
      }),
    ).rejects.toThrow(
      "Spatial semantic provider plugin correlation is invalid.",
    );
  });

  test("rejects unbounded requests before contacting Core", async () => {
    const post = vi.fn<TrustedRouteClient["post"]>();

    await expect(
      querySpatialSemanticNeighborhood(routeClient(post), {
        focusSessionId: SESSION_ID,
        maxNeighbors: 25,
      }),
    ).rejects.toThrow("Spatial neighborhood bound is invalid.");
    expect(post).not.toHaveBeenCalled();
  });

  test("accepts sixteen bounded focus messages plus twenty-four neighbors", async () => {
    const focusBase = projection().nodes[0];
    const neighborBase = projection().nodes[1];
    const focusNodes = Array.from({ length: 16 }, (_, index) => ({
      ...focusBase,
      brane_id: `brane_focus_${String(index).padStart(2, "0")}`,
      turn_id: `turn-focus-${String(index).padStart(2, "0")}`,
      title: `Focus message ${index + 1}`,
    }));
    const neighborNodes = Array.from({ length: 24 }, (_, index) => ({
      ...neighborBase,
      brane_id: `brane_neighbor_${String(index).padStart(2, "0")}`,
      session_id: `session-neighbor-${String(index).padStart(2, "0")}`,
      turn_id: `turn-neighbor-${String(index).padStart(2, "0")}`,
      title: `Neighbor ${index + 1}`,
    }));
    const post = vi.fn<TrustedRouteClient["post"]>(async () => ({
      ...projection(),
      nodes: [...focusNodes, ...neighborNodes],
      edges: neighborNodes.map((node, index) => ({
        source_brane_id: focusNodes[0].brane_id,
        target_brane_id: node.brane_id,
        kind: "semantic_similarity",
        score: 0.9 - index / 100,
        rank: index + 1,
      })),
    }));

    const result = await querySpatialSemanticNeighborhood(routeClient(post), {
      focusSessionId: SESSION_ID,
      maxNeighbors: 24,
    });

    expect(result.nodes).toHaveLength(40);
    expect(result.nodes.filter((node) => node.isFocus)).toHaveLength(16);
    expect(result.edges).toHaveLength(24);
  });

  test("accepts a focus-only empty projection", async () => {
    const post = vi.fn<TrustedRouteClient["post"]>(async () => ({
      ...projection(),
      state: "empty",
      nodes: [projection().nodes[0]],
      edges: [],
    }));

    const result = await querySpatialSemanticNeighborhood(routeClient(post), {
      focusSessionId: SESSION_ID,
    });

    expect(result.state).toBe("empty");
    expect(result.nodes).toHaveLength(1);
    expect(result.edges).toHaveLength(0);
  });

  test("rejects a ready projection with no exact focus node", async () => {
    const post = vi.fn<TrustedRouteClient["post"]>(async () => ({
      ...projection(),
      nodes: [projection().nodes[1]],
      edges: [],
    }));

    await expect(
      querySpatialSemanticNeighborhood(routeClient(post), {
        focusSessionId: SESSION_ID,
      }),
    ).rejects.toThrow("Spatial ready neighborhood graph is incomplete.");
  });

  test("rejects same-session and unlinked target claims", async () => {
    const sameSession = {
      ...projection().nodes[1],
      brane_id: `brane_${"c".repeat(32)}`,
      session_id: SESSION_ID,
    };
    const unlinked = {
      ...projection().nodes[1],
      brane_id: `brane_${"d".repeat(32)}`,
      session_id: "session-unlinked",
      turn_id: "turn-unlinked",
    };
    const sameSessionPost = vi.fn<TrustedRouteClient["post"]>(async () => ({
      ...projection(),
      nodes: [projection().nodes[0], sameSession],
      edges: [
        {
          ...projection().edges[0],
          target_brane_id: sameSession.brane_id,
        },
      ],
    }));
    const unlinkedPost = vi.fn<TrustedRouteClient["post"]>(async () => ({
      ...projection(),
      nodes: [...projection().nodes, unlinked],
    }));

    await expect(
      querySpatialSemanticNeighborhood(routeClient(sameSessionPost), {
        focusSessionId: SESSION_ID,
      }),
    ).rejects.toThrow("Spatial neighborhood target provenance is invalid.");
    await expect(
      querySpatialSemanticNeighborhood(routeClient(unlinkedPost), {
        focusSessionId: SESSION_ID,
      }),
    ).rejects.toThrow("Spatial neighborhood contains an unlinked target.");
  });

  test("rejects wrong-session focus and focus-mislabeled target claims", async () => {
    const wrongFocusPost = vi.fn<TrustedRouteClient["post"]>(async () => ({
      ...projection(),
      nodes: projection().nodes.map((node) =>
        node.is_focus
          ? { ...node, session_id: "session-wrong-focus" }
          : node,
      ),
    }));
    const mislabeledTargetPost = vi.fn<TrustedRouteClient["post"]>(async () => ({
      ...projection(),
      nodes: projection().nodes.map((node) =>
        node.brane_id === NEIGHBOR_BRANE_ID
          ? { ...node, is_focus: true, session_id: SESSION_ID }
          : node,
      ),
    }));

    await expect(
      querySpatialSemanticNeighborhood(routeClient(wrongFocusPost), {
        focusSessionId: SESSION_ID,
      }),
    ).rejects.toThrow("Spatial neighborhood focus provenance is invalid.");
    await expect(
      querySpatialSemanticNeighborhood(routeClient(mislabeledTargetPost), {
        focusSessionId: SESSION_ID,
      }),
    ).rejects.toThrow("Spatial ready neighborhood graph is incomplete.");
  });

  test("rejects reversed edges and duplicate ranks", async () => {
    const reversedPost = vi.fn<TrustedRouteClient["post"]>(async () => ({
      ...projection(),
      edges: [
        {
          ...projection().edges[0],
          source_brane_id: NEIGHBOR_BRANE_ID,
          target_brane_id: FOCUS_BRANE_ID,
        },
      ],
    }));
    const secondNeighbor = {
      ...projection().nodes[1],
      brane_id: `brane_${"e".repeat(32)}`,
      session_id: "session-second-neighbor",
      turn_id: "turn-second-neighbor",
    };
    const duplicateRankPost = vi.fn<TrustedRouteClient["post"]>(async () => ({
      ...projection(),
      nodes: [...projection().nodes, secondNeighbor],
      edges: [
        projection().edges[0],
        {
          ...projection().edges[0],
          target_brane_id: secondNeighbor.brane_id,
          rank: 1,
        },
      ],
    }));

    await expect(
      querySpatialSemanticNeighborhood(routeClient(reversedPost), {
        focusSessionId: SESSION_ID,
      }),
    ).rejects.toThrow("Spatial neighborhood edge direction is invalid.");
    await expect(
      querySpatialSemanticNeighborhood(routeClient(duplicateRankPost), {
        focusSessionId: SESSION_ID,
      }),
    ).rejects.toThrow("Spatial neighborhood edge rank is invalid.");
  });

  test("rejects latest-query turn version skew", async () => {
    const post = vi.fn<TrustedRouteClient["post"]>(async () => ({
      ...projection(),
      focus_turn_id: projection().nodes[0].turn_id,
    }));

    await expect(
      querySpatialSemanticNeighborhood(routeClient(post), {
        focusSessionId: SESSION_ID,
      }),
    ).rejects.toThrow("Spatial neighborhood turn correlation is invalid.");
  });
});

function projection() {
  return {
    schema_id: "spatial.semantic_neighborhood.v1",
    state: "ready",
    focus_session_id: SESSION_ID,
    focus_turn_id: null,
    source_watermark: 248,
    provider_id: SPATIAL_LOCAL_LEXICAL_PROVIDER_ID,
    provider_plugin_id: SPATIAL_LOCAL_LEXICAL_PLUGIN_ID,
    provider_capability_name: "spatial.semantic_neighborhood.rank",
    truncated: false,
    nodes: [
      {
        brane_id: FOCUS_BRANE_ID,
        session_id: SESSION_ID,
        turn_id: "91c62d32-17af-49fb-b8e1-9e62508ff031",
        role: "assistant",
        title: "John von Neumann",
        summary: "A completed answer in the current conversation.",
        created_at: "2026-08-24T11:00:00.000Z",
        source_event_sequence: 241,
        is_focus: true,
      },
      {
        brane_id: NEIGHBOR_BRANE_ID,
        session_id: "f249054a-401f-4838-8bd2-b713bfa81f4c",
        turn_id: "b43b2226-ce31-4fea-a263-9b7bcc34bbd5",
        role: "assistant",
        title: "A related conversation",
        summary: "Semantically related durable content from another session.",
        created_at: "2026-08-24T11:30:00.000Z",
        source_event_sequence: 245,
        is_focus: false,
      },
    ],
    edges: [
      {
        source_brane_id: FOCUS_BRANE_ID,
        target_brane_id: NEIGHBOR_BRANE_ID,
        kind: "semantic_similarity",
        score: 0.82,
        rank: 1,
      },
    ],
  };
}

function pagedProjection(options: {
  readonly rank?: number;
  readonly nextCursor?: string | null;
} = {}) {
  const rank = options.rank ?? 1;
  return {
    schema_id: "spatial.semantic_neighborhood.v2",
    state: "ready",
    focus_session_id: SESSION_ID,
    focus_turn_id: null,
    conversation_watermark: 401,
    provider_id: SPATIAL_LOCAL_LEXICAL_V2_PROVIDER_ID,
    provider_plugin_id: SPATIAL_LOCAL_LEXICAL_PLUGIN_ID,
    provider_capability_name: "relevance.query",
    candidate_snapshot_truncated: false,
    next_cursor:
      options.nextCursor === undefined ? "cursor-page-2" : options.nextCursor,
    nodes: [
      {
        brane_id: FOCUS_BRANE_ID,
        session_id: SESSION_ID,
        turn_id: "91c62d32-17af-49fb-b8e1-9e62508ff031",
        role: "assistant",
        title: "John von Neumann",
        summary: "A completed answer in the current conversation.",
        created_at: "2026-08-24T11:00:00.000Z",
        source_event_sequence: 241,
        is_focus: true,
      },
      {
        brane_id: NEIGHBOR_BRANE_ID,
        session_id: "f249054a-401f-4838-8bd2-b713bfa81f4c",
        turn_id: "b43b2226-ce31-4fea-a263-9b7bcc34bbd5",
        role: "assistant",
        title: "A related conversation",
        summary: "Semantically related durable content from another session.",
        created_at: "2026-08-24T11:30:00.000Z",
        source_event_sequence: 245,
        is_focus: false,
      },
    ],
    edges: [
      {
        source_brane_id: FOCUS_BRANE_ID,
        target_brane_id: NEIGHBOR_BRANE_ID,
        kind: "semantic_similarity",
        score: 0.82,
        rank,
      },
    ],
  };
}

function routeClient(post: TrustedRouteClient["post"]): TrustedRouteClient {
  return {
    get: vi.fn(),
    post,
    postBinary: vi.fn(),
    postWithoutBody: vi.fn(),
    put: vi.fn(),
    delete: vi.fn(),
  };
}
