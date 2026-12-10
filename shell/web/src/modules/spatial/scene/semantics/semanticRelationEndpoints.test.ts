// @vitest-environment node
import * as THREE from "three";
import { describe, expect, test, vi } from "vitest";
import { SemanticRelationEndpoints } from "./semanticRelationEndpoints";

function fixture() {
  const group = new THREE.Group();
  const endpoints = new SemanticRelationEndpoints(group);
  const mesh = group.getObjectByName("semantic-relation-endpoints") as THREE.Mesh<THREE.BufferGeometry, THREE.MeshBasicMaterial>;
  const camera = new THREE.PerspectiveCamera(45, 1.5, 0.1, 200);
  const start = new THREE.Vector3(1, 2, -10);
  const end = new THREE.Vector3(5, 2, -65);
  return { group, endpoints, mesh, camera, start, end };
}
const selected = new THREE.Color("#ec84cd");
const hovered = new THREE.Color("#276559");
const vertex = (mesh: THREE.Mesh, index: number) => new THREE.Vector3().fromBufferAttribute(mesh.geometry.getAttribute("position"), index);
const colorAt = (mesh: THREE.Mesh, index: number) => new THREE.Color().fromBufferAttribute(mesh.geometry.getAttribute("color"), index);

describe("semantic relation endpoints", () => {
  test.each([false, true])("shared endpoints keep selection regardless of iteration order (%s)", selectedFirst => {
    const { endpoints, mesh, camera, start, end } = fixture();
    endpoints.allocate(2);
    endpoints.begin(camera, 800);
    for (const isSelection of [selectedFirst, !selectedFirst]) {
      endpoints.mark("primary", "same-id", start, isSelection ? selected : hovered, isSelection);
    }
    endpoints.mark("satellite", "same-id", end, hovered, false);
    endpoints.finish();
    expect(mesh.visible).toBe(true);
    expect(mesh.geometry.drawRange.count).toBe(48);
    expect(colorAt(mesh, 0).getHex()).toBe(selected.getHex());
    expect(colorAt(mesh, 8).getHex()).toBe(hovered.getHex());
    // The hover diamond is filled and the larger selection outline has a hole.
    expect(vertex(mesh, 4).distanceTo(start)).toBeGreaterThan(0);
    expect(vertex(mesh, 12).distanceTo(end)).toBe(0);
    expect(mesh.material.blending).toBe(THREE.NormalBlending);
    expect(mesh.material.depthTest).toBe(false);
    endpoints.dispose();
  });

  test("mark size in screen pixels holds at different depths and camera orientations", () => {
    const { endpoints, mesh, camera } = fixture();
    camera.position.set(10, -5, 1);
    camera.lookAt(1, 2, -20);
    camera.updateMatrixWorld();
    endpoints.allocate(1);
    for (const height of [350, 1100]) {
      endpoints.begin(camera, height);
      const centers = [-10, -80].map(z => new THREE.Vector3(1, 0, z).applyMatrix4(camera.matrixWorld));
      centers.forEach((world, i) => endpoints.mark("satellite", String(i), world, selected, true));
      endpoints.finish();
      centers.forEach((world, i) => {
        const projected = vertex(mesh, i * 8).project(camera);
        const center = world.clone().project(camera);
        expect((projected.y - center.y) * height / 2).toBeCloseTo(5.5, 3);
        expect(projected.x).toBeCloseTo(center.x, 6);
      });
    }
    endpoints.dispose();
  });

  test("retired endpoints release their slots and never remain on an empty frame", () => {
    const { endpoints, group, mesh, camera, start } = fixture();
    endpoints.allocate(1);
    endpoints.begin(camera, 600);
    endpoints.mark("primary", "old", start, selected, true);
    endpoints.finish();
    const geometry = mesh.geometry;
    endpoints.begin(camera, 600);
    endpoints.mark("satellite", "new", start, hovered, false);
    endpoints.finish();
    expect(mesh.geometry).toBe(geometry);
    expect(colorAt(mesh, 0).getHex()).toBe(hovered.getHex());
    expect(vertex(mesh, 4).distanceTo(start)).toBe(0);
    endpoints.begin(camera, 600);
    endpoints.finish();
    expect(mesh.visible).toBe(false);
    expect(mesh.geometry.drawRange.count).toBe(0);
    const dispose = vi.spyOn(geometry, "dispose");
    endpoints.allocate(4);
    expect(dispose).toHaveBeenCalledOnce();
    endpoints.dispose();
    expect(group.children).toHaveLength(0);
  });
});
