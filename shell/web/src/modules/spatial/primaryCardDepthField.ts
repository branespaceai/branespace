import * as THREE from "three";

export interface SpatialPrimaryDepthSurface {
  readonly id: string;
  readonly matrixWorld: THREE.Matrix4;
  readonly widthPixels: number;
  readonly heightPixels: number;
  readonly visible: boolean;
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
  readonly #material = new THREE.MeshBasicMaterial({
    colorWrite: false,
    depthTest: true,
    depthWrite: true,
    // CSS cards use backface-visibility:hidden; the proxy must disappear from
    // the same rear view instead of occluding content through an absent card.
    side: THREE.FrontSide,
  });
  readonly #records = new Map<string, PrimaryDepthRecord>();
  readonly #pixelScale = new THREE.Matrix4();

  constructor(readonly scene: THREE.Scene) {
    this.#group.name = "spatial-primary-depth-field";
    this.scene.add(this.#group);
  }

  sync(surfaces: readonly SpatialPrimaryDepthSurface[]): void {
    const desiredIds = new Set(surfaces.map((surface) => surface.id));
    for (const [id, record] of this.#records) {
      if (desiredIds.has(id)) continue;
      record.mesh.removeFromParent();
      this.#records.delete(id);
    }

    for (const surface of surfaces) {
      let record = this.#records.get(surface.id);
      if (record === undefined) {
        const mesh = new THREE.Mesh(this.#geometry, this.#material);
        mesh.name = `spatial-primary-depth:${surface.id}`;
        mesh.userData.primaryId = surface.id;
        mesh.matrixAutoUpdate = false;
        record = { mesh };
        this.#records.set(surface.id, record);
        this.#group.add(mesh);
      }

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

  dispose(): void {
    this.#records.clear();
    this.#geometry.dispose();
    this.#material.dispose();
    this.#group.removeFromParent();
  }
}
