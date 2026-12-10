// @vitest-environment node
import * as THREE from "three";
import { describe, expect, test } from "vitest";
import type { SpatialClusterLayoutPlan } from "../../geometry/spatialClusterLayout";
import { retainedSourceId, spatialLayoutMaps } from "./spatialLayout";

describe("spatial layout maps", () => {
  test("splits a plan's positions by layer, faces source cards outward, and finds the read source", () => {
    const readKey = Symbol("read");
    const plan: SpatialClusterLayoutPlan = {
      positions: new Map([
        ["primary:m1", new THREE.Vector3(1, 0, 0)],
        ["satellite:s1", new THREE.Vector3(0, 2, 0)],
      ]),
      fitPoints: [],
      sourceShell: { center: new THREE.Vector3(), radius: 3 },
      sources: [
        {
          sourceId: "conversation:read", title: "Read", kind: "conversation",
          position: new THREE.Vector3(0, 0, 4), normal: new THREE.Vector3(0, 0, 1),
          clusterCenter: new THREE.Vector3(), clusterRadius: 1, count: 1,
          memberKeys: ["primary:m1"], focusPoints: [],
        },
        {
          sourceId: "module:crm", title: "CRM", kind: "module",
          position: new THREE.Vector3(5, 0, 0), normal: new THREE.Vector3(1, 0, 0),
          clusterCenter: new THREE.Vector3(), clusterRadius: 1, count: 1,
          memberKeys: ["satellite:s1"], focusPoints: [],
        },
      ],
    };
    const maps = spatialLayoutMaps(
      plan,
      { primary: [{ id: "m1" }, { id: "unplaced" }], satellites: [{ id: "s1" }] },
      (sourceId) => (sourceId === "conversation:read" ? readKey : undefined),
    );
    expect([...maps.satellitePositions.keys()]).toEqual(["s1"]);
    expect([...maps.conversationPositions.keys()]).toEqual(["m1", readKey]);
    expect(maps.conversationPositions.get(readKey)?.z).toBe(4);
    expect(maps.outwardNormals.get(readKey)?.z).toBe(1);
    expect(maps.readSource?.sourceId).toBe("conversation:read");
    expect(retainedSourceId(plan, "module:crm")).toBe("module:crm");
    expect(retainedSourceId(plan, "module:gone")).toBeUndefined();
    expect(retainedSourceId(plan, undefined)).toBeUndefined();
  });
});
