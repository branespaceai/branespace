// @vitest-environment node
import {
  describe,
  expect,
  test,
} from "vitest";
import {
  semanticRelationKey,
  resolveSemanticRelationFocus,
  selectReaderSemanticRelations,
  rankReaderSemanticRelations,
  semanticRelationOrdinalSalience,
} from "./semanticRelations";

describe("semanticRelations", () => {


  test("resolves every direct endpoint for a shared hovered satellite", () => {
    const relations = [
      { anchorId: "message-a", satelliteId: "shared", similarity: 0.96 },
      { anchorId: "message-b", satelliteId: "shared", similarity: 0.92 },
      { anchorId: "message-b", satelliteId: "other", similarity: 0.84 },
    ];

    const focus = resolveSemanticRelationFocus(relations, {
      hoveredSatelliteId: "shared",
      selectedPrimaryId: "message-b",
    });

    expect(focus.active).toBe(true);
    expect([...focus.primaryIds]).toEqual(["message-a", "message-b"]);
    expect([...focus.satelliteIds]).toEqual(["shared"]);
    expect([...focus.edges].map(([key, edge]) => [key, edge.source])).toEqual([
      [semanticRelationKey(relations[0]!), "hovered-satellite"],
      [semanticRelationKey(relations[1]!), "hovered-satellite"],
    ]);
    expect(focus.satelliteIds.has("other")).toBe(false);
  });


  test("holds selected links beside a primary hover and prioritizes their shared edge", () => {
    const relations = [
      { anchorId: "message-a", satelliteId: "shared", similarity: 0.96 },
      { anchorId: "message-b", satelliteId: "shared", similarity: 0.92 },
      { anchorId: "message-b", satelliteId: "other", similarity: 0.84 },
    ];

    const focus = resolveSemanticRelationFocus(relations, {
      hoveredPrimaryId: "message-b",
      selectedSatelliteId: "shared",
    });

    expect([...focus.primaryIds]).toEqual(["message-a", "message-b"]);
    expect([...focus.satelliteIds]).toEqual(["shared", "other"]);
    expect([...focus.edges].map(([key, edge]) => [key, edge.source])).toEqual([
      [semanticRelationKey(relations[0]!), "selected-satellite"],
      [semanticRelationKey(relations[1]!), "selected-satellite"],
      [semanticRelationKey(relations[2]!), "hovered-primary"],
    ]);
  });


  test("does not activate graph focus for an unknown interaction target", () => {
    const focus = resolveSemanticRelationFocus(
      [{ anchorId: "message", satelliteId: "related", similarity: 0.9 }],
      { hoveredSatelliteId: "not-in-the-projection" },
    );

    expect(focus.active).toBe(false);
    expect(focus.primaryIds.size).toBe(0);
    expect(focus.satelliteIds.size).toBe(0);
    expect(focus.edges.size).toBe(0);
  });


  test("selects a bounded deterministic reader neighborhood without shrinking full spatial data", () => {
    const relations = [
      { anchorId: "a", satelliteId: "a-3", similarity: 0.8, rank: 3 },
      { anchorId: "b", satelliteId: "b-1", similarity: 0.91, rank: 1 },
      { anchorId: "a", satelliteId: "a-1", similarity: 0.95, rank: 1 },
      { anchorId: "c", satelliteId: "c-2", similarity: 0.86, rank: 2 },
      { anchorId: "b", satelliteId: "b-2", similarity: 0.88, rank: 2 },
      { anchorId: "a", satelliteId: "a-2", similarity: 0.9, rank: 2 },
      { anchorId: "c", satelliteId: "c-1", similarity: 0.93, rank: 1 },
      { anchorId: "d", satelliteId: "d-1", similarity: 0.7, rank: 4 },
    ];

    const selected = selectReaderSemanticRelations(relations, 6);

    expect(selected).toHaveLength(6);
    expect(selected.map((relation) => relation.satelliteId)).toEqual([
      "a-1",
      "c-1",
      "b-1",
      "a-2",
      "b-2",
      "c-2",
    ]);
    expect(selectReaderSemanticRelations([...relations].reverse(), 6)).toEqual(
      selected,
    );
    expect(selectReaderSemanticRelations(relations)).toHaveLength(8);
    expect(relations).toHaveLength(8);
  });


  test("keeps the complete dedicated-wall pool in deterministic lane-interleaved rank order", () => {
    const relations = [
      { anchorId: "a", satelliteId: "message-2", similarity: 0.02, rank: 2, streamOrder: 0 },
      { anchorId: "a", satelliteId: "record-1", similarity: 0.99, rank: 1, streamOrder: 1 },
      { anchorId: "a", satelliteId: "message-1", similarity: 0.01, rank: 1, streamOrder: 0 },
      { anchorId: "a", satelliteId: "record-2", similarity: 1, rank: 2, streamOrder: 1 },
      { anchorId: "b", satelliteId: "message-1", similarity: 0.98, rank: 3, streamOrder: 0 },
      { anchorId: "a", satelliteId: "message-3", similarity: 0.5, rank: 3, streamOrder: 0 },
      { anchorId: "a", satelliteId: "record-3", similarity: 0.4, rank: 3, streamOrder: 1 },
    ];

    expect(
      rankReaderSemanticRelations(relations).map((item) => item.satelliteId),
    ).toEqual([
      "message-1",
      "record-1",
      "message-2",
      "record-2",
      "message-3",
      "record-3",
    ]);
    expect(rankReaderSemanticRelations([...relations].reverse())).toEqual(
      rankReaderSemanticRelations(relations),
    );
  });


  test("uses locale-independent code-unit tie breaks for opaque relation ids", () => {
    const relations = [
      {
        anchorId: "anchor:\u00e4",
        satelliteId: "satellite:\u00e4",
        similarity: 0.5,
        rank: 1,
        streamOrder: 0,
      },
      {
        anchorId: "anchor:z",
        satelliteId: "satellite:z",
        similarity: 0.5,
        rank: 1,
        streamOrder: 0,
      },
    ];

    expect(
      rankReaderSemanticRelations(relations).map(({ satelliteId }) =>
        satelliteId
      ),
    ).toEqual(["satellite:z", "satellite:\u00e4"]);
    expect(rankReaderSemanticRelations([...relations].reverse())).toEqual(
      rankReaderSemanticRelations(relations),
    );
  });


  test("derives shared visual salience from ordinal rank rather than raw score", () => {
    expect(semanticRelationOrdinalSalience(1)).toBe(1);
    expect(semanticRelationOrdinalSalience(4)).toBe(0.5);
    expect(semanticRelationOrdinalSalience(undefined, 3)).toBe(0.5);
  });
});
