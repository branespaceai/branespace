import type * as THREE from "three";
import type { RendererLike } from "./backend";
import type { SpatialRendererBackend } from "./contracts";

const BLOOM_STRENGTH = 0.55;
const BLOOM_RADIUS = 0.35;
// Only light above SDR white blooms. Text, panes and plates never exceed 1.0,
// so they stay crisp; hot materials carry HDR colors and cross the line.
const BLOOM_THRESHOLD = 1.0;

export interface SpatialScenePost {
  render(): void;
  dispose(): void;
}

/**
 * Bloom for the full scene on the WebGPU backend. Hot materials (live run
 * rings, active provider light, the globe core) carry colors above 1.0, so
 * only they cross the threshold and glow like projected light; ordinary
 * lines stay crisp. The canvas remains transparent: glow adds coverage only
 * where it shines, so the CSS backdrop stays visible. WebGL renders directly.
 */
export async function createScenePost(
  renderer: RendererLike,
  backend: SpatialRendererBackend,
  scene: THREE.Scene,
  camera: THREE.Camera,
): Promise<SpatialScenePost | undefined> {
  if (backend !== "webgpu") return undefined;
  try {
    const [{ PostProcessing }, { luminance, max, pass, vec4 }, { bloom }] =
      await Promise.all([
        import("three/webgpu"),
        import("three/tsl"),
        import("three/addons/tsl/display/BloomNode.js"),
      ]);
    const scenePass = pass(scene, camera);
    const color = scenePass.getTextureNode("output");
    const glow = bloom(color, BLOOM_STRENGTH, BLOOM_RADIUS, BLOOM_THRESHOLD);
    const post = new PostProcessing(
      renderer as unknown as ConstructorParameters<typeof PostProcessing>[0],
    );
    post.outputNode = vec4(
      color.rgb.add(glow.rgb),
      max(color.a, luminance(glow.rgb).clamp(0, 1)),
    );
    return {
      render: () => post.render(),
      dispose: () => {
        post.dispose();
        glow.dispose();
        scenePass.dispose();
      },
    };
  } catch {
    // Post-processing is an enhancement; the scene renders directly without it.
    return undefined;
  }
}
