import * as THREE from "three";

export type SpatialProjectionKind = "primary" | "satellite";
export type SpatialClusterMode = "helix" | "sphere";
export type SpatialProjectionCluster =
  | "conversation"
  | "related-message"
  | "file"
  | "agentic"
  | "other";

export interface SpatialClusterObject {
  readonly key: string;
  readonly id: string;
  readonly type?: string;
  readonly kind: SpatialProjectionKind;
  readonly role?: string;
}

export interface SpatialClusterPlacement {
  readonly cluster: SpatialProjectionCluster;
  readonly center: THREE.Vector3;
  readonly radius: number;
  readonly count: number;
}

export interface SpatialClusterLayoutPlan {
  readonly positions: ReadonlyMap<string, THREE.Vector3>;
  readonly fitPoints: readonly THREE.Vector3[];
  readonly clusters: readonly SpatialClusterPlacement[];
}

const CLUSTER_ORDER: readonly SpatialProjectionCluster[] = [
  "conversation",
  "related-message",
  "file",
  "agentic",
  "other",
];
const GOLDEN_ANGLE = Math.PI * (3 - Math.sqrt(5));
const LAYOUT_CENTER_Z = -9.5;
const FIT_PADDING = 1.25;

const FILE_TYPES = [
  "attachment",
  "artifact.file",
  "content.file",
  "file",
] as const;
const MESSAGE_TYPES = [
  "agent.session.message",
  "chat.message",
  "conversation.message",
  "message",
  "turn",
] as const;
const AGENTIC_TYPES = [
  "agent.artifact",
  "agent.job",
  "agent.move",
  "agent.reasoning",
  "agent.run",
  "agent.task",
  "agent.tool",
  "job",
  "move",
  "run",
  "tool",
] as const;
const RELATED_MESSAGE_TYPES = new Set([
  "related message",
  "related question",
  "related response",
]);
const MESSAGE_ROLES = new Set(["assistant", "system", "user"]);

export function classifySpatialProjectionCluster(
  object: Pick<SpatialClusterObject, "kind" | "type" | "role">,
): SpatialProjectionCluster {
  const type = normalize(object.type);
  const role = normalize(object.role);

  if (isMimeType(type) || FILE_TYPES.some((prefix) => hasTypePrefix(type, prefix))) {
    return "file";
  }
  if (AGENTIC_TYPES.some((prefix) => hasTypePrefix(type, prefix))) {
    return "agentic";
  }
  if (
    RELATED_MESSAGE_TYPES.has(type) ||
    MESSAGE_TYPES.some((prefix) => hasTypePrefix(type, prefix))
  ) {
    return object.kind === "satellite" ? "related-message" : "conversation";
  }
  if (type.length === 0 && MESSAGE_ROLES.has(role)) {
    return object.kind === "satellite" ? "related-message" : "conversation";
  }
  return "other";
}

export function buildSpatialClusterLayout(
  objects: readonly SpatialClusterObject[],
  mode: SpatialClusterMode,
): SpatialClusterLayoutPlan {
  if (objects.length === 0) {
    return { positions: new Map(), fitPoints: [], clusters: [] };
  }

  const byCluster = new Map<SpatialProjectionCluster, SpatialClusterObject[]>();
  for (const object of objects) {
    const cluster = classifySpatialProjectionCluster(object);
    const current = byCluster.get(cluster) ?? [];
    current.push(object);
    byCluster.set(cluster, current);
  }

  const activeClusters = CLUSTER_ORDER.filter((cluster) => byCluster.has(cluster));
  const centers = clusterCenters(activeClusters.length);
  const positions = new Map<string, THREE.Vector3>();
  const fitPoints: THREE.Vector3[] = [];
  const clusters: SpatialClusterPlacement[] = [];

  activeClusters.forEach((cluster, clusterIndex) => {
    const members = [...(byCluster.get(cluster) ?? [])].sort(compareObjects);
    const center = centers[clusterIndex] ?? new THREE.Vector3(0, 0, LAYOUT_CENTER_Z);
    const offsets = mode === "sphere"
      ? sphereOffsets(members.length, clusterIndex)
      : helixOffsets(members.length, clusterIndex);
    let occupiedRadius = 0;

    members.forEach((member, memberIndex) => {
      const offset = offsets[memberIndex] ?? new THREE.Vector3();
      const position = center.clone().add(offset);
      positions.set(member.key, position);
      fitPoints.push(position.clone());
      occupiedRadius = Math.max(occupiedRadius, offset.length());
    });

    const radius = occupiedRadius + FIT_PADDING;
    fitPoints.push(
      center.clone().add(new THREE.Vector3(radius, 0, 0)),
      center.clone().add(new THREE.Vector3(-radius, 0, 0)),
      center.clone().add(new THREE.Vector3(0, radius, 0)),
      center.clone().add(new THREE.Vector3(0, -radius, 0)),
      center.clone().add(new THREE.Vector3(0, 0, radius)),
      center.clone().add(new THREE.Vector3(0, 0, -radius)),
    );
    clusters.push({ cluster, center: center.clone(), radius, count: members.length });
  });

  return { positions, fitPoints, clusters };
}

function clusterCenters(count: number): THREE.Vector3[] {
  if (count <= 0) return [];
  if (count === 1) return [new THREE.Vector3(0, 0, LAYOUT_CENTER_Z)];
  if (count === 2) {
    return [
      new THREE.Vector3(-4.4, 0.45, LAYOUT_CENTER_Z + 0.35),
      new THREE.Vector3(4.4, -0.45, LAYOUT_CENTER_Z - 0.65),
    ];
  }
  if (count === 3) {
    return [
      new THREE.Vector3(-4.3, -2.35, LAYOUT_CENTER_Z + 0.45),
      new THREE.Vector3(4.3, -2.35, LAYOUT_CENTER_Z - 0.45),
      new THREE.Vector3(0, 3.45, LAYOUT_CENTER_Z - 1.15),
    ];
  }
  if (count === 4) {
    return [
      new THREE.Vector3(-4.35, 2.65, LAYOUT_CENTER_Z + 0.5),
      new THREE.Vector3(4.35, 2.65, LAYOUT_CENTER_Z - 0.4),
      new THREE.Vector3(-4.35, -2.65, LAYOUT_CENTER_Z - 0.85),
      new THREE.Vector3(4.35, -2.65, LAYOUT_CENTER_Z - 1.45),
    ];
  }

  return Array.from({ length: count }, (_, index) => {
    const angle = -Math.PI / 2 + (index / count) * Math.PI * 2;
    return new THREE.Vector3(
      Math.cos(angle) * 6.25,
      Math.sin(angle) * 4.15,
      LAYOUT_CENTER_Z - (index % 3) * 0.65,
    );
  });
}

function helixOffsets(count: number, clusterIndex: number): THREE.Vector3[] {
  if (count <= 1) return count === 0 ? [] : [new THREE.Vector3()];
  const radius = clusterRadius(count);
  const verticalStep = Math.min(0.72, 3.4 / Math.max(1, count - 1));
  const phase = clusterIndex * 0.73;
  const offsets = Array.from({ length: count }, (_, index) => {
    const angle = phase + index * GOLDEN_ANGLE;
    const radial = radius * (0.76 + (index % 3) * 0.08);
    return new THREE.Vector3(
      Math.cos(angle) * radial,
      (index - (count - 1) / 2) * verticalStep,
      Math.sin(angle) * radial * 0.82,
    );
  });
  return recenter(offsets);
}

function sphereOffsets(count: number, clusterIndex: number): THREE.Vector3[] {
  if (count <= 1) return count === 0 ? [] : [new THREE.Vector3()];
  const radius = clusterRadius(count);
  const phase = clusterIndex * 0.73;
  const offsets = Array.from({ length: count }, (_, index) => {
    const y = 1 - (2 * (index + 0.5)) / count;
    const radial = Math.sqrt(Math.max(0, 1 - y * y));
    const angle = phase + index * GOLDEN_ANGLE;
    return new THREE.Vector3(
      Math.cos(angle) * radial * radius,
      y * radius * 0.9,
      Math.sin(angle) * radial * radius * 1.08,
    );
  });
  return recenter(offsets);
}

function recenter(offsets: readonly THREE.Vector3[]): THREE.Vector3[] {
  const centroid = offsets.reduce(
    (sum, offset) => sum.add(offset),
    new THREE.Vector3(),
  ).multiplyScalar(1 / Math.max(1, offsets.length));
  return offsets.map((offset) => offset.clone().sub(centroid));
}

function clusterRadius(count: number): number {
  return Math.min(2.9, 1.15 + Math.sqrt(count) * 0.47);
}

function compareObjects(left: SpatialClusterObject, right: SpatialClusterObject): number {
  return left.key.localeCompare(right.key) || left.id.localeCompare(right.id);
}

function normalize(value: string | undefined): string {
  return value?.trim().toLowerCase() ?? "";
}

function hasTypePrefix(type: string, prefix: string): boolean {
  return type === prefix ||
    type.startsWith(`${prefix}.`) ||
    type.startsWith(`${prefix}:`) ||
    type.startsWith(`${prefix}/`);
}

function isMimeType(type: string): boolean {
  return /^[a-z0-9][a-z0-9!#$&^_.+-]*\/[a-z0-9][a-z0-9!#$&^_.+-]*$/.test(type);
}
