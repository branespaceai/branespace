import * as THREE from "three";
import { describe, expect, test } from "vitest";
import { drainConversation, mountConversation } from "./fixtures.test.fixture";

const CENTER = new THREE.Vector3(0, 0, -9.5);

function shell(): THREE.Vector3[] {
  return [
    new THREE.Vector3(3.5, 0, -9.5),
    new THREE.Vector3(-3.5, 0, -9.5),
    new THREE.Vector3(0, 3.5, -9.5),
    new THREE.Vector3(0, -3.5, -9.5),
    new THREE.Vector3(0, 0, -6),
    new THREE.Vector3(0, 0, -13),
  ];
}

describe("scene entry materialization", () => {
  test("tiles bloom from the core in reading order, flash as they start, and settle clean", () => {
    const { camera, conversation, items } = mountConversation(4, 1_000, 640);
    const spatialItems = items.map((item) => ({ ...item, spatialScale: 0.58 }));
    conversation.sync(spatialItems, []);
    const targets = new Map(
      spatialItems.map((item, index) => [item.id, new THREE.Vector3(index * 3 - 4.5, -4, 0)]),
    );
    conversation.setSpatialLayout(targets, shell(), undefined, CENTER);
    // The fixture mounts in a spatial mode; the entry shot starts from the reader.
    conversation.setMode("reader");
    const home = camera.position.clone();

    conversation.setMode("sphere");
    const objects = spatialItems.map((item) =>
      conversation.scene.getObjectByName(`spatial-primary:${item.id}`) as THREE.Object3D
    );
    // Everything starts near the core, unlit, and the camera starts farther out.
    for (const [index, object] of objects.entries()) {
      const expected = CENTER.clone().lerp(targets.get(spatialItems[index]!.id)!, 0.15);
      expect(object.position.distanceTo(expected)).toBeLessThan(1e-6);
      expect(spatialItems[index]!.cardElement.style.opacity).toBe("0");
    }
    expect(camera.position.distanceTo(CENTER)).toBeGreaterThan(home.distanceTo(CENTER));
    expect(camera.position.y).toBeGreaterThan(home.y);

    // First frame: the first tile starts out and flashes; the last still waits.
    conversation.update(1 / 60);
    expect(spatialItems[0]!.cardElement.dataset.spatialReveal).toBe("flash");
    expect(spatialItems[3]!.cardElement.dataset.spatialReveal).toBeUndefined();
    const lastStart = CENTER.clone().lerp(targets.get(spatialItems[3]!.id)!, 0.15);
    expect(objects[3]!.position.distanceTo(lastStart)).toBeLessThan(1e-6);
    for (let frame = 0; frame < 10; frame += 1) conversation.update(1 / 60);
    expect(objects[3]!.position.distanceTo(lastStart)).toBeGreaterThan(1e-3);
    expect(spatialItems[3]!.cardElement.dataset.spatialReveal).toBe("flash");

    // Flashes end and everything reaches its place with no flag left behind.
    expect(drainConversation(conversation)).toBeLessThan(240);
    for (const [index, object] of objects.entries()) {
      expect(object.position.distanceTo(targets.get(spatialItems[index]!.id)!)).toBeLessThan(0.002);
      expect(spatialItems[index]!.cardElement.style.opacity).toBe("1");
      expect(spatialItems[index]!.cardElement.dataset.spatialReveal).toBeUndefined();
    }

    // Reduced motion / immediate frames snap the whole entry at once.
    conversation.setMode("reader");
    conversation.setMode("sphere");
    conversation.update(1 / 60, true);
    for (const [index, object] of objects.entries()) {
      expect(object.position.distanceTo(targets.get(spatialItems[index]!.id)!)).toBeLessThan(1e-6);
      expect(spatialItems[index]!.cardElement.dataset.spatialReveal).toBeUndefined();
    }
    conversation.dispose();
  });
});
