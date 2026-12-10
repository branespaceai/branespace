// @vitest-environment node
import * as THREE from "three";
import { afterEach, describe, expect, test, vi } from "vitest";
import { buildSpatialClusterLayout } from "../../geometry/spatialClusterLayout";
import { DARK_SPATIAL_PALETTE } from "../../geometry/spatialPalette";
import {
  SPATIAL_ATMOSPHERE_NAME_PREFIX,
  createSpatialTopologyGuides,
} from "./topologyGuides";

afterEach(() => vi.restoreAllMocks());

function singleSourceLayout() {
  return buildSpatialClusterLayout([{
    key: "primary:one",
    id: "one",
    kind: "primary",
    sourceId: "conversation:one",
    sourceTitle: "One",
    sourceKind: "conversation",
  }], "sphere");
}

describe("Spatial topology resource custody", () => {
  test("only active source lines and lights render in the sharp layer, and release only their own objects", () => {
    const scene = new THREE.Scene();
    const sharp = new THREE.Group();
    const otherLayerObject = new THREE.Object3D();
    sharp.add(otherLayerObject);
    const guides = createSpatialTopologyGuides(scene, sharp);
    const layout = singleSourceLayout();
    guides.updateLayout(layout, "sphere");
    guides.setRoutes(layout.sources, undefined, "conversation:one");
    const selected = sharp.children.filter(object => object !== otherLayerObject && object.visible);
    expect(selected.map(object => object.name).sort()).toEqual([
      "spatial-atmosphere:connector-glow-cluster-selected",
      "spatial-atmosphere:connector-glow-source-selected",
      "spatial-source-connector-selected",
    ]);
    expect(scene.getObjectByName("spatial-source-connector-selected")).toBeUndefined();
    expect(scene.getObjectByName("spatial-cluster-guide:conversation:one")).toBeDefined();
    guides.dispose();
    expect(sharp.children).toEqual([otherLayerObject]);
    expect(scene.children).toEqual([]);
  });

  test("releases every guide resource and preserves the first cleanup failure", () => {
    const scene = new THREE.Scene();
    const guides = createSpatialTopologyGuides(scene);
    const layout = singleSourceLayout();
    const resources = new Set<THREE.BufferGeometry | THREE.Material>();
    const rememberResources = (): void => {
      scene.traverse((object) => {
        if (
          object instanceof THREE.Mesh ||
          object instanceof THREE.Line ||
          object instanceof THREE.Points
        ) {
          resources.add(object.geometry);
          const materials = Array.isArray(object.material)
            ? object.material : [object.material];
          for (const material of materials) resources.add(material);
        }
      });
    };
    guides.updateLayout(layout, "sphere");
    rememberResources();
    guides.setRoutes(layout.sources, "conversation:one", undefined);
    rememberResources();
    guides.setRoutes(layout.sources, undefined, "conversation:one");
    rememberResources();
    const failures = [new Error("first cleanup failed"), new Error("later cleanup failed")];
    const disposals = [...resources].map((resource, index) =>
      vi.spyOn(resource, "dispose").mockImplementation(() => {
        if (index < failures.length) throw failures[index];
      })
    );

    expect(() => guides.dispose()).toThrow(failures[0]);
    expect(scene.children).toEqual([]);
    expect(resources.size).toBe(25);
    for (const dispose of disposals) expect(dispose).toHaveBeenCalledOnce();
  });
});

describe("Spatial topology atmosphere", () => {
  test("keeps decorative furniture named, unpickable and out of the reader", () => {
    const scene = new THREE.Scene();
    const guides = createSpatialTopologyGuides(scene);
    guides.setPalette(DARK_SPATIAL_PALETTE);
    const layout = singleSourceLayout();
    const decorative = (): THREE.Object3D[] => {
      const found: THREE.Object3D[] = [];
      scene.traverse((object) => {
        if (object instanceof THREE.Points || object.name.startsWith(SPATIAL_ATMOSPHERE_NAME_PREFIX)) {
          found.push(object);
        }
      });
      return found;
    };

    guides.updateLayout(layout, "sphere");
    const shell = scene.getObjectByName(`${SPATIAL_ATMOSPHERE_NAME_PREFIX}globe-shell`);
    expect(shell).toBeInstanceOf(THREE.InstancedMesh);
    expect(shell?.visible).toBe(true);
    expect(decorative().every((object) => object.name.startsWith(SPATIAL_ATMOSPHERE_NAME_PREFIX))).toBe(true);
    expect(decorative().every((object) => object.userData.satelliteId === undefined)).toBe(true);
    // Every layer follows the real source shell; nothing is placed elsewhere.
    for (const name of ["spatial-source-globe-wire", `${SPATIAL_ATMOSPHERE_NAME_PREFIX}core-glow`, `${SPATIAL_ATMOSPHERE_NAME_PREFIX}orbit-ring-0`]) {
      const object = scene.getObjectByName(name)!;
      expect(object.position.distanceTo(layout.sourceShell.center)).toBeLessThan(1e-9);
      expect(object.scale.x).toBeGreaterThanOrEqual(layout.sourceShell.radius);
    }
    const cluster = scene.getObjectByName("spatial-cluster:conversation:one")!;
    expect(cluster.visible).toBe(true);
    expect(cluster.getObjectByName(`${SPATIAL_ATMOSPHERE_NAME_PREFIX}cluster-disc:conversation:one`)).toBeInstanceOf(THREE.Mesh);

    guides.updateLayout(layout, "helix");
    expect(shell?.visible).toBe(false);
    expect(scene.getObjectByName(`${SPATIAL_ATMOSPHERE_NAME_PREFIX}core-glow`)?.visible).toBe(false);
    expect(cluster.visible).toBe(true);

    guides.updateLayout(layout, "reader");
    expect(cluster.visible).toBe(false);
    guides.dispose();
  });

  test("switches the hologram on: shell brightens, rings trace in, reduced motion snaps", () => {
    const scene = new THREE.Scene();
    const camera = new THREE.PerspectiveCamera(48, 1, 0.1, 100);
    camera.position.set(0, 0, 9);
    camera.updateMatrixWorld();
    const guides = createSpatialTopologyGuides(scene);
    const shell = scene.getObjectByName(`${SPATIAL_ATMOSPHERE_NAME_PREFIX}globe-shell`) as THREE.InstancedMesh<THREE.BufferGeometry, THREE.MeshBasicMaterial>;
    const ring = scene.getObjectByName(`${SPATIAL_ATMOSPHERE_NAME_PREFIX}globe-ring-0`) as THREE.Line<THREE.BufferGeometry, THREE.LineDashedMaterial>;
    const orbit = scene.getObjectByName(`${SPATIAL_ATMOSPHERE_NAME_PREFIX}orbit-ring-0`) as THREE.Line<THREE.BufferGeometry, THREE.LineDashedMaterial>;
    expect(ring.geometry.getAttribute("lineDistance")).toBeDefined();

    guides.updateLayout(singleSourceLayout(), "sphere");
    expect(shell.material.opacity).toBe(0);
    expect(ring.material.dashSize).toBe(0);
    guides.update(0.35, camera, true);
    expect(shell.material.opacity).toBeGreaterThan(0);
    expect(shell.material.opacity).toBeLessThan(0.9);
    expect(ring.material.dashSize).toBeGreaterThan(0);
    expect(ring.material.dashSize).toBeLessThan(Math.PI * 2);
    // Orbit rings start a beat later than the globe rings.
    expect(orbit.material.dashSize).toBeLessThan(ring.material.dashSize);
    for (let frame = 0; frame < 60; frame += 1) guides.update(0.05, camera, true);
    expect(shell.material.opacity).toBeCloseTo(0.9, 6);
    expect(ring.material.dashSize).toBeCloseTo(Math.PI * 2, 6);
    expect(ring.material.gapSize).toBe(0);
    expect(orbit.material.gapSize).toBe(0);

    // Re-laying out an already shown sphere does not restart the switch-on.
    guides.updateLayout(singleSourceLayout(), "sphere");
    expect(shell.material.opacity).toBeCloseTo(0.9, 6);

    // Hidden then shown again restarts it; without animation it snaps.
    guides.updateLayout(singleSourceLayout(), "reader");
    guides.updateLayout(singleSourceLayout(), "sphere");
    expect(shell.material.opacity).toBe(0);
    guides.update(1 / 60, camera, false);
    expect(shell.material.opacity).toBeCloseTo(0.9, 6);
    expect(ring.material.dashSize).toBeCloseTo(Math.PI * 2, 6);
    guides.dispose();
  });

  test("animates ambient motion only when asked and never on its own", () => {
    const scene = new THREE.Scene();
    const camera = new THREE.PerspectiveCamera(48, 1, 0.1, 100);
    camera.position.set(3, 2, 9);
    camera.lookAt(0, 0, -9);
    camera.updateMatrixWorld();
    const guides = createSpatialTopologyGuides(scene);
    guides.updateLayout(singleSourceLayout(), "sphere");
    const ring = scene.getObjectByName(`${SPATIAL_ATMOSPHERE_NAME_PREFIX}globe-ring-0`)!;
    const glow = scene.getObjectByName(`${SPATIAL_ATMOSPHERE_NAME_PREFIX}core-glow`)!;
    const shell = scene.getObjectByName(`${SPATIAL_ATMOSPHERE_NAME_PREFIX}globe-shell`) as THREE.InstancedMesh;
    const wire = scene.getObjectByName("spatial-source-globe-wire")!;
    const rest = ring.quaternion.clone();
    const wireRest = wire.quaternion.clone();

    guides.update(1 / 60, camera, false);
    expect(ring.quaternion.angleTo(rest)).toBeLessThan(1e-6);
    expect(glow.quaternion.angleTo(camera.quaternion)).toBeLessThan(1e-6);
    expect(wire.quaternion.angleTo(wireRest)).toBeLessThan(1e-6);
    const shellRest = new THREE.Matrix4();
    shell.getMatrixAt(0, shellRest);

    guides.update(1 / 60, camera, true);
    guides.update(1 / 60, camera, true);
    expect(ring.quaternion.angleTo(rest)).toBeGreaterThan(0);
    // The globe itself turns: its wire and its point shell move together.
    expect(wire.quaternion.angleTo(wireRest)).toBeGreaterThan(0);
    const shellTurned = new THREE.Matrix4();
    shell.getMatrixAt(0, shellTurned);
    expect(shellTurned.equals(shellRest)).toBe(false);
    const advanced = ring.quaternion.clone();

    // A long stall cannot fast-forward the scene; steps are bounded.
    guides.update(10, camera, true);
    expect(ring.quaternion.angleTo(advanced)).toBeLessThan(0.01);
    guides.update(0, camera, true);
    guides.update(-1, camera, true);
    guides.dispose();
  });
});
