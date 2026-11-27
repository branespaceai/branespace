import type { SpatialPrimaryDepthPick } from "../../geometry/primaryCardDepthField";
import type { RelationCalloutPick } from "../callouts/relationCallouts";
import type { SpatialRendererPick } from "../host/contracts";
import { READER_INTERACTIVE_SELECTOR } from "../host/readerExclusions";

const SOURCE_SHELL_CLICK_SLOP_PX = 5;
const OVERLAY_SELECTOR = ".spatial-toolbar, .spatial-alternative, .spatial-inspector, .contextual-view";
/**
 * A hover outlives a miss for this long, so the pointer can cross the gap
 * between a brane and its callout plates without the stack vanishing.
 */
export const HOVER_GRACE_MS = 400;

export interface PointerPoint {
  readonly clientX: number;
  readonly clientY: number;
}

/** What the pointer layer needs from the renderer: hit tests and reactions. */
export interface PointerInputHost {
  readonly container: HTMLElement;
  readonly signal: AbortSignal;
  isReader(): boolean;
  /** A related-brane callout plate under the pointer; it wins over the scene. */
  pickCallout(clientX: number, clientY: number): RelationCalloutPick | undefined;
  /** Whether callout plates are on screen; only then does a miss get a grace. */
  calloutsVisible(): boolean;
  pickSatellite(clientX: number, clientY: number): SpatialRendererPick | undefined;
  pickConversation(clientX: number, clientY: number): SpatialPrimaryDepthPick | undefined;
  pickSourceShell(clientX: number, clientY: number): boolean;
  /** The gesture tracker's verdict on a click that followed a drag. */
  rejectClick(event: MouseEvent): boolean;
  /** The satellite the workspace currently reports as hovered. */
  hoveredSatellite(): string | undefined;
  onSatelliteHover(satelliteId: string | undefined): void;
  onSatelliteSelect(pick: SpatialRendererPick): void;
  onConversationHover(itemId: string | undefined, internalKey?: symbol): void;
  onConversationSelect(itemId: string, internalKey?: symbol): void;
  onCalloutHover(index: number | undefined): void;
  onCalloutSelect(pick: RelationCalloutPick): void;
  returnToSourceOverview(): void;
}

/**
 * Pointer hit testing for the full scene. A callout plate owns the
 * interaction first, then a semantic particle in front, then a projected
 * card, then the source shell; the reader overlay's own controls are never
 * intercepted. Hover is reconciled again from the last pointer position
 * after every frame, because cards and particles move under a resting
 * pointer, and a miss only ends a hover after a short grace.
 */
export class SpatialPointerInput {
  #hoveredSatelliteId: string | undefined;
  #hoveredConversationPick: SpatialPrimaryDepthPick | undefined;
  #hoveredCalloutIndex: number | undefined;
  #pageClick: PointerPoint | undefined;
  #probe: PointerPoint | undefined;
  #sourceShellPointerDown: PointerPoint | undefined;
  #missSince: number | undefined;
  #graceTimer: number | undefined;

  constructor(private readonly host: PointerInputHost) {
    const { container, signal } = host;
    container.addEventListener(
      "pointerdown",
      (event) => {
        this.#sourceShellPointerDown = undefined;
        if (host.isReader()) return;
        const eventTarget = event.target instanceof Element ? event.target : undefined;
        if (eventTarget?.closest(OVERLAY_SELECTOR)) return;
        // A callout plate, then a semantic particle in front, owns the
        // interaction. The particle picker already rejects hits hidden behind
        // these same exact card-depth planes. Keep OrbitControls from
        // converting the press into a scene rotation.
        if (
          host.pickCallout(event.clientX, event.clientY) !== undefined ||
          host.pickSatellite(event.clientX, event.clientY) !== undefined
        ) {
          event.preventDefault();
          event.stopImmediatePropagation();
          return;
        }
        if (eventTarget?.closest(".spatial-card")) return;
        if (eventTarget?.closest(READER_INTERACTIVE_SELECTOR)) return;
        if (host.pickConversation(event.clientX, event.clientY) === undefined) {
          if (host.pickSourceShell(event.clientX, event.clientY)) {
            // Do not suppress this press: OrbitControls must still be able to
            // turn the sphere. The matching click is accepted only if the
            // pointer stays within the bounded movement threshold.
            this.#sourceShellPointerDown = { clientX: event.clientX, clientY: event.clientY };
          }
          return;
        }
        // CSS3D card hit testing is renderer-owned; prevent OrbitControls from
        // treating a press on the projected card as the start of a scene drag.
        event.preventDefault();
        event.stopImmediatePropagation();
      },
      { capture: true, signal },
    );
    container.addEventListener(
      "pointermove",
      (event) => {
        if (
          this.#sourceShellPointerDown !== undefined &&
          movedPastSourceShellClickSlop(this.#sourceShellPointerDown, event.clientX, event.clientY)
        ) {
          this.#sourceShellPointerDown = undefined;
        }
        const eventTarget = event.target instanceof Element ? event.target : undefined;
        if (eventTarget?.closest(OVERLAY_SELECTOR)) {
          this.#probe = undefined;
          this.clearHover();
          return;
        }
        this.#probe = { clientX: event.clientX, clientY: event.clientY };
        this.reconcile(event.clientX, event.clientY);
      },
      { signal },
    );
    for (const type of ["pointerleave", "pointercancel"] as const) {
      container.addEventListener(
        type,
        () => {
          this.#sourceShellPointerDown = undefined;
          this.#probe = undefined;
          this.clearHover();
        },
        { signal },
      );
    }
    container.addEventListener(
      "click",
      (event) => {
        const sourceShellPress = this.#sourceShellPointerDown;
        this.#sourceShellPointerDown = undefined;
        if (event.detail === 0) return;
        const eventTarget = event.target instanceof Element ? event.target : undefined;
        if (eventTarget?.closest(OVERLAY_SELECTOR)) return;
        if (host.rejectClick(event)) {
          event.preventDefault();
          event.stopImmediatePropagation();
          return;
        }
        const callout = host.pickCallout(event.clientX, event.clientY);
        if (callout !== undefined) {
          event.preventDefault();
          event.stopPropagation();
          if ("page" in callout) {
            this.#pageClick = { clientX: event.clientX, clientY: event.clientY };
            this.#endGrace();
          }
          host.onCalloutSelect(callout);
          return;
        }
        const selected = host.pickSatellite(event.clientX, event.clientY);
        if (selected !== undefined) {
          event.preventDefault();
          event.stopPropagation();
          host.onSatelliteSelect(selected);
          return;
        }
        if (eventTarget?.closest(".spatial-card")) return;
        if (eventTarget?.closest(READER_INTERACTIVE_SELECTOR)) return;
        const selectedConversation = host.pickConversation(event.clientX, event.clientY);
        if (selectedConversation !== undefined) {
          event.preventDefault();
          event.stopPropagation();
          host.onConversationSelect(selectedConversation.itemId, selectedConversation.internalKey);
          return;
        }
        if (
          sourceShellPress === undefined ||
          movedPastSourceShellClickSlop(sourceShellPress, event.clientX, event.clientY) ||
          !host.pickSourceShell(event.clientX, event.clientY)
        ) return;
        event.preventDefault();
        event.stopPropagation();
        host.returnToSourceOverview();
      },
      { capture: true, signal },
    );
  }

  /** The last known pointer position inside the scene, if any. */
  get probe(): PointerPoint | undefined {
    return this.#probe;
  }

  /** Forgets the last pointer position and any hover it produced. */
  reset(): void {
    this.clearProbe();
    this.clearHover();
  }

  clearProbe(): void {
    this.#probe = undefined;
    this.#pageClick = undefined;
  }

  /** Re-runs hit testing at a pointer position; true when the hover changed. */
  reconcile(clientX: number, clientY: number, now = performance.now()): boolean {
    const host = this.host;
    // A shorter next page can move its footer out from under a resting
    // pointer. Keep the page available until the person moves again.
    if (this.#pageClick?.clientX === clientX && this.#pageClick.clientY === clientY &&
        host.calloutsVisible()) return false;
    this.#pageClick = undefined;
    // A callout plate belongs to the hovered brane, so the hover it came
    // from stays while the pointer rests on it.
    const callout = host.pickCallout(clientX, clientY);
    if (callout !== undefined) {
      this.#endGrace();
      host.container.dataset.spatialPointerTarget = "callout";
      if (this.#hoveredCalloutIndex === callout.index) return false;
      this.#hoveredCalloutIndex = callout.index;
      host.onCalloutHover(callout.index);
      return true;
    }
    let changed = this.#leaveCallout();
    const nextSatellite = host.pickSatellite(clientX, clientY);
    if (nextSatellite !== undefined) {
      this.#endGrace();
      changed = this.#updateConversationPick(undefined) || changed;
      host.container.dataset.spatialPointerTarget = "satellite";
      if (
        nextSatellite.satelliteId === this.#hoveredSatelliteId &&
        nextSatellite.satelliteId === host.hoveredSatellite()
      ) return changed;
      this.#hoveredSatelliteId = nextSatellite.satelliteId;
      host.onSatelliteHover(nextSatellite.satelliteId);
      return true;
    }
    const nextConversation = host.pickConversation(clientX, clientY);
    if (nextConversation === undefined && this.#hovering() && host.calloutsVisible()) {
      if (this.#missSince === undefined) {
        this.#missSince = now;
        this.#graceTimer = window.setTimeout(() => {
          this.#graceTimer = undefined;
          if (this.#probe !== undefined) this.reconcile(this.#probe.clientX, this.#probe.clientY);
        }, HOVER_GRACE_MS + 1);
        return changed;
      }
      if (now - this.#missSince < HOVER_GRACE_MS) return changed;
    }
    this.#endGrace();
    delete host.container.dataset.spatialPointerTarget;
    if (this.#hoveredSatelliteId !== undefined) {
      this.#hoveredSatelliteId = undefined;
      host.onSatelliteHover(undefined);
      changed = true;
    }
    return this.#updateConversationPick(nextConversation) || changed;
  }

  clearHover(): void {
    this.#pageClick = undefined;
    this.#endGrace();
    this.#leaveCallout();
    this.#updateConversationPick(undefined);
    delete this.host.container.dataset.spatialPointerTarget;
    if (this.#hoveredSatelliteId === undefined) return;
    this.#hoveredSatelliteId = undefined;
    this.host.onSatelliteHover(undefined);
  }

  #hovering(): boolean {
    return this.#hoveredSatelliteId !== undefined || this.#hoveredConversationPick !== undefined;
  }

  #endGrace(): void {
    this.#missSince = undefined;
    if (this.#graceTimer === undefined) return;
    window.clearTimeout(this.#graceTimer);
    this.#graceTimer = undefined;
  }

  #leaveCallout(): boolean {
    if (this.#hoveredCalloutIndex === undefined) return false;
    this.#hoveredCalloutIndex = undefined;
    this.host.onCalloutHover(undefined);
    return true;
  }

  #updateConversationPick(next: SpatialPrimaryDepthPick | undefined): boolean {
    if (
      next?.itemId === this.#hoveredConversationPick?.itemId &&
      next?.internalKey === this.#hoveredConversationPick?.internalKey
    ) return false;
    if (this.#hoveredConversationPick !== undefined) {
      this.host.onConversationHover(undefined, this.#hoveredConversationPick.internalKey);
    }
    this.#hoveredConversationPick = next;
    if (next !== undefined) this.host.onConversationHover(next.itemId, next.internalKey);
    return true;
  }
}

function movedPastSourceShellClickSlop(
  origin: PointerPoint,
  clientX: number,
  clientY: number,
): boolean {
  return Math.hypot(clientX - origin.clientX, clientY - origin.clientY) >
    SOURCE_SHELL_CLICK_SLOP_PX;
}
