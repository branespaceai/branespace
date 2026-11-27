import * as THREE from "three";
import { POSITION_EPSILON, stepCriticalScalar, stepCriticalVector } from "./motion";

/**
 * Critically damped springs that carry the orbit pivot, the camera position
 * and its zoom toward one goal pose. Aiming resets the momentum, so a new
 * goal never inherits the previous flight.
 */
export class CameraSpring {
  readonly target = new THREE.Vector3();
  readonly position = new THREE.Vector3();
  zoom: number;
  readonly #targetVelocity = new THREE.Vector3();
  readonly #positionVelocity = new THREE.Vector3();
  #zoomVelocity = 0;

  constructor(camera: THREE.PerspectiveCamera, pivot: THREE.Vector3) {
    this.position.copy(camera.position);
    this.target.copy(pivot);
    this.zoom = camera.zoom;
  }

  aim(target: THREE.Vector3, position: THREE.Vector3, zoom: number): void {
    this.target.copy(target);
    this.position.copy(position);
    this.zoom = zoom;
    this.#targetVelocity.set(0, 0, 0);
    this.#positionVelocity.set(0, 0, 0);
    this.#zoomVelocity = 0;
  }

  /** Manual control took over: drop the flight and hold the camera's zoom. */
  release(camera: THREE.PerspectiveCamera): void {
    this.#targetVelocity.set(0, 0, 0);
    this.#positionVelocity.set(0, 0, 0);
    this.zoom = camera.zoom;
    this.#zoomVelocity = 0;
  }

  /** Checks the destination frame even if the camera is still flying toward it. */
  contains(points: readonly THREE.Vector3[], camera: THREE.PerspectiveCamera): boolean {
    const view = camera.clone();
    view.position.copy(this.position);
    view.zoom = this.zoom;
    view.lookAt(this.target);
    view.updateProjectionMatrix();
    view.updateMatrixWorld();
    const projected = new THREE.Vector3();
    return points.every(point => {
      projected.copy(point).project(view);
      return Math.abs(projected.x) <= 0.97 && Math.abs(projected.y) <= 0.97 && Math.abs(projected.z) < 1;
    });
  }

  /** Advances pivot, position and zoom; returns true while any still moves. */
  step(
    camera: THREE.PerspectiveCamera,
    pivot: THREE.Vector3,
    frequency: number,
    dt: number,
    immediate: boolean,
  ): boolean {
    let moving = stepCriticalVector(
      pivot, this.#targetVelocity, this.target, frequency, dt, immediate,
    );
    moving = stepCriticalVector(
      camera.position, this.#positionVelocity, this.position, frequency, dt, immediate,
    ) || moving;
    const zoom = stepCriticalScalar(
      camera.zoom, this.#zoomVelocity, this.zoom, frequency, dt, immediate, POSITION_EPSILON,
    );
    this.#zoomVelocity = zoom.velocity;
    if (zoom.value !== camera.zoom) {
      camera.zoom = zoom.value;
      camera.updateProjectionMatrix();
    }
    return zoom.moving || moving;
  }
}
