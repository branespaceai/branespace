import * as THREE from "three";

export interface CalloutRect {
  readonly left: number;
  readonly top: number;
  readonly right: number;
  readonly bottom: number;
}

/** CSS pixels relative to the scene, including the inspector's actual footprint. */
export interface CalloutViewport {
  readonly width: number;
  readonly height: number;
  readonly inspector?: CalloutRect;
}

const EDGE = 8;

export function calloutSpaceContains(
  view: CalloutViewport, rect: CalloutRect, hud?: CalloutRect,
): boolean {
  if (rect.left < EDGE || rect.top < EDGE ||
    rect.right > view.width - EDGE || rect.bottom > view.height - EDGE) return false;
  return [view.inspector, hud].every(obstacle =>
    !obstacle || rect.right <= obstacle.left - EDGE || rect.left >= obstacle.right + EDGE ||
    rect.bottom <= obstacle.top - EDGE || rect.top >= obstacle.bottom + EDGE
  );
}

export function projectCalloutAnchor(position: THREE.Vector3, camera: THREE.Camera, view: CalloutViewport) {
  const clip = new THREE.Vector4(position.x, position.y, position.z, 1)
    .applyMatrix4(camera.matrixWorldInverse).applyMatrix4(camera.projectionMatrix);
  if (clip.w <= 0 || Math.abs(clip.z) > clip.w || view.width <= 0 || view.height <= 0) return undefined;
  const projection = camera.projectionMatrix.elements;
  return {
    x: (1 + clip.x / clip.w) * view.width / 2,
    y: (1 - clip.y / clip.w) * view.height / 2,
    scaleX: projection[0]! * view.width / (2 * clip.w),
    scaleY: projection[5]! * view.height / (2 * clip.w),
  };
}

function freeRects(view: CalloutViewport, hud?: CalloutRect): CalloutRect[] {
  let free: CalloutRect[] = [{ left: EDGE, top: EDGE, right: view.width - EDGE, bottom: view.height - EDGE }];
  for (const obstacle of [view.inspector, hud]) {
    if (!obstacle) continue;
    const occupied = {
      left: obstacle.left - EDGE, right: obstacle.right + EDGE,
      top: obstacle.top - EDGE, bottom: obstacle.bottom + EDGE,
    };
    free = free.flatMap((area) => {
      if (area.left >= occupied.right || area.right <= occupied.left ||
        area.top >= occupied.bottom || area.bottom <= occupied.top) return [area];
      return [
        { ...area, right: occupied.left }, { ...area, left: occupied.right },
        { ...area, bottom: occupied.top }, { ...area, top: occupied.bottom },
      ].filter(box => box.right > box.left && box.bottom > box.top);
    });
  }
  return free;
}

interface ColumnOptions {
  readonly x: number;
  /** Preferred near edge, measured out from the hovered brane's center. */
  readonly offsetX: number;
  readonly y: number;
  readonly above?: boolean;
  readonly width: number;
  readonly aspects: readonly number[];
  readonly gap: number;
  readonly footerAspect?: number;
  readonly hasOtherPages?: boolean;
  readonly hud?: CalloutRect;
}

/** Preserve the original side and rank order whenever they fit. Flip or slide
 * the column, then paginate when the available height cannot hold the group. */
export function fitCalloutColumn(view: CalloutViewport, options: ColumnOptions) {
  type Placement = {rect: CalloutRect; count: number; width: number; side: number; footer: boolean};
  if (!options.aspects.length) return undefined;
  const heightPerWidth = [0];
  for (const aspect of options.aspects) heightPerWidth.push(heightPerWidth.at(-1)! + 1 / aspect);
  const footerHeight = options.footerAspect === undefined ? 0 : 1 / options.footerAspect;
  const needsPaging = options.hasOtherPages || options.aspects.length > 1;
  const singleFooterHeight = needsPaging ? footerHeight : 0;
  let best: Placement | undefined;
  let bestDistance = Infinity;
  for (const area of freeRects(view, options.hud)) {
    const roomHeight = area.bottom - area.top;
    const minimumGaps = singleFooterHeight > 0 ? options.gap : 0;
    const width = Math.min(options.width, area.right - area.left,
      (roomHeight - minimumGaps) / (heightPerWidth[1]! + singleFooterHeight));
    if (width <= 0) continue;
    // Do not replace the column with illegible slivers alongside a panel.
    if (width < Math.min(options.width, 80, view.width - 2 * EDGE)) continue;
    for (let count = options.aspects.length; count > 0; count--) {
      const footer = options.footerAspect !== undefined && (count < options.aspects.length || options.hasOtherPages === true);
      const height = width * (heightPerWidth[count]! + (footer ? footerHeight : 0)) +
        (count - 1 + Number(footer)) * options.gap;
      if (height > roomHeight + 1e-6) continue;
      const wantedY = options.above ? options.y - height : options.y;
      const top = THREE.MathUtils.clamp(wantedY, area.top, area.bottom - height);
      for (const side of [1, -1]) {
        const wantedX = options.x + side * options.offsetX - (side < 0 ? width : 0);
        const left = THREE.MathUtils.clamp(wantedX, area.left, area.right - width);
        const distance = Math.hypot(left - wantedX, top - wantedY);
        if (!best || count > best.count || (count === best.count &&
          (width > best.width || (width === best.width && distance < bestDistance)))) {
          best = { rect: {left, top, right: left + width, bottom: top + height}, count, width, side, footer };
          bestDistance = distance;
        }
      }
      break;
    }
  }
  return best;
}
