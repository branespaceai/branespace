import * as THREE from "three";
import {
  ARC_SEGMENTS,
  arcControl,
  bezierPoint,
  depthFade,
  relationWeight,
} from "../renderer/layers/sceneGeometry";
import type { SemanticReactiveOverlay } from "./reactiveOverlay";
import {
  type SemanticFieldInteraction,
  type SemanticRelationInput,
  resolveSemanticRelationFocus,
  semanticRelationKey,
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
  readonly relations: readonly SemanticRelationInput[];
  readonly interaction: SemanticFieldInteraction;
  readonly hologram: string;
  readonly camera: THREE.Camera;
  readonly ends: RelationEdgeEnds;
}

/**
 * Relation wiring for the full scene: the links of the hovered brane, lit
 * from the hovered end, fading toward the other and thinning with depth,
 * with the overlay's scan pulses riding them. Wiring is a transient hover
 * highlight, drawn above card depth so a connection never looks severed.
 */
export class SemanticRelationEdges {
  readonly #geometry = new THREE.BufferGeometry();
  readonly #material = new THREE.LineBasicMaterial({
    color: 0xffffff,
    depthTest: false,
    depthWrite: false,
    opacity: 0.72,
    transparent: true,
    vertexColors: true,
    blending: THREE.AdditiveBlending,
  });
  readonly #lines = new THREE.LineSegments(this.#geometry, this.#material);
  #positions = new Float32Array(0);
  #colors = new Float32Array(0);
  readonly #control = new THREE.Vector3();
  readonly #point = new THREE.Vector3();
  readonly #tail = new THREE.Vector3();
  readonly #head = new THREE.Vector3();
  readonly #cameraPosition = new THREE.Vector3();

  constructor(group: THREE.Group, private readonly overlay: SemanticReactiveOverlay) {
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
    this.overlay.allocate(edgeCount);
  }

  hide(): void {
    this.#geometry.setDrawRange(0, 0);
    this.#lines.visible = false;
    this.overlay.hidePulses();
  }

  update(frame: RelationEdgeFrame, dt: number, immediate: boolean): void {
    if (frame.reader) {
      this.hide();
      return;
    }
    const relationFocus = resolveSemanticRelationFocus(frame.relations, frame.interaction);
    const hoverFocus = relationFocus.source === "hovered-primary" ||
      relationFocus.source === "hovered-satellite";
    if (frame.interaction.sourceFocusActive === true || !hoverFocus) {
      this.hide();
      return;
    }
    const fromSatellite = relationFocus.source === "hovered-satellite";
    const focusKey = `${relationFocus.source}:${fromSatellite
      ? frame.interaction.hoveredSatelliteId
      : frame.interaction.hoveredPrimaryId}`;
    const pulse = this.overlay.beginPulses(focusKey, dt, immediate);
    const color = new THREE.Color().setStyle(frame.hologram);
    frame.camera.getWorldPosition(this.#cameraPosition);
    let edgeIndex = 0;
    for (const relation of frame.relations) {
      if (!relationFocus.relationKeys.has(semanticRelationKey(relation))) continue;
      const anchor = frame.ends.anchorPosition(relation.anchorId);
      const satellite = frame.ends.satellitePosition(relation.satelliteId);
      if (anchor === undefined || satellite === undefined) continue;
      // Every link leaves as an arc, lit from the hovered end and fading
      // toward the other; a point far deeper than the hovered end thins
      // further, and the whole link carries its similarity as weight.
      arcControl(anchor, satellite, frame.camera, this.#control);
      const hoveredDepth = (fromSatellite ? satellite : anchor).distanceTo(this.#cameraPosition);
      const weight = relationWeight(relation.similarity);
      const base = edgeIndex * VERTICES_PER_EDGE;
      for (let segment = 0; segment < EDGE_ARC_SEGMENTS; segment += 1) {
        for (const side of [0, 1]) {
          const t = (segment + side) / EDGE_ARC_SEGMENTS;
          bezierPoint(anchor, this.#control, satellite, t, this.#point);
          const vertex = base + segment * 2 + side;
          this.#positions.set([this.#point.x, this.#point.y, this.#point.z], vertex * 3);
          const endDim = fromSatellite
            ? THREE.MathUtils.lerp(EDGE_END_DIM, 1, t)
            : THREE.MathUtils.lerp(1, EDGE_END_DIM, t);
          const light = weight * endDim *
            depthFade(this.#point.distanceTo(this.#cameraPosition), hoveredDepth);
          this.#colors.set([color.r * light, color.g * light, color.b * light], vertex * 3);
        }
      }
      // The pulse leaves the hovered end and follows the curve.
      const along = (phase: number): number => (fromSatellite ? 1 - phase : phase);
      bezierPoint(anchor, this.#control, satellite, along(pulse.tail), this.#tail);
      bezierPoint(anchor, this.#control, satellite, along(pulse.head), this.#head);
      this.overlay.setPulse(edgeIndex, this.#tail, this.#head, color, { tail: 0, head: 1 });
      edgeIndex += 1;
    }
    this.#geometry.getAttribute("position").needsUpdate = true;
    this.#geometry.getAttribute("color").needsUpdate = true;
    this.#geometry.setDrawRange(0, edgeIndex * VERTICES_PER_EDGE);
    this.#lines.visible = edgeIndex > 0;
    this.overlay.commitPulses(edgeIndex, immediate);
  }

  dispose(): void {
    this.#geometry.dispose();
    this.#material.dispose();
  }
}
