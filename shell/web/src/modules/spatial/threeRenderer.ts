import type { SpatialSemanticItem } from "../../contracts/spatial";

export type SpatialRendererBackend = "webgpu" | "webgl";
export type SpatialRendererLayout = "helix" | "sphere";

interface RendererLike {
  domElement: HTMLCanvasElement;
  setPixelRatio(value: number): void;
  setSize(width: number, height: number, updateStyle?: boolean): void;
  render(scene: unknown, camera: unknown): void;
  dispose(): void;
}

export interface ThreeSpatialRenderer {
  readonly backend: SpatialRendererBackend;
  setItems(items: readonly SpatialSemanticItem[], layout: SpatialRendererLayout): void;
  setTransform(rotationDegrees: number, zoom: number): void;
  resize(): void;
  dispose(): void;
}

export async function mountThreeSpatialRenderer(
  container: HTMLElement,
): Promise<ThreeSpatialRenderer | undefined> {
  if (
    typeof window === "undefined" ||
    (typeof WebGLRenderingContext === "undefined" && !("gpu" in navigator))
  ) {
    return undefined;
  }
  const THREE = await import("three");
  const canvas = document.createElement("canvas");
  canvas.className = "spatial-three-canvas";
  canvas.setAttribute("aria-hidden", "true");
  container.prepend(canvas);

  let renderer: RendererLike | undefined;
  let backend: SpatialRendererBackend = "webgl";
  if ("gpu" in navigator) {
    try {
      const { WebGPURenderer } = await import("three/webgpu");
      const candidate = new WebGPURenderer({ canvas, antialias: true, alpha: true });
      await candidate.init();
      renderer = candidate as unknown as RendererLike;
      backend = "webgpu";
    } catch {
      renderer = undefined;
    }
  }
  if (renderer === undefined && typeof WebGLRenderingContext !== "undefined") {
    try {
      renderer = new THREE.WebGLRenderer({ canvas, antialias: true, alpha: true });
    } catch {
      canvas.remove();
      return undefined;
    }
  }
  if (renderer === undefined) {
    canvas.remove();
    return undefined;
  }

  const scene = new THREE.Scene();
  const camera = new THREE.PerspectiveCamera(48, 1, 0.1, 100);
  camera.position.set(0, 0, 12);
  const group = new THREE.Group();
  scene.add(group);
  scene.add(new THREE.AmbientLight(0xb9c5ff, 1.3));
  const light = new THREE.PointLight(0x8a73ff, 18, 30);
  light.position.set(4, 5, 8);
  scene.add(light);
  const geometry = new THREE.IcosahedronGeometry(0.24, 2);
  const materials = {
    user: new THREE.MeshStandardMaterial({ color: 0x6f63ff, roughness: 0.35 }),
    assistant: new THREE.MeshStandardMaterial({ color: 0x35b7a4, roughness: 0.35 }),
    neutral: new THREE.MeshStandardMaterial({ color: 0xa6acc4, roughness: 0.45 }),
  };
  const meshes: InstanceType<typeof THREE.Mesh>[] = [];
  let disposed = false;
  let frame: number | undefined;

  function resize() {
    if (disposed) return;
    const rect = container.getBoundingClientRect();
    const width = Math.max(1, Math.floor(rect.width));
    const height = Math.max(1, Math.floor(rect.height));
    renderer!.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2));
    renderer!.setSize(width, height, false);
    camera.aspect = width / height;
    camera.updateProjectionMatrix();
  }

  function draw() {
    if (disposed) return;
    group.rotation.y += 0.0015;
    renderer!.render(scene, camera);
    frame = requestAnimationFrame(draw);
  }

  resize();
  draw();
  return {
    backend,
    setItems(items, layout) {
      for (const mesh of meshes) group.remove(mesh);
      meshes.length = 0;
      const count = Math.max(1, items.length);
      items.forEach((item, index) => {
        const mesh = new THREE.Mesh(geometry, materials[item.role]);
        if (layout === "helix") {
          const angle = index * 0.82;
          mesh.position.set(Math.cos(angle) * 3.2, 2.8 - (index / count) * 5.6, Math.sin(angle) * 3.2);
        } else {
          const y = 1 - (index / Math.max(1, count - 1)) * 2;
          const radius = Math.sqrt(Math.max(0, 1 - y * y));
          const angle = index * Math.PI * (3 - Math.sqrt(5));
          mesh.position.set(Math.cos(angle) * radius * 3.6, y * 3.6, Math.sin(angle) * radius * 3.6);
        }
        group.add(mesh);
        meshes.push(mesh);
      });
    },
    setTransform(rotationDegrees, zoom) {
      group.rotation.y = (rotationDegrees * Math.PI) / 180;
      camera.position.z = 12 / zoom;
    },
    resize,
    dispose() {
      disposed = true;
      if (frame !== undefined) cancelAnimationFrame(frame);
      geometry.dispose();
      Object.values(materials).forEach((material) => material.dispose());
      renderer!.dispose();
      canvas.remove();
    },
  };
}
