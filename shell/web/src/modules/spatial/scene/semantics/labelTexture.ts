import * as THREE from "three";
import type { ResolvedSpatialPalette } from "../geometry/spatialPalette";

export const LABEL_TEXTURE_ASPECT = 512 / 200;
export const READOUT_TEXTURE_ASPECT = 256 / 96;

/** One bare mono numeral in the accent color, for a small HUD readout. */
export function createReadoutTexture(
  text: string,
  color: string,
): THREE.CanvasTexture | undefined {
  const canvas = document.createElement("canvas");
  canvas.width = 256;
  canvas.height = 96;
  let context: CanvasRenderingContext2D | null = null;
  try {
    context = canvas.getContext("2d");
  } catch {
    return undefined;
  }
  if (context === null) return undefined;
  context.clearRect(0, 0, canvas.width, canvas.height);
  context.fillStyle = color;
  context.font = "600 60px ui-monospace, \"SF Mono\", Menlo, Consolas, monospace";
  context.textAlign = "center";
  context.textBaseline = "middle";
  context.fillText(text, 128, 50, 240);
  const texture = new THREE.CanvasTexture(canvas);
  texture.colorSpace = THREE.SRGBColorSpace;
  texture.needsUpdate = true;
  return texture;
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
  const canvas = document.createElement("canvas");
  canvas.width = 512;
  canvas.height = 200;
  let context: CanvasRenderingContext2D | null = null;
  try {
    context = canvas.getContext("2d");
  } catch {
    return undefined;
  }
  if (context === null) return undefined;

  context.clearRect(0, 0, canvas.width, canvas.height);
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
  drawBrackets(context, accent);

  context.fillStyle = accent;
  context.font = "700 22px system-ui, sans-serif";
  context.fillText(truncate(plate.eyebrow, 40), 28, 52, 456);
  context.fillStyle = palette.text;
  context.font = "700 40px system-ui, sans-serif";
  context.fillText(truncate(plate.title, 22), 28, 110, 456);
  context.fillStyle = palette.muted;
  context.font = "24px system-ui, sans-serif";
  context.fillText(truncate(plate.detail, 40), 28, 158, 456);

  const texture = new THREE.CanvasTexture(canvas);
  texture.colorSpace = THREE.SRGBColorSpace;
  texture.needsUpdate = true;
  return texture;
}

function drawBrackets(context: CanvasRenderingContext2D, color: string): void {
  const inset = 14;
  const length = 20;
  const left = 5 + inset;
  const right = 507 - inset;
  const top = 5 + inset;
  const bottom = 195 - inset;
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
