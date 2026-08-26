import * as THREE from "three";
import { describe, expect, test } from "vitest";
import { DomAnchorProvider } from "./domAnchorProvider";

describe("DomAnchorProvider", () => {
  test("projects only visible and bounded-overscan DOM messages", () => {
    const camera = new THREE.PerspectiveCamera(48, 2, 0.1, 100);
    camera.position.set(0, 0, 4);
    camera.lookAt(0, 0, -5.3);
    camera.updateProjectionMatrix();
    camera.updateMatrixWorld();
    const canvas = document.createElement("canvas");
    mockRect(canvas, rect(0, 0, 1000, 500));
    const reader = document.createElement("section");
    mockRect(reader, rect(100, 80, 800, 320));
    const visible = document.createElement("article");
    const overscan = document.createElement("article");
    const distant = document.createElement("article");
    mockRect(visible, rect(650, 160, 240, 80));
    mockRect(overscan, rect(110, -40, 260, 60));
    mockRect(distant, rect(110, -500, 260, 60));
    const provider = new DomAnchorProvider(camera, canvas);

    const anchors = provider.createAnchors(
      [
        { id: "visible", role: "user", element: visible },
        { id: "overscan", role: "assistant", element: overscan },
        { id: "distant", role: "neutral", element: distant },
      ],
      reader,
    );

    expect([...anchors.keys()]).toEqual(["visible", "overscan"]);
    expect(anchors.get("visible")).toMatchObject({
      side: -1,
      visible: true,
      overscanOnly: false,
    });
    expect(anchors.get("overscan")).toMatchObject({
      side: 1,
      visible: false,
      overscanOnly: true,
    });
    expect(anchors.get("visible")?.world.toArray().every(Number.isFinite)).toBe(true);
  });

  test("uses the shared camera for screen-to-world conversion", () => {
    const camera = new THREE.PerspectiveCamera(48, 2, 0.1, 100);
    camera.position.set(0, 0, 4);
    camera.lookAt(0, 0, -5.3);
    camera.updateProjectionMatrix();
    camera.updateMatrixWorld();
    const canvas = document.createElement("canvas");
    mockRect(canvas, rect(0, 0, 1000, 500));
    const provider = new DomAnchorProvider(camera, canvas);

    const center = provider.screenToWorldAtZ(500, 250, -5.3);

    expect(center.x).toBeCloseTo(0, 6);
    expect(center.y).toBeCloseTo(0, 6);
    expect(center.z).toBeCloseTo(-5.3, 6);
    expect(provider.worldPerPixelAtZ(-5.3)).toBeGreaterThan(0);
  });
});

function mockRect(element: Element, value: DOMRect): void {
  element.getBoundingClientRect = () => value;
}

function rect(left: number, top: number, width: number, height: number): DOMRect {
  return {
    x: left,
    y: top,
    left,
    top,
    width,
    height,
    right: left + width,
    bottom: top + height,
    toJSON: () => ({}),
  };
}
