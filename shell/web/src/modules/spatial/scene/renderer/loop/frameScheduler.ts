/**
 * When the scene draws. Frames are requested on demand; in the full scene a
 * bounded heartbeat keeps ambient motion alive at a modest rate while
 * someone is there. It pauses while the document or pane is hidden, never
 * runs under reduced motion, and after a while without input the scene
 * rests: the heartbeat stops and the host pauses its own ambient sources,
 * so a scene nobody is looking at costs nothing. Pointer, wheel or key
 * activity on the scene, or the page coming back into view, wakes it.
 */
export const HEARTBEAT_FRAME_MS = 1000 / 30;
/** Input silence after which the scene rests until the next activity. */
export const REST_AFTER_MS = 90_000;
/** Pointer motion is chatty; the rest countdown is re-armed at most this often. */
const REST_REARM_MIN_MS = 1_000;
const ACTIVITY_EVENTS = ["pointerdown", "pointermove", "wheel", "keydown", "touchstart"] as const;

export interface FrameSchedulerHost {
  readonly container: HTMLElement;
  readonly canvas: HTMLCanvasElement;
  readonly reducedMotion: MediaQueryList | undefined;
  readonly signal: AbortSignal;
  isReader(): boolean;
  /** Whether the full scene is live: mounted, accelerated, not the reader. */
  ambientAllowed(): boolean;
  draw(time: number, immediate: boolean): void;
  /** Ambient motion pauses while resting; the host stops its own sources too. */
  onRest(resting: boolean): void;
}

export class FrameScheduler {
  #frame: number | undefined;
  #heartbeat: number | undefined;
  #restTimer: number | undefined;
  #armedAt = Number.NEGATIVE_INFINITY;
  #resting = false;
  #drawing = false;
  #disposed = false;

  constructor(private readonly host: FrameSchedulerHost) {
    const { container, signal } = host;
    for (const type of ACTIVITY_EVENTS) {
      container.addEventListener(type, this.#onActivity, { capture: true, passive: true, signal });
    }
    document.addEventListener(
      "visibilitychange",
      () => {
        if (document.visibilityState !== "visible") {
          this.cancelHeartbeat();
          return;
        }
        this.noteActivity();
        this.scheduleHeartbeat();
      },
      { signal },
    );
    host.reducedMotion?.addEventListener?.("change", () => this.invalidate(), { signal });
    this.#armRest(performance.now());
  }

  /** True between beginFrame and frameDone. */
  get drawing(): boolean {
    return this.#drawing;
  }

  get resting(): boolean {
    return this.#resting;
  }

  /** A scene update paints once, after all its layers have received the change.
   * Three's post passes share one render target per animation frame. A partial
   * synchronous paint would cache stale textures for the rest of that frame. */
  invalidate(): void {
    if (this.#disposed || this.#drawing) return;
    if (this.host.isReader() && this.host.reducedMotion?.matches === true) {
      this.drawNow();
    } else if (this.#frame === undefined) {
      this.#frame = requestAnimationFrame(time => this.host.draw(time, this.host.reducedMotion?.matches === true));
    }
  }

  /** Draws right now, dropping any pending frame. */
  drawNow(): void {
    if (this.#disposed) return;
    this.cancelFrame();
    this.host.draw(performance.now(), true);
  }

  cancelFrame(): void {
    if (this.#frame === undefined) return;
    cancelAnimationFrame(this.#frame);
    this.#frame = undefined;
  }

  heartbeatAllowed(): boolean {
    return !this.#disposed &&
      !this.#resting &&
      this.host.ambientAllowed() &&
      this.host.reducedMotion?.matches !== true &&
      document.visibilityState === "visible" &&
      this.host.canvas.getClientRects().length > 0;
  }

  cancelHeartbeat(): void {
    if (this.#heartbeat === undefined) return;
    window.clearTimeout(this.#heartbeat);
    this.#heartbeat = undefined;
  }

  scheduleHeartbeat(): void {
    if (this.#heartbeat !== undefined || this.#frame !== undefined || !this.heartbeatAllowed()) return;
    this.#heartbeat = window.setTimeout(() => {
      this.#heartbeat = undefined;
      this.invalidate();
    }, HEARTBEAT_FRAME_MS);
  }

  /** The host draws between this and frameDone. */
  beginFrame(): void {
    this.#frame = undefined;
    this.#drawing = true;
  }

  /** Ends a frame: another follows when asked for, else the heartbeat may. */
  frameDone(again: boolean): void {
    this.#drawing = false;
    if (again) this.invalidate();
    if (this.#frame === undefined) this.scheduleHeartbeat();
  }

  /** Input arrived: a resting scene wakes, and the rest countdown restarts. */
  noteActivity(): void {
    if (this.#disposed) return;
    const now = performance.now();
    if (now - this.#armedAt >= REST_REARM_MIN_MS) this.#armRest(now);
    if (!this.#resting) return;
    this.#resting = false;
    this.host.onRest(false);
    this.invalidate();
  }

  dispose(): void {
    this.#disposed = true;
    this.cancelHeartbeat();
    this.cancelFrame();
    if (this.#restTimer === undefined) return;
    window.clearTimeout(this.#restTimer);
    this.#restTimer = undefined;
  }

  #onActivity = (): void => {
    this.noteActivity();
  };

  #armRest(now: number): void {
    this.#armedAt = now;
    if (this.#restTimer !== undefined) window.clearTimeout(this.#restTimer);
    this.#restTimer = window.setTimeout(() => {
      this.#restTimer = undefined;
      if (this.#disposed || this.#resting) return;
      this.#resting = true;
      this.cancelHeartbeat();
      this.host.onRest(true);
    }, REST_AFTER_MS);
  }
}
