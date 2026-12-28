import * as THREE from "three";
import type { ResolvedSpatialPalette } from "../geometry/spatialPalette";

export const LABEL_TEXTURE_ASPECT = 512 / 200;
export const READOUT_TEXTURE_ASPECT = 256 / 96;

export function createTextureCanvas(width: number, height: number) {
  const canvas = document.createElement("canvas");
  canvas.width = width;
  canvas.height = height;
  let context: CanvasRenderingContext2D | null;
  try {
    context = canvas.getContext("2d");
  } catch {
    return undefined;
  }
  if (context === null) return undefined;
  context.clearRect(0, 0, canvas.width, canvas.height);
  return { canvas, context };
}

export function finishTexture(canvas: HTMLCanvasElement): THREE.CanvasTexture {
  const texture = new THREE.CanvasTexture(canvas);
  texture.colorSpace = THREE.SRGBColorSpace;
  texture.needsUpdate = true;
  return texture;
}

/** One bare mono numeral in the accent color, for a small HUD readout. */
export function createReadoutTexture(
  text: string,
  color: string,
): THREE.CanvasTexture | undefined {
  const surface = createTextureCanvas(256, 96);
  if (!surface) return undefined;
  const { canvas, context } = surface;
  context.fillStyle = color;
  context.font = "600 60px ui-monospace, \"SF Mono\", Menlo, Consolas, monospace";
  context.textAlign = "center";
  context.textBaseline = "middle";
  context.fillText(text, 128, 50, 240);
  return finishTexture(canvas);
}

export interface SpatialLabelPlate {
  readonly eyebrow: string;
  readonly title: string;
  readonly detail: string;
}

/**
 * Paints one compact holographic label plate in the accent color: eyebrow,
 * title and detail. It shares the satellite pane's language (translucent
 * surface, glowing edge, brackets) at a size that reads beside a small body.
 */
export function createLabelTexture(
  plate: SpatialLabelPlate,
  palette: ResolvedSpatialPalette,
  accent: string,
): THREE.CanvasTexture | undefined {
  const surface = createTextureCanvas(512, 200);
  if (!surface) return undefined;
  const { canvas, context } = surface;
  roundedRect(context, 5, 5, 502, 190, 18);
  context.globalAlpha = 0.82;
  context.fillStyle = palette.surface;
  context.fill();
  context.globalAlpha = 1;
  context.strokeStyle = accent;
  context.shadowColor = accent;
  context.shadowBlur = 20;
  context.lineWidth = 4;
  context.globalAlpha = 0.55;
  context.stroke();
  context.shadowBlur = 0;
  context.shadowColor = "rgba(0, 0, 0, 0)";
  context.globalAlpha = 1;
  context.lineWidth = 2;
  context.stroke();
  drawCornerBrackets(context, accent, canvas, 5 + 14, 20);

  context.fillStyle = accent;
  context.font = "700 22px system-ui, sans-serif";
  context.fillText(truncate(plate.eyebrow, 40), 28, 52, 456);
  context.fillStyle = palette.text;
  context.font = "700 40px system-ui, sans-serif";
  context.fillText(truncate(plate.title, 22), 28, 110, 456);
  context.fillStyle = palette.muted;
  context.font = "24px system-ui, sans-serif";
  context.fillText(truncate(plate.detail, 40), 28, 158, 456);

  return finishTexture(canvas);
}

export function drawCornerBrackets(
  context: CanvasRenderingContext2D,
  color: string,
  canvas: HTMLCanvasElement,
  inset: number,
  length: number,
): void {
  const left = inset;
  const right = canvas.width - inset;
  const top = inset;
  const bottom = canvas.height - inset;
  context.strokeStyle = color;
  context.lineWidth = 3;
  context.globalAlpha = 0.9;
  for (const [x, y, dx, dy] of [
    [left, top, 1, 1],
    [right, top, -1, 1],
    [left, bottom, 1, -1],
    [right, bottom, -1, -1],
  ] as const) {
    context.beginPath();
    context.moveTo(x, y + dy * length);
    context.lineTo(x, y);
    context.lineTo(x + dx * length, y);
    context.stroke();
  }
  context.globalAlpha = 1;
}

export function roundedRect(
  context: CanvasRenderingContext2D,
  x: number,
  y: number,
  width: number,
  height: number,
  radius: number,
): void {
  context.beginPath();
  context.moveTo(x + radius, y);
  context.lineTo(x + width - radius, y);
  context.quadraticCurveTo(x + width, y, x + width, y + radius);
  context.lineTo(x + width, y + height - radius);
  context.quadraticCurveTo(x + width, y + height, x + width - radius, y + height);
  context.lineTo(x + radius, y + height);
  context.quadraticCurveTo(x, y + height, x, y + height - radius);
  context.lineTo(x, y + radius);
  context.quadraticCurveTo(x, y, x + radius, y);
  context.closePath();
}

export function truncate(value: string, maximum: number): string {
  const plain = value.replace(/\s+/gu, " ").trim();
  return plain.length <= maximum
    ? plain
    : `${plain.slice(0, maximum - 1).trimEnd()}…`;
}
