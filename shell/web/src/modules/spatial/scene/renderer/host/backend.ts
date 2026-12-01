import * as THREE from "three";
import type { SpatialRendererBackend } from "./contracts";

export interface RendererLike {
  readonly domElement: HTMLCanvasElement;
  setPixelRatio(value: number): void;
  setSize(width: number, height: number, updateStyle?: boolean): void;
  render(scene: THREE.Scene, camera: THREE.Camera): void;
  /** Whether a render clears the target first; off to composite an overlay. */
  autoClear: boolean;
  dispose(): void;
}

/** Watch only the graphics context selected by this mounted scene. */
export function observeAccelerationLoss(
  canvas: HTMLCanvasElement,
  deviceLost: Promise<GPUDeviceLostInfo> | undefined,
  onLoss: () => void,
): () => void {
  let notify: (() => void) | undefined = onLoss;
  const lost = () => {
    const active = notify;
    notify = undefined;
    active?.();
  };
  const lostWebGL = (event: Event) => {
    event.preventDefault();
    lost();
  };
  // Three's WebGPU renderer may select a WebGL fallback internally.
  canvas.addEventListener("webglcontextlost", lostWebGL);
  if (deviceLost) void deviceLost.then(lost);
  return () => {
    notify = undefined;
    canvas.removeEventListener("webglcontextlost", lostWebGL);
  };
}

export async function createRenderer(
  canvas: HTMLCanvasElement,
): Promise<
  | {
      readonly renderer: RendererLike;
      readonly backend: SpatialRendererBackend;
      readonly deviceLost?: Promise<GPUDeviceLostInfo>;
    }
  | undefined
> {
  if ("gpu" in navigator) {
    try {
      const { WebGPURenderer } = await import("three/webgpu");
      const candidate = new WebGPURenderer({ canvas, antialias: true, alpha: true });
      await candidate.init();
      // This device exists before the renderer first configures its canvas.
      const native = candidate.backend;
      const device = "device" in native && typeof GPUDevice !== "undefined" &&
        native.device instanceof GPUDevice ? native.device : undefined;
      return {
        renderer: candidate as unknown as RendererLike,
        backend: "webgpu",
        deviceLost: device?.lost,
      };
    } catch {
      // A failed WebGPU initialization is an expected capability fallback.
    }
  }
  if (typeof WebGLRenderingContext === "undefined") return undefined;
  try {
    return {
      renderer: new THREE.WebGLRenderer({ canvas, antialias: true, alpha: true }),
      backend: "webgl",
    };
  } catch {
    return undefined;
  }
}
