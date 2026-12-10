// @vitest-environment node
import { describe, expect, test } from "vitest";
import { buildSpatialClusterLayout, type SpatialClusterMode, type SpatialClusterObject } from "./spatialClusterLayout";

function item(sourceId: string, index: number): SpatialClusterObject {
  const id = `${sourceId}-${index}`;
  return { key: `satellite:${id}`, id, sourceId, sourceTitle: sourceId, kind: "satellite", rank: index };
}

test("a conversation arriving after related sources takes its readable home bearing", () => {
  const others = Array.from({ length: 5 }, (_, i) => item(`related-${i}`, 0));
  const read = { ...item("current", 0), kind: "primary" as const };
  const before = buildSpatialClusterLayout(others, "sphere");
  const after = buildSpatialClusterLayout([...others, read], "sphere", { previous: before });
  const current = after.sources.find((source) => source.sourceId === read.sourceId)!;
  expect(current.normal.z).toBeGreaterThan(0.25);
  expect(current.normal.y).toBeLessThan(0);
  for (const old of before.sources) {
    expect(after.sources.find((source) => source.sourceId === old.sourceId)!.normal).toEqual(old.normal);
  }
});

describe.each<SpatialClusterMode>(["sphere", "helix"])("%s source landmarks", (mode) => {
  test("adding an earlier source and expanding another keeps unrelated groups in place", () => {
    const original = ["archive", "downloads", "research"].map((id) => item(id, 0));
    const before = buildSpatialClusterLayout(original, mode);
    const expanded = Array.from({ length: 20 }, (_, i) => item("downloads", i + 1));
    const following = [item("a-new-source", 0), ...expanded, ...original.slice().reverse()];
    const after = buildSpatialClusterLayout(following, mode, { previous: before });
    for (const old of before.sources) {
      const current = after.sources.find((source) => source.sourceId === old.sourceId)!;
      expect(current.normal).toEqual(old.normal);
      expect(current.position).toEqual(old.position);
      if (old.sourceId !== "downloads") {
        expect(current.clusterCenter).toEqual(old.clusterCenter);
        expect(current.focusPoints).toEqual(old.focusPoints);
      }
    }
    for (let index = 0; index < after.sources.length; index++) {
      const left = after.sources[index]!;
      for (const right of after.sources.slice(index + 1)) {
        expect(left.clusterCenter.distanceTo(right.clusterCenter)).toBeGreaterThanOrEqual(
          left.clusterRadius + right.clusterRadius + 0.74999,
        );
      }
    }
    const reduced = buildSpatialClusterLayout(original, mode, { previous: after });
    for (const source of reduced.sources) {
      const seen = after.sources.find(({ sourceId }) => sourceId === source.sourceId)!;
      expect(source.normal).toEqual(seen.normal);
      expect(source.position).toEqual(seen.position);
      expect(source.clusterCenter).toEqual(seen.clusterCenter);
    }
  });

  test("successive arrivals keep measured source cards separated as the shell fills", () => {
    const footprint = { sourceFootprintWidth: 2.4, sourceFootprintHeight: 1.6 };
    const minimumGap = Math.hypot(footprint.sourceFootprintWidth, footprint.sourceFootprintHeight) + 0.5;
    const sequence = Array.from({ length: 32 }, (_, i) => item(`source-${32 - i}`, 0));
    let plan = buildSpatialClusterLayout(sequence.slice(0, 1), mode, footprint);
    for (let count = 2; count <= sequence.length; count++) {
      const before = plan;
      plan = buildSpatialClusterLayout(sequence.slice(0, count), mode, { ...footprint, previous: before });
      const byId = new Map(plan.sources.map((source) => [source.sourceId, source]));
      for (const old of before.sources) expect(byId.get(old.sourceId)!.normal).toEqual(old.normal);
    }
    for (let i = 0; i < plan.sources.length; i++) {
      const left = plan.sources[i]!;
      expect(Number.isFinite(left.position.length())).toBe(true);
      for (const right of plan.sources.slice(i + 1)) {
        expect(left.position.distanceTo(right.position)).toBeGreaterThanOrEqual(minimumGap - 1e-8);
      }
    }
  });

  test("the 29th item stays in its slot as an arrival fills the last page of 31 results", () => {
    const results = Array.from({ length: 31 }, (_, index) => item("files", index + 1));
    const hidden = item("other source", 0);
    const originalPage = results.slice(24).map((entry) => entry.key);
    const before = buildSpatialClusterLayout([...results, hidden], mode, {
      orderedMemberKeys: originalPage, visibleMemberKeys: new Set(originalPage), pageSize: 8,
    });
    const fileSource = before.sources.find((source) => source.sourceId === "files")!;
    const hiddenSource = before.sources.find((source) => source.sourceId === hidden.sourceId)!;
    expect(hiddenSource.count).toBe(1);
    expect(hiddenSource.memberKeys).toEqual([]);
    expect(hiddenSource.focusPoints).toEqual([hiddenSource.position]);
    expect(fileSource.count).toBe(31);
    expect(fileSource.memberKeys).toEqual(originalPage);
    expect(before.positions.size).toBe(7);

    const arrival = { ...item("files", 32), rank: 0 };
    const page = [...originalPage, arrival.key];
    const after = buildSpatialClusterLayout([arrival, hidden, item("a new source", 0), ...results], mode, {
      previous: before, orderedMemberKeys: page, visibleMemberKeys: new Set(page), pageSize: 8,
    });
    const files = after.sources.find((source) => source.sourceId === "files")!;
    expect(files.count).toBe(32);
    expect(files.memberKeys).toEqual(page);
    expect(files.normal).toEqual(fileSource.normal);
    for (const key of originalPage) expect(after.positions.get(key)).toEqual(before.positions.get(key));
    expect(after.positions.has(arrival.key)).toBe(true);
    expect(files.focusPoints).toHaveLength(8);
    files.focusPoints.forEach((point, i) => {
      expect(point.distanceTo(fileSource.focusPoints[i]!)).toBeLessThan(1e-9);
    });
    const center = after.positions.get(results[28]!.key)!;
    expect(center).toEqual(before.positions.get(results[28]!.key));
    for (const point of after.fitPoints) expect(files.focusPoints).not.toContainEqual(point);
  });
});
