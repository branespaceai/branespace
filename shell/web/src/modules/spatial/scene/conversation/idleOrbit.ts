import type { OrbitControls } from "three/addons/controls/OrbitControls.js";

export interface IdleOrbitOptions {
  /** Rest before the scene starts turning on its own. */
  readonly delayMs: number;
  readonly speed: number;
  readonly reducedMotion: MediaQueryList | undefined;
  /** Whether the owning scene may turn at all right now (not disposed, not the reader). */
  readonly allowed: () => boolean;
  readonly onInvalidate: () => void;
}

/**
 * Turns the scene slowly once the pointer has rested. Any user activity
 * restarts the wait; a framed source suppresses it; reduced motion disables
 * it. Every start and stop asks the scene for a frame.
 */
export class IdleOrbit {
  #timer: number | undefined;
  #suppressed = false;

  constructor(
    private readonly controls: OrbitControls,
    private readonly options: IdleOrbitOptions,
  ) {
    controls.autoRotate = false;
    controls.autoRotateSpeed = options.speed;
  }

  setSuppressed(suppressed: boolean): void {
    if (this.#suppressed === suppressed) return;
    this.#suppressed = suppressed;
    this.restart();
  }

  clear(): void {
    if (this.#timer !== undefined) {
      window.clearTimeout(this.#timer);
      this.#timer = undefined;
    }
    this.controls.autoRotate = false;
  }

  restart(): void {
    const wasRotating = this.controls.autoRotate;
    this.clear();
    if (!this.#allowed()) {
      if (wasRotating) this.options.onInvalidate();
      return;
    }
    this.#timer = window.setTimeout(() => {
      this.#timer = undefined;
      if (!this.#allowed()) return;
      this.controls.autoRotate = true;
      this.options.onInvalidate();
    }, this.options.delayMs);
    if (wasRotating) this.options.onInvalidate();
  }

  #allowed(): boolean {
    return this.options.allowed() &&
      !this.#suppressed &&
      this.options.reducedMotion?.matches !== true;
  }
}
