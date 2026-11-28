import * as THREE from "three";
import type { SpatialClusterLayoutPlan, SpatialSourcePlacement } from "../../geometry/spatialClusterLayout";
import type { SpatialConversation } from "../../conversation/spatialConversation";
import type { SemanticParticleField } from "../../semantics/semanticParticleField";
import { createBillboard, glowMaterial } from "../layers/sceneGeometry";
import type { SpatialSourceCards } from "./sourceCards";

const PULSE_PERIOD_SECONDS = 1.9;

/** One reusable source-to-group line. Its two lights follow the actual animated endpoints. */
export function createSourceRoute(
  parent: THREE.Object3D,
  glowGeometry: THREE.PlaneGeometry,
  glowTexture: THREE.Texture,
  kind: "hover" | "selected",
) {
  const selected = kind === "selected";
  const suffix = selected ? "-selected" : "";
  const geometry = new THREE.BufferGeometry();
  const positions = new THREE.Float32BufferAttribute(new Float32Array(6), 3);
  geometry.setAttribute("position", positions);
  geometry.setAttribute("color", new THREE.Float32BufferAttribute([1, 1, 1, 0.75, 0.75, 0.75], 3));
  // Use the actual state color on both light and dark backgrounds.
  const material = new THREE.LineBasicMaterial({
    color: 0xffffff, vertexColors: true, depthTest: false, depthWrite: false,
    transparent: true, opacity: selected ? 1 : 0.9,
  });
  const line = new THREE.Line(geometry, material);
  line.name = `spatial-source-connector${suffix}`;
  line.renderOrder = selected ? 61 : 60;
  line.frustumCulled = false;
  const glow = glowMaterial(glowTexture, 0.9, false);
  glow.blending = THREE.NormalBlending;
  const light = (name: string, size: number) => createBillboard(
    `spatial-atmosphere:connector-${name}${suffix}`, glowGeometry, glow, size, line.renderOrder + 1,
  );
  const start = light("glow-source", selected ? 0.6 : 0.44);
  const end = light("glow-cluster", selected ? 0.6 : 0.44);
  // The pinned route stays steady. Only the pointer's route carries a moving light.
  const pulse = selected ? undefined : light("pulse", 0.26);
  const billboards = pulse ? [start, end, pulse] : [start, end];
  line.visible = false;
  parent.add(line, ...billboards);

  let source: SpatialSourcePlacement | undefined;
  const member = new THREE.Vector3();
  const delta = new THREE.Vector3();

  function setSource(next: SpatialSourcePlacement | undefined) {
    source = next;
    line.visible = next !== undefined;
    for (const marker of billboards) marker.visible = line.visible;
  }

  function updateEndpoints(
    plan: SpatialClusterLayoutPlan,
    cards: SpatialSourceCards,
    conversation: Pick<SpatialConversation, "copyLivePosition">,
    particles: Pick<SemanticParticleField, "copyLivePosition">,
    clock: number,
  ) {
    if (!source) return;
    start.position.copy(source.position);
    const key = cards.internalKeyFor(source.sourceId);
    if (key !== undefined) conversation.copyLivePosition(key, start.position);
    delta.set(0, 0, 0);
    let count = 0;
    for (const key of source.memberKeys) {
      const target = plan.positions.get(key);
      if (!target) continue;
      const found = key.startsWith("primary:")
        ? conversation.copyLivePosition(key.slice("primary:".length), member)
        : key.startsWith("satellite:") && particles.copyLivePosition(key.slice("satellite:".length), member);
      if (found) {
        delta.add(member.sub(target));
        count++;
      }
    }
    end.position.copy(source.clusterCenter);
    if (count > 0) end.position.addScaledVector(delta, 1 / count);
    positions.setXYZ(0, start.position.x, start.position.y, start.position.z);
    positions.setXYZ(1, end.position.x, end.position.y, end.position.z);
    positions.needsUpdate = true;
    const phase = (clock % PULSE_PERIOD_SECONDS) / PULSE_PERIOD_SECONDS;
    pulse?.position.lerpVectors(start.position, end.position, phase);
  }

  return {
    setSource,
    updateEndpoints,
    billboards,
    setColor(color: string) {
      material.color.setStyle(color);
      glow.color.copy(material.color);
    },
    cleanup: [
      () => parent.remove(line, ...billboards),
      () => geometry.dispose(),
      () => material.dispose(),
      () => glow.dispose(),
    ],
  };
}
