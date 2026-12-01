import * as THREE from "three";
import { afterEach, expect, test, vi } from "vitest";
import { mountThreeSpatialRenderer } from "./threeRenderer";
import type { SpatialRendererProjection } from "./contracts";

const rendered = vi.hoisted(() => ({
  camera: undefined as THREE.PerspectiveCamera | undefined,
  scene: undefined as THREE.Scene | undefined,
}));

vi.mock("./backend", async (importOriginal) => ({
  ...(await importOriginal<typeof import("./backend")>()),
  createRenderer: async (canvas: HTMLCanvasElement) => ({
    backend: "webgl",
    renderer: {
      domElement: canvas,
      setPixelRatio() {},
      setSize() {},
      render(scene: THREE.Scene, camera: THREE.PerspectiveCamera) {
        // The HUD overlay is composited after the scene; keep the scene itself.
        if (scene.name === "spatial-overlay") return;
        rendered.scene = scene;
        rendered.camera = camera;
      },
      dispose() {},
    },
  }),
}));

afterEach(() => {
  document.body.replaceChildren();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
  rendered.camera = undefined;
  rendered.scene = undefined;
});

test("focuses a satellite through its particle position when no primary card exists", async () => {
  const paint = () => new Promise<void>(resolve => requestAnimationFrame(() => resolve()));
  vi.stubGlobal("WebGLRenderingContext", class {});
  vi.stubGlobal("matchMedia", vi.fn(() => ({
    matches: true,
    addEventListener: vi.fn(),
    removeEventListener: vi.fn(),
  })));
  vi.spyOn(HTMLCanvasElement.prototype, "getContext").mockImplementation(
    () => ({
      beginPath() {}, clearRect() {}, closePath() {}, fill() {}, fillText() {},
      lineTo() {}, moveTo() {}, quadraticCurveTo() {}, stroke() {},
      measureText: (text: string) => ({ width: text.length * 12 }),
    }) as unknown as CanvasRenderingContext2D,
  );
  const container = document.createElement("div");
  const reader = document.createElement("main");
  const composer = document.createElement("form");
  const message = document.createElement("article");
  const card = document.createElement("button");
  container.append(reader, composer, message, card);
  document.body.append(container);
  for (const element of [container, reader, composer, message, card]) {
    element.getBoundingClientRect = () => new DOMRect(0, 0, 960, 640);
  }
  vi.spyOn(HTMLCanvasElement.prototype, "getBoundingClientRect")
    .mockReturnValue(new DOMRect(0, 0, 960, 640));
  const renderer = await mountThreeSpatialRenderer(container);
  expect(renderer).toBeDefined();
  try {
    const projection: SpatialRendererProjection = {
      readerRoot: reader,
      composerRoot: composer,
      primary: [{
        id: "primary", role: "assistant", title: "Primary", summary: "Current turn",
        element: message, cardElement: card,
      }],
      satellites: [{
        id: "neighbor", type: "related session", title: "Neighbor",
        summary: "Related durable turn", sessionId: "other-session",
      }],
      relations: [{ anchorId: "primary", satelliteId: "neighbor", similarity: 0.9 }],
    };
    renderer!.syncProjection(projection);
    renderer!.setMode("helix");
    await paint();
    const camera = rendered.camera!;
    const before = camera.position.clone();
    const satellite = rendered.scene!.getObjectByName("semantic-satellite:neighbor")!;
    expect(satellite).toBeDefined();

    expect(renderer!.focus("neighbor")).toBe(true);
    await paint();
    expect(camera.position.distanceTo(before)).toBeGreaterThan(0.1);
    const projected = satellite.position.clone().project(camera);
    expect(Math.abs(projected.x)).toBeLessThan(1);
    expect(Math.abs(projected.y)).toBeLessThan(1);
    expect(projected.z).toBeGreaterThan(-1);
    expect(projected.z).toBeLessThan(1);
    const detail = camera.position.clone();
    const localPose = camera.position.clone().sub(satellite.position);
    renderer!.syncProjection({ ...projection, satellites: [], relations: [], refreshingSourceKinds: ["conversation"] });
    renderer!.setInteraction({});
    await paint();
    expect(camera.position.distanceTo(detail)).toBeLessThan(0.002);
    renderer!.syncProjection(projection);
    await paint();
    const restored = rendered.scene!.getObjectByName("semantic-satellite:neighbor")!;
    expect(camera.position.clone().sub(restored.position).distanceTo(localPose)).toBeLessThan(0.002);
    expect(camera.position.distanceTo(detail)).toBeLessThan(0.002);
    expect(renderer!.clearFocus()).toBe(true);
    await paint();
    expect(camera.position.distanceTo(before)).toBeLessThan(0.002);
    expect(renderer!.focus("neighbor")).toBe(true);
    renderer!.syncProjection({ ...projection, satellites: [], relations: [] });
    expect(renderer!.clearFocus()).toBe(false);
    expect(renderer!.focus("missing")).toBe(false);
    expect(renderer!.focus("primary")).toBe(true);
  } finally {
    renderer?.dispose();
  }
});
