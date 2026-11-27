import * as THREE from "three";
import type { SpatialRendererReadout } from "../host/contracts";

export interface ReadoutSample {
  readonly camera: THREE.Camera;
  /** The orbit pivot the bearing is measured around. */
  readonly pivot: THREE.Vector3;
  readonly messages: number;
  readonly related: number;
  readonly sources: SpatialRendererReadout["sources"];
  readonly indexing: boolean;
}

/**
 * Publishes the instrument readout only when a rounded value changes.
 * Bearing is the camera's position around the orbit pivot; the counts are
 * what the frame really renders, never what the projection merely offered.
 */
export class ReadoutPublisher {
  #last: SpatialRendererReadout | undefined;
  readonly #offset = new THREE.Vector3();

  /** A missing sample means the reader is back and the instrument clears. */
  publish(
    emit: ((readout: SpatialRendererReadout | undefined) => void) | undefined,
    sample: ReadoutSample | undefined,
  ): void {
    if (emit === undefined) return;
    if (sample === undefined) {
      if (this.#last === undefined) return;
      this.#last = undefined;
      emit(undefined);
      return;
    }
    this.#offset.copy(sample.camera.position).sub(sample.pivot);
    const level = Math.hypot(this.#offset.x, this.#offset.z);
    const next: SpatialRendererReadout = {
      azimuthDegrees: Math.round(
        THREE.MathUtils.radToDeg(Math.atan2(this.#offset.x, this.#offset.z)),
      ),
      elevationDegrees: Math.round(THREE.MathUtils.radToDeg(Math.atan2(this.#offset.y, level))),
      distance: Math.round(this.#offset.length() * 10) / 10,
      messages: sample.messages,
      related: sample.related,
      sources: sample.sources,
      indexing: sample.indexing,
    };
    if (this.#last !== undefined && sameReadout(this.#last, next)) return;
    this.#last = next;
    emit(next);
  }
}

function sameReadout(a: SpatialRendererReadout, b: SpatialRendererReadout): boolean {
  return a.azimuthDegrees === b.azimuthDegrees &&
    a.elevationDegrees === b.elevationDegrees &&
    a.distance === b.distance &&
    a.messages === b.messages &&
    a.related === b.related &&
    a.sources.conversation === b.sources.conversation &&
    a.sources.module === b.sources.module &&
    a.sources.source === b.sources.source &&
    a.indexing === b.indexing;
}
