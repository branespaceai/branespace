// @vitest-environment node
import * as THREE from "three";
import { describe, expect, test } from "vitest";
import {
  buildSpatialClusterLayout,
  type SpatialClusterMode,
  type SpatialClusterObject,
} from "./spatialClusterLayout";

describe("spatial source topology", () => {
  test.each<SpatialClusterMode>(["helix", "sphere"])(
    "%s places one real source node per source and its branes farther outward",
    (mode) => {
      const objects = [
        item("primary:a", "a", "conversation:one", "Conversation one", "primary"),
        item("satellite:b", "b", "conversation:one", "Conversation one", "satellite"),
        item(
          "satellite:c",
          "c",
          "module:calendar",
          "Calendar",
          "satellite",
          "module",
        ),
      ];
      const plan = buildSpatialClusterLayout(objects, mode);

      expect(plan.sources.map(({ sourceId }) => sourceId)).toEqual([
        "conversation:one",
        "module:calendar",
      ]);
      expect(plan.sources.map(({ count }) => count)).toEqual([2, 1]);
      expect(plan.positions.size).toBe(3);
      expect(plan.fitPoints).toHaveLength(mode === "sphere" ? 6 : 2);
      for (const source of plan.sources) {
        expect(source.normal.length()).toBeCloseTo(1, 8);
        const outward = source.clusterCenter.clone().sub(source.position);
        expect(outward.dot(source.normal)).toBeGreaterThan(5);
        for (const key of source.memberKeys) {
          const child = plan.positions.get(key)!;
          expect(
            child.clone().sub(source.position).dot(source.normal),
          ).toBeGreaterThan(5);
        }
      }
      const conversationSource = plan.sources[0]!;
      const moduleChild = plan.positions.get("satellite:c")!;
      const visibleBounds = new THREE.Box3().setFromPoints([...conversationSource.focusPoints]);
      expect(visibleBounds.containsPoint(plan.positions.get("primary:a")!)).toBe(true);
      for (const fitPoint of plan.fitPoints) {
        expect(conversationSource.focusPoints).not.toContainEqual(fitPoint);
      }
      expect(
        conversationSource.focusPoints.some((point) =>
          point.equals(moduleChild)
        ),
      ).toBe(false);
    },
  );

  test("orients sphere sources along their actual radial surface normals", () => {
    const plan = buildSpatialClusterLayout(
      Array.from({ length: 7 }, (_, index) =>
        item(
          `satellite:${index}`,
          `message-${index}`,
          `conversation:${index}`,
          `Conversation ${index}`,
          "satellite",
        )
      ),
      "sphere",
    );
    for (const source of plan.sources) {
      const radial = source.position.clone()
        .sub(plan.sourceShell.center)
        .normalize();
      expect(radial.dot(source.normal)).toBeGreaterThan(0.99);
      expect(source.position.distanceTo(plan.sourceShell.center)).toBeCloseTo(
        plan.sourceShell.radius,
        8,
      );
    }
    expect(plan.fitPoints).toHaveLength(6);
    for (const point of plan.fitPoints) {
      expect(point.distanceTo(plan.sourceShell.center)).toBeCloseTo(
        plan.sourceShell.radius,
        8,
      );
    }
    expect(plan.sourceShell.radius).toBeGreaterThanOrEqual(3.2);
    expect(
      Math.max(...plan.sources.map(({ position }) => position.z)) -
        Math.min(...plan.sources.map(({ position }) => position.z)),
    ).toBeGreaterThan(4);
  });

  test.each([1, 4, 8])(
    "keeps a sparse %i-source sphere dense without collapsing source cards",
    (count) => {
      const sourceWidth = 1.64;
      const sourceHeight = 1;
      const plan = buildSpatialClusterLayout(
        Array.from({ length: count }, (_, index) => item(
          `satellite:${index}`,
          `message-${index}`,
          `conversation:${index}`,
          `Conversation ${index}`,
          "satellite",
        )),
        "sphere",
        {
          sourceFootprintWidth: sourceWidth,
          sourceFootprintHeight: sourceHeight,
        },
      );

      // The shell is compact enough for each real card to occupy a meaningful
      // fraction of the home view, while the pairwise constraint below keeps
      // every measured card distinct as cardinality grows.
      expect(sourceWidth / plan.sourceShell.radius).toBeGreaterThan(0.2);
      for (let left = 0; left < plan.sources.length; left += 1) {
        for (let right = left + 1; right < plan.sources.length; right += 1) {
          expect(
            plan.sources[left]!.position.distanceTo(
              plan.sources[right]!.position,
            ),
          ).toBeGreaterThanOrEqual(
            Math.hypot(sourceWidth, sourceHeight) + 0.5,
          );
        }
      }
    },
  );

  test.each([2, 3, 4, 5, 6, 7, 8])(
    "keeps %i sparse source rays clear of the silhouette and camera axis",
    (count) => {
      const plan = buildSpatialClusterLayout(
        Array.from({ length: count }, (_, index) => item(
          `satellite:${index}`,
          `message-${index}`,
          `conversation:${index}`,
          `Conversation ${index}`,
          "satellite",
        )),
        "sphere",
      );

      for (const source of plan.sources) {
        expect(Math.abs(source.normal.z)).toBeGreaterThan(0.25);
        expect(Math.hypot(source.normal.x, source.normal.y)).toBeGreaterThan(
          0.25,
        );
      }
      expect(
        Math.max(...plan.sources.map(({ normal }) => Math.abs(normal.z))),
      ).toBeLessThan(0.85);
    },
  );

  test("keeps a single spherical source readable without facing it flat-on", () => {
    const source = buildSpatialClusterLayout([
      item("primary:a", "a", "conversation:a", "A", "primary"),
    ], "sphere").sources[0]!;

    // The read conversation faces the home camera from the lower right.
    expect(source.normal.x).toBeGreaterThan(0.3);
    expect(source.normal.y).toBeLessThan(-0.2);
    expect(source.normal.z).toBeGreaterThan(0.6);
    const related = buildSpatialClusterLayout([
      item("satellite:a", "a", "conversation:a", "A", "satellite"),
    ], "sphere").sources[0]!;
    expect(related.normal.x).toBeGreaterThan(0.6);
    expect(related.normal.z).toBeGreaterThan(0.6);
  });

  test("pins the read conversation to its home-facing slot among many sources", () => {
    const objects = [
      ...Array.from({ length: 4 }, (_, index) => item(
        `primary:${index}`,
        `message-${index}`,
        "conversation:zz-current",
        "Current conversation",
        "primary",
      )),
      ...Array.from({ length: 6 }, (_, index) => item(
        `satellite:${index}`,
        `related-${index}`,
        `conversation:${index}`,
        `Conversation ${index}`,
        "satellite",
      )),
    ];
    const plan = buildSpatialClusterLayout(objects, "sphere");
    const current = plan.sources.find(({ sourceId }) => sourceId === "conversation:zz-current")!;
    // Below the equator, and facing the home camera rather than the rear.
    expect(current.normal.y).toBeLessThan(-0.15);
    expect(current.normal.y).toBeGreaterThan(-0.6);
    expect(current.normal.z).toBeGreaterThan(0.25);
    expect(plan.sources).toHaveLength(7);
    for (const source of plan.sources) {
      expect(source.normal.length()).toBeCloseTo(1, 8);
      expect(source.position.distanceTo(plan.sourceShell.center)).toBeCloseTo(plan.sourceShell.radius, 8);
    }
    // Every other source still keeps its readable distance from the pinned one.
    for (const source of plan.sources) {
      if (source === current) continue;
      expect(source.position.distanceTo(current.position)).toBeGreaterThan(1.5);
    }
  });

  test("bows each brane row toward the viewer and steps lower rows forward", () => {
    const objects = Array.from({ length: 9 }, (_, index) => ({
      ...item(
        `primary:${index}`,
        `message-${index}`,
        "conversation:current",
        "Current conversation",
        "primary" as const,
      ),
      footprintWidth: 3.72,
      footprintHeight: 3,
    }));
    const plan = buildSpatialClusterLayout(objects, "sphere");
    const source = plan.sources[0]!;
    const tangent = new THREE.Vector3(0, 1, 0).cross(source.normal).normalize();
    const slot = (index: number) => {
      const offset = plan.positions.get(`primary:${index}`)!.clone().sub(source.clusterCenter);
      return { x: offset.dot(tangent), depth: offset.dot(source.normal) };
    };
    // Three columns: the side columns of the first row sit nearer the viewer.
    expect(Math.abs(slot(1).x)).toBeLessThan(1e-6);
    expect(slot(0).depth - slot(1).depth).toBeGreaterThan(0.4);
    expect(slot(2).depth - slot(1).depth).toBeGreaterThan(0.4);
    expect(slot(0).depth).toBeCloseTo(slot(2).depth, 6);
    // The next row steps forward by one fixed step at the same column.
    expect(slot(4).depth - slot(1).depth).toBeCloseTo(0.35, 6);
    expect(slot(7).depth - slot(4).depth).toBeCloseTo(0.35, 6);
  });

  test("keeps the maximum source helix inside a camera-fit vertical span", () => {
    const plan = buildSpatialClusterLayout(
      Array.from({ length: 64 }, (_, index) =>
        item(
          `satellite:${index}`,
          `message-${index}`,
          `conversation:${index}`,
          `Conversation ${index}`,
          "satellite",
        )
      ),
      "helix",
    );
    const y = plan.sources.map((source) => source.position.y);

    expect(Math.max(...y) - Math.min(...y)).toBeLessThanOrEqual(30);
    for (const source of plan.sources) {
      expect(Math.abs(source.normal.y)).toBeLessThan(1e-10);
    }
  });

  test.each<SpatialClusterMode>(["helix", "sphere"])(
    "%s keeps 65 measured source cards separated in the central geometry",
    (mode) => {
      const sourceWidth = 3.66;
      const sourceHeight = 1.44;
      const minimumDistance = Math.hypot(sourceWidth, sourceHeight) + 0.49;
      const plan = buildSpatialClusterLayout(
        Array.from({ length: 65 }, (_, index) => item(
          `satellite:${index}`,
          `message-${index}`,
          `conversation:${index}`,
          `Conversation ${index}`,
          "satellite",
        )),
        mode,
        {
          sourceFootprintWidth: sourceWidth,
          sourceFootprintHeight: sourceHeight,
        },
      );

      for (let left = 0; left < plan.sources.length; left += 1) {
        for (let right = left + 1; right < plan.sources.length; right += 1) {
          expect(
            plan.sources[left]!.position.distanceTo(
              plan.sources[right]!.position,
            ),
          ).toBeGreaterThanOrEqual(minimumDistance);
        }
      }
    },
  );

  test("uses non-overlapping deterministic brane slots within each outer plane", () => {
    const objects = Array.from({ length: 18 }, (_, index) =>
      item(
        `satellite:${index}`,
        `brane-${index}`,
        "conversation:shared",
        "Shared conversation",
        "satellite",
      )
    );
    const forward = buildSpatialClusterLayout(objects, "helix");
    const reversed = buildSpatialClusterLayout([...objects].reverse(), "helix");
    const points = objects.map((object) => forward.positions.get(object.key)!);

    for (const object of objects) {
      expect(forward.positions.get(object.key)?.toArray()).toEqual(
        reversed.positions.get(object.key)?.toArray(),
      );
    }
    for (let left = 0; left < points.length; left += 1) {
      for (let right = left + 1; right < points.length; right += 1) {
        expect(points[left]!.distanceTo(points[right]!)).toBeGreaterThan(1.89);
      }
    }
  });

  test("keeps source identities separate even when their brane types match", () => {
    const plan = buildSpatialClusterLayout([
      item("primary:one", "one", "conversation:a", "A", "primary"),
      item("satellite:two", "two", "conversation:b", "B", "satellite"),
      item(
        "satellite:three",
        "three",
        "module:c",
        "C",
        "satellite",
        "module",
      ),
    ], "helix");

    expect(plan.sources).toHaveLength(3);
    expect(new Set(plan.sources.map((source) => source.kind))).toEqual(
      new Set(["conversation", "module"]),
    );
  });

  test("preserves opaque source identity bytes when grouping branes", () => {
    const plan = buildSpatialClusterLayout([
      item("primary:a", "a", "conversation:s", "S", "primary"),
      item("primary:b", "b", "conversation:s ", "S space", "primary"),
    ], "helix");

    expect(plan.sources.map(({ sourceId }) => sourceId)).toEqual([
      "conversation:s",
      "conversation:s ",
    ]);
  });

  test("orders opaque source and member identities by stable code units", () => {
    const plan = buildSpatialClusterLayout([
      item("member:\u00e4", "id:\u00e4", "source:a", "A", "satellite"),
      item("member:z", "id:z", "source:a", "A", "satellite"),
      item("member:a", "id:a", "source:\u00e4", "A umlaut", "satellite"),
      item("member:b", "id:b", "source:z", "Z", "satellite"),
    ], "sphere");

    expect(plan.sources.map(({ sourceId }) => sourceId)).toEqual([
      "source:a",
      "source:z",
      "source:\u00e4",
    ]);
    expect(plan.sources[0]?.memberKeys).toEqual(["member:z", "member:\u00e4"]);
  });

  test("orders children by contract lane, lane-local rank, then stable identity", () => {
    const objects: SpatialClusterObject[] = [
      {
        ...item("satellite:a", "a", "module:x", "X", "satellite", "module"),
        streamOrder: 1,
        rank: 1,
      },
      {
        ...item("satellite:z", "z", "module:x", "X", "satellite", "module"),
        streamOrder: 0,
        rank: 2,
      },
      {
        ...item("satellite:y", "y", "module:x", "X", "satellite", "module"),
        streamOrder: 0,
        rank: 1,
      },
    ];

    expect(
      buildSpatialClusterLayout(objects, "sphere").sources[0]?.memberKeys,
    ).toEqual(["satellite:y", "satellite:z", "satellite:a"]);
  });

  test("separates live card footprints within one outer brane plane", () => {
    const objects = Array.from({ length: 18 }, (_, index) => ({
      ...item(
        `primary:${index}`,
        `message-${index}`,
        "conversation:current",
        "Current conversation",
        "primary" as const,
      ),
      footprintWidth: 3.72,
      footprintHeight: 1.54,
    }));
    const plan = buildSpatialClusterLayout(objects, "helix");
    const positions = objects.map((object) => plan.positions.get(object.key)!);
    const normal = plan.sources[0]!.normal;
    const tangent = new THREE.Vector3(0, 1, 0).cross(normal).normalize();
    const bitangent = normal.clone().cross(tangent).normalize();

    expect(positions[0]!.distanceTo(positions[1]!)).toBeGreaterThanOrEqual(4.21);
    for (let left = 0; left < positions.length; left += 1) {
      for (let right = left + 1; right < positions.length; right += 1) {
        const delta = positions[left]!.clone().sub(positions[right]!);
        expect(
          Math.abs(delta.dot(tangent)) >= 3.72 ||
            Math.abs(delta.dot(bitangent)) >= 1.54,
        ).toBe(true);
      }
    }
  });

  test("packs a large measured cluster into a balanced patch instead of a wall", () => {
    const objects = Array.from({ length: 64 }, (_, index) => ({
      ...item(
        `primary:${index}`,
        `message-${index}`,
        "conversation:current",
        "Current conversation",
        "primary" as const,
      ),
      footprintWidth: 3.72,
      footprintHeight: 1.54,
    }));
    const source = buildSpatialClusterLayout(objects, "sphere").sources[0]!;

    expect(source.clusterRadius).toBeLessThan(19);
  });

  test.each<SpatialClusterMode>(["helix", "sphere"])(
    "%s keeps maximum outer clusters collision-free across source planes",
    (mode) => {
      const objects: SpatialClusterObject[] = [
        ...Array.from({ length: 64 }, (_, index) => ({
          ...item(
            `primary:${index}`,
            `current-${index}`,
            "conversation:a",
            "Conversation A",
            "primary" as const,
          ),
          footprintWidth: 3.72,
          footprintHeight: 1.54,
        })),
        ...Array.from({ length: 64 }, (_, index) => item(
          `satellite:${index}`,
          `related-${index}`,
          `module:${String.fromCharCode(98 + Math.floor(index / 16))}`,
          `Module ${String.fromCharCode(66 + Math.floor(index / 16))}`,
          "satellite",
          "module",
        )),
      ];
      const plan = buildSpatialClusterLayout(objects, mode);
      const sourceByKey = new Map(
        plan.sources.flatMap((source) =>
          source.memberKeys.map((key) => [key, source.sourceId] as const)
        ),
      );

      for (let left = 0; left < objects.length; left += 1) {
        for (let right = left + 1; right < objects.length; right += 1) {
          const leftObject = objects[left]!;
          const rightObject = objects[right]!;
          if (
            sourceByKey.get(leftObject.key) ===
              sourceByKey.get(rightObject.key)
          ) {
            continue;
          }
          const minimumDistance = objectHalfDiagonal(leftObject) +
            objectHalfDiagonal(rightObject) + 0.74;
          expect(
            plan.positions.get(leftObject.key)!.distanceTo(
              plan.positions.get(rightObject.key)!,
            ),
          ).toBeGreaterThanOrEqual(minimumDistance);
        }
      }
      for (const source of plan.sources) {
        expect(
          source.clusterCenter.clone().sub(source.position).normalize().dot(
            source.normal,
          ),
        ).toBeGreaterThan(0.999);
        const childShellRadius = mode === "sphere"
          ? source.clusterCenter.distanceTo(plan.sourceShell.center)
          : Math.hypot(
            source.clusterCenter.x - plan.sourceShell.center.x,
            source.clusterCenter.z - plan.sourceShell.center.z,
          );
        expect(childShellRadius - source.clusterRadius).toBeGreaterThanOrEqual(
          plan.sourceShell.radius + 5.99,
        );
      }
      const center = new THREE.Vector3(0, 0, -9.5);
      const shellRadii = plan.sources.map((source) =>
        mode === "sphere"
          ? source.clusterCenter.distanceTo(center)
          : Math.hypot(
            source.clusterCenter.x - center.x,
            source.clusterCenter.z - center.z,
          )
      );
      for (const radius of shellRadii.slice(1)) {
        expect(radius).toBeCloseTo(shellRadii[0]!, 8);
      }
    },
  );
});

function objectHalfDiagonal(object: SpatialClusterObject): number {
  return Math.hypot(
    object.footprintWidth ?? 2.65,
    object.footprintHeight ?? 1.4,
  ) * 0.5;
}

function item(
  key: string,
  id: string,
  sourceId: string,
  sourceTitle: string,
  kind: "primary" | "satellite",
  sourceKind: "conversation" | "module" = "conversation",
): SpatialClusterObject {
  return { key, id, sourceId, sourceTitle, kind, sourceKind };
}
