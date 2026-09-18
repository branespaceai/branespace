import * as THREE from "three";
import type { SpatialClusterLayoutPlan } from "../geometry/spatialClusterLayout";
import type { SpatialRendererMode } from "./contracts";
import type { ResolvedSpatialPalette } from "../geometry/spatialPalette";
import type {
  SpatialConversation,
} from "../conversation/spatialConversation";
import type {
  SemanticParticleField,
} from "../semantics/semanticParticleField";
import type { SpatialSourceCards } from "./sourceCards";

/** Owns the guide GPU resources and their ordered, failure-isolated release. */
export function createSpatialTopologyGuides(scene: THREE.Scene) {
  const sourceConnectorGeometry = new THREE.BufferGeometry();
  const sourceConnectorPositions = new THREE.Float32BufferAttribute(
    [0, 0, 0, 0, 0, 0],
    3,
  );
  sourceConnectorGeometry.setAttribute("position", sourceConnectorPositions);
  const sourceConnectorMaterial = new THREE.LineBasicMaterial({
    color: 0xffffff,
    // This is a transient interaction affordance. Cards must not make the
    // highlighted source-to-cluster connection look cut in half.
    depthTest: false,
    depthWrite: false,
    opacity: 0.94,
    transparent: true,
  });
  const sourceConnector = new THREE.Line(
    sourceConnectorGeometry,
    sourceConnectorMaterial,
  );
  sourceConnector.name = "spatial-source-connector";
  sourceConnector.renderOrder = 60;
  sourceConnector.frustumCulled = false;
  sourceConnector.visible = false;
  scene.add(sourceConnector);
  const sourceConnectorStart = new THREE.Vector3();
  const sourceConnectorEnd = new THREE.Vector3();
  const sourceConnectorMember = new THREE.Vector3();
  const sourceConnectorMemberDelta = new THREE.Vector3();
  const sourceConnectorClusterDelta = new THREE.Vector3();
  const topologyGuideGroup = new THREE.Group();
  topologyGuideGroup.name = "spatial-topology-guides";
  const sourceGlobeGeometry = new THREE.SphereGeometry(1, 28, 18);
  const sourceGlobeSurfaceMaterial = new THREE.MeshBasicMaterial({
    color: 0xffffff,
    depthTest: true,
    depthWrite: false,
    opacity: 0.025,
    side: THREE.DoubleSide,
    transparent: true,
  });
  const sourceGlobeSurface = new THREE.Mesh(
    sourceGlobeGeometry,
    sourceGlobeSurfaceMaterial,
  );
  sourceGlobeSurface.name = "spatial-source-globe-surface";
  sourceGlobeSurface.renderOrder = 1;
  sourceGlobeSurface.visible = false;
  const sourceGlobeScaffold = new THREE.IcosahedronGeometry(1, 2);
  const sourceGlobeWireGeometry = new THREE.WireframeGeometry(
    sourceGlobeScaffold,
  );
  sourceGlobeScaffold.dispose();
  const sourceGlobeWireMaterial = new THREE.LineBasicMaterial({
    color: 0xffffff,
    depthTest: true,
    depthWrite: false,
    opacity: 0.075,
    transparent: true,
  });
  const sourceGlobeWire = new THREE.LineSegments(
    sourceGlobeWireGeometry,
    sourceGlobeWireMaterial,
  );
  sourceGlobeWire.name = "spatial-source-globe-wire";
  sourceGlobeWire.renderOrder = 2;
  sourceGlobeWire.visible = false;
  const clusterGuideGeometry = createUnitCircleGeometry(56);
  const clusterGuideMaterial = new THREE.LineBasicMaterial({
    color: 0xffffff,
    depthTest: true,
    depthWrite: false,
    opacity: 0.16,
    transparent: true,
  });
  const clusterGuideActiveMaterial = new THREE.LineBasicMaterial({
    color: 0xffffff,
    depthTest: false,
    depthWrite: false,
    opacity: 0.7,
    transparent: true,
  });
  const clusterGuideBySourceId = new Map<string, THREE.LineLoop>();
  topologyGuideGroup.add(sourceGlobeSurface, sourceGlobeWire);
  scene.add(topologyGuideGroup);

  function setPalette(palette: ResolvedSpatialPalette): void {
    sourceConnectorMaterial.color.set(palette.emphasis);
    sourceGlobeSurfaceMaterial.color.set(palette.emphasis);
    sourceGlobeWireMaterial.color.set(palette.emphasis);
    clusterGuideMaterial.color.set(palette.neutral);
    clusterGuideActiveMaterial.color.set(palette.emphasis);
  }

  function updateLayout(
    topologyPlan: SpatialClusterLayoutPlan,
    mode: SpatialRendererMode,
    hoveredSourceId: string | undefined,
    focusedSourceId: string | undefined,
  ): void {
    const showSphere = mode === "sphere" && topologyPlan.sourceShell.radius > 0;
    for (const globe of [sourceGlobeSurface, sourceGlobeWire]) {
      globe.visible = showSphere;
      globe.position.copy(topologyPlan.sourceShell.center);
      globe.scale.setScalar(Math.max(0.001, topologyPlan.sourceShell.radius));
    }
    const retainedSourceIds = new Set(
      topologyPlan.sources.map(({ sourceId }) => sourceId),
    );
    for (const [sourceId, guide] of clusterGuideBySourceId) {
      if (retainedSourceIds.has(sourceId)) continue;
      guide.removeFromParent();
      clusterGuideBySourceId.delete(sourceId);
    }
    const activeSourceId = hoveredSourceId ?? focusedSourceId;
    for (const source of topologyPlan.sources) {
      let guide = clusterGuideBySourceId.get(source.sourceId);
      if (guide === undefined) {
        guide = new THREE.LineLoop(
          clusterGuideGeometry,
          clusterGuideMaterial,
        );
        guide.name = `spatial-cluster-guide:${source.sourceId}`;
        guide.renderOrder = 18;
        guide.frustumCulled = false;
        clusterGuideBySourceId.set(source.sourceId, guide);
        topologyGuideGroup.add(guide);
      }
      guide.visible = mode !== "reader";
      guide.position.copy(source.clusterCenter);
      guide.quaternion.setFromUnitVectors(
        new THREE.Vector3(0, 0, 1),
        source.normal,
      );
      guide.scale.setScalar(Math.max(1.25, source.clusterRadius + 0.7));
      guide.material = source.sourceId === activeSourceId
        ? clusterGuideActiveMaterial
        : clusterGuideMaterial;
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
  }

  function dispose(): void {
    let cleanupFailed = false;
    let cleanupError: unknown;
    for (const cleanup of [
      () => sourceConnector.removeFromParent(),
      () => sourceConnectorGeometry.dispose(),
      () => sourceConnectorMaterial.dispose(),
      () => topologyGuideGroup.removeFromParent(),
      () => sourceGlobeGeometry.dispose(),
      () => sourceGlobeSurfaceMaterial.dispose(),
      () => sourceGlobeWireGeometry.dispose(),
      () => sourceGlobeWireMaterial.dispose(),
      () => clusterGuideGeometry.dispose(),
      () => clusterGuideMaterial.dispose(),
      () => clusterGuideActiveMaterial.dispose(),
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

  return { setPalette, updateLayout, updateConnector, dispose };
}

function createUnitCircleGeometry(segments: number): THREE.BufferGeometry {
  const count = Math.max(12, Math.floor(segments));
  return new THREE.BufferGeometry().setFromPoints(
    Array.from({ length: count }, (_, index) => {
      const angle = index / count * Math.PI * 2;
      return new THREE.Vector3(Math.cos(angle), Math.sin(angle), 0);
    }),
  );
}
