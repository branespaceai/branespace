const CLICK_SLOP_PX = 5;

/** Distinguish scene clicks from orbit/pan gestures without interfering with controls. */
export function trackSpatialPointerGesture(
  container: HTMLElement,
  enabled: () => boolean,
  signal: AbortSignal,
): (event: MouseEvent) => boolean {
  let origin: { clientX: number; clientY: number } | undefined;
  let dragged = false;
  const pointers = new Set<number>();
  const moved = (event: MouseEvent) => origin !== undefined &&
    Math.hypot(event.clientX - origin.clientX, event.clientY - origin.clientY) > CLICK_SLOP_PX;
  container.addEventListener("pointerdown", event => {
    if (!enabled()) return;
    if (pointers.size === 0) {
      origin = { clientX: event.clientX, clientY: event.clientY };
      dragged = event.button !== 0;
    } else dragged = true;
    pointers.add(event.pointerId);
  }, { capture: true, signal });
  // Observe captured pointers and releases outside the scene before controls
  // stop propagation. Returning to the press point never undoes a drag.
  window.addEventListener("pointermove", event => {
    if (pointers.has(event.pointerId)) dragged ||= moved(event);
  }, { capture: true, signal });
  window.addEventListener("pointerup", event => {
    if (pointers.delete(event.pointerId)) dragged ||= moved(event);
  }, { capture: true, signal });
  window.addEventListener("pointercancel", event => {
    if (pointers.delete(event.pointerId)) dragged = true;
  }, { capture: true, signal });
  container.addEventListener("pointerleave", () => {
    if (pointers.size > 0) dragged = true;
  }, { signal });
  return event => {
    // Keyboard and assistive activation has no pointer gesture to consume.
    if (event.detail === 0) return false;
    const reject = enabled() && (dragged || moved(event));
    origin = undefined;
    dragged = false;
    pointers.clear();
    return reject;
  };
}
