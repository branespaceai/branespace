import * as THREE from "three";

export interface SpatialPrimaryDepthSurface {
  readonly id: string;
  /** Shell-private identity for a disposable surface outside the canonical lane. */
  readonly internalKey?: symbol;
  readonly matrixWorld: THREE.Matrix4;
  readonly widthPixels: number;
  readonly heightPixels: number;
  readonly visible: boolean;
  /** Source cards expose a readable rear face and therefore occlude both ways. */
  readonly doubleSided?: boolean;
}

export interface SpatialPrimaryDepthPick {
  readonly itemId: string;
  readonly internalKey?: symbol;
}

interface PrimaryDepthRecord {
  readonly mesh: THREE.Mesh<THREE.PlaneGeometry, THREE.MeshBasicMaterial>;
}

/**
 * Invisible GPU depth proxies for the visible CSS3D primary cards.
 *
 * The transparent GPU canvas is stacked above the CSS3D layer. These proxies
 * write only depth: semantic objects behind a card are rejected by the GPU,
 * while semantic objects in front remain visible above the CSS card. No card
 * content is duplicated into the GPU projection.
 */
export class PrimaryCardDepthField {
  readonly #group = new THREE.Group();
  readonly #geometry = new THREE.PlaneGeometry(1, 1);
  readonly #frontMaterial = new THREE.MeshBasicMaterial({
    colorWrite: false,
    depthTest: true,
    depthWrite: true,
    // CSS cards use backface-visibility:hidden; the proxy must disappear from
    // the same rear view instead of occluding content through an absent card.
    side: THREE.FrontSide,
  });
  readonly #doubleMaterial = new THREE.MeshBasicMaterial({
    colorWrite: false,
    depthTest: true,
    depthWrite: true,
    side: THREE.DoubleSide,
  });
  readonly #records = new Map<string | symbol, PrimaryDepthRecord>();
  readonly #pixelScale = new THREE.Matrix4();
  readonly #pointer = new THREE.Vector2();
  readonly #raycaster = new THREE.Raycaster();

  constructor(readonly scene: THREE.Scene) {
    this.#group.name = "spatial-primary-depth-field";
    this.scene.add(this.#group);
  }

  sync(surfaces: readonly SpatialPrimaryDepthSurface[]): void {
    const desiredKeys = new Set(surfaces.map(surfaceRecordKey));
    for (const [key, record] of this.#records) {
      if (desiredKeys.has(key)) continue;
      record.mesh.removeFromParent();
      this.#records.delete(key);
    }

    for (const surface of surfaces) {
      const key = surfaceRecordKey(surface);
      let record = this.#records.get(key);
      if (record === undefined) {
        const mesh = new THREE.Mesh(
          this.#geometry,
          surface.doubleSided === true
            ? this.#doubleMaterial
            : this.#frontMaterial,
        );
        mesh.name = `spatial-primary-depth:${surface.id}`;
        mesh.userData.primaryId = surface.id;
        mesh.userData.internalKey = surface.internalKey;
        mesh.matrixAutoUpdate = false;
        record = { mesh };
        this.#records.set(key, record);
        this.#group.add(mesh);
      }
      record.mesh.material = surface.doubleSided === true
        ? this.#doubleMaterial
        : this.#frontMaterial;

      record.mesh.visible = surface.visible &&
        surface.widthPixels > 0 &&
        surface.heightPixels > 0;
      if (!record.mesh.visible) continue;

      // CSS3DObject world units are CSS pixels before the object scale. A unit
      // plane multiplied by the measured pixel dimensions therefore matches
      // the exact card plane in the shared camera coordinate system.
      this.#pixelScale.makeScale(
        surface.widthPixels,
        surface.heightPixels,
        1,
      );
      record.mesh.matrix
        .copy(surface.matrixWorld)
        .multiply(this.#pixelScale);
      record.mesh.matrixWorldNeedsUpdate = true;
      record.mesh.updateMatrixWorld(true);
    }
  }

  occluders(): readonly THREE.Object3D[] {
    return [...this.#records.values()]
      .map((record) => record.mesh)
      .filter((mesh) => mesh.visible);
  }

  /** Resolves the exact transformed card plane, including its front/back side. */
  pick(
    clientX: number,
    clientY: number,
    camera: THREE.PerspectiveCamera,
    viewport: HTMLElement,
  ): SpatialPrimaryDepthPick | undefined {
    const rect = viewport.getBoundingClientRect();
    if (rect.width <= 0 || rect.height <= 0) return undefined;
    this.#pointer.set(
      ((clientX - rect.left) / rect.width) * 2 - 1,
      -((clientY - rect.top) / rect.height) * 2 + 1,
    );
    camera.updateMatrixWorld();
    this.#raycaster.setFromCamera(this.#pointer, camera);
    const hit = this.#raycaster.intersectObjects([...this.occluders()], false)[0];
    const itemId = hit?.object.userData.primaryId;
    if (typeof itemId !== "string") return undefined;
    const internalKey = hit.object.userData.internalKey;
    return {
      itemId,
      internalKey: typeof internalKey === "symbol" ? internalKey : undefined,
    };
  }

  dispose(): void {
    this.#records.clear();
    this.#geometry.dispose();
    this.#frontMaterial.dispose();
    this.#doubleMaterial.dispose();
    this.#group.removeFromParent();
  }
}

function surfaceRecordKey(
  surface: SpatialPrimaryDepthSurface,
): string | symbol {
  return surface.internalKey ?? surface.id;
}
