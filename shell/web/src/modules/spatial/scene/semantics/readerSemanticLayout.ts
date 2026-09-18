import * as THREE from "three";
import {
  type SpatialMessageAnchor,
} from "../geometry/domAnchorProvider";
import {
  compareOpaqueSpatialIds,
} from "../geometry/spatialIdentityOrder";

export interface SemanticScreenRect {
  readonly left: number;
  readonly top: number;
  readonly right: number;
  readonly bottom: number;
  readonly width: number;
  readonly height: number;
}

export interface ReaderArtifactLayout {
  readonly centerX: number;
  readonly centerY: number;
  readonly width: number;
  readonly height: number;
  readonly rect: SemanticScreenRect;
}

export type ReaderArtifactDepthBand = "near" | "middle" | "far";

export interface ReaderArtifactPresentation {
  readonly band: ReaderArtifactDepthBand;
  /** Signed offset from the primary message's camera depth, in world units. */
  readonly cameraDepthOffset: number;
  /** Screen-space scale after depth compensation. */
  readonly scale: number;
  /** Whole-card alpha. The nearest layer remains the legible cluster face. */
  readonly opacity: number;
  /** CSS fallback depth with the same near/middle/far ordering. */
  readonly cssDepthPx: number;
}

export interface ReaderArtifactClusterTransform {
  readonly x: number;
  readonly y: number;
  readonly rotationDegrees: number;
}

export const MAX_READER_ARTIFACT_OVERLAP_RATIO = 0.24;

export const BASE_CARD_ASPECT = 2.55;

const READER_CARD_PREFERRED_WIDTH_PX = 196;

const READER_CARD_MIN_WIDTH_PX = 136;

const READER_CARD_WIDTH_STEP_PX = 12;

const READER_CARD_GAP_PX = 10;

const READER_VIEWPORT_MARGIN_PX = 8;

export interface ReaderSemanticAnchor {
  readonly side: -1 | 1;
  readonly screenY: number;
  readonly rect: SemanticScreenRect;
  readonly readerRect: SemanticScreenRect;
}

export interface ReaderArtifactLayoutRequest {
  readonly anchor: ReaderSemanticAnchor;
  readonly viewport: SemanticScreenRect;
  /** Hard exclusions: conversation, composer, controls and the source anchor. */
  readonly occupied: readonly SemanticScreenRect[];
  /** Other semantic cards may overlap in one restrained depth stack. */
  readonly artifacts?: readonly SemanticScreenRect[];
}

/**
 * Converts a measured card height to deterministic CSS Grid row occupancy.
 * Including the row gap in both terms keeps adjacent measured cards flush
 * without overlap while allowing variable-height media cards.
 */
export function readerMasonryRowSpan(
  measuredHeightPx: number,
  rowHeightPx: number,
  rowGapPx: number,
): number {
  if (
    !Number.isFinite(measuredHeightPx) ||
    !Number.isFinite(rowHeightPx) ||
    !Number.isFinite(rowGapPx) ||
    rowHeightPx <= 0 ||
    rowGapPx < 0
  ) {
    return 1;
  }
  return Math.max(
    1,
    Math.ceil((Math.max(0, measuredHeightPx) + rowGapPx) /
      (rowHeightPx + rowGapPx)),
  );
}

/**
 * Shared depth grammar for accelerated and DOM fallback reader projections.
 * Higher-ranked cards sit at the front and remain readable. Rear layers are
 * intentionally much quieter until the user expands the cluster.
 */
export function readerArtifactPresentation(
  index: number,
  total: number,
  similarity: number,
): ReaderArtifactPresentation {
  const safeTotal = Math.max(1, Math.floor(total));
  const safeIndex = clamp(Math.floor(index), 0, safeTotal - 1);
  const bandIndex = Math.min(2, safeIndex);
  void similarity;
  const bands = ["near", "middle", "far"] as const;
  const cameraDepthOffsets = [-0.18, 0.08, 0.34] as const;
  const scales = [1, 0.975, 0.95] as const;
  const opacities = [0.98, 0.38, 0.18] as const;
  // Keep the fallback's nearest layer on the measured layout plane and send
  // the remaining layers backward. Positive CSS depth would enlarge a card
  // beyond the safety rectangle reserved by the layout solver.
  const cssDepths = [0, -24, -48] as const;
  return {
    band: bands[bandIndex],
    cameraDepthOffset: cameraDepthOffsets[bandIndex],
    scale: scales[bandIndex],
    opacity: opacities[bandIndex],
    cssDepthPx: cssDepths[bandIndex],
  };
}

/** Deterministic stack/fan geometry; no ambient or randomized movement. */
export function readerArtifactClusterTransform(
  index: number,
  total: number,
  side: -1 | 1,
  expanded: boolean,
): ReaderArtifactClusterTransform {
  const safeTotal = Math.max(1, Math.floor(total));
  const safeIndex = clamp(Math.floor(index), 0, safeTotal - 1);
  if (safeIndex === 0) return { x: 0, y: 0, rotationDegrees: 0 };
  if (!expanded) {
    return {
      x: side * safeIndex * 4,
      y: safeIndex * 3,
      rotationDegrees: side * safeIndex,
    };
  }
  const rearCount = Math.max(1, safeTotal - 1);
  const rearIndex = safeIndex - 1;
  const angleDegrees = rearCount === 1
    ? 0
    : -28 + (56 * rearIndex) / (rearCount - 1);
  const angle = THREE.MathUtils.degToRad(angleDegrees);
  const radius = 84;
  return {
    x: side * Math.cos(angle) * radius,
    y: Math.sin(angle) * radius,
    rotationDegrees: side * angleDegrees * 0.16,
  };
}

/**
 * Returns the reader's primary content column as one full-height exclusion.
 *
 * Reader messages and the composer share a visual column even where no DOM
 * box currently occupies the space between them. Semantic cards belong in
 * the surrounding gutters, so treating only the individual boxes as occupied
 * lets a card appear to invade the conversation. Full spatial mode does not
 * use this exclusion.
 */
export function readerContentColumnExclusion(
  readerRect: SemanticScreenRect,
  contentRects: readonly SemanticScreenRect[],
): SemanticScreenRect | undefined {
  const reader = normalizeScreenRect(readerRect);
  if (reader.width <= 0 || reader.height <= 0) return undefined;

  const visibleContent = contentRects
    .map(normalizeScreenRect)
    .filter((rect) =>
      rect.width > 0 &&
      rect.height > 0 &&
      rect.right > reader.left &&
      rect.left < reader.right
    );
  if (visibleContent.length === 0) return undefined;

  const left = Math.max(
    reader.left,
    Math.min(...visibleContent.map((rect) => rect.left)),
  );
  const right = Math.min(
    reader.right,
    Math.max(...visibleContent.map((rect) => rect.right)),
  );
  if (right <= left) return undefined;

  return {
    left,
    top: reader.top,
    right,
    bottom: reader.bottom,
    width: right - left,
    height: reader.height,
  };
}

/**
 * Places one labeled reader artifact into measured free screen space. The
 * result is either wholly inside the reader/canvas intersection and disjoint
 * from every message, composer/action exclusion, and the source anchor, or it
 * is absent. Other semantic cards may overlap by a small, bounded amount to
 * reveal depth without obscuring the reader. There is deliberately no
 * anonymous-dot fallback.
 */
export function placeReaderSemanticArtifact(
  request: ReaderArtifactLayoutRequest,
): ReaderArtifactLayout | undefined {
  const readerBounds = normalizeScreenRect(request.anchor.readerRect);
  const viewport = normalizeScreenRect(request.viewport);
  const intersection = intersectScreenRects(readerBounds, viewport);
  if (intersection === undefined) return undefined;
  const safeBounds = insetScreenRect(intersection, READER_VIEWPORT_MARGIN_PX);
  if (
    safeBounds.width < READER_CARD_MIN_WIDTH_PX ||
    safeBounds.height < READER_CARD_MIN_WIDTH_PX / BASE_CARD_ASPECT
  ) {
    return undefined;
  }

  const occupied = [
    normalizeScreenRect(request.anchor.rect),
    ...request.occupied.map(normalizeScreenRect),
  ]
    .filter((rect) => rect.width > 0 && rect.height > 0)
    .map((rect) => expandScreenRect(rect, READER_CARD_GAP_PX));
  const artifacts = (request.artifacts ?? [])
    .map(normalizeScreenRect)
    .filter((rect) => rect.width > 0 && rect.height > 0);
  const maximumWidth = Math.min(
    READER_CARD_PREFERRED_WIDTH_PX,
    Math.floor(safeBounds.width),
  );
  const widths: number[] = [];
  for (
    let width = maximumWidth;
    width >= READER_CARD_MIN_WIDTH_PX;
    width -= READER_CARD_WIDTH_STEP_PX
  ) {
    widths.push(width);
  }
  if (
    widths.at(-1) !== READER_CARD_MIN_WIDTH_PX &&
    maximumWidth >= READER_CARD_MIN_WIDTH_PX
  ) {
    widths.push(READER_CARD_MIN_WIDTH_PX);
  }

  for (const width of widths) {
    const height = width / BASE_CARD_ASPECT;
    if (height > safeBounds.height) continue;
    const halfWidth = width * 0.5;
    const halfHeight = height * 0.5;
    const preferredX = request.anchor.side < 0
      ? request.anchor.rect.left - READER_CARD_GAP_PX - halfWidth
      : request.anchor.rect.right + READER_CARD_GAP_PX + halfWidth;
    const preferredY = clamp(
      request.anchor.screenY,
      safeBounds.top + halfHeight,
      safeBounds.bottom - halfHeight,
    );
    const xCenters = uniqueFiniteNumbers([
      preferredX,
      clamp(
        preferredX,
        safeBounds.left + halfWidth,
        safeBounds.right - halfWidth,
      ),
      safeBounds.left + halfWidth,
      safeBounds.right - halfWidth,
      safeBounds.left + safeBounds.width * 0.5,
      ...occupied.flatMap((rect) => [
        rect.left - halfWidth,
        rect.right + halfWidth,
      ]),
    ]);
    const yCenters = uniqueFiniteNumbers([
      preferredY,
      safeBounds.top + halfHeight,
      safeBounds.bottom - halfHeight,
      safeBounds.top + safeBounds.height * 0.5,
      ...occupied.flatMap((rect) => [
        rect.top - halfHeight,
        rect.bottom + halfHeight,
      ]),
      ...artifacts.flatMap((rect) => {
        const overlap = Math.min(rect.height, height) *
          MAX_READER_ARTIFACT_OVERLAP_RATIO;
        return [
          rect.top - halfHeight + overlap,
          rect.bottom + halfHeight - overlap,
        ];
      }),
    ]);
    const candidates = xCenters.flatMap((centerX) =>
      yCenters.map((centerY) => ({ centerX, centerY }))
    );
    candidates.sort((left, right) => {
      const leftDistance = squaredDistance(
        left.centerX,
        left.centerY,
        preferredX,
        preferredY,
      );
      const rightDistance = squaredDistance(
        right.centerX,
        right.centerY,
        preferredX,
        preferredY,
      );
      return leftDistance - rightDistance ||
        left.centerY - right.centerY ||
        left.centerX - right.centerX;
    });

    for (const candidate of candidates) {
      const rect = screenRectFromCenter(
        candidate.centerX,
        candidate.centerY,
        width,
        height,
      );
      if (!containsScreenRect(safeBounds, rect)) continue;
      if (occupied.some((other) => screenRectsIntersect(rect, other))) continue;
      const artifactOverlaps = artifacts.filter((other) =>
        screenRectsIntersect(rect, other)
      );
      if (artifactOverlaps.length > 1) continue;
      if (
        artifactOverlaps.some((other) =>
          screenRectOverlapRatio(rect, other) >
            MAX_READER_ARTIFACT_OVERLAP_RATIO + 1e-6
        )
      ) {
        continue;
      }
      return {
        ...candidate,
        width,
        height,
        rect,
      };
    }
  }
  return undefined;
}

export function normalizeScreenRect(
  value: SemanticScreenRect,
): SemanticScreenRect {
  const firstX = Number.isFinite(value.left) ? value.left : 0;
  const secondX = Number.isFinite(value.right)
    ? value.right
    : firstX + (Number.isFinite(value.width) ? value.width : 0);
  const firstY = Number.isFinite(value.top) ? value.top : 0;
  const secondY = Number.isFinite(value.bottom)
    ? value.bottom
    : firstY + (Number.isFinite(value.height) ? value.height : 0);
  const left = Math.min(firstX, secondX);
  const right = Math.max(firstX, secondX);
  const top = Math.min(firstY, secondY);
  const bottom = Math.max(firstY, secondY);
  return {
    left,
    top,
    right,
    bottom,
    width: right - left,
    height: bottom - top,
  };
}

function intersectScreenRects(
  left: SemanticScreenRect,
  right: SemanticScreenRect,
): SemanticScreenRect | undefined {
  const intersectionLeft = Math.max(left.left, right.left);
  const intersectionTop = Math.max(left.top, right.top);
  const intersectionRight = Math.min(left.right, right.right);
  const intersectionBottom = Math.min(left.bottom, right.bottom);
  if (
    intersectionRight <= intersectionLeft ||
    intersectionBottom <= intersectionTop
  ) {
    return undefined;
  }
  return {
    left: intersectionLeft,
    top: intersectionTop,
    right: intersectionRight,
    bottom: intersectionBottom,
    width: intersectionRight - intersectionLeft,
    height: intersectionBottom - intersectionTop,
  };
}

function insetScreenRect(
  rect: SemanticScreenRect,
  amount: number,
): SemanticScreenRect {
  const left = rect.left + amount;
  const top = rect.top + amount;
  const right = Math.max(left, rect.right - amount);
  const bottom = Math.max(top, rect.bottom - amount);
  return {
    left,
    top,
    right,
    bottom,
    width: right - left,
    height: bottom - top,
  };
}

function expandScreenRect(
  rect: SemanticScreenRect,
  amount: number,
): SemanticScreenRect {
  return {
    left: rect.left - amount,
    top: rect.top - amount,
    right: rect.right + amount,
    bottom: rect.bottom + amount,
    width: rect.width + amount * 2,
    height: rect.height + amount * 2,
  };
}

function screenRectFromCenter(
  centerX: number,
  centerY: number,
  width: number,
  height: number,
): SemanticScreenRect {
  const left = centerX - width * 0.5;
  const top = centerY - height * 0.5;
  return {
    left,
    top,
    right: left + width,
    bottom: top + height,
    width,
    height,
  };
}

function containsScreenRect(
  outer: SemanticScreenRect,
  inner: SemanticScreenRect,
): boolean {
  return inner.left >= outer.left &&
    inner.top >= outer.top &&
    inner.right <= outer.right &&
    inner.bottom <= outer.bottom;
}

function screenRectsIntersect(
  left: SemanticScreenRect,
  right: SemanticScreenRect,
): boolean {
  return left.left < right.right &&
    left.right > right.left &&
    left.top < right.bottom &&
    left.bottom > right.top;
}

function screenRectOverlapRatio(
  left: SemanticScreenRect,
  right: SemanticScreenRect,
): number {
  const overlap = intersectScreenRects(left, right);
  if (overlap === undefined) return 0;
  const smallerArea = Math.min(
    left.width * left.height,
    right.width * right.height,
  );
  return smallerArea <= 0
    ? 0
    : (overlap.width * overlap.height) / smallerArea;
}

function uniqueFiniteNumbers(values: readonly number[]): number[] {
  const seen = new Set<string>();
  const result: number[] = [];
  for (const value of values) {
    if (!Number.isFinite(value)) continue;
    const key = value.toFixed(4);
    if (seen.has(key)) continue;
    seen.add(key);
    result.push(value);
  }
  return result;
}

function squaredDistance(
  leftX: number,
  leftY: number,
  rightX: number,
  rightY: number,
): number {
  return (leftX - rightX) ** 2 + (leftY - rightY) ** 2;
}

function clamp(value: number, minimum: number, maximum: number): number {
  return Math.min(maximum, Math.max(minimum, value));
}

export function screenRectsSignature(rects: readonly SemanticScreenRect[]): string {
  return rects.map(screenRectSignature).join(";");
}

function screenRectSignature(rect: SemanticScreenRect): string {
  return [rect.left, rect.top, rect.right, rect.bottom]
    .map((value) => value.toFixed(2))
    .join(",");
}

export function anchorSignature(
  anchors: ReadonlyMap<string, SpatialMessageAnchor>,
): string {
  return [...anchors.values()]
    .sort((left, right) => compareOpaqueSpatialIds(left.id, right.id))
    .map((anchor) =>
      [
        anchor.id,
        anchor.visible ? "1" : "0",
        anchor.overscanOnly ? "1" : "0",
        String(anchor.side),
        anchor.screenX.toFixed(2),
        anchor.screenY.toFixed(2),
        screenRectSignature(normalizeScreenRect(anchor.rect)),
        screenRectSignature(normalizeScreenRect(anchor.readerRect)),
        anchor.world.x.toFixed(4),
        anchor.world.y.toFixed(4),
        anchor.world.z.toFixed(4),
      ].join(":")
    )
    .join("|");
}
