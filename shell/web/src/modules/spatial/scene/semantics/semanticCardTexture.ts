import * as THREE from "three";
import type { SpatialSourceKind } from "../geometry/spatialClusterLayout";
import {
  type ResolvedSpatialPalette,
} from "../geometry/spatialPalette";
import {
  type SemanticSatelliteInput,
} from "./semanticParticleField";

const CARD_SURFACE_ALPHA = 0.84;
const CARD_GLOW_BLUR = 26;
const CARD_GLOW_ALPHA = 0.55;
const CARD_BRACKET_INSET = 16;
const CARD_BRACKET_LENGTH = 26;

/**
 * Paints one holographic pane: a translucent surface, a glowing edge and
 * corner brackets in the semantic role color, then the readable text. The
 * final paint order is deliberately surface, type, title, summary so a
 * palette change is verifiable from the last fills alone.
 */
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
  const semanticColor = semanticCssColor(data, palette);
  roundedRect(context, 6, 6, 628, 238, 22);
  context.globalAlpha = CARD_SURFACE_ALPHA;
  context.fillStyle = palette.surface;
  context.fill();
  context.globalAlpha = 1;

  // Soft outer glow first, then a crisp edge. Shadow state is reset so the
  // remaining strokes and text stay sharp.
  context.strokeStyle = semanticColor;
  context.shadowColor = semanticColor;
  context.shadowBlur = CARD_GLOW_BLUR;
  context.lineWidth = 5;
  context.globalAlpha = CARD_GLOW_ALPHA;
  context.stroke();
  context.shadowBlur = 0;
  context.shadowColor = "rgba(0, 0, 0, 0)";
  context.globalAlpha = 1;
  context.lineWidth = 3;
  context.stroke();
  drawCornerBrackets(context, semanticColor);

  const hasThumbnail = drawCardThumbnail(
    context,
    data.thumbnail,
    semanticColor,
  );
  const textWidth = hasThumbnail ? 350 : 568;
  drawEyebrowRule(context, semanticColor, textWidth);
  context.fillStyle = semanticColor;
  drawKindGlyph(context, data.sourceKind);
  context.font = "700 25px system-ui, sans-serif";
  context.fillText(
    truncate(data.type.toUpperCase(), hasThumbnail ? 21 : 34),
    KIND_GLYPH_TEXT_X,
    52,
    textWidth - (KIND_GLYPH_TEXT_X - 34),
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

/** The eyebrow text starts here, past the kind glyph. */
const KIND_GLYPH_TEXT_X = 60;

/**
 * One glyph per kind of brane, in the card's own colour already set on the
 * context: a message is a point, a module's record a square, another source
 * a ring. Shape carries the class, so colour stays free for role and
 * attention.
 */
function drawKindGlyph(
  context: CanvasRenderingContext2D,
  kind: SpatialSourceKind | undefined,
): void {
  context.lineWidth = 3;
  context.globalAlpha = 1;
  if (kind === "module") {
    roundedRect(context, 35, 37, 14, 14, 2);
    context.stroke();
  } else if (kind === "source") {
    roundedRect(context, 35, 37, 14, 14, 7);
    context.stroke();
  } else {
    roundedRect(context, 37, 39, 10, 10, 5);
    context.fill();
  }
}

function drawCornerBrackets(
  context: CanvasRenderingContext2D,
  color: string,
): void {
  const left = 6 + CARD_BRACKET_INSET;
  const right = 634 - CARD_BRACKET_INSET;
  const top = 6 + CARD_BRACKET_INSET;
  const bottom = 244 - CARD_BRACKET_INSET;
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
    context.moveTo(x, y + dy * CARD_BRACKET_LENGTH);
    context.lineTo(x, y);
    context.lineTo(x + dx * CARD_BRACKET_LENGTH, y);
    context.stroke();
  }
  context.globalAlpha = 1;
}

function drawEyebrowRule(
  context: CanvasRenderingContext2D,
  color: string,
  width: number,
): void {
  context.strokeStyle = color;
  context.lineWidth = 1.5;
  context.globalAlpha = 0.35;
  context.beginPath();
  context.moveTo(34, 64);
  context.lineTo(34 + width, 64);
  context.stroke();
  context.globalAlpha = 1;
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
    left.sourceKind === right.sourceKind &&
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
