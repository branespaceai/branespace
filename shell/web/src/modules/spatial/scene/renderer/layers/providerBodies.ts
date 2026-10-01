import * as THREE from "three";
import type { SpatialClusterLayoutPlan } from "../../geometry/spatialClusterLayout";
import { compareOpaqueSpatialIds } from "../../geometry/spatialIdentityOrder";
import {
  DARK_SPATIAL_PALETTE,
  type ResolvedSpatialPalette,
} from "../../geometry/spatialPalette";
import {
  LABEL_TEXTURE_ASPECT,
  createLabelTexture,
  type SpatialLabelPlate,
} from "../../semantics/labelTexture";
import type { SpatialRendererMode, SpatialRendererProviderBody } from "../host/contracts";
import {
  HOT_LIGHT,
  createBillboard,
  createRadialFalloffTexture,
  glowMaterial,
  additiveLineMaterial,
} from "./sceneGeometry";

/** Bound providers are data-bearing scene objects, never atmosphere. */
export const SPATIAL_PROVIDER_NAME_PREFIX = "spatial-provider:";

/**
 * Distance from the user's space, derived only from Core's data-egress
 * class: what never leaves the host rides the orrery ring, what stays on the
 * user's own hardware or network takes the middle orbit, and everything that
 * reaches an external service hangs overhead on a visible tether. A class
 * the scene does not recognize is treated as leaving the space.
 */
export type SpatialEgressTier = "local" | "owned" | "external";

export function egressTier(dataEgressClass: string): SpatialEgressTier {
  switch (dataEgressClass) {
    case "none":
    case "local_process":
      return "local";
    case "local_network":
    case "user_owned_remote":
      return "owned";
    default:
      return "external";
  }
}

export function providerBodyKey(
  body: Pick<SpatialRendererProviderBody, "role" | "providerId" | "modelId">,
): string {
  return `${body.role}\u0000${body.providerId}\u0000${body.modelId}`;
}

export function providerModelKey(providerId: string, modelId: string): string {
  return `${providerId}\u0000${modelId}`;
}

const PROVIDER_LABELS: Readonly<Record<string, string>> = {
  anthropic: "Anthropic",
  gemini: "Gemini",
  mcp: "MCP",
  ollama: "Ollama",
  openai: "OpenAI",
};

export function providerLabel(providerPluginId: string): string {
  const segment = providerPluginId.split(".").filter(Boolean).at(-1) ?? providerPluginId;
  const known = PROVIDER_LABELS[segment.toLowerCase()];
  if (known !== undefined) return known;
  return segment.length === 0
    ? "Provider"
    : segment.charAt(0).toUpperCase() + segment.slice(1);
}

const ROLE_LABELS: Readonly<Record<SpatialRendererProviderBody["role"], string>> = {
  leaf_model: "Model",
  memory_embedding: "Embedding",
  image_generation: "Image",
  web_search: "Web search",
};

function humanize(value: string): string {
  return value.replace(/[_-]+/g, " ").trim();
}

export function providerPlate(body: SpatialRendererProviderBody): SpatialLabelPlate {
  const authority = body.grantState === "active" ? "" : ` · authority ${body.grantState}`;
  return {
    eyebrow: `${ROLE_LABELS[body.role]} · ${humanize(body.dataEgressClass)}${authority}`,
    title: providerLabel(body.providerPluginId),
    detail: body.providerClass === null
      ? body.modelId
      : `${body.modelId} · ${humanize(body.providerClass)}`,
  };
}

const ORBIT_TILT = THREE.MathUtils.degToRad(72);
const TIER_RING_RADIUS: Readonly<Record<"local" | "owned", number>> = {
  local: 1.46,
  owned: 2.3,
};
const SKY_HEIGHT = 1.9;
const SKY_STEP = 0.3;
const SKY_SPREAD = 1.3;
const ORB_RADIUS = 0.36;
const GLOW_SCALE = 1.7;
const ACTIVE_GLOW_SCALE = 2.4;
const LABEL_WIDTH = 2.3;
const LABEL_OFFSET_Y = -0.95;
const TETHER_END_DIM = 0.3;
const PULSE_SIZE = 0.32;
const PULSE_PERIOD_SECONDS = 1.4;
const MAX_AMBIENT_STEP_SECONDS = 0.05;

interface BodyRecord {
  readonly key: string;
  body: SpatialRendererProviderBody;
  readonly group: THREE.Group;
  readonly orb: THREE.LineSegments;
  readonly glow: THREE.Mesh;
  readonly label: THREE.Mesh;
  readonly labelMaterial: THREE.MeshBasicMaterial;
  labelTexture: THREE.CanvasTexture | undefined;
  plateKey: string;
  readonly tether: THREE.Line;
  readonly tetherPositions: THREE.Float32BufferAttribute;
  readonly tetherColors: THREE.Float32BufferAttribute;
  readonly pulse: THREE.Mesh;
  tier: SpatialEgressTier;
  active: boolean;
}

/**
 * Renders every bound provider as a small hologram body placed by its
 * data-egress class, with a label plate carrying Core's own facts and, for
 * external providers, a tether to the source globe. A tether pulses only
 * while a live turn is actually bound to that provider.
 */
export function createSpatialProviderBodies(scene: THREE.Scene) {
  const glowTexture = createRadialFalloffTexture(64, 2.4);
  const glowGeometry = new THREE.PlaneGeometry(1, 1);
  const labelGeometry = new THREE.PlaneGeometry(
    LABEL_WIDTH,
    LABEL_WIDTH / LABEL_TEXTURE_ASPECT,
  );
  const orbScaffold = new THREE.IcosahedronGeometry(ORB_RADIUS, 1);
  const orbGeometry = new THREE.WireframeGeometry(orbScaffold);
  orbScaffold.dispose();
  const orbMaterial = additiveLineMaterial(0.6);
  const orbMutedMaterial = additiveLineMaterial(0.3);
  const glowMat = glowMaterial(glowTexture, 0.45, true);
  const activeGlowMat = glowMaterial(glowTexture, 0.85, true);
  const tetherMaterial = new THREE.LineBasicMaterial({
    color: 0xffffff,
    vertexColors: true,
    transparent: true,
    opacity: 0.55,
    depthTest: true,
    depthWrite: false,
    blending: THREE.AdditiveBlending,
  });
  const pulseMaterial = glowMaterial(glowTexture, 0.9, false);
  const root = new THREE.Group();
  root.name = "spatial-provider-bodies";
  scene.add(root);
  const records = new Map<string, BodyRecord>();
  const cameraQuaternion = new THREE.Quaternion();
  const center = new THREE.Vector3(0, 0, -9.5);
  const scratch = new THREE.Vector3();
  let radius = 3.2;
  let palette = DARK_SPATIAL_PALETTE;
  let mode: SpatialRendererMode = "reader";
  let activeKeys: ReadonlySet<string> = new Set();
  let clockSeconds = 0;

  function sync(bodies: readonly SpatialRendererProviderBody[]): void {
    const desired = new Map<string, SpatialRendererProviderBody>();
    for (const body of bodies) {
      const key = providerBodyKey(body);
      if (!desired.has(key)) desired.set(key, body);
    }
    for (const [key, record] of records) {
      if (desired.has(key)) continue;
      disposeRecord(record);
      records.delete(key);
    }
    for (const [key, body] of desired) {
      let record = records.get(key);
      if (record === undefined) {
        record = createRecord(key, body);
        records.set(key, record);
      }
      record.body = body;
      record.tier = egressTier(body.dataEgressClass);
      refreshPlate(record);
      applyActivity(record);
    }
    layout();
  }

  function createRecord(key: string, body: SpatialRendererProviderBody): BodyRecord {
    const group = new THREE.Group();
    group.name = `${SPATIAL_PROVIDER_NAME_PREFIX}${body.role}:${body.providerId}`;
    const orb = new THREE.LineSegments(orbGeometry, orbMaterial);
    orb.name = `${SPATIAL_PROVIDER_NAME_PREFIX}orb:${body.providerId}`;
    orb.renderOrder = 20;
    orb.frustumCulled = false;
    const glow = createBillboard(
      `${SPATIAL_PROVIDER_NAME_PREFIX}glow:${body.providerId}`,
      glowGeometry,
      glowMat,
      GLOW_SCALE,
      19,
    );
    glow.visible = true;
    const labelMaterial = new THREE.MeshBasicMaterial({
      color: 0xffffff,
      alphaTest: 0.04,
      depthTest: true,
      depthWrite: false,
      side: THREE.DoubleSide,
      transparent: true,
    });
    const label = new THREE.Mesh(labelGeometry, labelMaterial);
    label.name = `${SPATIAL_PROVIDER_NAME_PREFIX}label:${body.providerId}`;
    label.renderOrder = 21;
    label.frustumCulled = false;
    label.position.set(0, LABEL_OFFSET_Y, 0);
    group.add(orb, glow, label);
    const tetherGeometry = new THREE.BufferGeometry();
    const tetherPositions = new THREE.Float32BufferAttribute([0, 0, 0, 0, 0, 0], 3);
    const tetherColors = new THREE.Float32BufferAttribute([1, 1, 1, 1, 1, 1], 3);
    tetherGeometry.setAttribute("position", tetherPositions);
    tetherGeometry.setAttribute("color", tetherColors);
    const tether = new THREE.Line(tetherGeometry, tetherMaterial);
    tether.name = `${SPATIAL_PROVIDER_NAME_PREFIX}tether:${body.providerId}`;
    tether.renderOrder = 18;
    tether.frustumCulled = false;
    tether.visible = false;
    const pulse = createBillboard(
      `${SPATIAL_PROVIDER_NAME_PREFIX}pulse:${body.providerId}`,
      glowGeometry,
      pulseMaterial,
      PULSE_SIZE,
      62,
    );
    root.add(group, tether, pulse);
    return {
      key,
      body,
      group,
      orb,
      glow,
      label,
      labelMaterial,
      labelTexture: undefined,
      plateKey: "",
      tether,
      tetherPositions,
      tetherColors,
      pulse,
      tier: egressTier(body.dataEgressClass),
      active: false,
    };
  }

  function refreshPlate(record: BodyRecord): void {
    const plate = providerPlate(record.body);
    const accent = record.body.grantState === "active" ? palette.hologram : palette.muted;
    const plateKey = JSON.stringify([plate, palette.key, accent]);
    if (plateKey === record.plateKey) return;
    record.plateKey = plateKey;
    const texture = createLabelTexture(plate, palette, accent);
    record.labelTexture?.dispose();
    record.labelTexture = texture;
    record.labelMaterial.map = texture ?? null;
    record.labelMaterial.color.set(texture === undefined ? accent : "#ffffff");
    record.labelMaterial.opacity = texture === undefined ? 0.25 : 1;
    record.labelMaterial.needsUpdate = true;
    record.orb.material = record.body.grantState === "active" ? orbMaterial : orbMutedMaterial;
  }

  function applyActivity(record: BodyRecord): void {
    record.active = activeKeys.has(
      providerModelKey(record.body.providerId, record.body.modelId),
    );
    record.glow.material = record.active ? activeGlowMat : glowMat;
    record.glow.scale.setScalar(record.active ? ACTIVE_GLOW_SCALE : GLOW_SCALE);
    record.pulse.visible = record.active && record.tether.visible;
  }

  function layout(): void {
    const visible = mode !== "reader";
    const byTier: Record<SpatialEgressTier, BodyRecord[]> = {
      local: [],
      owned: [],
      external: [],
    };
    for (const record of records.values()) byTier[record.tier].push(record);
    for (const tier of Object.keys(byTier) as SpatialEgressTier[]) {
      const members = byTier[tier].sort((left, right) =>
        compareOpaqueSpatialIds(left.key, right.key)
      );
      members.forEach((record, index) => {
        placeBody(record, tier, index, members.length);
        record.group.visible = visible;
        record.tether.visible = visible && tier === "external";
        record.pulse.visible = record.active && record.tether.visible;
      });
    }
  }

  function placeBody(
    record: BodyRecord,
    tier: SpatialEgressTier,
    index: number,
    count: number,
  ): void {
    const position = record.group.position;
    if (tier === "external") {
      position.set(
        center.x + (index - (count - 1) / 2) * SKY_SPREAD * radius,
        center.y + (SKY_HEIGHT + index * SKY_STEP) * radius,
        center.z,
      );
    } else {
      const ringRadius = TIER_RING_RADIUS[tier] * radius;
      const angle = Math.PI / 2 + (index + (tier === "owned" ? 0.5 : 0)) * (Math.PI * 2 / Math.max(1, count));
      position.set(
        center.x + Math.cos(angle) * ringRadius,
        center.y + Math.sin(angle) * Math.cos(ORBIT_TILT) * ringRadius,
        center.z + Math.sin(angle) * Math.sin(ORBIT_TILT) * ringRadius,
      );
    }
    record.tetherPositions.setXYZ(0, position.x, position.y, position.z);
    record.tetherPositions.setXYZ(1, center.x, center.y, center.z);
    record.tetherPositions.needsUpdate = true;
    record.tether.geometry.computeBoundingSphere();
  }

  function setPalette(next: ResolvedSpatialPalette): void {
    if (next.key === palette.key) return;
    palette = next;
    const hologram = new THREE.Color().setStyle(palette.hologram);
    const muted = new THREE.Color().setStyle(palette.muted);
    orbMaterial.color.copy(hologram);
    orbMutedMaterial.color.copy(muted);
    glowMat.color.copy(hologram);
    // A provider serving a live turn is a light source; an idle one is not.
    activeGlowMat.color.copy(hologram).multiplyScalar(HOT_LIGHT);
    pulseMaterial.color.copy(hologram).multiplyScalar(HOT_LIGHT);
    for (const record of records.values()) {
      record.tetherColors.setXYZ(0, hologram.r, hologram.g, hologram.b);
      record.tetherColors.setXYZ(
        1,
        hologram.r * TETHER_END_DIM,
        hologram.g * TETHER_END_DIM,
        hologram.b * TETHER_END_DIM,
      );
      record.tetherColors.needsUpdate = true;
      refreshPlate(record);
    }
  }

  function updateLayout(plan: SpatialClusterLayoutPlan, nextMode: SpatialRendererMode): void {
    mode = nextMode;
    center.copy(plan.sourceShell.center);
    radius = Math.max(1, plan.sourceShell.radius);
    layout();
  }

  /** Providers with a live turn bound to them, keyed by provider and model. */
  function setActiveProviders(keys: ReadonlySet<string>): void {
    activeKeys = new Set(keys);
    for (const record of records.values()) applyActivity(record);
  }

  function update(dt: number, camera: THREE.Camera, animate: boolean): void {
    camera.getWorldQuaternion(cameraQuaternion);
    for (const record of records.values()) {
      record.glow.quaternion.copy(cameraQuaternion);
      record.label.quaternion.copy(cameraQuaternion);
      record.pulse.quaternion.copy(cameraQuaternion);
    }
    if (animate && dt > 0) clockSeconds += Math.min(dt, MAX_AMBIENT_STEP_SECONDS);
    const phase = (clockSeconds % PULSE_PERIOD_SECONDS) / PULSE_PERIOD_SECONDS;
    for (const record of records.values()) {
      if (!record.pulse.visible) continue;
      // The request leaves the user's space: the pulse travels outward.
      record.pulse.position.lerpVectors(center, record.group.position, phase);
    }
  }

  /** Visible body positions, so the home frame can include the providers. */
  function fitPoints(): readonly THREE.Vector3[] {
    return [...records.values()]
      .filter((record) => record.group.visible)
      .map((record) => record.group.position.clone());
  }

  function positionOf(providerId: string, modelId: string, target: THREE.Vector3): boolean {
    const wanted = providerModelKey(providerId, modelId);
    for (const record of records.values()) {
      if (providerModelKey(record.body.providerId, record.body.modelId) !== wanted) continue;
      if (!record.group.visible) return false;
      target.copy(record.group.position);
      return true;
    }
    return false;
  }

  function disposeRecord(record: BodyRecord): void {
    record.group.removeFromParent();
    record.tether.removeFromParent();
    record.pulse.removeFromParent();
    record.tether.geometry.dispose();
    record.labelTexture?.dispose();
    record.labelMaterial.dispose();
  }

  function dispose(): void {
    let cleanupFailed = false;
    let cleanupError: unknown;
    for (const cleanup of [
      ...[...records.values()].map((record) => () => disposeRecord(record)),
      () => records.clear(),
      () => root.removeFromParent(),
      () => glowGeometry.dispose(),
      () => labelGeometry.dispose(),
      () => orbGeometry.dispose(),
      () => orbMaterial.dispose(),
      () => orbMutedMaterial.dispose(),
      () => glowMat.dispose(),
      () => activeGlowMat.dispose(),
      () => tetherMaterial.dispose(),
      () => pulseMaterial.dispose(),
      () => glowTexture.dispose(),
    ]) {
      try {
        cleanup();
      } catch (error) {
        if (!cleanupFailed) {
          cleanupFailed = true;
          cleanupError = error;
        }
      }
    }
    if (cleanupFailed) throw cleanupError;
  }

  void scratch;
  return {
    sync,
    setPalette,
    updateLayout,
    setActiveProviders,
    update,
    fitPoints,
    positionOf,
    dispose,
  };
}
