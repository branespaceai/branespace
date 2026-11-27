/** The overlay is positioned in CSS pixels in the same field as the inspector. */
export function calloutViewport(field: HTMLElement) {
  const bounds = field.getBoundingClientRect();
  const inspector = field.closest(".spatial-enhancement")?.querySelector<HTMLElement>(".spatial-inspector");
  const panel = inspector?.closest('[data-spatial-instrument="inspected"]') ?? inspector;
  const rect = inspector?.hidden === false ? panel?.getBoundingClientRect() : undefined;
  return {
    width: bounds.width,
    height: bounds.height,
    inspector: rect === undefined || rect.width === 0 || rect.height === 0 ? undefined : {
      left: rect.left - bounds.left, right: rect.right - bounds.left,
      top: rect.top - bounds.top, bottom: rect.bottom - bounds.top,
    },
  };
}
