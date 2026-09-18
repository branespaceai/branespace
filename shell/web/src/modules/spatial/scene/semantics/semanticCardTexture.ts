import * as THREE from "three";
import {
  type ResolvedSpatialPalette,
} from "../geometry/spatialPalette";
import {
  type SemanticSatelliteInput,
} from "./semanticParticleField";

export function createCardTexture(
  data: SemanticSatelliteInput,
  palette: ResolvedSpatialPalette,
): THREE.CanvasTexture | undefined {
  const canvas = document.createElement("canvas");
  canvas.width = 640;
  canvas.height = 250;
  let context: CanvasRenderingContext2D | null = null;
  try {
    context = canvas.getContext("2d");
  } catch {
    return undefined;
  }
  if (context === null) return undefined;

  context.clearRect(0, 0, canvas.width, canvas.height);
  roundedRect(context, 4, 4, 632, 242, 28);
  context.fillStyle = palette.surface;
  context.fill();
  const semanticColor = semanticCssColor(data, palette);
  context.strokeStyle = semanticColor;
  context.lineWidth = 4;
  context.stroke();

  const hasThumbnail = drawCardThumbnail(
    context,
    data.thumbnail,
    semanticColor,
  );
  const textWidth = hasThumbnail ? 350 : 568;
  context.fillStyle = semanticColor;
  context.font = "700 25px system-ui, sans-serif";
  context.fillText(
    truncate(data.type.toUpperCase(), hasThumbnail ? 22 : 36),
    34,
    52,
    textWidth,
  );
  context.fillStyle = palette.text;
  context.font = "700 36px system-ui, sans-serif";
  context.fillText(
    truncate(data.title, hasThumbnail ? 20 : 34),
    34,
    111,
    textWidth,
  );
  context.fillStyle = palette.muted;
  context.font = "25px system-ui, sans-serif";
  drawWrappedText(
    context,
    truncate(data.summary, hasThumbnail ? 68 : 112),
    34,
    158,
    textWidth,
    34,
    2,
  );

  const texture = new THREE.CanvasTexture(canvas);
  texture.colorSpace = THREE.SRGBColorSpace;
  texture.needsUpdate = true;
  return texture;
}

function drawCardThumbnail(
  context: CanvasRenderingContext2D,
  thumbnail: HTMLImageElement | undefined,
  borderColor: string,
): boolean {
  const sourceWidth = thumbnail?.naturalWidth ?? 0;
  const sourceHeight = thumbnail?.naturalHeight ?? 0;
  if (
    thumbnail === undefined ||
    !Number.isFinite(sourceWidth) ||
    !Number.isFinite(sourceHeight) ||
    sourceWidth <= 0 ||
    sourceHeight <= 0
  ) {
    return false;
  }

  const x = 420;
  const y = 28;
  const width = 184;
  const height = 194;
  const scale = Math.min(width / sourceWidth, height / sourceHeight);
  const drawWidth = sourceWidth * scale;
  const drawHeight = sourceHeight * scale;
  const drawX = x + (width - drawWidth) * 0.5;
  const drawY = y + (height - drawHeight) * 0.5;

  try {
    context.save();
    roundedRect(context, x, y, width, height, 18);
    context.clip();
    context.drawImage(
      thumbnail,
      0,
      0,
      sourceWidth,
      sourceHeight,
      drawX,
      drawY,
      drawWidth,
      drawHeight,
    );
    context.restore();
  } catch {
    // A broken or not-yet-decoded image must not suppress the readable card.
    try {
      context.restore();
    } catch {
      // The drawing context may have failed before saving any state.
    }
    return false;
  }

  roundedRect(context, x, y, width, height, 18);
  context.strokeStyle = borderColor;
  context.lineWidth = 3;
  context.stroke();
  return true;
}

function roundedRect(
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

function drawWrappedText(
  context: CanvasRenderingContext2D,
  value: string,
  x: number,
  y: number,
  maxWidth: number,
  lineHeight: number,
  maxLines: number,
): void {
  const words = value.split(/\s+/u);
  let line = "";
  let lineIndex = 0;
  for (const word of words) {
    const candidate = line.length === 0 ? word : `${line} ${word}`;
    if (context.measureText(candidate).width <= maxWidth) {
      line = candidate;
      continue;
    }
    context.fillText(line, x, y + lineIndex * lineHeight, maxWidth);
    lineIndex += 1;
    if (lineIndex >= maxLines) return;
    line = word;
  }
  if (line.length > 0 && lineIndex < maxLines) {
    context.fillText(line, x, y + lineIndex * lineHeight, maxWidth);
  }
}

function semanticRole(
  data: SemanticSatelliteInput,
): "user" | "assistant" | "neutral" {
  if (data.role !== undefined) return data.role;
  const type = data.type.toLocaleLowerCase();
  if (type.includes("question")) return "user";
  if (type.includes("response") || type.includes("assistant")) {
    return "assistant";
  }
  return "neutral";
}

function semanticCssColor(
  data: SemanticSatelliteInput,
  palette: ResolvedSpatialPalette,
): string {
  return palette[semanticRole(data)];
}

export function sameTextureData(
  left: SemanticSatelliteInput,
  right: SemanticSatelliteInput,
): boolean {
  return left.type === right.type &&
    left.title === right.title &&
    left.summary === right.summary &&
    left.role === right.role &&
    left.accent === right.accent &&
    left.thumbnailIdentity === right.thumbnailIdentity &&
    (left.thumbnailIdentity !== undefined || left.thumbnail === right.thumbnail);
}

function truncate(value: string, maximum: number): string {
  const plain = value.replace(/\s+/gu, " ").trim();
  return plain.length <= maximum
    ? plain
    : `${plain.slice(0, maximum - 1).trimEnd()}…`;
}
