import * as THREE from "three";
import type { Node } from "three/webgpu";
import type { RendererLike } from "../host/backend";
import type { SpatialRendererBackend } from "../host/contracts";
import { FOCUS_FALLOFF, MAX_FOCUS_REGIONS, type SceneFocusRegion } from "./sceneFocus";

const BLOOM_STRENGTH = 0.55;
const BLOOM_RADIUS = 0.35;
// Only light above SDR white blooms. Text, panes and plates never exceed 1.0,
// so they stay crisp; hot materials carry HDR colors and cross the line.
const BLOOM_THRESHOLD = 1.0;
/** Periphery softness: a half-resolution Gaussian wide enough to read as focus. */
const FOCUS_BLUR_SIGMA = 6;
/** Lens: a chromatic fringe of this many device pixels at the frame's edge. */
const LENS_FRINGE_PX = 2.5;
/** Horizontal streaks drawn out of hot light, at quarter resolution. */
const STREAK_SIGMA = 14;
const STREAK_STRENGTH = 0.38;
/** Scanlines: a few percent of brightness, three device pixels apart. */
const SCANLINE_INTENSITY = 0.055;
const SCANLINE_PERIOD_PX = 3;
/** Brightest value the blurred periphery may carry (hot light is 2.8). */
const HDR_CEILING = 8;

type Vec4Node = Node<"vec4">;

function idleFocusSlot(): THREE.Vector4 {
  return new THREE.Vector4(-10, -10, 0.001, 0.001);
}

/** The display nodes' declarations lag their runtime shapes; they all yield vec4. */
function asVec4(node: unknown): Vec4Node {
  return node as Vec4Node;
}

export interface SpatialScenePost {
  render(): void;
  /** Rack focus: sharp inside any region, soft beyond them all; strength 0 is off. */
  setFocus(regions: readonly SceneFocusRegion[], strength: number): void;
  /** Lens texture on or off; it only reads against a dark backdrop. */
  setLens(enabled: boolean): void;
  dispose(): void;
}

/**
 * The full scene's optics on the WebGPU backend. Hot materials (live run
 * rings, active provider light, the globe core) carry colors above 1.0, so
 * only they bloom like projected light while ordinary lines stay crisp.
 * Rack focus softens everything outside the sharp islands around what the
 * pointer holds and relates to, and on dark skins a lens texture adds a
 * chromatic fringe, horizontal light streaks and faint scanlines. The
 * `overlay` scene is rendered as its own pass and composited last, so the
 * HUD it holds is never blurred, bloomed or scanned; a second canvas render
 * would lose the frame on WebGPU, whose multisampled canvas attachment is
 * discarded once resolved. The canvas remains transparent: light adds
 * coverage only where it shines, so the CSS backdrop stays visible. WebGL
 * renders directly.
 */
export async function createScenePost(
  renderer: RendererLike,
  backend: SpatialRendererBackend,
  scene: THREE.Scene,
  overlay: THREE.Scene,
  camera: THREE.Camera,
): Promise<SpatialScenePost | undefined> {
  if (backend !== "webgpu") return undefined;
  try {
    const [
      { RenderPipeline },
      {
        float, int, length, luminance, max, min, mix, pass, screenCoordinate, screenSize, sin,
        smoothstep, uniform, uniformArray, uv, vec2, vec4,
      },
      { bloom },
      { gaussianBlur },
    ] = await Promise.all([
      import("three/webgpu"),
      import("three/tsl"),
      import("three/addons/tsl/display/BloomNode.js"),
      import("three/addons/tsl/display/GaussianBlurNode.js"),
    ]);
    const scenePass = pass(scene, camera);
    const color = scenePass.getTextureNode("output");
    const overlayPass = pass(overlay, camera);
    const hudColor = overlayPass.getTextureNode("output");
    // One vec4 per sharp island: center xy and radii zw in uv. An unused slot
    // sits far off screen with a tiny radius, so it softens nothing.
    const focusRegions = uniformArray(
      Array.from({ length: MAX_FOCUS_REGIONS }, () => idleFocusSlot()),
      "vec4",
    );
    const focusStrength = uniform(0);
    const lensStrength = uniform(0);

    // Every effect samples the scene texture directly: a render-to-texture
    // that itself contains blur passes runs them nested and corrupts the
    // frame. The blur output is clamped because unpremultiplying a tiny
    // half-float alpha overflows, and a non-finite value poisons `mix` even
    // at zero strength.
    const softNode = gaussianBlur(color, 1, FOCUS_BLUR_SIGMA, {
      premultipliedAlpha: true,
      resolutionScale: 0.5,
    });
    const softSample = asVec4(softNode);
    const soft = vec4(softSample.rgb.clamp(float(0), float(HDR_CEILING)), softSample.a);
    const screenUv = uv();
    let sharpness: Node<"float"> = float(1);
    for (let index = 0; index < MAX_FOCUS_REGIONS; index += 1) {
      const slot = asVec4(focusRegions.element(int(index)));
      const distance = length(screenUv.sub(slot.xy).div(slot.zw));
      sharpness = min(sharpness, smoothstep(float(1), float(FOCUS_FALLOFF), distance));
    }
    const softness = sharpness.mul(focusStrength);

    // Lens: a chromatic fringe that grows toward the edges, sampled straight
    // from the scene texture; the periphery blur keeps the plain image.
    const fringeOffset = screenUv.sub(vec2(0.5, 0.5)).mul(float(LENS_FRINGE_PX)).div(screenSize);
    const fringed = vec4(
      color.sample(screenUv.add(fringeOffset)).r,
      color.g,
      color.sample(screenUv.sub(fringeOffset)).b,
      color.a,
    );
    const sharp = mix(color, fringed, lensStrength);
    const image = mix(sharp, soft, softness);
    const glow = bloom(color, BLOOM_STRENGTH, BLOOM_RADIUS, BLOOM_THRESHOLD);
    // Streaks are drawn out of the scene's own hot pixels (light above SDR
    // white), never out of the bloom node's internals.
    const hot = vec4(color.rgb.sub(float(1)).max(float(0)), float(1));
    const streakNode = gaussianBlur(hot, vec2(1, 0), STREAK_SIGMA, { resolutionScale: 0.25 });
    const light = glow.rgb.add(asVec4(streakNode).rgb.mul(float(STREAK_STRENGTH)).mul(lensStrength));
    const lit = image.rgb.add(light);
    // Static scanlines: a few percent of brightness, a fixed number of device
    // pixels apart, computed from the fragment's own position.
    const scanPhase = screenCoordinate.y.mul(float((Math.PI * 2) / SCANLINE_PERIOD_PX));
    const scanned = lit.mul(
      float(1).sub(sin(scanPhase).mul(float(0.5)).add(float(0.5)).mul(float(SCANLINE_INTENSITY))),
    );
    const post = new RenderPipeline(
      renderer as unknown as ConstructorParameters<typeof RenderPipeline>[0],
    );
    // The overlay's render target holds premultiplied color, so it composites
    // "over" the optics without a second alpha multiply.
    const optics = mix(lit, scanned, lensStrength);
    post.outputNode = vec4(
      optics.mul(float(1).sub(hudColor.a)).add(hudColor.rgb),
      max(max(image.a, luminance(light).clamp(0, 1)), hudColor.a),
    );
    return {
      render: () => post.render(),
      setFocus: (regions, strength) => {
        const slots = focusRegions.array as THREE.Vector4[];
        for (let index = 0; index < MAX_FOCUS_REGIONS; index += 1) {
          const region = regions[index];
          if (region === undefined) {
            slots[index]!.copy(idleFocusSlot());
            continue;
          }
          // Regions are projected y-up (NDC); the post quad's `uv()` on this
          // backend runs top-down, so the island is mirrored on upload.
          slots[index]!.set(
            region.center.x, 1 - region.center.y, region.radius.x, region.radius.y,
          );
        }
        focusStrength.value = regions.length === 0 ? 0 : strength;
      },
      setLens: (enabled) => {
        lensStrength.value = enabled ? 1 : 0;
      },
      dispose: () => {
        post.dispose();
        for (const node of [glow, softNode, streakNode]) {
          (node as { dispose?: () => void }).dispose?.();
        }
        scenePass.dispose();
        overlayPass.dispose();
      },
    };
  } catch {
    // Post-processing is an enhancement; the scene renders directly without it.
    return undefined;
  }
}
