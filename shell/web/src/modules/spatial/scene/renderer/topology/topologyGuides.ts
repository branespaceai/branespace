import * as THREE from "three";
import type { SpatialClusterLayoutPlan } from "../../geometry/spatialClusterLayout";
import type { SpatialRendererMode } from "../host/contracts";
import type { ResolvedSpatialPalette } from "../../geometry/spatialPalette";
import type {
  SpatialConversation,
} from "../../conversation/spatialConversation";
import type {
  SemanticParticleField,
} from "../../semantics/semanticParticleField";
import type { SpatialSourceCards } from "./sourceCards";
import {
  HOT_LIGHT,
  Z_AXIS,
  additiveLineMaterial as ringMaterial,
  additiveMeshMaterial as discMaterial,
  createBillboard as billboard,
  createRadialFalloffTexture,
  createUnitCircleGeometry,
  glowMaterial,
} from "../layers/sceneGeometry";

/**
 * Name prefix of decorative scene furniture: the globe shell, rings, glows
 * and link pulses. These objects are presentation only. They never depend on
 * semantic results, are never pickable, and must not be mistaken for semantic
 * objects.
 */
export const SPATIAL_ATMOSPHERE_NAME_PREFIX = "spatial-atmosphere:";

const GLOBE_SHELL_POINT_COUNT = 720;
const GLOBE_SHELL_POINT_SIZE = 0.11;
const GLOBE_RING_SCALES = [1.05, 1.15, 1.27] as const;
const GLOBE_RING_TILTS: readonly THREE.Euler[] = [
  new THREE.Euler(1.35, 0.3, 0),
  new THREE.Euler(0.25, 0.9, 0.4),
  new THREE.Euler(1, 0, -0.7),
];
const GLOBE_RING_SPIN_RADIANS_PER_SECOND = [0.05, -0.036, 0.028] as const;
const GLOBE_SPIN_RADIANS_PER_SECOND = 0.03;
const GLOBE_SPIN_AXIS = new THREE.Vector3(0.18, 1, 0.08).normalize();
const ORBIT_RING_SCALES = [1.46, 1.53] as const;
const ORBIT_RING_TILTS: readonly THREE.Euler[] = [
  new THREE.Euler(THREE.MathUtils.degToRad(72), 0, 0),
  new THREE.Euler(THREE.MathUtils.degToRad(-72), 0.35, 0),
];
const ORBIT_RING_SPIN_RADIANS_PER_SECOND = [0.012, -0.009] as const;
const CORE_GLOW_SCALE = 2.7;
const CORE_LIGHT_SCALE = 1.1;
export const CLUSTER_OUTER_RING_SCALE = 1.08;
const CONNECTOR_GLOW_SIZE = 0.44;
const CONNECTOR_PULSE_SIZE = 0.26;
const CONNECTOR_PULSE_PERIOD_SECONDS = 1.9;
const CONNECTOR_END_DIM = 0.55;
const MAX_AMBIENT_STEP_SECONDS = 0.05;
// Switching the hologram on: the shell brightens, the core swells and the
// rings trace themselves in over this long, orbit rings a beat later.
const REVEAL_SECONDS = 1.4;
const ORBIT_REVEAL_DELAY = 0.3;
const UNIT_CIRCUMFERENCE = Math.PI * 2;
const SHELL_OPACITY = 0.9;
const WIRE_OPACITY = 0.14;
const GLOW_TEXTURE_SIZE = 96;
const DOT_TEXTURE_SIZE = 32;
const GOLDEN_ANGLE = Math.PI * (3 - Math.sqrt(5));

/** Owns the guide GPU resources and their ordered, failure-isolated release. */
export function createSpatialTopologyGuides(scene: THREE.Scene) {
  const glowTexture = createRadialFalloffTexture(GLOW_TEXTURE_SIZE, 2.4);
  const dotTexture = createRadialFalloffTexture(DOT_TEXTURE_SIZE, 1.6);
  const circleGeometry = createUnitCircleGeometry(96);
  // Tracing rings dash along the circle; distances live on the shared geometry.
  new THREE.Line(circleGeometry).computeLineDistances();
  const glowGeometry = new THREE.PlaneGeometry(1, 1);
  const cameraQuaternion = new THREE.Quaternion();
  const spinQuaternion = new THREE.Quaternion();
  const shellMatrix = new THREE.Matrix4();
  const shellPosition = new THREE.Vector3();
  const shellScale = new THREE.Vector3();
  let shellRadius = 0;
  let shellKey = "";
  let shellAngle = 0;
  let clockSeconds = 0;
  let reveal = 1;
  let sphereShown = false;

  // Source-to-cluster link: a transient hover/focus affordance drawn above
  // card depth so the highlighted connection never looks cut in half.
  const sourceConnectorGeometry = new THREE.BufferGeometry();
  const sourceConnectorPositions = new THREE.Float32BufferAttribute(
    [0, 0, 0, 0, 0, 0],
    3,
  );
  const sourceConnectorColors = new THREE.Float32BufferAttribute(
    [1, 1, 1, 1, 1, 1],
    3,
  );
  sourceConnectorGeometry.setAttribute("position", sourceConnectorPositions);
  sourceConnectorGeometry.setAttribute("color", sourceConnectorColors);
  const sourceConnectorMaterial = new THREE.LineBasicMaterial({
    color: 0xffffff,
    vertexColors: true,
    depthTest: false,
    depthWrite: false,
    opacity: 0.94,
    transparent: true,
    blending: THREE.AdditiveBlending,
  });
  const sourceConnector = new THREE.Line(
    sourceConnectorGeometry,
    sourceConnectorMaterial,
  );
  sourceConnector.name = "spatial-source-connector";
  sourceConnector.renderOrder = 60;
  sourceConnector.frustumCulled = false;
  sourceConnector.visible = false;
  const connectorGlowMaterial = glowMaterial(glowTexture, 0.85, false);
  const connectorGlowSource = billboard(
    `${SPATIAL_ATMOSPHERE_NAME_PREFIX}connector-glow-source`,
    glowGeometry,
    connectorGlowMaterial,
    CONNECTOR_GLOW_SIZE,
    61,
  );
  const connectorGlowCluster = billboard(
    `${SPATIAL_ATMOSPHERE_NAME_PREFIX}connector-glow-cluster`,
    glowGeometry,
    connectorGlowMaterial,
    CONNECTOR_GLOW_SIZE,
    61,
  );
  const connectorPulse = billboard(
    `${SPATIAL_ATMOSPHERE_NAME_PREFIX}connector-pulse`,
    glowGeometry,
    connectorGlowMaterial,
    CONNECTOR_PULSE_SIZE,
    62,
  );
  scene.add(
    sourceConnector,
    connectorGlowSource,
    connectorGlowCluster,
    connectorPulse,
  );
  const sourceConnectorStart = new THREE.Vector3();
  const sourceConnectorEnd = new THREE.Vector3();
  const sourceConnectorMember = new THREE.Vector3();
  const sourceConnectorMemberDelta = new THREE.Vector3();
  const sourceConnectorClusterDelta = new THREE.Vector3();

  // Central source globe: a layered hologram rather than a single wire.
  const topologyGuideGroup = new THREE.Group();
  topologyGuideGroup.name = "spatial-topology-guides";
  const sourceGlobeGeometry = new THREE.SphereGeometry(1, 28, 18);
  const sourceGlobeSurfaceMaterial = new THREE.MeshBasicMaterial({
    color: 0xffffff,
    depthTest: true,
    depthWrite: false,
    opacity: 0.035,
    side: THREE.DoubleSide,
    transparent: true,
    blending: THREE.AdditiveBlending,
  });
  const sourceGlobeSurface = new THREE.Mesh(
    sourceGlobeGeometry,
    sourceGlobeSurfaceMaterial,
  );
  sourceGlobeSurface.name = "spatial-source-globe-surface";
  sourceGlobeSurface.renderOrder = 1;
  const sourceGlobeScaffold = new THREE.IcosahedronGeometry(1, 2);
  const sourceGlobeWireGeometry = new THREE.WireframeGeometry(
    sourceGlobeScaffold,
  );
  sourceGlobeScaffold.dispose();
  const sourceGlobeWireMaterial = new THREE.LineBasicMaterial({
    color: 0xffffff,
    depthTest: true,
    depthWrite: false,
    opacity: WIRE_OPACITY,
    transparent: true,
    blending: THREE.AdditiveBlending,
  });
  const sourceGlobeWire = new THREE.LineSegments(
    sourceGlobeWireGeometry,
    sourceGlobeWireMaterial,
  );
  sourceGlobeWire.name = "spatial-source-globe-wire";
  sourceGlobeWire.renderOrder = 2;
  // The point-cloud shell is one instanced billboard mesh: point primitives
  // have backend-specific size and texture semantics, while camera-facing
  // quads with a soft dot texture render identically on WebGL and WebGPU.
  const sourceGlobeShellDirections = createFibonacciDirections(
    GLOBE_SHELL_POINT_COUNT,
  );
  const sourceGlobeShellMaterial = glowMaterial(dotTexture, SHELL_OPACITY, true);
  const sourceGlobeShell = new THREE.InstancedMesh(
    glowGeometry,
    sourceGlobeShellMaterial,
    GLOBE_SHELL_POINT_COUNT,
  );
  sourceGlobeShell.name = `${SPATIAL_ATMOSPHERE_NAME_PREFIX}globe-shell`;
  sourceGlobeShell.renderOrder = 3;
  sourceGlobeShell.frustumCulled = false;
  sourceGlobeShell.instanceMatrix.setUsage(THREE.DynamicDrawUsage);
  const globeRingMaterial = tracingRingMaterial(0.3);
  const globeRings = GLOBE_RING_TILTS.map((tilt, index) => {
    const ring = new THREE.Line(circleGeometry, globeRingMaterial);
    ring.name = `${SPATIAL_ATMOSPHERE_NAME_PREFIX}globe-ring-${index}`;
    ring.renderOrder = 4;
    ring.frustumCulled = false;
    orientSpinningRing(ring, tilt, 0);
    return ring;
  });
  const orbitRingMaterial = tracingRingMaterial(0.2);
  const orbitRings = ORBIT_RING_TILTS.map((tilt, index) => {
    const ring = new THREE.Line(circleGeometry, orbitRingMaterial);
    ring.name = `${SPATIAL_ATMOSPHERE_NAME_PREFIX}orbit-ring-${index}`;
    ring.renderOrder = 4;
    ring.frustumCulled = false;
    orientSpinningRing(ring, tilt, 0);
    return ring;
  });
  const coreGlowMaterial = glowMaterial(glowTexture, 0.5, true);
  const coreGlow = billboard(
    `${SPATIAL_ATMOSPHERE_NAME_PREFIX}core-glow`,
    glowGeometry,
    coreGlowMaterial,
    1,
    0,
  );
  const coreLightMaterial = glowMaterial(glowTexture, 0.85, true);
  const coreLight = billboard(
    `${SPATIAL_ATMOSPHERE_NAME_PREFIX}core-light`,
    glowGeometry,
    coreLightMaterial,
    1,
    0,
  );
  const globeLayers: readonly THREE.Object3D[] = [
    sourceGlobeSurface,
    sourceGlobeWire,
    sourceGlobeShell,
    ...globeRings,
    ...orbitRings,
    coreGlow,
    coreLight,
  ];
  for (const layer of globeLayers) layer.visible = false;
  topologyGuideGroup.add(...globeLayers);

  // Per-source outer cluster: a thin ring pair around a faint translucent
  // disc so each source's branes read as one holographic pane.
  const clusterDiscGeometry = new THREE.CircleGeometry(1, 64);
  const clusterGuideMaterial = ringMaterial(0.28);
  const clusterGuideActiveMaterial = new THREE.LineBasicMaterial({
    color: 0xffffff,
    depthTest: false,
    depthWrite: false,
    opacity: 0.7,
    transparent: true,
    blending: THREE.AdditiveBlending,
  });
  const clusterOuterRingMaterial = ringMaterial(0.14);
  const clusterDiscMaterial = discMaterial(0.045);
  const clusterDiscActiveMaterial = discMaterial(0.09);
  const clusterGroupBySourceId = new Map<string, {
    readonly group: THREE.Group;
    readonly guide: THREE.Line;
    readonly disc: THREE.Mesh;
  }>();
  scene.add(topologyGuideGroup);

  const billboards: readonly THREE.Object3D[] = [
    connectorGlowSource,
    connectorGlowCluster,
    connectorPulse,
    coreGlow,
    coreLight,
  ];

  function setPalette(palette: ResolvedSpatialPalette): void {
    const hologram = new THREE.Color().setStyle(palette.hologram);
    sourceConnectorColors.setXYZ(0, hologram.r, hologram.g, hologram.b);
    sourceConnectorColors.setXYZ(
      1,
      hologram.r * CONNECTOR_END_DIM,
      hologram.g * CONNECTOR_END_DIM,
      hologram.b * CONNECTOR_END_DIM,
    );
    sourceConnectorColors.needsUpdate = true;
    for (const material of [
      connectorGlowMaterial,
      sourceGlobeSurfaceMaterial,
      sourceGlobeWireMaterial,
      sourceGlobeShellMaterial,
      globeRingMaterial,
      orbitRingMaterial,
      coreGlowMaterial,
      clusterGuideMaterial,
      clusterGuideActiveMaterial,
      clusterOuterRingMaterial,
      clusterDiscMaterial,
      clusterDiscActiveMaterial,
    ]) {
      material.color.copy(hologram);
    }
    // The globe's core is the one piece of furniture bright enough to bloom.
    coreLightMaterial.color.copy(hologram).multiplyScalar(HOT_LIGHT);
  }

  function updateLayout(
    topologyPlan: SpatialClusterLayoutPlan,
    mode: SpatialRendererMode,
    hoveredSourceId: string | undefined,
    focusedSourceId: string | undefined,
  ): void {
    const showSphere = mode === "sphere" && topologyPlan.sourceShell.radius > 0;
    const radius = Math.max(0.001, topologyPlan.sourceShell.radius);
    if (showSphere && !sphereShown) {
      reveal = 0;
      applyReveal();
    }
    sphereShown = showSphere;
    for (const layer of globeLayers) {
      layer.visible = showSphere;
      layer.position.copy(topologyPlan.sourceShell.center);
    }
    for (const layer of [sourceGlobeSurface, sourceGlobeWire]) {
      layer.scale.setScalar(radius);
    }
    shellRadius = radius;
    globeRings.forEach((ring, index) => {
      ring.scale.setScalar(radius * GLOBE_RING_SCALES[index]!);
    });
    orbitRings.forEach((ring, index) => {
      ring.scale.setScalar(radius * ORBIT_RING_SCALES[index]!);
    });
    coreGlow.scale.setScalar(radius * CORE_GLOW_SCALE);
    coreLight.scale.setScalar(radius * CORE_LIGHT_SCALE);
    if (reveal < 1) applyReveal();

    const retainedSourceIds = new Set(
      topologyPlan.sources.map(({ sourceId }) => sourceId),
    );
    for (const [sourceId, cluster] of clusterGroupBySourceId) {
      if (retainedSourceIds.has(sourceId)) continue;
      cluster.group.removeFromParent();
      clusterGroupBySourceId.delete(sourceId);
    }
    const activeSourceId = hoveredSourceId ?? focusedSourceId;
    for (const source of topologyPlan.sources) {
      let cluster = clusterGroupBySourceId.get(source.sourceId);
      if (cluster === undefined) {
        const group = new THREE.Group();
        group.name = `spatial-cluster:${source.sourceId}`;
        const guide = new THREE.Line(circleGeometry, clusterGuideMaterial);
        guide.name = `spatial-cluster-guide:${source.sourceId}`;
        guide.renderOrder = 18;
        guide.frustumCulled = false;
        const disc = new THREE.Mesh(clusterDiscGeometry, clusterDiscMaterial);
        disc.name = `${SPATIAL_ATMOSPHERE_NAME_PREFIX}cluster-disc:${source.sourceId}`;
        disc.renderOrder = 17;
        disc.frustumCulled = false;
        const outerRing = new THREE.Line(circleGeometry, clusterOuterRingMaterial);
        outerRing.name = `${SPATIAL_ATMOSPHERE_NAME_PREFIX}cluster-ring:${source.sourceId}`;
        outerRing.renderOrder = 18;
        outerRing.frustumCulled = false;
        outerRing.scale.setScalar(CLUSTER_OUTER_RING_SCALE);
        group.add(disc, guide, outerRing);
        cluster = { group, guide, disc };
        clusterGroupBySourceId.set(source.sourceId, cluster);
        topologyGuideGroup.add(group);
      }
      cluster.group.visible = mode !== "reader";
      cluster.group.position.copy(source.clusterCenter);
      cluster.group.quaternion.setFromUnitVectors(Z_AXIS, source.normal);
      cluster.group.scale.setScalar(clusterFrameScale(source));
      const active = source.sourceId === activeSourceId;
      cluster.guide.material = active
        ? clusterGuideActiveMaterial
        : clusterGuideMaterial;
      cluster.disc.material = active
        ? clusterDiscActiveMaterial
        : clusterDiscMaterial;
    }
  }

  function updateConnector(
    topologyPlan: SpatialClusterLayoutPlan,
    mode: SpatialRendererMode,
    hoveredSourceId: string | undefined,
    focusedSourceId: string | undefined,
    sourceCards: SpatialSourceCards,
    conversation: Pick<SpatialConversation, "copyLivePosition">,
    particles: Pick<SemanticParticleField, "copyLivePosition">,
  ): void {
    // Selection persists camera focus, not visual wiring. Pointer hover and
    // keyboard focus are the only transient connector affordances.
    const activeSourceId = hoveredSourceId ?? focusedSourceId;
    const source = topologyPlan.sources.find(
      (candidate) => candidate.sourceId === activeSourceId,
    );
    if (mode === "reader" || source === undefined) {
      sourceConnector.visible = false;
      connectorGlowSource.visible = false;
      connectorGlowCluster.visible = false;
      connectorPulse.visible = false;
      return;
    }
    sourceConnectorStart.copy(source.position);
    const sourceInternalKey = sourceCards.internalKeyFor(source.sourceId);
    if (sourceInternalKey !== undefined) {
      conversation.copyLivePosition(sourceInternalKey, sourceConnectorStart);
    }
    sourceConnectorClusterDelta.set(0, 0, 0);
    let liveMemberCount = 0;
    for (const memberKey of source.memberKeys) {
      const target = topologyPlan.positions.get(memberKey);
      if (target === undefined) continue;
      const copied = memberKey.startsWith("primary:")
        ? conversation.copyLivePosition(
          memberKey.slice("primary:".length),
          sourceConnectorMember,
        )
        : memberKey.startsWith("satellite:") && particles.copyLivePosition(
          memberKey.slice("satellite:".length),
          sourceConnectorMember,
        );
      if (!copied) continue;
      sourceConnectorMemberDelta.copy(sourceConnectorMember).sub(target);
      sourceConnectorClusterDelta.add(sourceConnectorMemberDelta);
      liveMemberCount += 1;
    }
    sourceConnectorEnd.copy(source.clusterCenter);
    if (liveMemberCount > 0) {
      sourceConnectorEnd.addScaledVector(
        sourceConnectorClusterDelta,
        1 / liveMemberCount,
      );
    }
    sourceConnectorPositions.setXYZ(
      0,
      sourceConnectorStart.x,
      sourceConnectorStart.y,
      sourceConnectorStart.z,
    );
    sourceConnectorPositions.setXYZ(
      1,
      sourceConnectorEnd.x,
      sourceConnectorEnd.y,
      sourceConnectorEnd.z,
    );
    sourceConnectorPositions.needsUpdate = true;
    sourceConnectorMaterial.opacity = hoveredSourceId === source.sourceId
      ? 1
      : 0.9;
    sourceConnector.visible = true;
    connectorGlowSource.position.copy(sourceConnectorStart);
    connectorGlowCluster.position.copy(sourceConnectorEnd);
    connectorGlowSource.visible = true;
    connectorGlowCluster.visible = true;
    positionConnectorPulse();
    connectorPulse.visible = true;
  }

  /**
   * Faces every glow toward the camera and, only when asked, advances the
   * ambient motion of the rings and link pulse. Ambient motion never keeps
   * the frame loop alive by itself: it rides on frames another motion
   * already requested, which keeps a still scene still.
   */
  function update(dt: number, camera: THREE.Camera, animate: boolean): void {
    camera.getWorldQuaternion(cameraQuaternion);
    for (const object of billboards) object.quaternion.copy(cameraQuaternion);
    if (!animate || !(dt > 0)) {
      if (reveal < 1) {
        reveal = 1;
        applyReveal();
      }
      refreshShellInstances();
      return;
    }
    if (reveal < 1) {
      reveal = Math.min(1, reveal + Math.min(dt, MAX_AMBIENT_STEP_SECONDS) / REVEAL_SECONDS);
      applyReveal();
    }
    clockSeconds += Math.min(dt, MAX_AMBIENT_STEP_SECONDS);
    // The globe itself turns slowly: its wire and point shell share one axis.
    shellAngle = clockSeconds * GLOBE_SPIN_RADIANS_PER_SECOND;
    sourceGlobeWire.quaternion.setFromAxisAngle(GLOBE_SPIN_AXIS, shellAngle);
    refreshShellInstances();
    globeRings.forEach((ring, index) => {
      orientSpinningRing(
        ring,
        GLOBE_RING_TILTS[index]!,
        clockSeconds * GLOBE_RING_SPIN_RADIANS_PER_SECOND[index]!,
      );
    });
    orbitRings.forEach((ring, index) => {
      orientSpinningRing(
        ring,
        ORBIT_RING_TILTS[index]!,
        clockSeconds * ORBIT_RING_SPIN_RADIANS_PER_SECOND[index]!,
      );
    });
    if (sourceConnector.visible) positionConnectorPulse();
  }

  /** The switch-on: brightness, core and traced rings follow one eased clock. */
  function applyReveal(): void {
    const eased = 1 - (1 - reveal) * (1 - reveal);
    sourceGlobeShellMaterial.opacity = SHELL_OPACITY * eased;
    sourceGlobeWireMaterial.opacity = WIRE_OPACITY * eased;
    coreLight.scale.setScalar(shellRadius * CORE_LIGHT_SCALE * (0.3 + 0.7 * eased));
    traceRing(globeRingMaterial, eased);
    const orbit = Math.max(0, (reveal - ORBIT_REVEAL_DELAY) / (1 - ORBIT_REVEAL_DELAY));
    traceRing(orbitRingMaterial, 1 - (1 - orbit) * (1 - orbit));
  }

  /** Faces every shell dot toward the camera; skipped while nothing changed. */
  function refreshShellInstances(): void {
    const key = [
      cameraQuaternion.x.toFixed(4),
      cameraQuaternion.y.toFixed(4),
      cameraQuaternion.z.toFixed(4),
      cameraQuaternion.w.toFixed(4),
      shellRadius.toFixed(4),
      shellAngle.toFixed(4),
    ].join(",");
    if (key === shellKey) return;
    shellKey = key;
    shellScale.setScalar(GLOBE_SHELL_POINT_SIZE);
    for (let index = 0; index < GLOBE_SHELL_POINT_COUNT; index += 1) {
      shellPosition
        .set(
          sourceGlobeShellDirections[index * 3]!,
          sourceGlobeShellDirections[index * 3 + 1]!,
          sourceGlobeShellDirections[index * 3 + 2]!,
        )
        .applyAxisAngle(GLOBE_SPIN_AXIS, shellAngle)
        .multiplyScalar(shellRadius);
      shellMatrix.compose(shellPosition, cameraQuaternion, shellScale);
      sourceGlobeShell.setMatrixAt(index, shellMatrix);
    }
    sourceGlobeShell.instanceMatrix.needsUpdate = true;
  }

  function positionConnectorPulse(): void {
    const phase = (clockSeconds % CONNECTOR_PULSE_PERIOD_SECONDS) /
      CONNECTOR_PULSE_PERIOD_SECONDS;
    connectorPulse.position.lerpVectors(
      sourceConnectorStart,
      sourceConnectorEnd,
      phase,
    );
  }

  function orientSpinningRing(
    ring: THREE.Object3D,
    tilt: THREE.Euler,
    angle: number,
  ): void {
    ring.quaternion
      .setFromEuler(tilt)
      .multiply(spinQuaternion.setFromAxisAngle(Z_AXIS, angle));
  }

  function dispose(): void {
    let cleanupFailed = false;
    let cleanupError: unknown;
    for (const cleanup of [
      () => sourceConnector.removeFromParent(),
      () => connectorGlowSource.removeFromParent(),
      () => connectorGlowCluster.removeFromParent(),
      () => connectorPulse.removeFromParent(),
      () => topologyGuideGroup.removeFromParent(),
      () => sourceConnectorGeometry.dispose(),
      () => sourceConnectorMaterial.dispose(),
      () => connectorGlowMaterial.dispose(),
      () => glowGeometry.dispose(),
      () => circleGeometry.dispose(),
      () => sourceGlobeGeometry.dispose(),
      () => sourceGlobeSurfaceMaterial.dispose(),
      () => sourceGlobeWireGeometry.dispose(),
      () => sourceGlobeWireMaterial.dispose(),
      () => sourceGlobeShell.dispose(),
      () => sourceGlobeShellMaterial.dispose(),
      () => globeRingMaterial.dispose(),
      () => orbitRingMaterial.dispose(),
      () => coreGlowMaterial.dispose(),
      () => coreLightMaterial.dispose(),
      () => clusterDiscGeometry.dispose(),
      () => clusterGuideMaterial.dispose(),
      () => clusterGuideActiveMaterial.dispose(),
      () => clusterOuterRingMaterial.dispose(),
      () => clusterDiscMaterial.dispose(),
      () => clusterDiscActiveMaterial.dispose(),
      () => glowTexture.dispose(),
      () => dotTexture.dispose(),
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

  return { setPalette, updateLayout, updateConnector, update, dispose };
}

/** The uniform scale of a cluster's frame: its disc, guide, ring and marks. */
export function clusterFrameScale(source: { readonly clusterRadius: number }): number {
  return Math.max(1.25, source.clusterRadius + 0.7);
}

function createFibonacciDirections(count: number): Float32Array {
  const directions = new Float32Array(count * 3);
  for (let index = 0; index < count; index += 1) {
    const y = 1 - (2 * index + 1) / count;
    const radial = Math.sqrt(Math.max(0, 1 - y * y));
    const theta = index * GOLDEN_ANGLE;
    directions[index * 3] = Math.cos(theta) * radial;
    directions[index * 3 + 1] = y;
    directions[index * 3 + 2] = Math.sin(theta) * radial;
  }
  return directions;
}

/** A ring that can draw itself in: a dash that grows around the circle. */
function tracingRingMaterial(opacity: number): THREE.LineDashedMaterial {
  return new THREE.LineDashedMaterial({
    color: 0xffffff,
    transparent: true,
    opacity,
    depthTest: true,
    depthWrite: false,
    blending: THREE.AdditiveBlending,
    dashSize: UNIT_CIRCUMFERENCE,
    gapSize: 0,
  });
}

function traceRing(material: THREE.LineDashedMaterial, progress: number): void {
  const clamped = THREE.MathUtils.clamp(progress, 0, 1);
  material.dashSize = UNIT_CIRCUMFERENCE * clamped;
  material.gapSize = clamped >= 1 ? 0 : UNIT_CIRCUMFERENCE * (1 - clamped) + 0.001;
}
