import type { AreaDatum, ChartTone, PieDatum } from "./types.ts";

export interface Point { x: number; y: number }
export interface CubicSegment { from: Point; c1: Point; c2: Point; to: Point }
export interface PieSlice extends PieDatum {
  tone: ChartTone;
  fraction: number;
  path: string;
}
export interface PieModel {
  state: "ready" | "empty" | "invalid";
  message: string;
  total: number;
  slices: PieSlice[];
}
export interface AreaPoint extends AreaDatum { px: number; py: number }
export interface AreaModel {
  state: "ready" | "empty" | "invalid";
  message: string;
  points: AreaPoint[];
  ceiling: number;
  line: string;
  area: string;
  segments: CubicSegment[];
}

export const PIE_SIZE = 180;
export const PIE_RADIUS = 76;
export const AREA_WIDTH = 600;
export const AREA_HEIGHT = 168;
export const AREA_TOP = 10;
export const AREA_BOTTOM = 158;
const TAU = Math.PI * 2;
const f = (n: number) => Number(n.toFixed(4));
const polar = (radius: number, angle: number): Point => ({
  x: PIE_SIZE / 2 + radius * Math.cos(angle),
  y: PIE_SIZE / 2 + radius * Math.sin(angle),
});
const xy = (p: Point) => `${f(p.x)} ${f(p.y)}`;

/** A real full circle needs two arcs; coincident endpoints are not a full arc. */
export function sectorPath(start: number, end: number, innerRadius: number): string {
  if (end <= start) return "";
  const outerStart = polar(PIE_RADIUS, start);
  const outerEnd = polar(PIE_RADIUS, end);
  const large = end - start > Math.PI ? 1 : 0;
  const r = PIE_RADIUS;
  if (end - start >= TAU - 1e-10) {
    const opposite = polar(r, start + Math.PI);
    let path = `M ${xy(outerStart)} A ${r} ${r} 0 1 1 ${xy(opposite)} A ${r} ${r} 0 1 1 ${xy(outerStart)} Z`;
    if (innerRadius > 0) {
      const inner = polar(innerRadius, start);
      const other = polar(innerRadius, start + Math.PI);
      path += ` M ${xy(inner)} A ${innerRadius} ${innerRadius} 0 1 0 ${xy(other)} A ${innerRadius} ${innerRadius} 0 1 0 ${xy(inner)} Z`;
    }
    return path;
  }
  let path = `M ${xy(outerStart)} A ${r} ${r} 0 ${large} 1 ${xy(outerEnd)}`;
  if (innerRadius > 0) {
    path += ` L ${xy(polar(innerRadius, end))} A ${innerRadius} ${innerRadius} 0 ${large} 0 ${xy(polar(innerRadius, start))} Z`;
  } else path += ` L ${PIE_SIZE / 2} ${PIE_SIZE / 2} Z`;
  return path;
}

export function buildPie(data: readonly PieDatum[], variant: "pie" | "donut" = "donut"): PieModel {
  const invalid = (message: string): PieModel => ({ state: "invalid", message, total: 0, slices: [] });
  const ids = new Set<string>();
  let total = 0;
  for (const item of data) {
    if (!item.id || ids.has(item.id)) return invalid("Each category needs a unique, nonempty ID.");
    ids.add(item.id);
    if (!Number.isFinite(item.value) || item.value < 0) return invalid("Category values must be finite and nonnegative.");
    total += item.value;
  }
  if (!Number.isFinite(total)) return invalid("The total is too large to display safely.");
  let angle = -Math.PI / 2;
  const slices = data.map((item, index): PieSlice => {
    const fraction = total > 0 ? item.value / total : 0;
    const end = angle + fraction * TAU;
    const path = sectorPath(angle, end, variant === "pie" ? 0 : 49);
    angle = end;
    return { ...item, tone: item.tone ?? (index % 4 + 1) as ChartTone, fraction, path };
  });
  return { state: total > 0 ? "ready" : "empty", message: "No activity yet", total, slices };
}

/**
 * C1 cubic Hermite interpolation expressed as SVG Bezier segments.
 * At extrema the tangent is zero. Else it is limited to the smaller neighboring
 * secant. Both control points remain between their interval's endpoint values:
 * the Bezier convex hull cannot produce a spurious spike or dip.
 * This deliberately favors a calm, bounded curve over aggressive smoothing.
 */
export function boundedSpline(points: readonly Point[]): CubicSegment[] {
  if (points.length < 2) return [];
  const slopes = points.slice(1).map((point, i) =>
    (point.y - points[i].y) / (point.x - points[i].x));
  const tangents = points.map((_, i) => {
    if (i === 0) return slopes[0];
    if (i === points.length - 1) return slopes[i - 1];
    const left = slopes[i - 1], right = slopes[i];
    if (left === 0 || right === 0 || Math.sign(left) !== Math.sign(right)) return 0;
    return Math.sign(left) * Math.min(Math.abs(left), Math.abs(right));
  });
  return points.slice(1).map((to, i) => {
    const from = points[i];
    const h = (to.x - from.x) / 3;
    return {
      from, to,
      c1: { x: from.x + h, y: from.y + tangents[i] * h },
      c2: { x: to.x - h, y: to.y - tangents[i + 1] * h },
    };
  });
}

export function niceCeiling(value: number): number {
  if (value <= 0) return 1;
  const unit = 10 ** Math.floor(Math.log10(value));
  if (unit === 0) return value; // Subnormal positive data, still not an empty set.
  const step = [1, 1.5, 2, 2.5, 3, 4, 5, 6, 8, 10].find((n) => n * unit >= value) ?? 10;
  const result = step * unit;
  return Number.isFinite(result) && result > 0 ? result : value;
}

export function buildArea(data: readonly AreaDatum[]): AreaModel {
  const blank = (state: "empty" | "invalid", message: string): AreaModel => ({
    state, message, points: [], ceiling: 1, line: "", area: "", segments: [],
  });
  if (!data.length) return blank("empty", "No samples yet");
  for (let i = 0; i < data.length; i++) {
    const point = data[i];
    if (!Number.isFinite(point.x) || !Number.isFinite(point.value) || point.value < 0)
      return blank("invalid", "Samples need finite positions and nonnegative finite values.");
    if (i > 0 && point.x <= data[i - 1].x)
      return blank("invalid", "Sample positions must be strictly increasing; sort and aggregate upstream.");
  }
  const first = data[0].x, last = data[data.length - 1].x;
  const span = last - first;
  if (!Number.isFinite(span)) return blank("invalid", "The sample range is too large to display safely.");
  const maximum = data.reduce((max, point) => Math.max(max, point.value), 0);
  const ceiling = niceCeiling(maximum);
  const points = data.map((point): AreaPoint => ({
    ...point,
    px: data.length === 1 ? AREA_WIDTH / 2 : (point.x - first) / span * AREA_WIDTH,
    py: AREA_BOTTOM - point.value / ceiling * (AREA_BOTTOM - AREA_TOP),
  }));
  // Floating-point positions that collapse cannot safely define spline intervals.
  if (points.some((p, i) => i > 0 && p.px - points[i - 1].px < 1e-9))
    return blank("invalid", "The sample positions are too close to distinguish at this scale.");
  const segments = boundedSpline(points.map((p) => ({ x: p.px, y: p.py })));
  const line = `M ${f(points[0].px)} ${f(points[0].py)}` + segments.map((s) =>
    ` C ${xy(s.c1)} ${xy(s.c2)} ${xy(s.to)}`).join("");
  const area = points.length > 1
    ? `${line} L ${f(points[points.length - 1].px)} ${AREA_BOTTOM} L ${f(points[0].px)} ${AREA_BOTTOM} Z`
    : ""; // One sample is a dot, not an invented trend or area.
  return { state: "ready", message: "", points, ceiling, line, area, segments };
}

/** Nearest-sample hit zones cover the plot, including irregular sample spacing. */
export function sampleBand(points: readonly AreaPoint[], index: number): { left: number; width: number } {
  const left = index === 0 ? 0 : (points[index - 1].px + points[index].px) / 2;
  const right = index === points.length - 1 ? AREA_WIDTH : (points[index].px + points[index + 1].px) / 2;
  return { left: left / AREA_WIDTH * 100, width: (right - left) / AREA_WIDTH * 100 };
}
