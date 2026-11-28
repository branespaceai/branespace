import * as THREE from "three";
import {
  ARC_SEGMENTS,
  arcControl,
  bezierPoint,
  depthFade,
  relationWeight,
} from "../renderer/layers/sceneGeometry";
import type { SemanticReactiveOverlay } from "./reactiveOverlay";
import { SemanticRelationEndpoints } from "./semanticRelationEndpoints";
import {
  type SemanticFieldInteraction,
  type SemanticRelationFocus,
} from "./semanticRelations";

/** The far end of a lit link keeps this much of the hovered end's light. */
const EDGE_END_DIM = 0.7;
/** Straight pieces per relation arc; tests address vertices through it. */
export const EDGE_ARC_SEGMENTS = ARC_SEGMENTS;
const VERTICES_PER_EDGE = EDGE_ARC_SEGMENTS * 2;

/** Where the two ends of a relation are right now, or nowhere. */
export interface RelationEdgeEnds {
  anchorPosition(anchorId: string): THREE.Vector3 | undefined;
  satellitePosition(satelliteId: string): THREE.Vector3 | undefined;
}

export interface RelationEdgeFrame {
  readonly reader: boolean;
  readonly interaction: SemanticFieldInteraction;
  readonly focus: SemanticRelationFocus;
  readonly selectedColor: string;
  readonly hoverColor: string;
  readonly camera: THREE.Camera;
  readonly canvas: HTMLCanvasElement;
  readonly ends: RelationEdgeEnds;
}

/**
 * Each admitted edge occupies one arc, even when both targets claim it.
 * The selected path stays lit; the transient hover preview adds a scan pulse.
 */
export class SemanticRelationEdges {
  readonly #geometry = new THREE.BufferGeometry();
  readonly #material = new THREE.LineBasicMaterial({
    color: 0xffffff,
    depthTest: false,
    depthWrite: false,
    opacity: 0.9,
    transparent: true,
    vertexColors: true,
  });
  readonly #endpoints: SemanticRelationEndpoints;
  readonly #lines = new THREE.LineSegments(this.#geometry, this.#material);
  #positions = new Float32Array(0);
  #colors = new Float32Array(0);
  readonly #control = new THREE.Vector3();
  readonly #point = new THREE.Vector3();
  readonly #tail = new THREE.Vector3();
  readonly #head = new THREE.Vector3();
  readonly #cameraPosition = new THREE.Vector3();
  readonly #selectedColor = new THREE.Color();
  readonly #hoverColor = new THREE.Color();

  constructor(group: THREE.Group, private readonly overlay: SemanticReactiveOverlay) {
    this.#endpoints = new SemanticRelationEndpoints(group);
    this.#lines.name = "semantic-relation-edges";
    // Positions are rewritten for each hovered relation subset. Do not let a
    // cached bound from an earlier hover cull the next connection.
    this.#lines.frustumCulled = false;
    group.add(this.#lines);
  }

  /** Sizes the buffers for this many relations; the overlay's pulses follow. */
  allocate(edgeCount: number): void {
    this.#positions = new Float32Array(edgeCount * VERTICES_PER_EDGE * 3);
    this.#colors = new Float32Array(edgeCount * VERTICES_PER_EDGE * 3);
    this.#geometry.setAttribute("position", new THREE.BufferAttribute(this.#positions, 3));
    this.#geometry.setAttribute("color", new THREE.BufferAttribute(this.#colors, 3));
    this.#geometry.setDrawRange(0, 0);
    this.#endpoints.allocate(edgeCount);
    this.overlay.allocate(edgeCount);
  }

  hide(): void {
    this.#geometry.setDrawRange(0, 0);
    this.#lines.visible = false;
    this.#endpoints.hide();
    this.overlay.hidePulses();
  }

  update(frame: RelationEdgeFrame, dt: number, immediate: boolean): void {
    const { interaction, focus } = frame;
    if (frame.reader || interaction.sourceFocusActive || !focus.active ||
      (interaction.selectedSatelliteId === undefined && interaction.hoveredSatelliteId === undefined &&
        interaction.hoveredPrimaryId === undefined)) {
      this.hide();
      return;
    }
    const hoverKey = interaction.hoveredSatelliteId !== undefined ? `satellite:${interaction.hoveredSatelliteId}` :
      interaction.hoveredPrimaryId !== undefined ? `primary:${interaction.hoveredPrimaryId}` : undefined;
    const pulse = hoverKey === undefined || immediate ? undefined : this.overlay.beginPulses(hoverKey, dt, immediate);
    this.#selectedColor.setStyle(frame.selectedColor);
    this.#hoverColor.setStyle(frame.hoverColor);
    frame.camera.getWorldPosition(this.#cameraPosition);
    this.#endpoints.begin(frame.camera, frame.canvas.clientHeight || frame.canvas.height);
    let edgeIndex = 0;
    let pulseCount = 0;
    for (const { relation, source } of focus.edges.values()) {
      if (source === "selected-primary") continue;
      const anchor = frame.ends.anchorPosition(relation.anchorId);
      const satellite = frame.ends.satellitePosition(relation.satelliteId);
      if (anchor === undefined || satellite === undefined) continue;
      const selected = source === "selected-satellite";
      const fromSatellite = source !== "hovered-primary";
      const color = selected ? this.#selectedColor : this.#hoverColor;
      this.#endpoints.mark("primary", relation.anchorId, anchor, color, selected);
      this.#endpoints.mark("satellite", relation.satelliteId, satellite, color, selected);
      // Every link leaves as an arc, lit from the hovered end and fading
      // toward the other; a point far deeper than the hovered end thins
      // further, and the whole link carries its similarity as weight.
      arcControl(anchor, satellite, frame.camera, this.#control);
      const originDepth = (fromSatellite ? satellite : anchor).distanceTo(this.#cameraPosition);
      const weight = relationWeight(relation.similarity);
      const base = edgeIndex * VERTICES_PER_EDGE;
      for (let segment = 0; segment < EDGE_ARC_SEGMENTS; segment += 1) {
        for (let side = 0; side < 2; ++side) {
          const t = (segment + side) / EDGE_ARC_SEGMENTS;
          bezierPoint(anchor, this.#control, satellite, t, this.#point);
          const offset = (base + segment * 2 + side) * 3;
          this.#point.toArray(this.#positions, offset);
          const endDim = fromSatellite
            ? THREE.MathUtils.lerp(EDGE_END_DIM, 1, t)
            : THREE.MathUtils.lerp(1, EDGE_END_DIM, t);
          const light = weight * endDim *
            depthFade(this.#point.distanceTo(this.#cameraPosition), originDepth);
          this.#colors[offset] = color.r * light;
          this.#colors[offset + 1] = color.g * light;
          this.#colors[offset + 2] = color.b * light;
        }
      }
      // The pulse leaves the hovered end and follows the curve.
      if (pulse && !selected) {
        bezierPoint(anchor, this.#control, satellite, fromSatellite ? 1 - pulse.tail : pulse.tail, this.#tail);
        bezierPoint(anchor, this.#control, satellite, fromSatellite ? 1 - pulse.head : pulse.head, this.#head);
        this.overlay.setPulse(pulseCount++, this.#tail, this.#head, color, { tail: 0, head: 1 });
      }
      edgeIndex += 1;
    }
    this.#geometry.getAttribute("position").needsUpdate = true;
    this.#geometry.getAttribute("color").needsUpdate = true;
    this.#geometry.setDrawRange(0, edgeIndex * VERTICES_PER_EDGE);
    this.#lines.visible = edgeIndex > 0;
    this.#endpoints.finish();
    if (pulseCount) this.overlay.commitPulses(pulseCount, immediate);
    else this.overlay.hidePulses();
  }

  dispose(): void {
    this.#lines.removeFromParent();
    this.#endpoints.dispose();
    this.#geometry.dispose();
    this.#material.dispose();
  }
}
