import * as THREE from "three";
import { afterEach, describe, expect, test, vi } from "vitest";
import { buildSpatialClusterLayout } from "../geometry/spatialClusterLayout";
import { createSpatialTopologyGuides } from "./topologyGuides";

afterEach(() => vi.restoreAllMocks());

describe("Spatial topology resource custody", () => {
  test("releases every guide resource and preserves the first cleanup failure", () => {
    const scene = new THREE.Scene();
    const guides = createSpatialTopologyGuides(scene);
    const layout = buildSpatialClusterLayout([{
      key: "primary:one",
      id: "one",
      kind: "primary",
      sourceId: "conversation:one",
      sourceTitle: "One",
      sourceKind: "conversation",
    }], "sphere");
    const resources = new Set<THREE.BufferGeometry | THREE.Material>();
    const rememberResources = (): void => {
      scene.traverse((object) => {
        if (object instanceof THREE.Mesh || object instanceof THREE.Line) {
          resources.add(object.geometry);
          const materials = Array.isArray(object.material)
            ? object.material : [object.material];
          for (const material of materials) resources.add(material);
        }
      });
    };
    guides.updateLayout(layout, "sphere", undefined, undefined);
    rememberResources();
    guides.updateLayout(layout, "sphere", "conversation:one", undefined);
    rememberResources();
    const failures = [new Error("first cleanup failed"), new Error("later cleanup failed")];
    const disposals = [...resources].map((resource, index) =>
      vi.spyOn(resource, "dispose").mockImplementation(() => {
        if (index < failures.length) throw failures[index];
      })
    );

    expect(() => guides.dispose()).toThrow(failures[0]);
    expect(scene.children).toEqual([]);
    expect(resources.size).toBe(9);
    for (const dispose of disposals) expect(dispose).toHaveBeenCalledOnce();
  });
});
