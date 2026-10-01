import * as THREE from "three";
import type { ResolvedSpatialPalette } from "../../geometry/spatialPalette";
import { roundedRect, truncate } from "../../semantics/labelTexture";

export interface SpatialTelemetryLine {
  readonly text: string;
  readonly tone: "accent" | "text" | "muted";
}

export interface SpatialTelemetryTexture {
  readonly texture: THREE.CanvasTexture;
  /** Width over height of the painted plate. */
  readonly aspect: number;
}

const WIDTH = 512;
const PADDING_X = 26;
const PADDING_Y = 20;
const LINE_HEIGHT = 40;
const MAX_CHARS = 32;
/**
 * The plate body is solid. Relation edges, threads and tethers cross the
 * scene freely and are composited in HDR, so even a few percent of a hot
 * edge shows through a dark plate; only full coverage keeps a plate legible
 * over any number of them on either skin.
 */
const SURFACE_ALPHA = 1;
/** The instrument face on canvas, with the mono stack behind it. */
const MONO = "\"B612\", ui-monospace, \"SF Mono\", Menlo, Consolas, monospace";
const FONT_READY_BUDGET_MS = 300;

/**
 * Waits briefly for the instrument face so the first plates paint with it;
 * a slow load paints with the fallback and the next repaint picks the face
 * up. Without a font API there is nothing to wait for, and the caller's
 * timing is left exactly as it was.
 */
export function instrumentFontReady(): Promise<void> | undefined {
  const fonts = (document as Partial<Document>).fonts;
  if (fonts === undefined) return undefined;
  return Promise.race([
    Promise.all([fonts.load(`500 25px ${MONO}`), fonts.load(`700 25px ${MONO}`)]).then(() => undefined, () => undefined),
    new Promise<void>((resolve) => setTimeout(resolve, FONT_READY_BUDGET_MS)),
  ]);
}

/**
 * A plate narrower than this on screen shows only its compact lines; wider
 * than the second, all of them. The gap between the two keeps a plate from
 * flickering between the two as the camera drifts.
 */
export const COMPACT_BELOW_PX = 170;
export const FULL_ABOVE_PX = 210;
export type PlateDetail = "compact" | "full";

/** The detail a plate this wide on screen should show, given what it shows now. */
export function plateDetailFor(widthPx: number, current: PlateDetail): PlateDetail {
  if (widthPx < COMPACT_BELOW_PX) return "compact";
  if (widthPx > FULL_ABOVE_PX) return "full";
  return current;
}

/** On-screen pixels per world unit at this depth for a perspective camera. */
export function pixelsPerUnit(camera: THREE.Camera, depth: number, viewportHeight: number): number {
  const fov = (camera as Partial<THREE.PerspectiveCamera>).fov ?? 50;
  return viewportHeight / (2 * Math.max(depth, 0.001) * Math.tan(THREE.MathUtils.degToRad(fov) / 2));
}

/** Width over height of a plate with this many lines, with or without a canvas. */
export function telemetryAspect(lineCount: number): number {
  return WIDTH / (PADDING_Y * 2 + Math.max(1, lineCount) * LINE_HEIGHT);
}

/**
 * Paints a compact telemetry strip: mono lines on a solid surface with a
 * thin glowing edge and an accent rail, one line per fact, no title.
 */
export function createTelemetryTexture(
  lines: readonly SpatialTelemetryLine[],
  palette: ResolvedSpatialPalette,
  accent: string,
): SpatialTelemetryTexture | undefined {
  if (lines.length === 0) return undefined;
  const canvas = document.createElement("canvas");
  canvas.width = WIDTH;
  canvas.height = PADDING_Y * 2 + lines.length * LINE_HEIGHT;
  let context: CanvasRenderingContext2D | null = null;
  try {
    context = canvas.getContext("2d");
  } catch {
    return undefined;
  }
  if (context === null) return undefined;

  context.clearRect(0, 0, canvas.width, canvas.height);
  roundedRect(context, 3, 3, canvas.width - 6, canvas.height - 6, 10);
  context.globalAlpha = SURFACE_ALPHA;
  context.fillStyle = palette.surface;
  context.fill();
  context.globalAlpha = 0.7;
  context.strokeStyle = accent;
  context.shadowColor = accent;
  context.shadowBlur = 12;
  context.lineWidth = 2;
  context.stroke();
  context.shadowBlur = 0;
  context.shadowColor = "rgba(0, 0, 0, 0)";
  context.globalAlpha = 1;
  // A short accent rail beside the header marks the leader's side.
  context.fillStyle = accent;
  context.beginPath();
  context.moveTo(3, PADDING_Y + 8);
  context.lineTo(7, PADDING_Y + 8);
  context.lineTo(7, PADDING_Y + LINE_HEIGHT - 8);
  context.lineTo(3, PADDING_Y + LINE_HEIGHT - 8);
  context.closePath();
  context.fill();

  context.textBaseline = "middle";
  context.textAlign = "left";
  (context as { letterSpacing?: string }).letterSpacing = "1.5px";
  lines.forEach((line, index) => {
    const y = PADDING_Y + index * LINE_HEIGHT + LINE_HEIGHT / 2;
    context.fillStyle = line.tone === "accent"
      ? accent
      : line.tone === "text"
        ? palette.text
        : palette.muted;
    context.font = `${line.tone === "accent" ? "700" : "500"} 25px ${MONO}`;
    context.fillText(truncate(line.text, MAX_CHARS), PADDING_X, y, WIDTH - PADDING_X * 2);
  });

  const texture = new THREE.CanvasTexture(canvas);
  texture.colorSpace = THREE.SRGBColorSpace;
  texture.needsUpdate = true;
  return { texture, aspect: canvas.width / canvas.height };
}
