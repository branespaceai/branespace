import {
  readerContentColumnExclusion,
  type SemanticScreenRect,
} from "../../semantics/readerSemanticLayout";
import type { SpatialRendererProjection } from "./contracts";

/** Controls the scene never intercepts and the reader field never covers. */
export const READER_INTERACTIVE_SELECTOR =
  "a[href], button, input, select, textarea, summary, [role='button'], [role='link'], [contenteditable='true'], [tabindex]:not([tabindex='-1'])";

/**
 * Screen rectangles the reader's semantic field keeps clear: the composer,
 * the content column around the messages, and every interactive control.
 */
export function readerExclusions(projection: SpatialRendererProjection): SemanticScreenRect[] {
  const composerRect = projection.composerRoot.getBoundingClientRect();
  const contentColumn = readerContentColumnExclusion(
    projection.readerRoot.getBoundingClientRect(),
    [
      composerRect,
      ...projection.primary.map((item) => item.element.getBoundingClientRect()),
    ],
  );
  const exclusions: SemanticScreenRect[] = [composerRect];
  if (contentColumn !== undefined) exclusions.push(contentColumn);
  for (const control of projection.readerRoot.querySelectorAll<HTMLElement>(
    READER_INTERACTIVE_SELECTOR,
  )) {
    exclusions.push(control.getBoundingClientRect());
  }
  return exclusions.filter((rect) => rect.width > 0 && rect.height > 0);
}
