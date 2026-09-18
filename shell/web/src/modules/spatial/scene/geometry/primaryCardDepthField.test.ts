import * as THREE from "three";
import { describe, expect, test } from "vitest";
import { PrimaryCardDepthField } from "./primaryCardDepthField";

describe("PrimaryCardDepthField", () => {
  test("mirrors CSS3D card planes as invisible depth-writing GPU proxies", () => {
    const scene = new THREE.Scene();
    const field = new PrimaryCardDepthField(scene);
    const matrixWorld = new THREE.Matrix4().compose(
      new THREE.Vector3(2, -1, -7),
      new THREE.Quaternion().setFromEuler(new THREE.Euler(0.2, -0.35, 0.1)),
      new THREE.Vector3(0.01, 0.01, 0.01),
    );

    field.sync([
      {
        id: "turn",
        matrixWorld,
        widthPixels: 240,
        heightPixels: 100,
        visible: true,
      },
    ]);

    const proxy = scene.getObjectByName("spatial-primary-depth:turn") as
      THREE.Mesh<THREE.PlaneGeometry, THREE.MeshBasicMaterial>;
    const position = new THREE.Vector3();
    const quaternion = new THREE.Quaternion();
    const scale = new THREE.Vector3();
    proxy.matrixWorld.decompose(position, quaternion, scale);
    expect(position.toArray()).toEqual([2, -1, -7]);
    expect(quaternion.angleTo(
      new THREE.Quaternion().setFromEuler(new THREE.Euler(0.2, -0.35, 0.1)),
    )).toBeLessThan(1e-7);
    expect(scale.x).toBeCloseTo(2.4);
    expect(scale.y).toBeCloseTo(1);
    expect(proxy.material.colorWrite).toBe(false);
    expect(proxy.material.depthTest).toBe(true);
    expect(proxy.material.depthWrite).toBe(true);
    expect(proxy.material.side).toBe(THREE.FrontSide);
    expect(field.occluders()).toEqual([proxy]);

    field.sync([{
      id: "turn",
      matrixWorld,
      widthPixels: 240,
      heightPixels: 100,
      visible: true,
      doubleSided: true,
    }]);
    expect(proxy.material.side).toBe(THREE.DoubleSide);
    const rearRay = new THREE.Raycaster(
      new THREE.Vector3(2, -1, -9),
      new THREE.Vector3(0, 0, 1),
    );
    expect(rearRay.intersectObject(proxy).length).toBeGreaterThan(0);

    field.sync([]);
    expect(scene.getObjectByName("spatial-primary-depth:turn")).toBeUndefined();
    expect(field.occluders()).toEqual([]);
    field.dispose();
    expect(scene.getObjectByName("spatial-primary-depth-field")).toBeUndefined();
  });

  test("picks the exact transformed card plane instead of its screen AABB", () => {
    const scene = new THREE.Scene();
    const field = new PrimaryCardDepthField(scene);
    const internalKey = Symbol("source");
    const camera = new THREE.PerspectiveCamera(60, 1, 0.1, 100);
    camera.position.set(0, 0, 0);
    camera.lookAt(0, 0, -5);
    camera.updateMatrixWorld();
    const viewport = document.createElement("div");
    viewport.getBoundingClientRect = () => ({
      x: 0,
      y: 0,
      left: 0,
      top: 0,
      right: 1_000,
      bottom: 1_000,
      width: 1_000,
      height: 1_000,
      toJSON: () => undefined,
    });
    const matrixWorld = new THREE.Matrix4().compose(
      new THREE.Vector3(0, 0, -5),
      new THREE.Quaternion().setFromEuler(new THREE.Euler(0, Math.PI / 4, 0)),
      new THREE.Vector3(0.01, 0.01, 0.01),
    );
    field.sync([{
      id: "source-card",
      internalKey,
      matrixWorld,
      widthPixels: 200,
      heightPixels: 100,
      visible: true,
      doubleSided: true,
    }]);

    expect(field.pick(500, 500, camera, viewport)).toEqual({
      itemId: "source-card",
      internalKey,
    });
    // This lies inside the projected quad's axis-aligned bounding rectangle,
    // but outside the angled plane itself near its smaller far edge.
    expect(field.pick(600, 405, camera, viewport)).toBeUndefined();

    field.dispose();
  });
});
