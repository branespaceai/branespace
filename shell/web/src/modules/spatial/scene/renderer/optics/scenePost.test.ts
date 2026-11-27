import { Camera, Scene } from "three";
import { WebGPURenderer } from "three/webgpu";
import { expect, test, vi } from "vitest";
import { createScenePost } from "./scenePost";

test("constructs the WebGPU scene effects without a deprecation warning", async () => {
  const renderer = new WebGPURenderer({ canvas: document.createElement("canvas") });
  const warning = vi.spyOn(console, "warn");
  try {
    const effects = await createScenePost(renderer, "webgpu", new Scene(), new Scene(), new Camera());
    expect(effects).toBeDefined();
    effects?.dispose();
    expect(warning).not.toHaveBeenCalled();
  } finally {
    warning.mockRestore();
  }
});
