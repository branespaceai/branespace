import * as THREE from "three";
import type {
  SpatialClusterLayoutPlan,
  SpatialSourcePlacement,
} from "../../geometry/spatialClusterLayout";
import type { ResolvedSpatialPalette } from "../../geometry/spatialPalette";
import type { SpatialRendererMode } from "../host/contracts";
import { additiveLineMaterial } from "../layers/sceneGeometry";
import { CLUSTER_OUTER_RING_SCALE, clusterFrameScale } from "./topologyGuides";

export const SPATIAL_ORBIT_TICKS_NAME_PREFIX = "spatial-orbit-ticks:";
/** The azimuth scale sits outside the orbit rings, in shell radii. */
const AZIMUTH_SCALE_RADIUS = 1.62;
const AZIMUTH_TICK_STEP_DEGREES = 10;
const AZIMUTH_MAJOR_EVERY = 3;
const AZIMUTH_MINOR_LENGTH = 0.035;
const AZIMUTH_MAJOR_LENGTH = 0.08;
/** A member's tick straddles its cluster's outer ring, in the cluster frame. */
const MEMBER_TICK_INNER = CLUSTER_OUTER_RING_SCALE - 0.04;
const MEMBER_TICK_OUTER = CLUSTER_OUTER_RING_SCALE + 0.06;
const TICK_OPACITY = 0.55;
const Z_AXIS = new THREE.Vector3(0, 0, 1);

/**
 * Thirty-six ticks around the horizontal plane through the shell's centre,
 * a longer one every thirty degrees, with zero toward +Z: the bearing the
 * readout's azimuth measures, so the compass and the scene agree.
 */
export function azimuthScaleVertices(): number[] {
  const vertices: number[] = [];
  for (let index = 0; index < 360 / AZIMUTH_TICK_STEP_DEGREES; index += 1) {
    const angle = THREE.MathUtils.degToRad(index * AZIMUTH_TICK_STEP_DEGREES);
    const length = index % AZIMUTH_MAJOR_EVERY === 0 ? AZIMUTH_MAJOR_LENGTH : AZIMUTH_MINOR_LENGTH;
    const x = Math.sin(angle);
    const z = Math.cos(angle);
    vertices.push(
      x * AZIMUTH_SCALE_RADIUS, 0, z * AZIMUTH_SCALE_RADIUS,
      x * (AZIMUTH_SCALE_RADIUS + length), 0, z * (AZIMUTH_SCALE_RADIUS + length),
    );
  }
  return vertices;
}

/** One tick per member brane at its bearing on the cluster's outer ring. */
export function memberTickVertices(
  source: SpatialSourcePlacement,
  positions: ReadonlyMap<string, THREE.Vector3>,
): number[] {
  const inverse = new THREE.Quaternion().setFromUnitVectors(Z_AXIS, source.normal).invert();
  const local = new THREE.Vector3();
  const vertices: number[] = [];
  for (const key of source.memberKeys) {
    const position = positions.get(key);
    if (position === undefined) continue;
    local.copy(position).sub(source.clusterCenter).applyQuaternion(inverse);
    if (Math.hypot(local.x, local.y) < 1e-6) continue;
    const angle = Math.atan2(local.y, local.x);
    const cos = Math.cos(angle);
    const sin = Math.sin(angle);
    vertices.push(
      cos * MEMBER_TICK_INNER, sin * MEMBER_TICK_INNER, 0,
      cos * MEMBER_TICK_OUTER, sin * MEMBER_TICK_OUTER, 0,
    );
  }
  return vertices;
}

/**
 * Index marks the orrery way: every cluster ring carries a tick at each of
 * its branes' bearings, and the shell wears a degree scale the readout's
 * azimuth reads against. Both are drawn from positions the layout already
 * holds and nothing else; the marks stay still while the rings turn.
 */
export function createSpatialOrbitTicks(scene: THREE.Scene) {
  const root = new THREE.Group();
  root.name = "spatial-orbit-ticks";
  root.visible = false;
  const material = additiveLineMaterial(TICK_OPACITY);
  const azimuthGeometry = new THREE.BufferGeometry();
  azimuthGeometry.setAttribute("position", new THREE.Float32BufferAttribute(azimuthScaleVertices(), 3));
  const azimuth = new THREE.LineSegments(azimuthGeometry, material);
  azimuth.name = `${SPATIAL_ORBIT_TICKS_NAME_PREFIX}azimuth`;
  azimuth.renderOrder = 4;
  azimuth.frustumCulled = false;
  root.add(azimuth);
  const clusters = new Map<string, THREE.LineSegments>();
  scene.add(root);

  function updateLayout(plan: SpatialClusterLayoutPlan, mode: SpatialRendererMode): void {
    setMode(mode);
    azimuth.position.copy(plan.sourceShell.center);
    azimuth.scale.setScalar(Math.max(plan.sourceShell.radius, 1e-3));
    const retained = new Set(plan.sources.map((source) => source.sourceId));
    for (const [sourceId, lines] of clusters) {
      if (retained.has(sourceId)) continue;
      lines.removeFromParent();
      lines.geometry.dispose();
      clusters.delete(sourceId);
    }
    for (const source of plan.sources) {
      const vertices = memberTickVertices(source, plan.positions);
      const geometry = new THREE.BufferGeometry();
      geometry.setAttribute("position", new THREE.Float32BufferAttribute(vertices, 3));
      let lines = clusters.get(source.sourceId);
      if (lines === undefined) {
        lines = new THREE.LineSegments(geometry, material);
        lines.name = `${SPATIAL_ORBIT_TICKS_NAME_PREFIX}${source.sourceId}`;
        lines.renderOrder = 18;
        lines.frustumCulled = false;
        root.add(lines);
        clusters.set(source.sourceId, lines);
      } else {
        lines.geometry.dispose();
        lines.geometry = geometry;
      }
      lines.visible = vertices.length > 0;
      lines.position.copy(source.clusterCenter);
      lines.quaternion.setFromUnitVectors(Z_AXIS, source.normal);
      lines.scale.setScalar(clusterFrameScale(source));
    }
  }

  function setMode(mode: SpatialRendererMode): void {
    root.visible = mode !== "reader";
  }

  function setPalette(palette: ResolvedSpatialPalette): void {
    material.color.set(palette.hologram);
  }

  function dispose(): void {
    root.removeFromParent();
    azimuthGeometry.dispose();
    for (const lines of clusters.values()) lines.geometry.dispose();
    clusters.clear();
    material.dispose();
  }

  return { updateLayout, setMode, setPalette, dispose };
}
