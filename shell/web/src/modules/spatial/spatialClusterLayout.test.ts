import { describe, expect, test } from "vitest";
import {
  buildSpatialClusterLayout,
  classifySpatialProjectionCluster,
  type SpatialClusterMode,
  type SpatialClusterObject,
} from "./spatialClusterLayout";

describe("spatial projection cluster classification", () => {
  test("uses canonical type, projection kind, and role without content heuristics", () => {
    expect(cluster("agent.session.message", "primary", "user")).toBe("conversation");
    expect(cluster("Related response", "satellite", "assistant")).toBe(
      "related-message",
    );
    expect(cluster("attachment.image", "satellite")).toBe("file");
    expect(cluster("image/png", "primary")).toBe("file");
    expect(cluster("agent.run.result", "primary", "assistant")).toBe("agentic");
    expect(cluster("agent.tool.call", "satellite")).toBe("agentic");
    expect(cluster(undefined, "primary", "user")).toBe("conversation");
    expect(cluster("unrecognized.domain.object", "satellite", "assistant")).toBe(
      "other",
    );
  });
});

describe("spatial cluster layout", () => {
  test("places present semantic categories into separated 3D neighborhoods", () => {
    const plan = buildSpatialClusterLayout([
      item("primary:message", "message", "agent.session.message", "primary", "user"),
      item("satellite:message", "related", "Related question", "satellite", "user"),
      item("primary:file", "file", "application/pdf", "primary"),
      item("primary:run", "run", "agent.run.result", "primary", "assistant"),
    ], "helix");

    expect(plan.clusters.map(({ cluster }) => cluster)).toEqual([
      "conversation",
      "related-message",
      "file",
      "agentic",
    ]);
    for (let left = 0; left < plan.clusters.length; left += 1) {
      for (let right = left + 1; right < plan.clusters.length; right += 1) {
        expect(
          plan.clusters[left]!.center.distanceTo(plan.clusters[right]!.center),
        ).toBeGreaterThan(5);
      }
    }
    expect(plan.positions.size).toBe(4);
    expect(plan.fitPoints.length).toBeGreaterThan(plan.positions.size);
  });

  test("is stable when canonical projection input order changes", () => {
    const objects = Array.from({ length: 9 }, (_, index) =>
      item(
        `primary:${index}`,
        `message-${index}`,
        index % 3 === 0 ? "agent.run.result" : "agent.session.message",
        "primary",
        index % 2 === 0 ? "user" : "assistant",
      )
    );
    const forward = buildSpatialClusterLayout(objects, "helix");
    const reversed = buildSpatialClusterLayout([...objects].reverse(), "helix");

    for (const object of objects) {
      expect(forward.positions.get(object.key)?.toArray()).toEqual(
        reversed.positions.get(object.key)?.toArray(),
      );
    }
  });

  test.each<SpatialClusterMode>(["helix", "sphere"])(
    "%s distributes members through real X, Y, and Z depth",
    (mode) => {
      const objects = Array.from({ length: 8 }, (_, index) =>
        item(
          `primary:${index}`,
          `message-${index}`,
          "agent.session.message",
          "primary",
          index % 2 === 0 ? "user" : "assistant",
        )
      );
      const plan = buildSpatialClusterLayout(objects, mode);
      const points = objects.map((object) => plan.positions.get(object.key)!);

      expect(axisRange(points, "x")).toBeGreaterThan(1);
      expect(axisRange(points, "y")).toBeGreaterThan(1);
      expect(axisRange(points, "z")).toBeGreaterThan(1);
      expect(plan.clusters).toHaveLength(1);
      expect(plan.clusters[0]!.center.toArray()).toEqual([0, 0, -9.5]);
    },
  );
});

function cluster(
  type: string | undefined,
  kind: "primary" | "satellite",
  role?: string,
): string {
  return classifySpatialProjectionCluster({ type, kind, role });
}

function item(
  key: string,
  id: string,
  type: string,
  kind: "primary" | "satellite",
  role?: string,
): SpatialClusterObject {
  return { key, id, type, kind, role };
}

function axisRange(
  points: readonly { readonly x: number; readonly y: number; readonly z: number }[],
  axis: "x" | "y" | "z",
): number {
  const values = points.map((point) => point[axis]);
  return Math.max(...values) - Math.min(...values);
}
