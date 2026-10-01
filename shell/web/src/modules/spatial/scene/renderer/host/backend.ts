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

export async function createRenderer(
  canvas: HTMLCanvasElement,
): Promise<
  | { readonly renderer: RendererLike; readonly backend: SpatialRendererBackend }
  | undefined
> {
  if ("gpu" in navigator) {
    try {
      const { WebGPURenderer } = await import("three/webgpu");
      const candidate = new WebGPURenderer({ canvas, antialias: true, alpha: true });
      await candidate.init();
      return {
        renderer: candidate as unknown as RendererLike,
        backend: "webgpu",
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
