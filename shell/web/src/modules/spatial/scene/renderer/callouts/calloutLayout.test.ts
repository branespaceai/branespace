// @vitest-environment node
import * as THREE from "three";
import { describe, expect, test } from "vitest";
import { calloutSpaceContains, fitCalloutColumn, projectCalloutAnchor } from "./calloutLayout";

describe("scene callout placement", () => {
  const view = {width: 800, height: 500};
  const column = {x: 300, y: 200, offsetX: 90, width: 150, aspects: [4, 4], gap: 5};

  test("keeps the preferred position in open space, flips at the right, and slides up at the bottom", () => {
    expect(fitCalloutColumn(view, column)?.rect).toEqual({left: 390, right: 540, top: 200, bottom: 280});
    const corner = fitCalloutColumn(view, {...column, x: 774, y: 520})!;
    expect(corner.side).toBe(-1);
    expect(corner.rect.right).toBe(684);
    expect(corner.rect.bottom).toBe(492);
    expect(corner.count).toBe(2);
    expect(corner.footer).toBe(false);
    expect(calloutSpaceContains(view, corner.rect)).toBe(true);
  });

  test("uses a short strip above a full-width inspector at high zoom and never paints through a covering inspector", () => {
    const short = {width: 320, height: 200, inspector: {left: 0, top: 71, right: 320, bottom: 200}};
    const options = {...column, y: 230, width: 810, footerAspect: 6, hasOtherPages: true};
    const visible = fitCalloutColumn(short, options)!;
    expect(visible.count).toBe(1);
    expect(visible.footer).toBe(true);
    expect(visible.rect.bottom).toBeCloseTo(63);
    expect(visible.width).toBeGreaterThan(80);
    expect(fitCalloutColumn({...short, inspector: {...short.inspector, top: 0}}, options)).toBeUndefined();
  });

  test("uses camera-space depth and zoom for off-axis billboards in a rotated perspective camera", () => {
    const camera = new THREE.PerspectiveCamera(50, view.width / view.height, 0.1, 100);
    camera.position.set(4, 2, 9);
    camera.lookAt(0, 0, 0);
    camera.zoom = 1.5;
    camera.updateProjectionMatrix();
    camera.updateMatrixWorld();
    const source = new THREE.Vector3(3, 1, -8).applyMatrix4(camera.matrixWorld);
    const right = new THREE.Vector3(1, 0, 0).applyQuaternion(camera.quaternion);
    const ahead = projectCalloutAnchor(source, camera, view)!;
    const beside = projectCalloutAnchor(source.clone().add(right), camera, view)!;
    expect(beside.x - ahead.x).toBeCloseTo(ahead.scaleX);
    expect(beside.y).toBeCloseTo(ahead.y);
    expect(projectCalloutAnchor(new THREE.Vector3(0, 0, 1).applyMatrix4(camera.matrixWorld), camera, view)).toBeUndefined();
  });
});
