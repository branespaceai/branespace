import * as THREE from "three";
import { afterEach, beforeEach, vi } from "vitest";

const rendererState = vi.hoisted(() => ({
  gpuCameras: [] as unknown[],
  cssCameras: [] as unknown[],
  gpuScenes: [] as unknown[],
  /** The HUD overlay composited after each scene frame, kept apart from the scene. */
  overlayScenes: [] as unknown[],
  cssScenes: [] as unknown[],
  cssObjects: [] as unknown[],
  gpuSizes: [] as Array<readonly [number, number]>,
  cssSizes: [] as Array<readonly [number, number]>,
  orbitControls: [] as Array<{
    autoRotate: boolean;
    autoRotateSpeed: number;
  }>,
  disposeCalls: 0,
}));

vi.mock("three", async (importOriginal) => {
  const actual = await importOriginal<typeof import("three")>();
  class WebGLRenderer {
    readonly domElement: HTMLCanvasElement;

    constructor(options: { canvas: HTMLCanvasElement }) {
      this.domElement = options.canvas;
    }

    setPixelRatio(): void {}
    setSize(width: number, height: number): void {
      rendererState.gpuSizes.push([width, height]);
    }
    render(scene: unknown, camera: unknown): void {
      if ((scene as { name?: string }).name === "spatial-overlay") {
        rendererState.overlayScenes.push(scene);
        return;
      }
      rendererState.gpuScenes.push(scene);
      rendererState.gpuCameras.push(camera);
    }
    dispose(): void {
      rendererState.disposeCalls += 1;
    }
  }
  return { ...actual, WebGLRenderer };
});

vi.mock("three/addons/renderers/CSS3DRenderer.js", async () => {
  const THREE = await vi.importActual<typeof import("three")>("three");
  class CSS3DObject extends THREE.Object3D {
    constructor(readonly element: HTMLElement) {
      super();
      rendererState.cssObjects.push(this);
    }
  }
  class CSS3DRenderer {
    readonly domElement = document.createElement("div");
    constructor() {
      const viewElement = document.createElement("div");
      const cameraElement = document.createElement("div");
      viewElement.style.pointerEvents = "none";
      viewElement.append(cameraElement);
      this.domElement.append(viewElement);
    }
    setSize(width: number, height: number): void {
      rendererState.cssSizes.push([width, height]);
    }
    render(scene: unknown, camera: unknown): void {
      rendererState.cssScenes.push(scene);
      rendererState.cssCameras.push(camera);
    }
  }
  return { CSS3DObject, CSS3DRenderer };
});

vi.mock("three/addons/controls/OrbitControls.js", async () => {
  const THREE = await vi.importActual<typeof import("three")>("three");
  class OrbitControls extends THREE.EventDispatcher {
    enabled = false;
    enableDamping = false;
    dampingFactor = 0;
    enablePan = false;
    screenSpacePanning = false;
    enableRotate = false;
    enableZoom = false;
    autoRotate = false;
    autoRotateSpeed = 0;
    minDistance = 0;
    maxDistance = Number.POSITIVE_INFINITY;
    minPolarAngle = 0;
    maxPolarAngle = Math.PI;
    readonly target = new THREE.Vector3();
    constructor() {
      super();
      rendererState.orbitControls.push(this);
    }
    update(): boolean {
      return false;
    }
    dispose(): void {}
  }
  return { OrbitControls };
});

export const SPATIAL_PALETTE_PROPERTIES = [
  "--spatial-card-surface",
  "--spatial-card-text",
  "--spatial-card-muted",
  "--spatial-card-user",
  "--spatial-card-assistant",
  "--spatial-card-neutral",
  "--spatial-card-emphasis",
  "--spatial-card-edge-muted",
  "--spatial-hologram",
  "--spatial-attention",
] as const;

export function spatialPaletteValues(
  surface: string,
  text: string,
  assistant: string,
): Readonly<Record<string, string>> {
  return Object.fromEntries(
    SPATIAL_PALETTE_PROPERTIES.map((name) => [name, ({
      "--spatial-card-surface": surface,
      "--spatial-card-text": text,
      "--spatial-card-muted": "#607b86",
      "--spatial-card-user": "#315cbd",
      "--spatial-card-assistant": assistant,
      "--spatial-card-neutral": "#526b78",
      "--spatial-card-emphasis": "#0e7788",
      "--spatial-card-edge-muted": "#496f7f",
      "--spatial-hologram": "#2fb8d6",
      "--spatial-attention": "#d9a441",
    })[name]]),
  );
}

export async function flushMutationObserver(): Promise<void> {
  await Promise.resolve();
  await Promise.resolve();
}

export function drainFrames(callbacks: Map<number, FrameRequestCallback>): number {
  let frames = 0;
  while (callbacks.size > 0 && frames < 300) {
    const current = [...callbacks.values()];
    callbacks.clear();
    current.forEach((callback) => callback(frames * 16.67));
    frames += 1;
  }
  return frames;
}

export function screenPoint(
  world: THREE.Vector3,
  camera: THREE.PerspectiveCamera,
  viewport: DOMRect,
): { readonly x: number; readonly y: number } {
  camera.updateMatrixWorld();
  const projected = world.clone().project(camera);
  return {
    x: Number(
      (viewport.left + (projected.x + 1) * viewport.width * 0.5).toFixed(6),
    ),
    y: Number(
      (viewport.top + (1 - projected.y) * viewport.height * 0.5).toFixed(6),
    ),
  };
}

export function fakeCanvasContext(): Partial<CanvasRenderingContext2D> {
  return {
    beginPath: vi.fn(),
    clearRect: vi.fn(),
    closePath: vi.fn(),
    fill: vi.fn(),
    fillText: vi.fn(),
    lineTo: vi.fn(),
    measureText: vi.fn((value: string) => ({ width: value.length * 12 }) as TextMetrics),
    moveTo: vi.fn(),
    quadraticCurveTo: vi.fn(),
    stroke: vi.fn(),
  };
}

export function mockRect(element: Element, value: DOMRect): void {
  element.getBoundingClientRect = () => value;
}

export function rect(left: number, top: number, width: number, height: number): DOMRect {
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

export let frameCallbacks: Map<number, FrameRequestCallback>;

let nextFrame = 0;

beforeEach(() => {
  rendererState.gpuCameras.length = 0;
  rendererState.cssCameras.length = 0;
  rendererState.gpuScenes.length = 0;
  rendererState.overlayScenes.length = 0;
  rendererState.cssScenes.length = 0;
  rendererState.cssObjects.length = 0;
  rendererState.gpuSizes.length = 0;
  rendererState.cssSizes.length = 0;
  rendererState.orbitControls.length = 0;
  rendererState.disposeCalls = 0;
  frameCallbacks = new Map();
  nextFrame = 0;
  vi.stubGlobal("WebGLRenderingContext", class {});
  vi.stubGlobal(
    "requestAnimationFrame",
    vi.fn((callback: FrameRequestCallback) => {
      nextFrame += 1;
      frameCallbacks.set(nextFrame, callback);
      return nextFrame;
    }),
  );
  vi.stubGlobal(
    "cancelAnimationFrame",
    vi.fn((frame: number) => frameCallbacks.delete(frame)),
  );
  Object.defineProperty(window, "matchMedia", {
    configurable: true,
    value: vi.fn(() => ({
      matches: false,
      addEventListener: vi.fn(),
    })),
  });
  vi.spyOn(HTMLCanvasElement.prototype, "getContext").mockImplementation(
    () => fakeCanvasContext() as unknown as CanvasRenderingContext2D,
  );
  vi.spyOn(HTMLCanvasElement.prototype, "getBoundingClientRect").mockImplementation(
    () => rect(0, 0, 1000, 600),
  );
});

afterEach(() => {
  document.body.replaceChildren();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

export { rendererState };
