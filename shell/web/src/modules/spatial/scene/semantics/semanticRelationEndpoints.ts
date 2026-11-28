import * as THREE from "three";

const CORNERS = [[0, 1], [-1, 0], [0, -1], [1, 0]] as const;
const VERTICES_PER_MARK = 8;
const INDICES_PER_MARK = 24;

/** One camera-facing batch. A selection has an open center; a hover mark is solid. */
export class SemanticRelationEndpoints {
  readonly #material = new THREE.MeshBasicMaterial({
    vertexColors: true,
    transparent: true,
    depthTest: false,
    depthWrite: false,
  });
  readonly #mesh = new THREE.Mesh(new THREE.BufferGeometry(), this.#material);
  readonly #slots = { primary: new Map<string, number>(), satellite: new Map<string, number>() };
  readonly #right = new THREE.Vector3();
  readonly #up = new THREE.Vector3();
  #positions = new THREE.BufferAttribute(new Float32Array(0), 3);
  #colors = new THREE.BufferAttribute(new Float32Array(0), 3);
  #selected = new Uint8Array(0);
  #count = 0;
  #camera?: THREE.Camera;
  #pixelScale = 0;

  constructor(group: THREE.Group) {
    this.#mesh.name = "semantic-relation-endpoints";
    this.#mesh.renderOrder = 21;
    this.#mesh.frustumCulled = false;
    this.#mesh.visible = false;
    group.add(this.#mesh);
  }

  allocate(edgeCount: number): void {
    this.hide();
    const capacity = edgeCount * 2;
    if (capacity <= this.#selected.length) return;
    this.#selected = new Uint8Array(capacity);
    const components = capacity * VERTICES_PER_MARK * 3;
    this.#positions = new THREE.BufferAttribute(new Float32Array(components), 3).setUsage(THREE.DynamicDrawUsage);
    this.#colors = new THREE.BufferAttribute(new Float32Array(components), 3).setUsage(THREE.DynamicDrawUsage);
    const indices: number[] = [];
    for (let mark = 0; mark < capacity; mark++) {
      const base = mark * VERTICES_PER_MARK;
      for (let corner = 0; corner < 4; corner++) {
        const a = base + corner;
        const b = base + (corner + 1) % 4;
        indices.push(a, b, a + 4, b, b + 4, a + 4);
      }
    }
    const geometry = new THREE.BufferGeometry();
    geometry.setAttribute("position", this.#positions);
    geometry.setAttribute("color", this.#colors);
    geometry.setIndex(indices);
    geometry.setDrawRange(0, 0);
    this.#mesh.geometry.dispose();
    this.#mesh.geometry = geometry;
  }

  begin(camera: THREE.Camera, viewportHeight: number): void {
    this.#slots.primary.clear();
    this.#slots.satellite.clear();
    this.#count = 0;
    this.#camera = camera;
    camera.updateWorldMatrix(true, false);
    this.#right.setFromMatrixColumn(camera.matrixWorld, 0).normalize();
    this.#up.setFromMatrixColumn(camera.matrixWorld, 1).normalize();
    this.#pixelScale = viewportHeight > 0 ? 2 / (viewportHeight * camera.projectionMatrix.elements[5]) : 0;
  }

  mark(kind: "primary" | "satellite", id: string, world: THREE.Vector3, color: THREE.Color, selected: boolean): void {
    const camera = this.#camera;
    if (!camera || this.#pixelScale <= 0) return;
    const slots = this.#slots[kind];
    const existing = slots.get(id);
    if (existing !== undefined && (!selected || this.#selected[existing])) return;
    const view = camera.matrixWorldInverse.elements;
    const projection = camera.projectionMatrix.elements;
    const viewZ = view[2] * world.x + view[6] * world.y + view[10] * world.z + view[14];
    const clipW = projection[11] * viewZ + projection[15];
    if (clipW <= 0) return;
    const slot = existing ?? this.#count;
    if (slot >= this.#selected.length) return;
    if (existing === undefined) {
      this.#count++;
      slots.set(id, slot);
    }
    this.#selected[slot] = selected ? 1 : 0;
    const radius = (selected ? 5.5 : 3) * clipW * this.#pixelScale;
    for (let vertex = 0; vertex < VERTICES_PER_MARK; vertex++) {
      const [x, y] = CORNERS[vertex % 4]!;
      const length = vertex < 4 ? radius : selected ? radius * 0.55 : 0;
      const i = slot * VERTICES_PER_MARK + vertex;
      this.#positions.setXYZ(i,
        world.x + length * (this.#right.x * x + this.#up.x * y),
        world.y + length * (this.#right.y * x + this.#up.y * y),
        world.z + length * (this.#right.z * x + this.#up.z * y));
      this.#colors.setXYZ(i, color.r, color.g, color.b);
    }
  }

  finish(): void {
    const components = this.#count * VERTICES_PER_MARK * 3;
    if (components) {
      for (const attribute of [this.#positions, this.#colors]) {
        attribute.clearUpdateRanges();
        attribute.addUpdateRange(0, components);
        attribute.needsUpdate = true;
      }
    }
    this.#mesh.geometry.setDrawRange(0, this.#count * INDICES_PER_MARK);
    this.#mesh.visible = this.#count > 0;
  }

  hide(): void {
    this.#camera = undefined;
    this.#count = 0;
    this.#slots.primary.clear();
    this.#slots.satellite.clear();
    this.#mesh.visible = false;
    this.#mesh.geometry.setDrawRange(0, 0);
  }

  dispose(): void {
    this.hide();
    this.#mesh.removeFromParent();
    this.#mesh.geometry.dispose();
    this.#material.dispose();
  }
}
